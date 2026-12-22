"""注入层（prompt injection）缺陷修复回归 —— 2026-12-21。

覆盖：
1. 长期记忆 / 用户画像的「相似度×衰减×重要性」有效分写回 chunk.score，
   不再被 persona_prompt._filter_chunks 的相对门 + 重排撤销（P0-1）；
2. 重要日期提醒行（score=1.0）独立成组，不再把同批画像检索条目整段滤掉；
3. lore 关系图谱块（via="graph"）独立成组并豁免 0.85 相对门（P0-2）；
4. 字符预算：装不下的块跳过而不是 break，后面的短块可以补位（P0-3）；
5. graph_search 实体名向量链接（numpy 矩阵缓存）与旧纯 Python 余弦等价（P1-2）。
"""
from __future__ import annotations

import asyncio

import pytest

from roleplay.core.knowledge.embedder import HashingEmbedder
from roleplay.core.knowledge.graph_search import GraphSearcher
from roleplay.core.knowledge.memory_tier import LongTermMemory
from roleplay.core.knowledge.profile import UserProfile
from roleplay.core.knowledge.vector_store import KnowledgeBase
from roleplay.core.persona_prompt import (
    BUDGETED_SCORE_GROUPS,
    _filter_chunks,
    _score_group,
    build_cmprag_context,
    build_graph_context,
    build_rag_context,
)
from roleplay.core.rag.base import RetrievedChunk


# ────────────── 1. 长期记忆的有效分写回 ──────────────


async def test_memory_retrieve_writes_effective_score_back(tmp_path):
    kb = KnowledgeBase(HashingEmbedder(dim=64), persist_dir=tmp_path / "kb")
    ltm = LongTermMemory(kb, decay_lambda=0.05, retention_days=60)
    await ltm.consolidate_entries(
        "s1",
        [
            {"type": "fact", "content": "我最喜欢的颜色是深蓝色", "importance": 0.55,
             "confidence": 0.8, "subject": "user"},
        ],
        character_id="c1",
    )
    res = await ltm.retrieve("我最喜欢的颜色", top_k=3, character_id="c1")
    assert res
    # 有效分 = raw × decay × (0.5+0.5*imp)；写回后应严格小于 raw（有衰减/重要性折价）
    c = res[0]
    assert 0.0 < c.score < 1.0


async def test_memory_order_survives_injection_filter(tmp_path):
    """注入层的 _filter_chunks 不得撤销 LongTermMemory 的衰减/重要性重排。"""
    kb = KnowledgeBase(HashingEmbedder(dim=64), persist_dir=tmp_path / "kb")
    ltm = LongTermMemory(kb, decay_lambda=0.05, retention_days=60)
    # 两条同文本距离的条目：一条重要度高（eff 高），一条低
    await ltm.consolidate_entries(
        "s1",
        [
            {"type": "fact", "content": "用户住在南京", "importance": 0.9, "confidence": 0.9},
            {"type": "fact", "content": "用户住在南京的旧城区", "importance": 0.2, "confidence": 0.2},
        ],
        character_id="c1",
    )
    res = await ltm.retrieve("用户住在哪里", top_k=2, character_id="c1")
    assert len(res) >= 1
    # 经过注入层过滤后，顺序与入选必须与 retrieve 一致（首条仍是第一条）
    kept = _filter_chunks(list(res))
    assert kept, "高有效分记忆不得被相对门滤掉"
    assert kept[0].text == res[0].text


# ────────────── 2. 提醒行独立成组 ──────────────


def test_reminder_group_is_separate_and_budgeted():
    reminder = RetrievedChunk(text="今天是妈妈的生日", score=1.0,
                              metadata={"namespace": "profile", "type": "reminder"})
    p1 = RetrievedChunk(text="用户喜欢猫", score=0.62, metadata={"namespace": "profile"})
    p2 = RetrievedChunk(text="用户是夜班护士", score=0.58, metadata={"namespace": "profile"})
    assert _score_group(reminder.metadata) == "reminder"
    assert "reminder" in BUDGETED_SCORE_GROUPS
    kept = _filter_chunks([reminder, p1, p2])
    texts = [c.text for c in kept]
    assert "今天是妈妈的生日" in texts
    assert "用户喜欢猫" in texts and "用户是夜班护士" in texts, (
        "提醒行的 1.0 不得把同批画像条目用 0.85 相对门清空"
    )


# ────────────── 3. lore 图谱块独立成组 ──────────────


def test_graph_group_is_separate_and_budgeted():
    assert _score_group({"via": "graph"}) == "graph"
    assert "graph" in BUDGETED_SCORE_GROUPS
    chunks = [
        RetrievedChunk(text="康斯坦丁 —养母→ 无名者。", score=0.38,
                       metadata={"namespace": "lore_wu_ming_zhe", "via": "graph"}),
        RetrievedChunk(text="维尔汀 —隶属→ 圣洛夫基金会。", score=0.27,
                       metadata={"namespace": "lore_wu_ming_zhe", "via": "graph"}),
    ]
    assert len(_filter_chunks(chunks)) == 2


def test_graph_chunks_not_killed_by_strong_lore_vector_hits():
    """强 lore 向量命中（top1≈0.95）在场时，图谱块（0.2–0.45 尺度）也不被误杀。"""
    chunks = [
        RetrievedChunk(text="lore 强命中", score=0.95, metadata={"namespace": "lore_wu_ming_zhe"}),
        RetrievedChunk(text="lore 次命中", score=0.90, metadata={"namespace": "lore_wu_ming_zhe"}),
        RetrievedChunk(text="暴雨 —引起→ 世界", score=0.38,
                       metadata={"namespace": "lore_wu_ming_zhe", "via": "graph",
                                 "edge": "暴雨 —引起→ 世界"}),
    ]
    kept = _filter_chunks(chunks)
    assert any((c.metadata or {}).get("via") == "graph" for c in kept)


# ────────────── 4. 预算：跳过而非 break ──────────────


def test_context_budget_skips_oversized_block_and_fills_later_short_block():
    first = RetrievedChunk(text="丙" * 100, score=1.0,
                           metadata={"namespace": "cmprag", "via": "cmprag"})
    long = RetrievedChunk(text="甲" * 900, score=0.95,
                          metadata={"namespace": "cmprag", "via": "cmprag"})
    short = RetrievedChunk(text="乙" * 100, score=0.9,
                           metadata={"namespace": "cmprag", "via": "cmprag"})
    ctx = build_cmprag_context([first, long, short], max_chars=300)
    # 首块 100 先占位；第二块 900 放不下（预算 300）应跳过；第三块 100 必须补位
    assert "丙" * 50 in ctx
    assert "乙" * 50 in ctx
    assert "甲" * 50 not in ctx


def test_graph_context_budget_skips_oversized_block_and_fills_later_short_block():
    first = RetrievedChunk(text="丙" * 100, score=1.0,
                           metadata={"namespace": "graph_x", "via": "graph"})
    long = RetrievedChunk(text="甲" * 900, score=0.9,
                          metadata={"namespace": "graph_x", "via": "graph"})
    short = RetrievedChunk(text="乙" * 100, score=0.8,
                           metadata={"namespace": "graph_x", "via": "graph"})
    ctx = build_graph_context([first, long, short], max_chars=300)
    assert "丙" * 50 in ctx
    assert "乙" * 50 in ctx
    assert "甲" * 50 not in ctx


def test_rag_context_budget_skips_oversized_block_and_fills_later_short_block():
    # 同一组内分数必须过 0.85 相对门（0.96/0.94/0.92 都在 top1 的 0.85 之上）
    first = RetrievedChunk(text="丙" * 100, score=0.96, metadata={"namespace": "lore_x"})
    long = RetrievedChunk(text="甲" * 900, score=0.94, metadata={"namespace": "lore_x"})
    short = RetrievedChunk(text="乙" * 100, score=0.92, metadata={"namespace": "lore_x"})
    ctx = build_rag_context([first, long, short], max_chars=300)
    assert "丙" * 50 in ctx
    assert "乙" * 50 in ctx
    assert "甲" * 50 not in ctx


# ────────────── 5. graph_search 向量链接矩阵缓存与旧余弦等价 ──────────────


class _FixedEmbedder:
    name = "fixed"
    _dim = 8

    def __init__(self, vec):
        self._vec = vec

    def embed_query(self, text):
        return list(self._vec)


class _FakeStore:
    def __init__(self, entities):
        self._entities = entities

    def entities(self):
        return self._entities


def test_graph_vector_link_matches_pure_python_cosine():
    from roleplay.core.knowledge.graph_search import _cosine

    ents = [
        {"id": "a", "name": "A", "vec": [0.9, 0.1, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0]},
        {"id": "b", "name": "B", "vec": [0.1, 0.9, 0.1, 0.0, 0.0, 0.0, 0.0, 0.0]},
        {"id": "c", "name": "C", "vec": [0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 1.0]},
        {"id": "bad_dim", "name": "D", "vec": [0.5, 0.5]},
        {"id": "no_vec", "name": "E", "vec": []},
    ]
    q = [0.8, 0.2, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0]
    searcher = GraphSearcher(_FakeStore(ents), None, embedder=_FixedEmbedder(q),
                             link_threshold=0.5)
    got = searcher.link("zzz")
    old = []
    for e in ents:
        if not e.get("vec") or len(e["vec"]) != len(q):
            continue
        s = _cosine(q, e["vec"])
        old.append((e["id"], s))
    old.sort(key=lambda kv: kv[1], reverse=True)
    old_top = {eid: round(s, 4) for eid, s in old[:3] if s >= 0.5}
    assert got == old_top
    assert "a" in got  # 正对照：余弦确实过了阈值


def test_graph_vector_link_handles_dimension_mismatch_and_zero_cosine():
    ents = [
        {"id": "a", "name": "A", "vec": [1.0, 0.0, 0.0, 0.0]},
        {"id": "mismatch", "name": "M", "vec": [1.0, 0.0]},
    ]
    q = [0.0, 0.0, 1.0, 0.0]  # 与 a 正交 → 0 分
    searcher = GraphSearcher(_FakeStore(ents), None, embedder=_FixedEmbedder(q),
                             link_threshold=0.5)
    assert searcher.link("zzz") == {}
    # 维度不一致/零余弦都按 0 分处理（与旧 _cosine 的「不匹配返回 0」语义一致）
    scored = dict(searcher._vector_scores(q))
    assert scored["a"] == 0.0 and scored["mismatch"] == 0.0
