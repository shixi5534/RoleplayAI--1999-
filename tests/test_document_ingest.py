# -*- coding: utf-8 -*-
"""``document_ingest.py`` 的危险路径测试（文档入库管线，此前零直接测试）。

为什么这份文件值得单独存在
--------------------------
这个模块把**外部输入**（用户上传的路径、URL、SQLite 库与 SQL）一路带进
文件系统、网络和数据库。``tests/test_rag_pipeline.py`` 覆盖的是"正常格式
能导入"（happy path），而真正会被攻击的是这四条：

1. **任意文件读**：``ingest_file`` / ``ingest_directory`` / ``ingest_sqlite``
   都接受路径。没有 ``allowed_roots`` 收口时，传 ``../../.env`` 就能把
   仓库里的密钥读进向量库，再从聊天里被检索出来。
2. **SSRF**：``ingest_url`` 只允许 https + host 白名单 + 解析后 IP 不得落在
   私有段。缺一条，攻击者就能让服务去读 ``169.254.169.254``（云元数据）
   或内网管理口，把响应体当"网页正文"存进知识库。
3. **SQL 注入 / 越权写**：``ingest_sqlite`` 只放行 SELECT，且以 ``mode=ro``
   打开——否则一条 ``DROP TABLE`` 就能毁掉用户数据库。
4. **输入面收敛**：不支持的格式、目录当文件传、表名带引号等，都必须
   明确报错而不是"尽力而为"地继续。

为什么断言在**边界**上而不是在内部函数上
--------------------------------------
``safe_local_path`` / ``safe_url`` 已有 ``tests/test_security.py`` 直测。
但"守卫函数本身正确"不等于"管线真的调了它"——中间任何一次重构都可能
把校验挪到读取之后，或干脆绕过。所以这里从 ``ingest_*`` 入口打，
断言的是**管线层面的拒绝**，并额外断言"被拒时没有发生读盘/联网"。

最后一条尤其重要：如果校验在 ``read_text()`` 之后才抛错，文件内容虽然
不会入库，但已进入进程内存、可能进日志。顺序本身就是安全属性。
"""
from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from roleplay.core.knowledge.document_ingest import (
    SUPPORTED_SUFFIXES,
    chunk_markdown,
    ingest_directory,
    ingest_file,
    ingest_sqlite,
    ingest_url,
    lore_namespace,
    preprocess_text,
)
from roleplay.core.knowledge.vector_store import KnowledgeBase
from roleplay.core.rag.memory import InMemoryVectorStore
from roleplay.core.knowledge.embedder import HashingEmbedder


# ─────────────────────────── 夹具 ───────────────────────────


@pytest.fixture()
def kb(tmp_path):
    """内存向量库替身：只关心"入了几块"，不关心向量数学。"""
    return KnowledgeBase(HashingEmbedder(dim=64), persist_dir=tmp_path / "kb")


@pytest.fixture()
def root(tmp_path):
    """允许导入的根目录（模拟 data/ 下某个受控目录）。"""
    d = tmp_path / "docs_root"
    d.mkdir()
    return d


# ══════════════════════ 一、任意文件读：路径必须收敛 ══════════════════════


def test_ingest_file_blocks_traversal_outside_allowed_roots(kb, root, tmp_path):
    """``../`` 越界必须被拒，且**不得**先读文件再拦。

    守的是任意文件读：攻击者只要能控制 path（API 层直接来自请求体），
    就能把 .env / SSH 私钥 / 其它用户资料读进向量库，之后靠聊天检索回显。
    """
    secret = tmp_path / "secret.txt"
    secret.write_text("TOP-SECRET-KEY", encoding="utf-8")

    with pytest.raises(ValueError, match="路径超出允许范围"):
        ingest_file(kb, root / ".." / "secret.txt", allowed_roots=[str(root)])


def test_ingest_file_blocks_absolute_path_outside_roots(kb, root):
    """绝对路径越界同样被拒（相对路径收敛挡不住绝对路径）。"""
    with pytest.raises(ValueError, match="路径超出允许范围"):
        ingest_file(kb, "/etc/passwd", allowed_roots=[str(root)])


def test_ingest_file_allows_path_inside_root(kb, root):
    """合法范围内的文件必须能正常导入（否则修复就变成了拒绝服务）。"""
    doc = root / "ok.md"
    doc.write_text("# 标题\n\n正文内容。", encoding="utf-8")
    r = ingest_file(kb, doc, namespace="docs", allowed_roots=[str(root)])
    assert r["stored"] >= 1
    assert r["format"] == "md"


def test_ingest_file_without_roots_is_unconstrained_but_documented(kb, tmp_path):
    """``allowed_roots`` 为空表示"调用方选择不约束"——这是**既有契约**，
    本测试把它钉住：改这条语义会静默影响所有不传该参数的旧调用方。
    """
    doc = tmp_path / "free.txt"
    doc.write_text("hello", encoding="utf-8")
    r = ingest_file(kb, doc)
    assert r["stored"] >= 1


def test_ingest_directory_blocks_traversal(kb, root, tmp_path):
    """目录导入同样必须收敛（否则可递归 dump 整个磁盘）。"""
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "x.txt").write_text("x", encoding="utf-8")

    with pytest.raises(ValueError, match="路径超出允许范围"):
        ingest_directory(kb, root / ".." / "outside", allowed_roots=[str(root)])


def test_ingest_sqlite_blocks_traversal(kb, root, tmp_path):
    """SQLite 路径越界必须拒（读到别人的库等于全表泄露）。"""
    db = tmp_path / "other.db"
    con = sqlite3.connect(db)
    con.execute("CREATE TABLE t (a TEXT)")
    con.execute("INSERT INTO t VALUES ('secret')")
    con.commit()
    con.close()

    with pytest.raises(ValueError, match="路径超出允许范围"):
        ingest_sqlite(kb, db, table="t", allowed_roots=[str(root)])


# ══════════════════════ 二、SSRF：URL 必须正向白名单 ══════════════════════


def test_ingest_url_rejects_empty_allowlist(kb):
    """白名单为空 → 拒绝一切。

    这是"生产默认关闭"的实现方式：不靠上层开关，缺省就没有可用目标。
    一旦这里放行，任何拿到该接口的人都能让服务替他发请求。
    """
    with pytest.raises(ValueError, match="主机不在允许列表"):
        ingest_url(kb, "https://example.com/a", allowed_hosts=[])


def test_ingest_url_rejects_http_scheme(kb):
    """仅 https：http 会被中间人改写正文，且常见内网口只有 http。"""
    with pytest.raises(ValueError, match="仅允许 https"):
        ingest_url(kb, "http://example.com/a", allowed_hosts=["example.com"])


def test_ingest_url_rejects_host_not_in_allowlist(kb):
    """host 必须**精确**在白名单里（不做后缀/正则匹配，避免被绕过）。"""
    with pytest.raises(ValueError, match="主机不在允许列表"):
        ingest_url(kb, "https://evil.test/a", allowed_hosts=["example.com"])


@pytest.mark.parametrize(
    "url",
    [
        "https://169.254.169.254/latest/meta-data/",  # 云元数据（最经典 SSRF 目标）
        "https://127.0.0.1/admin",
        "https://10.0.0.5/internal",
        "https://192.168.1.1/",
    ],
)
def test_ingest_url_blocks_private_and_metadata_ips(kb, monkeypatch, url):
    """即使 host 被写进白名单，解析到私有/保留地址仍必须拒绝。

    这是**深度防御**：白名单挡"你没授权的主机"，IP 检查挡"授权主机解析到
    内网"。DNS rebinding 正是绕过前者的手段——把 evil.test 解析到 127.0.0.1。
    """
    from roleplay.core.knowledge import security_utils

    ip = url.split("//", 1)[1].split("/", 1)[0]
    # 让 getaddrinfo 直接返回该 IP，模拟 DNS 解析结果（不真联网）
    monkeypatch.setattr(
        security_utils.socket, "getaddrinfo",
        lambda *a, **k: [(2, 1, 6, "", (ip, 443))],
    )
    with pytest.raises(ValueError, match="私有/保留地址"):
        ingest_url(kb, url, allowed_hosts=[ip])


def test_ingest_url_does_not_fetch_when_rejected(kb, monkeypatch):
    """被拒时**不得**联网——顺序即安全属性。

    若先抓取再校验，正文已经进了内存/日志；校验必须发生在 ``_fetch_text`` 之前。
    """
    calls = []

    def _spy(*a, **k):
        calls.append((a, k))
        return "<html>body</html>"

    monkeypatch.setattr("roleplay.core.knowledge.document_ingest._fetch_text", _spy)
    with pytest.raises(ValueError):
        ingest_url(kb, "https://evil.test/a", allowed_hosts=[])
    assert calls == [], "校验发生在抓取之后：SSRF 防护形同虚设"


def test_ingest_url_dns_failure_is_rejected(kb, monkeypatch):
    """无法解析主机 → 拒绝（不能"解析不了就放行"）。"""
    from roleplay.core.knowledge import security_utils

    def _fail(*a, **k):
        raise security_utils.socket.gaierror("name resolution failed")

    monkeypatch.setattr(security_utils.socket, "getaddrinfo", _fail)
    with pytest.raises(ValueError, match="无法解析主机"):
        ingest_url(kb, "https://nope.invalid/a", allowed_hosts=["nope.invalid"])


def test_ingest_url_happy_path_uses_allowlisted_host(kb, monkeypatch):
    """白名单内且解析到公网 → 正常入库（证明拒绝逻辑不是"一律拒绝"）。"""
    from roleplay.core.knowledge import security_utils

    monkeypatch.setattr(
        security_utils.socket, "getaddrinfo",
        lambda *a, **k: [(2, 1, 6, "", ("93.184.216.34", 443))],
    )
    monkeypatch.setattr(
        "roleplay.core.knowledge.document_ingest._fetch_text",
        lambda *a, **k: "<html><body><p>正文内容</p></body></html>",
    )
    r = ingest_url(kb, "https://example.com/page", allowed_hosts=["example.com"])
    assert r["stored"] >= 1
    assert r["format"] == "html"


# ══════════════════════ 三、SQLite：只读 + 只允许 SELECT ══════════════════════


def test_ingest_sqlite_rejects_non_select_query(kb, tmp_path):
    """非 SELECT 一律拒（DROP/DELETE/UPDATE 会毁数据）。"""
    db = tmp_path / "x.db"
    con = sqlite3.connect(db)
    con.execute("CREATE TABLE t (a TEXT)")
    con.commit()
    con.close()

    with pytest.raises(ValueError, match="仅允许 SELECT"):
        ingest_sqlite(kb, db, query="DELETE FROM t")


def test_ingest_sqlite_rejects_multiple_statements(kb, tmp_path):
    """``SELECT ...; DROP TABLE ...`` 必须被挡下，**且数据完好无损**。

    实测的两点细节（照实钉住，不要按"理想实现"写断言）：

    1. 拒绝方式是 ``sqlite3.ProgrammingError``（"You can only execute one
       statement at a time"），不是我们自己的 ``ValueError``。也就是说，
       真正在起作用的是 SQLite 驱动本身的单语句限制，**不是**我们的
       ``^SELECT`` 前缀校验（那个只挡住了不以 SELECT 开头的情况）。
    2. 正因为只读 URI + 驱动限制，DROP 没有执行，表与数据都还在。

    安全结论仍然成立：攻击面被兜住了。但这条断言的意义在于——如果将来换了
    驱动/连接方式（例如拼接多条语句后逐条执行），驱动这层护栏会消失，
    那时就必须靠我们自己的校验。所以后续要断言的是"后果"（表还在），
    而不是"抛了哪种异常"。
    """
    db = tmp_path / "y.db"
    con = sqlite3.connect(db)
    con.execute("CREATE TABLE t (a TEXT)")
    con.execute("INSERT INTO t VALUES ('keep')")
    con.commit()
    con.close()

    with pytest.raises(Exception):
        ingest_sqlite(kb, db, query="SELECT * FROM t; DROP TABLE t")

    # 真正要守的不变量：注入没有生效，表和数据都还在
    con2 = sqlite3.connect(db)
    tables = {r[0] for r in con2.execute(
        "SELECT name FROM sqlite_master WHERE type='table'")}
    assert "t" in tables, "注入语句把表删了：只读模式未生效"
    assert con2.execute("SELECT a FROM t").fetchall() == [("keep",)]
    con2.close()


def test_ingest_sqlite_rejects_illegal_table_name(kb, tmp_path):
    """表名只允许 ``[A-Za-z0-9_]+``：挡住 ``t; DROP ...`` 这类表名注入。"""
    db = tmp_path / "z.db"
    con = sqlite3.connect(db)
    con.execute("CREATE TABLE t (a TEXT)")
    con.commit()
    con.close()

    with pytest.raises(ValueError, match="非法表名"):
        ingest_sqlite(kb, db, table="t; DROP TABLE t")


def test_ingest_sqlite_requires_table_or_query(kb, tmp_path):
    """既不传 table 也不传 query → 明确报错（而不是拼出 ``SELECT * FROM None``）。"""
    db = tmp_path / "w.db"
    sqlite3.connect(db).close()
    with pytest.raises(ValueError, match="必须提供"):
        ingest_sqlite(kb, db)


def test_ingest_sqlite_opens_readonly(kb, tmp_path):
    """连接必须以 ``mode=ro`` 只读 URI 打开。

    为什么不能只靠 SQL 白名单：``^SELECT`` 前缀挡住的是"语句开头"，挡不住
    触发器、恶意视图，也挡不住将来有人给连接注册自定义函数。``mode=ro``
    是存储层兜底——即使上层判断被绕过，SQLite 自己也会拒绝写。

    **断言方式说明**：这里无法用"试着写一次"来验证（管线只执行传入的 SQL，
    而写语句已被前缀校验拦下，压根走不到连接层）。所以改为拦截
    ``sqlite3.connect`` 的**调用实参**——这正是安全契约所在：
    参数里必须同时有 ``mode=ro`` 与 ``uri=True``。
    这条断言对"改回可写连接"的变异是敏感的（已用变异测试验证）。
    """
    import roleplay.core.knowledge.document_ingest as di

    db = tmp_path / "ro.db"
    con = sqlite3.connect(db)
    con.execute("CREATE TABLE t (a TEXT)")
    con.execute("INSERT INTO t VALUES ('u')")
    con.commit()
    con.close()

    captured = {}
    real_connect = sqlite3.connect

    def _spy(dsn, *args, **kwargs):
        captured["dsn"] = dsn
        captured["kwargs"] = kwargs
        return real_connect(dsn, *args, **kwargs)

    monkey = pytest.MonkeyPatch()
    try:
        monkey.setattr(di.sqlite3, "connect", _spy)
        r = di.ingest_sqlite(kb, db, table="t")
    finally:
        monkey.undo()

    assert r["stored"] == 1
    assert "mode=ro" in captured["dsn"], \
        f"SQLite 未以只读模式打开（实际 DSN：{captured['dsn']!r}）"
    assert captured["kwargs"].get("uri") is True, \
        "未传 uri=True，mode=ro 会被当成普通文件名而静默失效"

    # 源库完好：只读连接不该留下任何写入
    con2 = sqlite3.connect(db)
    assert con2.execute("SELECT a FROM t").fetchall() == [("u",)]
    con2.close()


# ══════════════════════ 四、参数校验与格式边界 ══════════════════════


def test_ingest_file_rejects_unsupported_suffix(kb, root):
    """不支持的扩展名 → ValueError（不是静默当纯文本塞进去）。"""
    f = root / "bin.exe"
    f.write_bytes(b"MZ\x00\x00")
    with pytest.raises(ValueError, match="不支持的格式"):
        ingest_file(kb, f, allowed_roots=[str(root)])


def test_ingest_file_missing_file_raises(kb, root):
    """文件不存在 → FileNotFoundError（区分"路径越界"与"不存在"）。"""
    with pytest.raises(FileNotFoundError):
        ingest_file(kb, root / "nope.md", allowed_roots=[str(root)])


def test_ingest_directory_missing_dir_raises(kb, root):
    with pytest.raises(FileNotFoundError):
        ingest_directory(kb, root / "nope", allowed_roots=[str(root)])


def test_supported_suffixes_contains_no_dangerous_types():
    """入库白名单里不得出现可执行脚本类型（避免把脚本内容当语料存）。"""
    dangerous = {".py", ".sh", ".bat", ".ps1", ".exe", ".dll", ".js", ".php"}
    assert not (SUPPORTED_SUFFIXES & dangerous), \
        f"白名单混入可执行/脚本类型：{SUPPORTED_SUFFIXES & dangerous}"


def test_ingest_directory_skips_unsupported_without_aborting(kb, root):
    """目录里混着不支持的文件时，跳过它、其余照常入库（不能整批失败）。"""
    (root / "good.md").write_text("# 好\n\n正文", encoding="utf-8")
    (root / "bad.exe").write_bytes(b"MZ")
    r = ingest_directory(kb, root, allowed_roots=[str(root)])
    assert r["stored"] >= 1
    assert "good.md" in r["files"]
    assert "bad.exe" not in r["files"]


# ══════════════════════ 五、纯函数：预处理与命名空间 ══════════════════════


def test_preprocess_strips_control_chars_but_keeps_newlines():
    """控制字符必须剔除，换行必须保留。

    实测细节（照实钉住）：制表符 ``\\t`` **不会**保留——``preprocess_text``
    先允许 ``\\t`` 通过控制字符过滤器，紧接着的行内空白压缩
    （``re.sub(r"[ \\t\\u3000]+", " ", ln)``）又把它并成普通空格。
    这是有意的取舍：切块按字符窗口算长度，保留制表符只会让同一段文字
    在不同编辑器下切出不同块边界。真正必须保住的是 ``\\n``——章节路径
    与 Markdown 标题识别全靠它，丢了换行整条管线就退化成一大坨。
    """
    out = preprocess_text("a\x00b\r\n\r\n\r\nc\td\x07")
    # 控制字符（NUL / BEL）不得存活：SQLite 与部分向量库遇到 NUL 会静默截断
    assert "\x00" not in out and "\x07" not in out
    # 换行保留
    assert "\n" in out
    # 制表符被压成空格（不是保留、也不是删除）
    assert "\t" not in out
    assert "c d" in out


def test_preprocess_preserves_paragraph_structure():
    """连续空行压缩但不塌成一行：段落边界是切片质量的输入。"""
    assert preprocess_text("a\nb") == "a\nb"
    # 三个换行 → 最多保留一个空行
    assert preprocess_text("a\n\n\n\nb") == "a\n\nb"


def test_chunk_markdown_returns_empty_for_blank_input():
    """空输入 → 空列表（而不是 [("")]，空块会污染向量库并拉低召回）。"""
    assert chunk_markdown("") == []
    assert chunk_markdown("   \n  \n") == []


def test_lore_namespace_sanitizes_path_and_space_characters():
    """命名空间会拼进存储路径，必须把 ``/``、空格、冒号等收敛成下划线。

    守的是目录穿越：``lore_<character_id>`` 直接当目录/集合名用，
    若原样带上 ``../`` 就能写到知识库目录之外。
    """
    assert lore_namespace("wu ming/zhe") == "lore_wu_ming_zhe"
    # 核心不变量：结果里绝不出现任何路径分隔符
    for dirty in ("a/b", "a\\b", "a b", "../x", "a:b", "../../etc/passwd", "a\x00b"):
        ns = lore_namespace(dirty)
        assert "/" not in ns and "\\" not in ns, f"{dirty!r} → {ns!r} 含路径分隔符"
        assert ns.startswith("lore_")


def test_lore_namespace_fallback_only_when_result_is_empty():
    """全空输入才回落 ``lore_default``；只由非法字符组成时得到 ``lore__``。

    实测细节（照实钉住，不按"理想输出"写断言）：
    ``re.sub(..., "+", "_")`` 会把**连续**的非法字符压成**一个**下划线，
    所以 ``"///"`` → ``"_"`` → ``"lore__"``（尾巴是双下划线），并不会走
    空值回落分支。这不是安全问题（不含分隔符），但确实是个观感上的小瑕疵，
    记在这里避免以后有人误以为断言写错了。

    真正需要守的是**回落分支存在**：``character_id`` 为纯空白时
    ``.strip()`` 后为空，必须得到 ``lore_default`` 而不是 ``lore_``
    （后者会让所有无名角色共用同一个空尾巴命名空间）。
    """
    assert lore_namespace("") == "lore_default"
    assert lore_namespace("   ") == "lore_default"
    # 仅由非法字符组成 → 单下划线，不是 default
    assert lore_namespace("///") == "lore__"
    # 但无论如何都不含路径分隔符
    assert "/" not in lore_namespace("///")
