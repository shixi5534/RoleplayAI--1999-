"""session_id 转义的**单射性**与**可逆性**——隐私级不变量的性质测试。

## 它防的是什么（用户可见后果）

**跨会话记忆泄漏**。Web 端 `session_id` 由客户端提供（前端生成 UUID 后存
localStorage），服务端只把它当一个不透明键。若转义**不是单射**，两个不同的
`session_id` 会映射到同一个文件：

    旧实现：_safe("a:b")   == "_safe"("a_x3ab")  == "a_x3ab"
            _safe("qq:private:123") == _safe("qq_x3aprivate_x3a123")

于是任何客户端只要把 `qq_x3aprivate_<uin>` 这个字符串当成自己的 `session_id`
提交，就能读到**别人 QQ 私聊的记忆**——对话历史里是完整的人设、剧情与用户
自述。这不是"数据轻微串味"，是**可被主动利用的隐私缺陷**。

同一根因还有第二种形态：`escaped[:128]` 的截断发生在转义之后，长 id 截断后
也可能碰撞（两个不同会话的历史被合并，表现为"角色记得我没说过的事"）。

## 历史事故

- 原始 bug 由本文件的测试发现（2026-12-08，"把历史 bug 转成属性测试"专项）。
  `session_memory._safe` 的 docstring 当时只写了「转义既保住文件名安全，
  又不丢渠道记忆」，**没有**声明单射性——那条隐式假设从未被写成命题。
- 同一函数的**前一次**修复（QQ 渠道 id 含冒号被整条拒绝 → 记忆全失）说明
  这个函数历史上已经因为"没想清楚 id 空间"出过一次事故。两次事故是同一个
  认知缺口：文件的键空间 ≠ 输入的 id 空间。

## 为什么是性质而不是样本

样本测试只能证明"我挑的这几个 id 不碰撞"。而这是一个**编码函数**，它的正确性
要求对**整个输入域**成立。hypothesis 能生成任意 Unicode（含代理对、组合字符、
零宽字符、超长串），恰好是人工挑不出来的那些。

## 形式化命题

设 `E = _escape_session_id`，`D = _unescape_session_id`，`S = _safe`：

- **I1（单射）**：`S(x) == S(y) ⟹ x == y`（对编码后的前缀而言）
- **I2（可逆）**：`D(E(x)) == x`
- **I3（字符集）**：`E(x)` 只含 `[A-Za-z0-9_-]`，且长度受控
- **I4（迁移保真）**：存量旧格式文件名映射到唯一的新格式名，且不同旧名不撞
"""
from __future__ import annotations

import pytest
from hypothesis import HealthCheck, given, settings as hyp_settings
from hypothesis import strategies as st

from roleplay.core.session_memory import (
    _escape_session_id,
    _unescape_session_id,
    SessionMemory,
)

FAST = hyp_settings(
    max_examples=200, deadline=None, suppress_health_check=[HealthCheck.too_slow]
)

# 病态字母表：冒号/下划线（历史 bug 的核心）、路径分隔符、点、百分号、
# 零宽字符、组合字符、代理对边界、全角、超长重复。
NASTY = st.text(
    alphabet=st.sampled_from(
        list("abZ09:-_.%/\\ ~中文日한")
        + ["\x00", "\x1f", "\u200b", "\u200d", "\ufeff", "😀", "𝄞", "\u0301", "：" , "＿"]
    ),
    min_size=0,
    max_size=40,
)

SAFE_ALPHABET = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-"


# ── I1：单射 ──

def test_i1_the_original_collision_is_gone():
    """I1 的最小反例：旧实现的两个碰撞对。

    这是**本次修复针对的那个 bug** 的直接回归。它必须永远红不了，
    且必须能被一眼看懂——所以固定写死这两个具体值，而不是靠随机。
    """
    # 冒号 vs 字面量 "_x3a"
    assert SessionMemory._safe("a:b") != SessionMemory._safe("a_x3ab")
    # 真实 QQ 渠道 id vs 它的转义外形（这就是攻击者会提交的字符串）
    assert SessionMemory._safe("qq:private:123") != SessionMemory._safe(
        "qq_x3aprivate_x3a123"
    )
    assert SessionMemory._safe("qq:private:123") == "qq_x3a_private_x3a_123"


def test_i1b_underscore_itself_is_escaped():
    """I1 的第二形态：`_` 自己必须被转义，否则 `_x3a_` 仍会与 `:` 撞。

    若把 `_` 当安全字符保留，则：

        escape("_x3a_") == "_" + "x3a" + "_" == escape(":")

    单射性立刻再次破坏。这条测试就是"为什么不能图省事少转义一个字符"。
    """
    assert _escape_session_id("_x3a_") != _escape_session_id(":")
    assert _escape_session_id("_x3a_") == "_x5f_x3a_x5f_"


@FAST
@given(a=NASTY, b=NASTY)
def test_i1c_no_two_inputs_share_a_file_key(a, b):
    """I1 的随机版：任意两个不同 id，其文件键必须不同。

    注意跳过"转义后超 128 被截断"的情形——那是 I1 的**已知边界**，
    由 I1d 单独断言（截断必然损失单射性，只能靠更保守的截断策略缓解）。
    """
    ea = SessionMemory._safe(a)
    eb = SessionMemory._safe(b)
    if ea is None or eb is None:
        return
    # 只在未触发截断时断言严格单射
    if _escape_session_id(a) == ea and _escape_session_id(b) == eb:
        assert ea != eb or a == b, f"{a!r} 与 {b!r} 撞到同一个文件键 {ea!r}"


def test_i1d_truncation_collision_is_bounded():
    """I1d：**已知边界**——超长 id 截断后可能碰撞，但截断必须是"块边界安全"的。

    如实记录而不是假装没有：转义把长度放大（每个非法字符从 1 字节变 5+ 字节），
    所以 128 上限对超长 id 确实会截断。但要求两条：

    1. 正常 id（UUID 36 字符、QQ `qq:private:<uin>` 约 25 字符）**永不触发截断**；
    2. 截断结果必须仍是**合法转义串**（不切断 `_xHH_` 块），否则
       `_canonical_stem` 会把它误当旧格式再解码一次 → 文件名二次漂移
       （这正是性质测试抓到的第二个 bug）。
    """
    long_id = "a" * 200 + ":"
    escaped = _escape_session_id(long_id)
    assert len(escaped) > 128
    safe = SessionMemory._safe(long_id)
    assert safe is not None
    assert len(safe) <= 128
    # ② 截断后不得漂移：自己就是规范形式
    assert SessionMemory._canonical_stem(safe) == safe, (
        f"截断产生了非法中间态：{safe!r}"
    )
    # ③ 截断后仍可反解（损失尾部，但不是乱码）
    assert _unescape_session_id(safe).startswith("a" * 100)

    # ① 正常 id 一律不截断（前端 UUID / QQ / 群聊 / 脚本四种真实形态）
    for real in (
        "0671ced5-e21a-45de-9c76-fae748866147",     # 前端 UUID
        "qq:private:3360431635",                    # QQ 私聊
        "qq:group:933785402:3360431635",            # QQ 群聊
        "e2e_verify_session",                       # 脚本
    ):
        safe = SessionMemory._safe(real)
        assert safe is not None and len(safe) <= 128
        # 已是安全字符集的 id 走 `_SAFE` 快路径**原样保留**（零迁移成本）；
        # 含非法字符的走转义。两条路径都不许截断。
        if all(c.isascii() and (c.isalnum() or c in "-_") for c in real):
            assert safe == real, f"安全 id 被改写了：{real!r} -> {safe!r}"
        else:
            assert safe == _escape_session_id(real)


def test_i1e_fast_path_no_longer_opens_the_escape_block_collision():
    """I1 的第三形态（2026-12-15 修）：**转义产物本身就是"安全 id"**。

    转义只用 `[A-Za-z0-9_-]`，所以 `_safe` 的 `_SAFE` 快路径会把转义产物照原样
    返回——而攻击者提交的正是这个串：

        _safe("qq:private:3360431635")        == "qq_x3a_private_x3a_3360431635"
        _safe("qq_x3a_private_x3a_3360431635") == 同一个串   # 旧快路径原样返回

    修法：快路径只留给**不含 `_x<hex>_` 字面量**的安全 id；含块字面量的串再走
    一次 `_escape_session_id`（`_` → `_x5f_`）。

    这里同时钉住代价：**单射优先，牺牲幂等**。两者不可兼得（见 `_safe` docstring）。
    """
    victim = SessionMemory._safe("qq:private:3360431635")
    attacker = SessionMemory._safe("qq_x3a_private_x3a_3360431635")
    assert victim == "qq_x3a_private_x3a_3360431635"
    assert attacker != victim, f"快路径又把转义产物原样返回了：{attacker!r}"
    assert attacker == "qq_x5f_x3a_x5f_private_x5f_x3a_x5f_3360431635"

    # 端到端：攻击者读不到受害者历史
    mem = SessionMemory(persist_dir=None, max_turns=50, max_total_chars=0)
    mem.append("qq:private:3360431635", "user", "受害者的秘密")
    mem.append("qq_x3a_private_x3a_3360431635", "user", "攻击者的一句话")
    assert [t["content"] for t in mem.get_history("qq:private:3360431635")] == [
        "受害者的秘密"
    ]
    assert [t["content"] for t in mem.get_history("qq_x3a_private_x3a_3360431635")] == [
        "攻击者的一句话"
    ]

    # 零迁移成本仍然成立：不含块字面量的安全 id（UUID / 旧脚本 id）原样保留
    for real in ("0671ced5-e21a-45de-9c76-fae748866147", "e2e_verify_session", "arc-0"):
        assert SessionMemory._safe(real) == real


# ── I2：可逆 ──

@FAST
@given(s=NASTY)
def test_i2_escape_then_unescape_roundtrips(s):
    """I2：`D(E(x)) == x`。可逆 ⟹ 单射（数学上更强）。

    可逆性还有一个工程价值：**迁移存量文件**必须能从文件名还原原始 session_id。
    没有它，改了转义规则就等于把所有历史会话"改名为无人认领的孤儿文件"。
    """
    assert _unescape_session_id(_escape_session_id(s)) == s


@FAST
@given(s=NASTY)
def test_i2b_safe_is_idempotent_for_already_safe_ids(s):
    """I2b：已经是安全字符集的 id 必须**原样**保留（UUID 零迁移）。

    `arc-0`、`0671ced5-...` 这类 id 若被改写，存量 185 个会话文件全部失联。
    注意 `_` 不在"原样保留"集合里（它被转义成 `_x5f_`），所以这条要排除含 `_` 的输入。
    """
    if not s or any(c not in SAFE_ALPHABET for c in s):
        return
    if len(s) > 128:
        return
    assert SessionMemory._safe(s) == s


# ── I3：字符集与长度 ──

@FAST
@given(s=NASTY)
def test_i3_escaped_form_is_filesystem_safe(s):
    """I3：转义结果只含 `[A-Za-z0-9_-]`，因此不可能路径穿越/注入。

    这是 `_safe` 存在的**原始理由**（安全），必须继续成立——修单射性不能
    把安全检查弄丢。特别断言：结果里不含 `/`、`\\`、`.`、`:`、NUL。
    """
    e = _escape_session_id(s)
    assert e == "" or all(c.isascii() and (c.isalnum() or c in "-_") for c in e), (
        f"{s!r} 转义出非法字符：{e!r}"
    )
    for bad in ("/", "\\", ".", ":", "\x00", ".."):
        assert bad not in e


def test_i3b_no_path_traversal():
    """I3b：经典穿越载荷都被中和（样本补充，覆盖随机生成不易命中的长串）。"""
    for evil in ("../etc/passwd", "..\\..\\windows", "a/../../b", "/abs/path", "C:\\x"):
        safe = SessionMemory._safe(evil)
        assert safe and "/" not in safe and "\\" not in safe and ".." not in safe


# ── I4：存量文件迁移 ──

def test_i4_legacy_migration_maps_to_new_format():
    """I4：显式迁移把旧格式文件名映射到**新格式**，且新旧名一一对应。

    存量证据（`data/sessions/` 实测存在）：`qq_x3aprivate_x3a3360431635.json`
    是旧格式。迁移本身**不在启动路径上**（见 I1f 的不可判定性论证），
    由 `migrate_legacy_files()` 显式执行。

    这条测试只验证**映射规则**正确：旧名解码 → 原始 id → 新名编码。
    """
    import re as _re

    cases = {
        "qq_x3aprivate_x3a3360431635": ("qq:private:3360431635",
                                        "qq_x3a_private_x3a_3360431635"),
        "qq_x3agroup_x3a933785402_x3a3360431635": (
            "qq:group:933785402:3360431635",
            "qq_x3a_group_x3a_933785402_x3a_3360431635",
        ),
    }
    for old, (raw_id, new) in cases.items():
        # 旧规则解码出原始 id
        decoded = _re.sub(
            r"_x([0-9a-f]{2})(?!_)", lambda m: chr(int(m.group(1), 16)), old
        )
        assert decoded == raw_id, f"{old} 解码得 {decoded!r}，期望 {raw_id!r}"
        # 新规则编码出目标名
        assert _escape_session_id(raw_id) == new
        # 目标名可反解回原始 id（迁移可逆）
        assert _unescape_session_id(new) == raw_id


def test_i4a_explicit_migration_actually_renames_files():
    """I4a：`migrate_legacy_files()` 真的改盘、且不覆盖已存在的目标。

    重点验证「不覆盖」：目标已存在时跳过并报告，绝不把两份历史合成一份。
    """
    import json
    import tempfile
    from pathlib import Path

    with tempfile.TemporaryDirectory() as tmp:
        d = Path(tmp)
        old = d / "qq_x3aprivate_x3a555.json"
        old.write_text(json.dumps([{"role": "user", "content": "旧", "ts": 1.0}]),
                       encoding="utf-8")
        mem = SessionMemory(persist_dir=d, max_turns=50, max_total_chars=0)
        moved = mem.migrate_legacy_files()
        assert old.name in moved
        assert (d / "qq_x3a_private_x3a_555.json").exists()

    # 目标已存在的情形：跳过而不是覆盖
    with tempfile.TemporaryDirectory() as tmp:
        d = Path(tmp)
        (d / "qq_x3aprivate_x3a556.json").write_text(
            json.dumps([{"role": "user", "content": "旧", "ts": 1.0}]), encoding="utf-8")
        (d / "qq_x3a_private_x3a_556.json").write_text(
            json.dumps([{"role": "user", "content": "新", "ts": 2.0}]), encoding="utf-8")
        mem = SessionMemory(persist_dir=d, max_turns=50, max_total_chars=0)
        moved = mem.migrate_legacy_files()
        assert " (skipped: 目标已存在)" in moved.get("qq_x3aprivate_x3a556.json", "")
        # 目标内容未被旧文件覆盖
        kept = json.loads((d / "qq_x3a_private_x3a_556.json").read_text(encoding="utf-8"))
        assert kept[0]["content"] == "新"


@FAST
@given(s=NASTY)
def test_i4b_current_format_stems_are_left_alone(s):
    """I4b：**已是新格式**的文件名不得被再迁移一次（否则幂等性破坏、文件漂移）。

    `_canonical_stem` 对 UUID / 纯安全 id / 新格式串都必须返回自身。
    这条测试抓到了本文件的**第二个真 bug**：`escaped[:128]` 把 `_xHH_` 块切成
    非法中间态（如 `..._x3`），`_canonical_stem` 于是把它当旧格式再解码一次，
    产生二次转义。修法是 `_truncate_escaped` 按块边界回退。
    """
    new_fmt = SessionMemory._safe(s) or "x"
    assert SessionMemory._canonical_stem(new_fmt) == new_fmt, (
        f"新格式串被二次迁移：{new_fmt!r} -> {SessionMemory._canonical_stem(new_fmt)!r}"
    )


def test_i4c_migration_is_injective_on_real_stems():
    """I4c：迁移映射在真实存量文件名上单射（不同旧名不许撞到同一新名）。"""
    real_stems = [
        "qq_x3aprivate_x3a3360431635",
        "qq_x3agroup_x3a933785402_x3a3360431635",
        "arc-0", "arc-1", "arc-2", "arc-3",
        "acc",
        "cmit_probe_01", "cmit_probe_02",
        "e2e_verify_session", "verify_scope",
        "0671ced5-e21a-45de-9c76-fae748866147",
        "21e0fed9-3dfb-4f9d-8bb4-35746f50c294",
    ]
    mapped = [SessionMemory._canonical_stem(s) for s in real_stems]
    assert len(set(mapped)) == len(mapped), f"迁移后碰撞：{mapped}"


# ── 集成：真实 SessionMemory 上的跨会话隔离 ──

def test_i1e_real_memory_does_not_leak_across_colliding_ids():
    """I1e：**端到端**——两个历史上会碰撞的 id，在真实 SessionMemory 上不共享历史。

    这是本文件的核心断言：不是"转义函数看起来对"，而是"两个会话真的读不到
    对方的历史"。用一个临时目录跑真实的 append/get_history 路径。
    """
    import tempfile
    from pathlib import Path

    with tempfile.TemporaryDirectory() as tmp:
        d = Path(tmp)
        mem = SessionMemory(persist_dir=d, max_turns=50, max_total_chars=0)
        # 模拟攻击者：victim 用真实 QQ id，attacker 用它的旧转义外形
        mem.append("qq:private:123", "user", "受害者的秘密")
        mem.append("qq_x3aprivate_x3a123", "user", "攻击者的一句话")

        victim = mem.get_history("qq:private:123")
        attacker = mem.get_history("qq_x3aprivate_x3a123")
        assert [t["content"] for t in victim] == ["受害者的秘密"], (
            f"受害者历史被污染：{victim}"
        )
        assert [t["content"] for t in attacker] == ["攻击者的一句话"], (
            f"攻击者读到了别人的历史：{attacker}"
        )

        # 重新加载（模拟重启）后仍隔离且各自完好
        reloaded = SessionMemory(persist_dir=d, max_turns=50, max_total_chars=0)
        assert [t["content"] for t in reloaded.get_history("qq:private:123")] == [
            "受害者的秘密"
        ]
        assert [
            t["content"] for t in reloaded.get_history("qq_x3aprivate_x3a123")
        ] == ["攻击者的一句话"]


def test_i1f_legacy_migration_is_explicit_and_lossless():
    """I1f：旧格式文件由**显式** `migrate_legacy_files()` 迁移，不是启动时瞎猜。

    这条测试记录了本专项最重要的一个**否定结论**：

    > 「自动迁移旧文件名」与「跨会话不串味」在字符串层面**不可兼得**。

    理由：旧实现产生 ``qq_x3aprivate_x3a123``（冒号 → ``_x3a``，无尾部 ``_``）；
    新格式是 ``qq_x3a_private_x3a_123``。而 ``qq_x3aprivate_x3a123`` 这个字符串
    同时是：

    - 旧命名空间里 ``qq:private:123`` 的**合法文件名**；
    - 新命名空间里某个**真实 session_id** 的合法值（攻击者可以就这么提交）。

    字符串层面无信息区分二者。任何"启动时自动迁移"都会把后者当旧文件改名，
    从而把攻击者的会话合并进受害者的历史——**这正是要修的那个洞**。

    故取舍：**安全优先**。升级后旧会话不会自动出现（显式调一次迁移即可），
    但绝不会串到别的会话。「暂时读不到」可修复，「读到别人的记忆」不可逆。
    """
    import json
    import tempfile
    from pathlib import Path

    with tempfile.TemporaryDirectory() as tmp:
        d = Path(tmp)
        legacy = d / "qq_x3aprivate_x3a999.json"   # 旧格式：: → _x3a（无尾部 _）
        legacy.write_text(
            json.dumps([{"role": "user", "content": "升级前的旧记忆", "ts": 1.0}]),
            encoding="utf-8",
        )
        # ① 启动**不**自动迁移：旧文件原样在盘上，且不会被塞进任何会话
        mem = SessionMemory(persist_dir=d, max_turns=50, max_total_chars=0)
        assert legacy.exists(), "启动路径不应改动磁盘（自动迁移会引入串味）"
        assert mem.get_history("qq:private:999") == [], (
            "自动读到了未迁移的旧文件——说明自动迁移又回来了"
        )

        # ② 显式迁移后，用**原始 id** 能读到旧记忆
        moved = mem.migrate_legacy_files()
        assert moved, f"显式迁移未生效：{moved}"
        assert not legacy.exists(), "迁移后旧文件应已改名"
        new_name = d / "qq_x3a_private_x3a_999.json"
        assert new_name.exists(), f"迁移目标名不对：{list(d.glob('*.json'))}"

        reloaded = SessionMemory(persist_dir=d, max_turns=50, max_total_chars=0)
        got = reloaded.get_history("qq:private:999")
        assert [t["content"] for t in got] == ["升级前的旧记忆"], (
            f"显式迁移后仍读不到旧记忆：{got}"
        )


def test_i1g_auto_migration_would_have_created_the_leak():
    """I1g：**证明**自动迁移会造成串味（把 I1f 的取舍钉成可执行事实）。

    构造一个"长得像旧转义"的真实 session_id（攻击者的 id），再放一个真正的
    旧格式文件。若 `_canonical_stem` 自动迁移，两者会映射到同一个文件；
    当前实现**不**自动迁移，故保持隔离。
    """
    attacker_id = "qq_x3aprivate_x3a123"      # 攻击者提交的真实 id（全安全字符）
    victims_stem = "qq_x3aprivate_x3a123"     # 受害者的旧格式文件名（同一串！）

    # 当前实现：两者都是"原样"，但它们是**同一个文件**——这正是不可判定处。
    assert SessionMemory._canonical_stem(victims_stem) == victims_stem

    # 若走旧迁移逻辑，它会解码成 qq:private:123 并改名 →
    # 攻击者的写入就会落到受害者的历史里。
    import re as _re

    legacy_decoded = _re.sub(
        r"_x([0-9a-f]{2})(?!_)", lambda m: chr(int(m.group(1), 16)), victims_stem
    )
    assert legacy_decoded == "qq:private:123", (
        "旧迁移逻辑确实会把攻击者的 id 解码成受害者的 id —— 这就是串味的机制"
    )
    # 结论：不能自动迁移。安全的是"两者都当作独立文件"，代价是旧文件需显式迁移。
    assert SessionMemory._safe(legacy_decoded) != SessionMemory._safe(attacker_id)


@pytest.mark.parametrize("size", [1, 2, 10, 40])
def test_i2c_roundtrip_scales_with_length(size):
    """I2c：往返在常见 id 长度上都成立（1 字节到 40 字节）。"""
    s = "a:" * size
    assert _unescape_session_id(_escape_session_id(s)) == s
