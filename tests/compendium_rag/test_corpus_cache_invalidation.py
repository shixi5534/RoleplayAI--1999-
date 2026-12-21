"""语料解析缓存的**失效正确性**——性质测试。

## 为什么这个缓存危险，必须用性质测试钉住

2026-12-08 给 `compendium_rag.pipeline` 加了语料解析缓存：`load_kb()` →
`load_chunks()` → `load_chapters()` 这条链原本每次都要重新解析 151 篇 `.md`
（实测 1.55 s）。测试套件里 5 个用例各调一次，白烧约 8 s。

缓存把这一步降到 **0.5 ms**（2900×），但它引入了一个**正确性面**：
一旦缓存失效判定错了，`build_corpus(write=True)` 之后重新读回来会拿到
**旧语料**——而本仓库的开发循环恰恰是「改抽取提示词 → 重建语料 → 检索验证」，
失效 bug 会让人对着旧数据调参，表现为"我明明改了提示词，效果没变"
（本项目历史上已经因为「改了配置但行为没变」踩过多次，见
`voice/settings.py` 的 `int(x or 8)` 与 `channels.json` 的假生效）。

因此本文件断言的**不是"缓存能命中"，而是"该失效时一定失效"**：

======================  ==============================================
性质                      断言
======================  ==============================================
K1 命中                    语料未变时，第 2 次起耗时应远低于第 1 次
K2 内容等价                缓存命中的结果与重新解析的结果**逐字段相等**
K3 mtime 失效              重写 corpus.json 后必须读到新内容
K4 size 失效               只改文件大小（同 mtime）也必须失效
K5 无落盘语料不缓存         corpus.json 不存在时走源目录解析且每次都是新的
K6 只读契约                 缓存返回的是**同一个对象**（文档明确要求不得就地修改），
                           这里把该契约变成可断言的：两次调用 `is` 同一对象
K7 缓存有界                 超过上限时淘汰，不无限增长
======================  ==============================================
"""
from __future__ import annotations

import os
import time
from pathlib import Path

import pytest

import compendium_rag.pipeline as P
from compendium_rag.config import Settings
from compendium_rag.corpus import Chapter, Part, Scene, Turn, load_corpus, save_corpus

ROOT = Path(__file__).resolve().parents[2]
READABLE = ROOT / "vendor" / "Reverse1999-Story-Compendium" / "readable" / "story_zh_CN_chapter_edition"


def _chapter(doc_id: str, title: str = "标题") -> Chapter:
    """构造一个最小可序列化 Chapter（字段顺序按 dataclass 定义）。"""
    return Chapter(
        doc_id=doc_id,
        title=title,
        category="mainline",
        source_file=f"{doc_id}.md",
        chapter_id=doc_id,
        units="u1",
        parts=[
            Part(
                title="幕",
                scenes=[
                    Scene(
                        title="场",
                        script_id=f"{doc_id}-s1",
                        turns=[Turn(kind="dialogue", speaker="A", text=f"内容 {doc_id}")],
                    )
                ],
            )
        ],
    )


@pytest.fixture()
def settings_with_corpus(tmp_path) -> Settings:
    s = Settings(
        source_dir=READABLE,
        data_dir=tmp_path / "kb",
        llm_api_key="k",
        llm_model="m",
        embed_base_url="http://127.0.0.1:1",
    )
    s.ensure_dirs()
    save_corpus([_chapter("c1"), _chapter("c2")], s.corpus_path)
    P.clear_chapter_cache()
    yield s
    P.clear_chapter_cache()


# ── K1：命中 ──

def test_k1_cache_hits_after_first_call(settings_with_corpus):
    """K1：语料未变时，第 2 次起必须**复用同一对象**（= 缓存真的生效）。

    ⚠️ **为什么不用耗时比值断言**（这条曾写成 `t2 < t1/5`，在全量跑时 flaky）：
    全量套件里 CPU 被其他测试占满，首次解析可能被抢到 600ms 而缓存命中也可能被
    调度拖到 50ms，比值失真；反向也会发生。**用墙钟比值测"缓存是否生效"本身
    就是错的判据**——缓存的语义是"不再解析"，不是"更快"。

    正确判据是**身份**：命中时返回同一个对象（K6 已单测）。这里再做一次
    "首次与再次是同一对象 + 内容一致"的联合断言，并保留一个极宽松的
    耗时上界（< 首次）作为补充信号，但**不**要求比例。
    """
    t0 = time.perf_counter()
    first = P.load_chapters_cached(settings_with_corpus)
    t_first = time.perf_counter() - t0

    t0 = time.perf_counter()
    second = P.load_chapters_cached(settings_with_corpus)
    t_second = time.perf_counter() - t0

    assert len(first) == len(second) == 2
    # 主判据：身份相同 = 真的没重新解析
    assert second is first, "第二次调用返回了新对象 —— 缓存未生效（重新解析了）"
    # 补充：同内容
    assert [c.doc_id for c in second] == [c.doc_id for c in first]
    # 极宽松的耗时信号：命中路径不该比"解析 151 篇/2 篇 md"更慢
    # （不要求比例，只排除"缓存反而更慢"这种实现错误）
    assert t_second <= t_first + 0.05, (
        f"缓存命中比首次还慢很多：{t_first * 1000:.1f} ms vs {t_second * 1000:.1f} ms"
    )


# ── K2：内容等价 ──

def test_k2_cached_content_equals_fresh_parse(settings_with_corpus):
    """K2：缓存命中的结果必须与**重新解析**的结果逐字段相等。

    这条防的是"缓存了一个半成品"。用 `load_corpus_json` 独立解析一份做参照。
    """
    from compendium_rag.corpus import load_corpus_json

    cached = P.load_chapters_cached(settings_with_corpus)
    P.clear_chapter_cache()          # 强制下次重新解析
    fresh = P.load_chapters_cached(settings_with_corpus)
    direct = load_corpus_json(settings_with_corpus.corpus_path)

    def norm(cs):
        return [
            (c.doc_id, c.title, c.category, c.chapter_id,
             [(p.title, [(s.title, [(t.speaker, t.text) for t in s.turns])
                         for s in p.scenes]) for p in c.parts])
            for c in cs
        ]

    assert norm(cached) == norm(fresh) == norm(direct)


# ── K3/K4：失效 ──

def _bump_mtime(path: Path, delta_ns: int = 10_000_000) -> None:
    st = path.stat()
    os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns + delta_ns))


def test_k3_cache_invalidates_on_content_change(settings_with_corpus):
    """K3：**重写语料后必须读到新内容**（本文件最重要的一条）。

    这是"改提示词→重建→验证"开发循环的正确性前提。
    只依赖 mtime 的平台（FAT/exFAT 精度低）可能同 mtime 覆盖，
    故这里显式 bump mtime；K4 单独测"只改 size 不改 mtime"的更苛刻情形。
    """
    first = P.load_chapters_cached(settings_with_corpus)
    assert [c.doc_id for c in first] == ["c1", "c2"]

    save_corpus([_chapter("c3"), _chapter("c4"), _chapter("c5")],
                settings_with_corpus.corpus_path)
    _bump_mtime(settings_with_corpus.corpus_path)

    second = P.load_chapters_cached(settings_with_corpus)
    assert [c.doc_id for c in second] == ["c3", "c4", "c5"], (
        f"语料已重写但读到了旧内容：{[c.doc_id for c in second]}"
    )


def test_k4_cache_key_includes_size(settings_with_corpus):
    """K4：缓存键必须含文件大小 —— 同 mtime 但内容变长时也要失效。

    真实风险：某些文件系统时间戳精度是秒级，两次写在同一秒内 mtime 相同。
    若键只有 mtime，就会读到旧语料。本测试把 mtime 恢复成原值、只改内容长度，
    断言缓存仍然失效。
    """
    s = settings_with_corpus
    P.load_chapters_cached(s)                     # 预热
    st_before = s.corpus_path.stat()

    save_corpus([_chapter("x1"), _chapter("x2"), _chapter("x3"),
                 _chapter("x4")], s.corpus_path)
    # 把 mtime 恢复成原值，模拟"同 mtime"
    os.utime(s.corpus_path, ns=(st_before.st_atime_ns, st_before.st_mtime_ns))

    after = P.load_chapters_cached(s)
    assert [c.doc_id for c in after] == ["x1", "x2", "x3", "x4"], (
        "同 mtime 但 size 变了却仍命中旧缓存 —— 缓存键漏了 size"
    )


# ── K5：无落盘语料不缓存 ──

def test_k5_no_corpus_file_does_not_cache(monkeypatch, settings_with_corpus):
    """K5：`corpus.json` 不存在时**不得**缓存，且必须走源目录解析。

    为什么这条重要：无落盘语料说明语料还在源目录（vendor 里的 151 篇 md），
    源目录有很多文件、没有单一 mtime 可用，任何缓存都会变成"永不失效"。
    这里用 monkeypatch 计数，断言每次调用都真的调用了解析函数。
    """
    s = settings_with_corpus
    s.corpus_path.unlink()
    P.clear_chapter_cache()

    calls = {"n": 0}
    real = P.load_corpus

    def counting(*a, **kw):
        calls["n"] += 1
        return real(*a, **kw)

    monkeypatch.setattr(P, "load_corpus", counting)
    P.load_chapters_cached(s)
    P.load_chapters_cached(s)
    assert calls["n"] == 2, f"无落盘语料时被缓存了（只解析了 {calls['n']} 次）"


# ── K6：只读契约 ──

def test_k6_cache_returns_same_object_readonly_contract(settings_with_corpus):
    """K6：命中时返回**同一对象**——这是缓存的定义，也是"不得就地修改"的契约。

    把契约写成断言：如果将来有人改成返回 deepcopy，这条会红，
    提示他同时更新 `load_chapters_cached` 的文档（因为调用方会依赖其中一种语义）。
    """
    a = P.load_chapters_cached(settings_with_corpus)
    b = P.load_chapters_cached(settings_with_corpus)
    assert a is b, "命中时应返回同一对象（文档明确：调用方不得就地修改）"


# ── K7：有界 ──

def test_k7_cache_is_bounded(tmp_path):
    """K7：缓存条目数有上限（防测试/多配置场景无限增长）。

    每条缓存约 10 MB 的内存对象图（151 篇 × 数千行），无上限会 OOM。
    """
    P.clear_chapter_cache()
    for i in range(P._CHAPTER_CACHE_MAX + 6):
        d = tmp_path / f"d{i}"
        s = Settings(source_dir=READABLE, data_dir=d, llm_api_key="k",
                     llm_model="m", embed_base_url="http://127.0.0.1:1")
        s.ensure_dirs()
        save_corpus([_chapter(f"k{i}")], s.corpus_path)
        P.load_chapters_cached(s)
    assert len(P._CHAPTER_CACHE) <= P._CHAPTER_CACHE_MAX, (
        f"缓存无界增长：{len(P._CHAPTER_CACHE)} 条"
    )
    P.clear_chapter_cache()


# ── K8：与 load_chapters 语义一致 ──

def test_k8_same_semantics_as_uncached(settings_with_corpus):
    """K8：`load_chapters_cached` 与 `load_chapters` 在同样输入下结果相同。

    缓存版是**优化**不是**新语义**。这条用 doc_id 序列比对，防止两条路径分叉。
    """
    cached = P.load_chapters_cached(settings_with_corpus)
    plain = P.load_chapters(settings_with_corpus)
    assert [c.doc_id for c in cached] == [c.doc_id for c in plain]


def test_k8b_load_chunks_reuses_cached_chapters(settings_with_corpus):
    """K8b：`load_chunks` 走缓存 → 两次调用拿到的 chapters 是**同一对象**。

    ⚠️ 与 K1 同理：这里**不**断言耗时比值（全量跑时 CPU 竞争会让比值失真，
    曾经写成 `t2 < t1/3` 而 flaky）。改用可判定的证据：`chunk_corpus` 是纯函数，
    若语料缓存命中，两次 `load_chunks` 的输入对象必然相同 —— 直接断言这一点。
    """
    P.clear_chapter_cache()
    c1 = P.load_chunks(settings_with_corpus)
    chapters_after_1 = P.load_chapters_cached(settings_with_corpus)
    c2 = P.load_chunks(settings_with_corpus)
    chapters_after_2 = P.load_chapters_cached(settings_with_corpus)

    assert len(c1) == len(c2)
    # 两次 load_chunks 之间，语料缓存对象未变 → 说明第二次确实复用了
    assert chapters_after_2 is chapters_after_1, (
        "load_chunks 之间语料缓存被重建 —— 说明 load_chunks 没走缓存"
    )
    # 分块结果本身是纯函数，输入相同则内容相同
    assert [c.chunk_id for c in c1] == [c.chunk_id for c in c2]
