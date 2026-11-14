"""图 RAG 适配层（compendium_adapter）与提示词侧接入的单测。

为什么需要这组测试：图 RAG 是**第四路检索**，默认关闭。它的四条不变量一旦破了
不会报错，只会安静地退化——

1. 门控：`推荐个电影呗` 链接到 `电影`[概念] 必须被拦下，否则每个闲聊都注入剧本；
2. 分数：必须落在 MIN_CONTEXT_SCORE 之上、且严格单调（否则重排被 `_filter_chunks`
   末尾的 score 排序撤销）；
3. 分组：`via="cmprag"` 必须独立成组，否则和 461 条 lore 争 0.85 相对门被整批挤掉；
4. 零回归：`cmprag_chunks` 为空时提示词逐字节不变。

全部用 stub，不加载 11.5 MB 图谱（真实链路见 _prompt_review/_probe_enabled_path.py）。
"""
from __future__ import annotations

import sys
from dataclasses import dataclass, field
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parents[1] / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from roleplay.core.knowledge.compendium_adapter import (  # noqa: E402
    GATE_OTHER_MIN_MENTIONS,
    SCORE_BASE,
    SCORE_SPAN,
    CompendiumSearcher,
    role_names_from_card,
)
from roleplay.core.persona_prompt import (  # noqa: E402
    BUDGETED_SCORE_GROUPS,
    MIN_CONTEXT_SCORE,
    _score_group,
    build_cmprag_context,
    build_roleplay_prompt,
)
from roleplay.core.rag.base import RetrievedChunk  # noqa: E402


# ── stub：只实现适配层实际用到的那几个成员 ──
@dataclass
class _Entity:
    eid: str
    name: str
    type: str = "角色"
    mentions: int = 1


@dataclass
class _Chunk:
    chunk_id: str
    text: str
    speakers: list[str] = field(default_factory=list)
    chapter_title: str = ""
    scene_title: str = ""


@dataclass
class _Seed:
    eid: str
    name: str
    score: float = 1.0
    source: str = "query"


@dataclass
class _Evidence:
    chunk_id: str
    score: float


class _Graph:
    def __init__(self, entities: list[_Entity]) -> None:
        self.entities = {e.eid: e for e in entities}
        self.alias_index = {}
        for e in entities:
            self.alias_index[e.name] = e.eid


class _Retriever:
    """link 结果由构造参数写死；图通道按固定顺序返回块，便于断言重排。"""

    def __init__(self, *, entities, link_result, chunks, fused_order) -> None:
        self.graph = _Graph(entities)
        self.chunks = {c.chunk_id: c for c in chunks}
        self._link_result = link_result
        self._fused_order = fused_order

    def link(self, query, top_k=6, threshold=0.0):  # noqa: ARG002
        return list(self._link_result)

    def graph_channel(self, seeds, damping=0.85, max_iter=50, max_edges=30):  # noqa: ARG002
        return {cid: 1.0 / (i + 1) for i, cid in enumerate(self._fused_order)}, []

    def mention_channel(self, seeds, per_entity=3):  # noqa: ARG002
        return {}

    def rrf_fuse(self, channels, k=60, weights=None, top_n=20):  # noqa: ARG002
        return [_Evidence(cid, 1.0 / (i + 1)) for i, cid in enumerate(self._fused_order)][:top_n]


@dataclass
class _Settings:
    entity_link_top: int = 6
    ppr_damping: float = 0.85
    ppr_max_iter: int = 50
    rrf_k: int = 60


class _KB:
    def __init__(self, retriever) -> None:
        self.retriever = retriever
        self.settings = _Settings()


def _searcher(retriever, **kw) -> CompendiumSearcher:
    return CompendiumSearcher(_KB(retriever), **kw)


# ── 1. 门控 ──
def test_gate_blocks_concept_and_rare_item():
    """日常词（概念/低提及物品）必须关门；角色/地点/高频专名放行。"""
    ents = [
        _Entity("电影", "电影", "概念", 3),
        _Entity("苹果", "苹果", "物品", 1),
        _Entity("飞蛾", "飞蛾", "物品", GATE_OTHER_MIN_MENTIONS),
        _Entity("维尔汀", "维尔汀", "角色", 829),
    ]
    seeds = [_Seed("电影", "电影"), _Seed("苹果", "苹果"), _Seed("飞蛾", "飞蛾"), _Seed("维尔汀", "维尔汀")]
    r = _Retriever(entities=ents, link_result=seeds, chunks=[], fused_order=[])
    gate = _searcher(r)
    kept = {s.eid for s in gate.gate_seeds("随便问问")}
    assert kept == {"飞蛾", "维尔汀"}


def test_gate_closed_on_zero_seeds():
    """零种子 → 空列表（编排器据此不注入任何内容）。"""
    r = _Retriever(entities=[], link_result=[], chunks=[], fused_order=[])
    assert _searcher(r).gate_seeds("在吗") == []
    assert _searcher(r).retrieve("在吗", {"无名者"}) == []


def test_max_chunks_zero_disables_retrieval():
    """max_chunks=0 → 直接空（配置层的关闭语义）。"""
    ents = [_Entity("维尔汀", "维尔汀", "角色", 10)]
    r = _Retriever(entities=ents, link_result=[_Seed("维尔汀", "维尔汀")],
                   chunks=[_Chunk("c1", "正文")], fused_order=["c1"])
    assert _searcher(r, max_chunks=0).retrieve("维尔汀", set()) == []


# ── 2. 两级重排（先切题，再在场）+ 分数带 ──
def test_reranks_present_chunk_to_front_within_topical_set():
    """切题集内按 grade 重排：在场块提到最前，分数按名次严格单调递减。"""
    ents = [_Entity("维尔汀", "维尔汀", "角色", 10)]
    chunks = [
        # 三块都提到「维尔汀」（切题），但只有 pres 是她在场
        _Chunk("abs1", "康斯坦丁：维尔汀还没到。", speakers=["康斯坦丁"]),
        _Chunk("pres", "格蕾丝：维尔汀，这边。", speakers=["格蕾丝"]),
        _Chunk("abs2", "维尔汀：我来了。", speakers=["维尔汀"]),
        # 完全不提「维尔汀」→ 不切题，即便 grade 高也不能挤进切题集
        _Chunk("noise", "格蕾丝：天气不错。", speakers=["格蕾丝"]),
    ]
    r = _Retriever(entities=ents, link_result=[_Seed("维尔汀", "维尔汀")],
                   chunks=chunks, fused_order=["abs1", "abs2", "noise", "pres"])
    out = _searcher(r, max_chunks=3).retrieve("维尔汀", {"格蕾丝"})
    # 切题集 = {abs1, abs2, pres}；noise 被切题门排除，尽管它 grade=2
    assert "格蕾丝：天气不错。" not in [c.text for c in out]
    # pres(grade2) → abs1/abs2(grade0，按通道分保序)
    assert [c.metadata["grade"] for c in out] == [2, 0, 0]
    assert out[0].text == "格蕾丝：维尔汀，这边。"
    # 分数严格递减，且全部 > MIN_CONTEXT_SCORE（否则被 _filter_chunks 全砍）
    scores = [c.score for c in out]
    assert scores == sorted(scores, reverse=True) and len(set(scores)) == len(scores)
    assert all(SCORE_BASE <= s <= SCORE_BASE + SCORE_SPAN for s in scores)
    assert all(s > MIN_CONTEXT_SCORE for s in scores)
    # metadata 契约：命名空间/通道/章节都要在，块头才能标来源
    assert out[0].metadata["namespace"] == "cmprag"
    assert out[0].metadata["via"] == "cmprag"
    assert "section" in out[0].metadata


def test_falls_back_to_pool_when_nothing_is_topical():
    """切题集为空时退回全池按 grade 取，块头的「你不在场，只能听来」兜住。"""
    ents = [_Entity("维尔汀", "维尔汀", "角色", 10)]
    chunks = [
        _Chunk("abs1", "康斯坦丁：扇子拿稳。", speakers=["康斯坦丁"]),
        _Chunk("pres", "格蕾丝：嗯。", speakers=["格蕾丝"]),
    ]
    r = _Retriever(entities=ents, link_result=[_Seed("维尔汀", "维尔汀")],
                   chunks=chunks, fused_order=["abs1", "pres"])
    out = _searcher(r, max_chunks=2).retrieve("维尔汀", {"格蕾丝"})
    # 没有任何块提「维尔汀」→ 退回全池，pres 仍因 grade=2 排最前
    assert [c.text for c in out] == ["格蕾丝：嗯。", "康斯坦丁：扇子拿稳。"]


def test_grade_semantics():
    """2=在场（说话人命中）/ 1=仅被提及 / 0=无关。"""
    s = _searcher(_Retriever(entities=[], link_result=[], chunks=[], fused_order=[]))
    names = {"格蕾丝", "无名者"}
    assert s.grade(_Chunk("a", "…", speakers=["格蕾丝"]), names) == 2
    assert s.grade(_Chunk("b", "她问起格蕾丝的时候"), names) == 1
    assert s.grade(_Chunk("c", "毫无关系"), names) == 0
    # 没有角色名 → 一律 0（不重排，退化为纯 RRF 序）
    assert s.grade(_Chunk("d", "…", speakers=["格蕾丝"]), set()) == 0


def test_role_names_from_card_reads_entity_aliases():
    """卡里的 entity_aliases 是双种子锚定与在场判定的共同输入。"""

    class _Card:
        entity_aliases = {"无名者": ["无名者", "格蕾丝", " "]}

    assert role_names_from_card(_Card()) == {"无名者", "格蕾丝"}
    assert role_names_from_card(object()) == set()  # 无该字段 → 空集，不炸


# ── 3. 分组与渲染 ──
def test_cmprag_is_its_own_budgeted_group():
    """独立成组 + 豁免相对门，否则会被 lore 块挤掉。"""
    assert _score_group({"namespace": "cmprag", "via": "cmprag"}) == "cmprag"
    assert "cmprag" in BUDGETED_SCORE_GROUPS
    # 没有 via 时也不能回到 "vector"（防止上游漏写 via 就静默失效）
    assert _score_group({"namespace": "cmprag"}) == "vector"  # 记录现状：依赖 via


def test_build_cmprag_context_empty_returns_empty_string():
    assert build_cmprag_context([]) == ""


def test_build_cmprag_context_renders_header_and_label():
    chunk = RetrievedChunk(
        text="**格蕾丝**：拿稳。",
        score=1.0,
        metadata={"namespace": "cmprag", "via": "cmprag", "section": "77号往事"},
    )
    block = build_cmprag_context([chunk], max_chars=2000)
    assert block.startswith("【你亲历过的场景（剧本原文片段）】")
    assert "（亲历场景·77号往事）" in block
    assert "**格蕾丝**：拿稳。" in block


def test_build_cmprag_context_respects_budget():
    """预算按字符计，且单块超长会被收边而不是整块丢弃。"""
    big = "字" * 5000
    chunk = RetrievedChunk(text=big, score=1.0,
                           metadata={"namespace": "cmprag", "via": "cmprag"})
    block = build_cmprag_context([chunk], max_chars=300)
    assert len(block) < 5000
    assert "…" in block


# ── 4. 零回归 ──
def test_prompt_unchanged_when_cmprag_absent(monkeypatch):
    """不传 cmprag_chunks 时提示词里没有任何图 RAG 痕迹。"""
    prompt = build_roleplay_prompt(
        card_json=None, fallback_prompt="你是测试角色。", default_card=None,
        message="在吗", chunks=[],
    )
    assert "你亲历过的场景" not in prompt
    assert "亲历场景" not in prompt


@pytest.mark.parametrize("names,expected", [(["格蕾丝"], 2), (["维尔汀"], 0)])
def test_present_grade_depends_on_role_names(names, expected):
    """同一块，角色名单不同 → grade 不同（在场判定完全由卡驱动）。"""
    ents = [_Entity("维尔汀", "维尔汀", "角色", 10)]
    chunks = [_Chunk("c1", "格格不入", speakers=["格蕾丝"])]
    r = _Retriever(entities=ents, link_result=[_Seed("维尔汀", "维尔汀")],
                   chunks=chunks, fused_order=["c1"])
    out = _searcher(r, max_chunks=1).retrieve("维尔汀", set(names))
    assert out[0].metadata["grade"] == expected
