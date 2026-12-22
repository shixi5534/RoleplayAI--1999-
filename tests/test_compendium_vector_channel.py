"""compendium 向量通道（qvec）与 RRF 融合分排序 —— 单测。

背景（2026-12-21 数学审查）：旧实现 `rrf_fuse` 的融合分**算完就丢**，最终排序的
次级键是 `channel[cid] = max(graph/mention 原始分)` —— PPR ~1.87 / mention ~1.0 /
cosine ~0.5 三种量纲不可比，多通道共识被作废。改为用融合分后：
  · 不开向量也 43→68 / 338；
  · 开向量（weight 3）→ 206 / 338。
本文件锁住四条不变量：

1. ``qvec=None`` → 不碰向量通道、不传 weights（或全 1.0），与旧行为一致；
2. 给了 qvec → channels 里出现 ``"vector"``，weights 里出现 ``vector``；
3. 向量路任何失败（chunk_index 缺 / vector_channel 抛 / 维度不对）→ 只丢这一路，
   graph+mention 的结果与 qvec=None 完全相同；
4. 最终排序的次级键是**融合分**，不是 raw channel 分（这才是收益来源）。

2026-12-22 追加：词面通道（lex，BM25 变体）。实测 339 条把 hit@3 从 60.9% 推到
89.6%（k=1, w_lex=4, w_vec=3）。本文件锁住：
5. 默认 `lex_weight=0` / `adapter_lex_weight=None`**不建词面通道、不调 lex_index**；
6. 权重>0 时 channels 里出现 ``"lex"``，weights 里出现 lex 权重；
7. 适配层专用 ``adapter_rrf_k`` 优先于共享 ``rrf_k``；
8. lex 通道任何失败（lex_index 为 None / search 抛）→ 只丢这一路。
"""
from __future__ import annotations

import asyncio
import sys
from dataclasses import dataclass, field
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parents[1] / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from roleplay.core.knowledge.channels.compendium import CompendiumChannel
from roleplay.core.knowledge.compendium_adapter import (
    CompendiumRegistry,
    CompendiumSearcher,
)
from roleplay.core.types import RetrievalContext, RetrievedChunk  # noqa: F401


# ── stubs ──
@dataclass
class _Entity:
    eid: str
    name: str
    type: str = "角色"
    mentions: int = 10
    aliases: list = field(default_factory=list)


@dataclass
class _Seed:
    eid: str
    name: str
    score: float = 1.0
    source: str = "query"


@dataclass
class _Chunk:
    chunk_id: str
    text: str
    speakers: list = field(default_factory=list)
    chapter_title: str = ""
    scene_title: str = ""


class _Graph:
    def __init__(self, entities):
        self.entities = {e.eid: e for e in entities}
        self.alias_index = {e.name: e.eid for e in entities}


class _Matrix:
    """只提供 _query_vector 用到的 shape。"""

    def __init__(self, dim):
        self.ndim = 2
        self.shape = (3, dim)


class _ChunkIndex:
    def __init__(self, dim=4):
        self.matrix = _Matrix(dim)


class _Retriever:
    """图通道按 fused 顺序返回固定分；向量通道可开关/可抛。"""

    def __init__(self, *, chunks, fused_order, vector_scores=None,
                 vector_raises=False, chunk_index=True,
                 lex_scores=None, lex_raises=False, lex_index=True):
        self.graph = _Graph([_Entity("e1", "维尔汀")])
        self.chunks = {c.chunk_id: c for c in chunks}
        self._fused_order = list(fused_order)
        self._vector_scores = dict(vector_scores or {})
        self._vector_raises = vector_raises
        self.chunk_index = _ChunkIndex() if chunk_index else None
        self._lex_scores = dict(lex_scores or {})
        self._lex_raises = lex_raises
        self._lex_index = _LexIndex(self._lex_scores, lex_raises) if lex_index else None
        self.lex_calls = []
        self.seen_k = None
        self.seen_weights = None
        self.seen_channels = None
        self.vector_calls = []

    def link(self, query, top_k=6, threshold=0.0):
        return [_Seed("e1", "维尔汀")]

    def graph_channel(self, seeds, damping=0.85, max_iter=50, max_edges=30):
        # graph raw 分故意很大（1.0 / 0.9 ...），复现「PPR 量纲压过 cosine」
        return {cid: 1.0 - i * 0.01 for i, cid in enumerate(self._fused_order)}, []

    def mention_channel(self, seeds, per_entity=3):
        return {}

    def vector_channel(self, qvec, top_k, min_score=None):
        self.vector_calls.append(tuple(qvec))
        if self._vector_raises:
            raise RuntimeError("vector down")
        return dict(self._vector_scores)

    @property
    def lex_index(self):
        return self._lex_index

    def rrf_fuse(self, channels, k=60, weights=None, top_n=20):
        self.seen_channels = dict(channels)
        self.seen_weights = dict(weights or {})
        self.seen_k = k
        agg = {}
        w = weights or {}
        for ch in sorted(channels):
            scored = channels[ch]
            if not scored:
                continue
            for rank, (cid, _raw) in enumerate(
                sorted(scored.items(), key=lambda kv: (-kv[1], kv[0])), start=1
            ):
                agg[cid] = agg.get(cid, 0.0) + w.get(ch, 1.0) / (k + rank)

        @dataclass
        class _Ev:
            chunk_id: str
            score: float

        out = sorted(agg.items(), key=lambda kv: (-kv[1], kv[0]))[:top_n]
        return [_Ev(cid, sc) for cid, sc in out]


class _LexIndex:
    """stub 词面索引：只实现 `search(query, top_k)`。"""

    def __init__(self, scores, raises=False):
        self._scores = dict(scores)
        self._raises = raises
        self.calls = []

    def search(self, query, top_k=30):
        self.calls.append((query, top_k))
        if self._raises:
            raise RuntimeError("lex down")
        return list(self._scores.items())[:top_k]


@dataclass
class _Settings:
    entity_link_top: int = 6
    ppr_damping: float = 0.85
    ppr_max_iter: int = 50
    rrf_k: int = 60
    vector_top: int = 30
    vector_weight: float = 1.0
    graph_weight: float = 1.0
    lex_top: int = 30
    lex_weight: float = 0.0
    adapter_vector_enabled: bool = True
    adapter_vector_weight: float | None = None
    adapter_lex_weight: float | None = None
    adapter_rrf_k: int | None = None
    embed_model: str = "bge-m3"


class _KB:
    def __init__(self, retriever, settings=None):
        self.retriever = retriever
        self.settings = settings or _Settings()


def _mk(chunks, fused_order, **kw):
    r = _Retriever(chunks=chunks, fused_order=fused_order, **kw)
    return r, CompendiumSearcher(_KB(r), max_chunks=3, rerank_pool=24)


# ── 1. qvec=None 零回归 ──
def test_qvec_none_does_not_touch_vector_channel():
    chunks = [_Chunk("a", "维尔汀：我来了。"), _Chunk("b", "康斯坦丁：维尔汀还没到。")]
    r, s = _mk(chunks, ["a", "b"])
    out = s.retrieve("维尔汀", set())
    assert r.vector_calls == []
    assert "vector" not in (r.seen_channels or {})
    assert [c.text for c in out] == ["维尔汀：我来了。", "康斯坦丁：维尔汀还没到。"]


def test_qvec_none_weights_are_neutral():
    """没有向量通道时 weights 只能是 graph/mention，且默认 1.0（= 历史行为）。"""
    chunks = [_Chunk("a", "维尔汀：我来了。")]
    r, s = _mk(chunks, ["a"])
    s.retrieve("维尔汀", set())
    assert set(r.seen_weights) <= {"graph", "mention"}
    assert all(v == 1.0 for v in r.seen_weights.values())


# ── 2. qvec 生效 ──
def test_qvec_adds_vector_channel_and_weight():
    chunks = [_Chunk("a", "维尔汀：我来了。"), _Chunk("b", "康斯坦丁：维尔汀还没到。")]
    r, s = _mk(chunks, ["a", "b"], vector_scores={"b": 0.99})
    s.retrieve("维尔汀", set(), qvec=[0.1, 0.2, 0.3, 0.4])
    assert r.vector_calls == [(0.1, 0.2, 0.3, 0.4)]
    assert "vector" in r.seen_channels
    assert r.seen_weights["vector"] == pytest.approx(_Settings().vector_weight)


def test_fused_score_is_the_ranking_key_not_raw_channel():
    """向量通道把 b 顶到第一：raw graph 分 a(1.0) > b(0.99) 也没用 —— 看融合分。"""
    chunks = [_Chunk("a", "维尔汀：我来了。"), _Chunk("b", "维尔汀：这边。")]
    r, s = _mk(chunks, ["a", "b"], vector_scores={"b": 0.9})
    # w_vec 大，b 在 vector 里 rank1 → 融合分超过 a
    s.settings.vector_weight = 3.0
    out = s.retrieve("维尔汀", set(), qvec=[0.1, 0.2, 0.3, 0.4])
    assert out[0].text == "维尔汀：这边。"
    assert out[0].metadata["rrf_score"] > out[1].metadata["rrf_score"]


def test_rrf_score_metadata_present_and_monotone():
    chunks = [_Chunk("a", "维尔汀：一。"), _Chunk("b", "维尔汀：二。"), _Chunk("c", "维尔汀：三。")]
    r, s = _mk(chunks, ["a", "b", "c"], vector_scores={"c": 0.8})
    out = s.retrieve("维尔汀", set(), qvec=[1.0, 0.0, 0.0, 0.0])
    rs = [c.metadata["rrf_score"] for c in out]
    assert rs == sorted(rs, reverse=True)
    # 分数带与重映射契约不变
    sc = [c.score for c in out]
    assert sc == sorted(sc, reverse=True) and len(set(sc)) == len(sc)
    assert all(0.6 <= x <= 1.0 for x in sc)


# ── 3. 降级：向量路失败只丢这一路 ──
def test_adapter_vector_weight_overrides_shared_vector_weight():
    """适配层专用权重优先；共享的 vector_weight 留给 KnowledgeBase.retrieve 的冻结口径。"""
    chunks = [_Chunk("a", "维尔汀：我来了。")]
    r, s = _mk(chunks, ["a"], vector_scores={"a": 0.5})
    s.settings.vector_weight = 1.0
    s.settings.adapter_vector_weight = 3.0
    s.retrieve("维尔汀", set(), qvec=[0.1, 0.2, 0.3, 0.4])
    assert r.seen_weights["vector"] == pytest.approx(3.0)

    s.settings.adapter_vector_weight = None      # 未设 → 回退到 vector_weight
    r2, s2 = _mk(chunks, ["a"], vector_scores={"a": 0.5})
    s2.settings.vector_weight = 2.5
    s2.retrieve("维尔汀", set(), qvec=[0.1, 0.2, 0.3, 0.4])
    assert r2.seen_weights["vector"] == pytest.approx(2.5)


def test_chunk_index_missing_skips_vector():
    chunks = [_Chunk("a", "维尔汀：我来了。"), _Chunk("b", "康斯坦丁：维尔汀还没到。")]
    base_r, base_s = _mk(chunks, ["a", "b"])
    base = base_s.retrieve("维尔汀", set())
    r, s = _mk(chunks, ["a", "b"], chunk_index=False, vector_scores={"b": 0.99})
    out = s.retrieve("维尔汀", set(), qvec=[0.1, 0.2, 0.3, 0.4])
    assert r.vector_calls == []
    assert [c.text for c in out] == [c.text for c in base]


def test_vector_channel_exception_degrades_to_same_result():
    chunks = [_Chunk("a", "维尔汀：我来了。"), _Chunk("b", "康斯坦丁：维尔汀还没到。")]
    base_r, base_s = _mk(chunks, ["a", "b"])
    base = base_s.retrieve("维尔汀", set())
    r, s = _mk(chunks, ["a", "b"], vector_raises=True)
    out = s.retrieve("维尔汀", set(), qvec=[0.1, 0.2, 0.3, 0.4])
    assert "vector" not in (r.seen_channels or {})
    assert [c.text for c in out] == [c.text for c in base]


def test_empty_vector_scores_does_not_add_channel():
    chunks = [_Chunk("a", "维尔汀：我来了。")]
    r, s = _mk(chunks, ["a"], vector_scores={})
    s.retrieve("维尔汀", set(), qvec=[0.1, 0.2, 0.3, 0.4])
    assert "vector" not in (r.seen_channels or {})


# ── 4. Channel 层：qvec 的取用与全部闸门 ──
class _Emb:
    def __init__(self, vec, name="ollama:bge-m3", degraded=False, boom=False):
        self.vec = vec
        self.name = name
        self.degraded = degraded
        self.boom = boom
        self.calls = []

    async def aembed_query(self, text):
        self.calls.append(text)
        if self.boom:
            raise RuntimeError("ollama down")
        return list(self.vec)


class _SearcherStub:
    """只实现 channel 用到的成员。"""

    def __init__(self, dim=4):
        self.settings = _Settings()
        self.retriever = type("R", (), {"chunk_index": _ChunkIndex(dim)})()
        self.calls = []

    def retrieve(self, query, role_names=None, qvec=None):
        self.calls.append(qvec)
        return [RetrievedChunk(text="x", score=1.0, metadata={"namespace": "cmprag"})]


class _Reg:
    def __init__(self, searcher, embedder):
        self.searcher = searcher
        self.embedder = embedder

    def get(self):
        return self.searcher


def _run(coro):
    return asyncio.run(coro)


def _ctx(query="维尔汀"):
    return RetrievalContext(query=query, character_card=None, max_chunks=3)


def test_channel_passes_qvec_from_shared_embedder():
    s = _SearcherStub()
    emb = _Emb([0.1, 0.2, 0.3, 0.4])
    ch = CompendiumChannel(_Reg(s, emb))
    out = _run(ch.retrieve(_ctx()))
    assert emb.calls == ["维尔汀"]
    assert s.calls == [[0.1, 0.2, 0.3, 0.4]]
    assert out.trace[0].extra.get("vector") is True


def test_channel_skips_vector_when_disabled():
    s = _SearcherStub()
    s.settings.adapter_vector_enabled = False
    emb = _Emb([0.1, 0.2, 0.3, 0.4])
    ch = CompendiumChannel(_Reg(s, emb))
    _run(ch.retrieve(_ctx()))
    assert emb.calls == []
    assert s.calls == [None]


def test_channel_skips_vector_without_embedder():
    s = _SearcherStub()
    ch = CompendiumChannel(_Reg(s, None))
    _run(ch.retrieve(_ctx()))
    assert s.calls == [None]


def test_channel_skips_degraded_embedder():
    s = _SearcherStub()
    emb = _Emb([0.1, 0.2, 0.3, 0.4], degraded=True)
    ch = CompendiumChannel(_Reg(s, emb))
    _run(ch.retrieve(_ctx()))
    assert emb.calls == []
    assert s.calls == [None]


def test_channel_skips_on_model_mismatch():
    s = _SearcherStub()
    emb = _Emb([0.1, 0.2, 0.3, 0.4], name="ollama:nomic-embed-text")
    ch = CompendiumChannel(_Reg(s, emb))
    _run(ch.retrieve(_ctx()))
    assert emb.calls == []
    assert s.calls == [None]


def test_channel_skips_on_dim_mismatch():
    s = _SearcherStub(dim=1024)          # 索引 1024 维
    emb = _Emb([0.1, 0.2, 0.3, 0.4])     # 查询只有 4 维
    ch = CompendiumChannel(_Reg(s, emb))
    _run(ch.retrieve(_ctx()))
    assert s.calls == [None]


def test_channel_survives_embedding_failure():
    s = _SearcherStub()
    emb = _Emb([0.1, 0.2, 0.3, 0.4], boom=True)
    ch = CompendiumChannel(_Reg(s, emb))
    out = _run(ch.retrieve(_ctx()))
    assert s.calls == [None]
    assert out.trace[0].ok is True
    assert len(out.chunks) == 1


def test_channel_handles_stub_searcher_without_qvec_param():
    """`tests/test_orchestrator_channels.py` 的 stub `retrieve(self, query, role_names=None)`。"""

    class _Legacy:
        def __init__(self):
            self.called = []

        def retrieve(self, query, role_names=None):
            self.called.append(query)
            return []

    s = _Legacy()
    ch = CompendiumChannel(_Reg(s, _Emb([0.1, 0.2, 0.3, 0.4])))
    _run(ch.retrieve(_ctx()))
    assert s.called == ["维尔汀"]


# ── 5. Registry 接 embedder ──
def test_registry_stores_embedder_and_peek_reports_it():
    reg = CompendiumRegistry("does-not-matter", embedder=None)
    assert reg.embedder is None
    assert reg.peek()["embedder"] is None
    emb = _Emb([0.0])
    reg2 = CompendiumRegistry("does-not-matter", embedder=emb)
    assert reg2.peek()["embedder"] == "ollama:bge-m3"


# ── 6. 词面通道（lex）──
def test_lex_off_by_default_does_not_touch_lex_index():
    chunks = [_Chunk("a", "维尔汀：我来了。"), _Chunk("b", "康斯坦丁：维尔汀还没到。")]
    r, s = _mk(chunks, ["a", "b"], lex_scores={"b": 99.0})
    s.retrieve("维尔汀", set())
    assert r.lex_index.calls == []
    assert "lex" not in (r.seen_channels or {})


def test_lex_weight_enables_channel_and_weight():
    chunks = [_Chunk("a", "维尔汀：我来了。"), _Chunk("b", "康斯坦丁：维尔汀还没到。")]
    r, s = _mk(chunks, ["a", "b"], lex_scores={"b": 99.0})
    s.settings.adapter_lex_weight = 4.0
    s.retrieve("维尔汀", set())
    assert "lex" in r.seen_channels
    assert r.seen_weights["lex"] == pytest.approx(4.0)
    assert r.lex_index.calls == [("维尔汀", 30)]


def test_lex_falls_back_to_shared_lex_weight_when_adapter_unset():
    chunks = [_Chunk("a", "维尔汀：我来了。")]
    r, s = _mk(chunks, ["a"], lex_scores={"a": 1.0})
    s.settings.lex_weight = 1.0
    s.retrieve("维尔汀", set())
    assert r.seen_weights["lex"] == pytest.approx(1.0)


def test_adapter_rrf_k_overrides_shared_k():
    chunks = [_Chunk("a", "维尔汀：我来了。")]
    r, s = _mk(chunks, ["a"])
    s.retrieve("维尔汀", set())
    assert r.seen_k == 60
    s.settings.adapter_rrf_k = 1
    s.retrieve("维尔汀", set())
    assert r.seen_k == 1


def test_lex_channel_exception_is_isolated():
    chunks = [_Chunk("a", "维尔汀：我来了。"), _Chunk("b", "康斯坦丁：维尔汀还没到。")]
    base_r, base_s = _mk(chunks, ["a", "b"])
    base = base_s.retrieve("维尔汀", set())
    r, s = _mk(chunks, ["a", "b"], lex_raises=True)
    s.settings.adapter_lex_weight = 4.0
    out = s.retrieve("维尔汀", set())
    assert "lex" not in (r.seen_channels or {})
    assert [c.text for c in out] == [c.text for c in base]


def test_lex_index_missing_is_skipped():
    chunks = [_Chunk("a", "维尔汀：我来了。")]
    r, s = _mk(chunks, ["a"], lex_index=False)
    s.settings.adapter_lex_weight = 4.0
    out = s.retrieve("维尔汀", set())
    assert "lex" not in (r.seen_channels or {})
    assert len(out) == 1


def test_lex_channel_ranks_top_by_bm25():
    """"lex 分数高的块排到第一（k=1, w_lex=4 时）"""
    chunks = [_Chunk("a", "维尔汀：一。"), _Chunk("b", "维尔汀：二。"), _Chunk("c", "维尔汀：三。")]
    r, s = _mk(chunks, ["a", "b", "c"], lex_scores={"c": 99.0})
    s.settings.adapter_lex_weight = 4.0
    s.settings.adapter_rrf_k = 1
    out = s.retrieve("维尔汀", set())
    assert out[0].text == "维尔汀：三。"
