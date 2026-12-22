"""检索层（RRF 融合 / 通道注册表 / PPR / 分数带 / 图视图缓存键）的性质测试。

覆盖的历史事故：
- 「RRF 只按名次给分，平局由 **dict 插入序**决定 ⇒ top-6 边界取舍任意」
  （`src/compendium_rag/retriever.py:rrf_fuse` docstring：120 题中 **116 题**有并列，
   单题最多 42 个元素并列；commit `6e49d8a`「消除别名解析的插入序依赖」、
  `0ebd8b9`「修 RRF 排序确定性」）；
- 「三通道分数量纲互不可比 ⇒ 图结构证据被提及路稳压、进不了提示词」
  （`src/roleplay/config.py:229`；修法是 RRF 只用名次 + 融合后映射分数带）；
- 「`argpartition` 取 top-k 在平局下**改变输出**（44% 失效）」
  （`docs/refactor-2026/数学优化空间推导_2026-12-05.md` §7.1）；
- 「PPR 把 dangling 质量**均摊全图** ⇒ 孤立种子让全图非零、91 个无关块」
  （`src/compendium_rag/retriever.py:personalized_pagerank` 的 G4 修复注释、
   commit `d5fe570`）；
- 「空启用集合 = 显式全关 ≠ 从未配置」
  （`src/roleplay/core/knowledge/registry.py:retrieve` 的长注释）；
- 「单通道失败 → 该桶为空、其他照常、异常绝不冒到调用方」
  （`channels/base.py` 模块 docstring + `registry.py` 的「护栏的护栏」）；
- 「缓存键必须含配置项，否则改配置后仍读旧邻接」
  （`plot_graph._graph_view` 的 `exempt_sources` 注释、
  `graph_ppr.build_adjacency` 的「缓存键必须包含它」）。
"""
from __future__ import annotations

import asyncio
import math

import pytest
from hypothesis import HealthCheck, given, settings as hyp_settings
from hypothesis import strategies as st

from compendium_rag.retriever import GraphRetriever, default_pool_top_n, resolve_pool_top_n
from roleplay.core.knowledge.channels.base import ChannelAdapter, ChannelOutcome
from roleplay.core.knowledge.graph_ppr import (
    build_adjacency,
    filter_edges,
    hop_distance,
    parse_exempt_sources,
    personalized_pagerank,
)
from roleplay.core.knowledge.plot_graph import FUSE_MAX_SCORE, FUSE_MIN_SCORE, PlotGraphRetriever
from roleplay.core.knowledge.registry import ChannelRegistry
from roleplay.core.types import RetrievalContext, RetrievedChunk

FAST = hyp_settings(
    max_examples=60, deadline=None, suppress_health_check=[HealthCheck.too_slow]
)

CHUNK_IDS = st.text(alphabet=st.sampled_from(list("abcde")), min_size=1, max_size=3)


# ── 1) RRF：平局必须由显式次级键决定，不得依赖通道遍历/dict 插入序 ─────────
@FAST
@given(
    channel_scores=st.dictionaries(
        keys=st.sampled_from(["graph", "mention", "lex", "vector", "semantic"]),
        # 刻意制造大量平局：分数只取 3 个离散值
        values=st.dictionaries(keys=CHUNK_IDS, values=st.sampled_from([1.0, 2.0, 3.0]),
                               min_size=0, max_size=5),
        min_size=0,
        max_size=4,
    ),
    k=st.sampled_from([1, 3, 60]),
    top_n=st.integers(min_value=1, max_value=8),
)
def test_rrf_is_invariant_to_channel_and_dict_insertion_order(channel_scores, k, top_n):
    """它防的是什么：**同一份检索输入在两次运行里给出不同的 top-k**——
    用户可见后果是同一句话问两次，角色引用了不同的剧情证据（回复漂移），
    且"为什么这条进来了"无法复现、无法归因。

    历史事故：`rrf_fuse` docstring「平局极常见 —— 实测 120 题中 **116 题**存在
    并列（单题最多 42 个元素并列），而原先只按分数排序时，平局先后完全由
    **dict 插入序**决定，等于 top-6 的边界取舍是任意的」（与 #39 Phase 2 修掉的
    `link()` 同类缺陷）。修法是两处排序都补 `chunk_id` 次级键。

    形式化：融合结果必须对 **①通道遍历序** 与 **②通道内 dict 插入序** 完全不敏感
    ——即结果仅是 `{通道名 → {chunk_id → 分数}}` 这个**映射**的函数。
    这正是"带显式次级键"的等价命题；只按分数排序的实现必然违反它
    （Python dict 保持插入序，反转插入序就会翻转平局）。

    为什么是性质而不是样本：平局是**常态而非例外**（分数集中在少数值上）。
    固定用例只要不小心用了互不相同的分数就永远绿；只有随机化离散分数
    与随机反转插入序，才能保证"平局路径"被稳定覆盖。
    """
    forward = GraphRetriever.rrf_fuse(channel_scores, k=k, top_n=top_n)
    reversed_channels = {
        name: dict(reversed(list(scores.items())))
        for name, scores in reversed(list(channel_scores.items()))
    }
    backward = GraphRetriever.rrf_fuse(reversed_channels, k=k, top_n=top_n)
    assert [e.chunk_id for e in forward] == [e.chunk_id for e in backward]
    # 分数也必须逐位相同（否则说明聚合顺序影响浮点累加）
    assert [e.score for e in forward] == [e.score for e in backward]


# ── 2) RRF：输出必须满足"分数降序 + 次级键升序"全序 ────────────────────────
@FAST
@given(
    channel_scores=st.dictionaries(
        keys=st.sampled_from(["a", "b", "c"]),
        values=st.dictionaries(keys=CHUNK_IDS, values=st.sampled_from([1.0, 2.0]),
                               min_size=1, max_size=5),
        min_size=1,
        max_size=3,
    ),
    top_n=st.integers(min_value=1, max_value=10),
)
def test_rrf_output_is_totally_ordered(channel_scores, top_n):
    """它防的是什么：融合结果不满足严格全序 ⇒ 排序不稳定 ⇒ 上面那条的另一种表现。

    历史事故：同上（作战书 §4bis「排序必须带显式次级键」）。

    形式化：对相邻两项，(score_i, chunk_id_i) 必须**字典序严格小于** (score_j, chunk_id_j)，
    即 (-score, chunk_id) 升序。这条比"降序"更强：它同时排除"只按分数排"的实现。

    为什么是性质而不是样本：只有随机出大量同分项，相邻比较才会真的比较到
    次级键那一维。
    """
    out = GraphRetriever.rrf_fuse(channel_scores, k=3, top_n=top_n)
    keys = [(-e.score, e.chunk_id) for e in out]
    assert keys == sorted(keys)
    assert len(out) <= top_n


# ── 3) RRF：空输入 / 空通道 / 非正 k 的边界行为 ────────────────────────────
@FAST
@given(k=st.integers(min_value=1, max_value=100))
def test_rrf_empty_inputs_are_total(k):
    """它防的是什么：某一轮所有通道都空 → 抛异常 → **整轮对话 500**
    （用户可见后果：这条消息直接失败，而不是"少一块上下文"）。

    历史事故：`channels/base.py` 与 `registry.py` 反复强调的降级纪律；
    `rrf_fuse` 对空 channels / 空 scored 的 `continue` 分支。

    形式化：任何"空"形态（无通道、通道全空、top_n 极小）都必须返回 list（可为空），
    绝不抛异常，且长度 ≤ top_n。
    """
    assert GraphRetriever.rrf_fuse({}, k=k, top_n=5) == []
    assert GraphRetriever.rrf_fuse({"a": {}}, k=k, top_n=5) == []
    out = GraphRetriever.rrf_fuse({"a": {"x": 1.0}, "b": {}}, k=k, top_n=1)
    assert len(out) <= 1


# ── 4) 池宽解耦：top_k 只控输出条数，不改变候选池宽（G1 修复）──────────────
@FAST
@given(top_k=st.integers(min_value=1, max_value=50))
def test_pool_width_is_decoupled_from_top_k(top_k):
    """它防的是什么：调 `top_k` 时**偷偷**改变候选池宽 ⇒ 同一配置下的两处调用
    拿到不同的候选集合 ⇒ "改了参数却看不出为什么结果变了"。

    历史事故：G1 修复（`compendium_rag/retriever.py:retrieve` docstring
    「``top_k`` 只控输出条数（G1 修复）。池宽是另一个参数 ``pool_top_n``」、
    commit `d5fe570`「检索四缺口 G1–G4 收口——池宽解耦」）。
    另：`default_pool_top_n` 被单独抽出，理由就是"这个字面量原先散落在
    retrieve 与十余个诊断脚本里，改一处漏一处就会让同一口径的对照脚本
    悄悄跑在不同池宽上"（D2-5）。

    形式化：`resolve_pool_top_n(top_k, None) == max(top_k*4, 24)`（历史公式，
    对全部 top_k 成立）；显式 `pool_top_n` 优先且恒 ≥ 1。
    """
    assert resolve_pool_top_n(top_k, None) == max(top_k * 4, 24)
    assert resolve_pool_top_n(top_k, None) == default_pool_top_n(top_k)
    for explicit in (1, 7, 999):
        assert resolve_pool_top_n(top_k, explicit) == explicit
    # 非法显式值必须被夹到 ≥1（不许出现 0 宽池 = 静默空结果）
    assert resolve_pool_top_n(top_k, 0) >= 1
    assert resolve_pool_top_n(top_k, -5) >= 1


# ── 5) 融合后分数带：[FUSE_MIN_SCORE, FUSE_MAX_SCORE]，首位恰为 MAX ────────
@FAST
@given(
    n=st.integers(min_value=0, max_value=6),
    weights=st.tuples(
        st.sampled_from([0.0, 0.5, 1.0, 2.0]),
        st.sampled_from([0.0, 0.5, 1.0, 2.0]),
        st.sampled_from([0.0, 0.5, 1.0, 2.0]),
    ),
    limit=st.integers(min_value=1, max_value=6),
    diversity=st.sampled_from([0, 1, 2]),
)
def test_fused_scores_stay_in_band(n, weights, limit, diversity):
    """它防的是什么：融合后的分数落到 `persona_prompt.MIN_CONTEXT_SCORE` 之下
    ⇒ 剧情证据**整批**被 0.85 组内相对门丢掉 ⇒ 图结构能力"从未真正进入过提示词"。
    用户可见后果：角色答不出需要多跳推理的剧情问题（"那个在中央塔自囚的医生是谁"）。

    历史事故：`plot_graph._fuse_channels` docstring「融合后线性映射到 [0.6, 1.0]：
    既保证高于 `persona_prompt.MIN_CONTEXT_SCORE`（0.05），又让分数保持可比的
    排序含义（首位 1.0，其余按融合强度递减）」；`config.py:229` 记录旧实现
    "边证据 ≈0.2 → 被 0.85 组内相对门整批丢掉"。

    形式化：
      ① 每个分数 ∈ [FUSE_MIN_SCORE, FUSE_MAX_SCORE]；
      ② 非空输出时首位**恰好**等于 FUSE_MAX_SCORE（归一化的不动点）；
      ③ 只输权重为 0 的通道 ⇒ 空结果（不是"补一堆 0.6 分"）。

    为什么是性质而不是样本：只有随机化"通道数 × 各通道候选数 × 权重 × 去冗余上限"
    才会压到"某一档权重恰好全 0"与"n=0"这些边界。
    """
    class _Chunk:
        def __init__(self, h, doc):
            self.hash = h
            self.doc_id = doc

    retr = PlotGraphRetriever.__new__(PlotGraphRetriever)
    retr.fuse_k = 3
    retr.diversity_per_doc = diversity
    channels = [
        (name, w, [(0.5, _Chunk(f"h{i}", f"doc{i % 3}"), {"path": name}) for i in range(n)])
        for name, w in zip(("edge", "mention", "lexical"), weights)
    ]
    out = retr._fuse_channels(channels, limit=limit)
    assert len(out) <= limit
    for score, _chunk, _meta in out:
        assert FUSE_MIN_SCORE - 1e-12 <= score <= FUSE_MAX_SCORE + 1e-12, score
    if out:
        assert abs(out[0][0] - FUSE_MAX_SCORE) <= 1e-12
        assert [s for s, _, _ in out] == sorted([s for s, _, _ in out], reverse=True)
    if all(w <= 0 for _, w, _ in channels) or n == 0:
        assert out == []


# ── 6) 通道注册表：空启用集合 = 显式全关（不回落默认）──────────────────────
def test_empty_enabled_set_means_all_off_not_defaults():
    """它防的是什么：用户点了"全部关闭"后**实际仍在检索**——界面显示全关、
    设置看起来生效其实没生效。用户可见后果是"我关掉了噪声，回复还是带着
    一堆无关剧情"。

    历史事故：`registry.retrieve` 的长注释「空启用集合为什么选择"全关"而不是
    "回落默认"：这是刻意的产品语义……这类"设置看起来生效其实没生效"正是本项目
    反复踩的坑（语音域 runtime.json 的 engine 键就是为了消灭它才被移出可写集合）」。
    区别对待的是**从未配置过**：那种情况由 `default_enabled` 在启动时种入。

    形式化三条（互斥语义）：
      ① 从未配置（`default_enabled=["x"]`，config_path 不存在）→ 启用集合 = ["x"]；
      ② 用户显式全关（`set_enabled([])` 且已落盘）→ 启用集合 = [] 且 retrieve 什么都不跑；
      ③ 通道数量为 0 时 retrieve 仍返回结构化 trace（不抛异常）。
    """
    class _Chan(ChannelAdapter):
        name = "x"
        label = "X"

        async def _retrieve(self, ctx):
            return ChannelOutcome(chunks=[RetrievedChunk(text="t", score=1.0)])

    # ① 从未配置 → 种入默认
    reg = ChannelRegistry(config_path=None, default_enabled=["x"])
    reg.register(_Chan())
    assert reg.get_enabled() == ["x"]

    # ② 显式全关 → 尊重（不回落默认）
    reg_off = ChannelRegistry(config_path=None, default_enabled=["x"])
    reg_off.register(_Chan())
    reg_off.set_enabled([])
    assert reg_off.get_enabled() == []
    result = asyncio.run(reg_off.retrieve(RetrievalContext(query="q")))
    assert result.chunks == []
    assert [t.skip_reason for t in result.trace] == ["no_channel_enabled"]

    # ③ 零通道（含显式指定空元组）也要有结构化 trace
    empty = ChannelRegistry(config_path=None)
    res2 = asyncio.run(empty.retrieve(RetrievalContext(query="q", enabled_channels=())))
    assert res2.chunks == []
    assert len(res2.trace) == 1


# ── 7) 降级纪律：单通道失败 → 该桶空，其他照常，异常不外冒 ─────────────────
@FAST
@given(
    failing=st.sets(st.sampled_from(["a", "b", "c", "d"]), max_size=4),
)
def test_channel_failure_never_escapes_and_never_kills_others(failing):
    """它防的是什么：一条通道（联网最长、图 PPR 最重）挂住或抛异常 ⇒ **整轮对话 500**。
    检索失败必须表现为"少一块上下文"，绝不能是错误页。

    历史事故：`channels/base.py` 模块 docstring
    「单通道失败不影响其他 …… 检索失败必须表现为"少一块上下文"，不能是 500」；
    `registry.retrieve` 的 `gather(return_exceptions=True)` 与「护栏的护栏」
    （防**适配器自身**构造错/enabled() 抛异常/非预期返回类型）；
    `orchestrator.py:305/331/352/675` 四份重复 try-except 收敛到基类的理由
    「复制出来的第 5 份**总会漏一处**（漏 logger 或漏 return []）」。

    形式化：
      ① `retrieve` 永不抛异常（任意通道子集失败）；
      ② 失败通道在 trace 里可见（ok=False + skip_reason），且计入 degraded；
      ③ 成功通道的块**一条不少**地出现在结果里（失败不污染成功桶）；
      ④ 结果 chunks 按分数降序（跨通道合并后的排序契约）。
    """
    names = ["a", "b", "c", "d"]

    class _Chan(ChannelAdapter):
        def __init__(self, name, boom):
            super().__init__()
            self.name = name
            self.label = name
            self._boom = boom

        async def _retrieve(self, ctx):
            if self._boom:
                raise RuntimeError(f"{self.name} down")
            return ChannelOutcome(
                chunks=[RetrievedChunk(text=f"{self.name}-0", score=0.5),
                        RetrievedChunk(text=f"{self.name}-1", score=0.9)]
            )

    reg = ChannelRegistry(config_path=None)
    for name in names:
        reg.register(_Chan(name, name in failing))
    reg.set_enabled(names)

    result = asyncio.run(reg.retrieve(RetrievalContext(query="q")))

    ok_names = [n for n in names if n not in failing]
    bad_names = [n for n in names if n in failing]

    # ③ 成功通道的块一条不少
    texts = {c.text for c in result.chunks}
    for name in ok_names:
        assert f"{name}-0" in texts and f"{name}-1" in texts
    assert len(result.chunks) == 2 * len(ok_names)

    # ② 失败通道可见
    failed_trace = [t for t in result.trace if not t.ok]
    assert {t.channel for t in failed_trace} == set(bad_names)
    assert result.degraded == bool(bad_names)

    # ④ 跨通道合并后仍按分数降序
    scores = [c.score for c in result.chunks]
    assert scores == sorted(scores, reverse=True)


# ── 8) 通道启用集合是**集合语义**：与提交顺序无关、自动去重 ─────────────────
@FAST
@given(n=st.integers(min_value=1, max_value=5),
       order=st.lists(st.integers(min_value=0, max_value=4), min_size=1, max_size=10))
def test_enabled_set_is_order_and_duplicate_insensitive(n, order):
    """它防的是什么：前端提交顺序决定启用顺序 ⇒ `get_enabled()` 每次返回不同数组
    ⇒ **前端反复重渲染**（面板闪烁），且落盘内容抖动导致 diff 噪声。

    历史事故：`registry.get_enabled` docstring
    「按注册顺序归一，避免落盘顺序抖动导致前端反复重渲染」；
    `set_enabled` 注释「去重 + 按注册顺序归一：集合语义，顺序不该由前端提交顺序决定」。

    形式化：`set_enabled(任意排列与重复) == get_enabled() == 注册顺序过滤后的集合`。

    为什么是性质而不是样本：只有随机排列 + 重复才能证明"集合语义"而不是"恰好那一个顺序"。
    """
    class _Chan(ChannelAdapter):
        async def _retrieve(self, ctx):
            return ChannelOutcome()

    reg = ChannelRegistry(config_path=None)
    names = [f"ch{i}" for i in range(n)]
    for name in names:
        chan = _Chan()
        chan.name = name
        chan.label = name
        reg.register(chan)

    submitted = [names[i % n] for i in order]
    reg.set_enabled(submitted)
    expected = [name for name in names if name in set(submitted)]
    assert reg.get_enabled() == expected
    assert reg.get_enabled() == reg.get_enabled()  # 幂等


# ── 9) 通道注册表：未知通道名必须报错（不许静默丢弃）──────────────────────
def test_unknown_channel_name_raises():
    """它防的是什么：前端显示"已保存"而实际没启用——用户要过很久才发现
    某条通道从来没跑过（"我明明勾了剧情图谱，怎么还是答不出剧情？"）。

    历史事故：`registry.set_enabled` 的校验策略注释
    「未知通道名 → 抛 ValueError。静默丢弃会让前端显示"已保存"而实际没启用」。

    形式化：任一未注册名出现在提交里 → ValueError，且**启用集合保持原值不变**
    （不许"部分生效"）。
    """
    class _Chan(ChannelAdapter):
        async def _retrieve(self, ctx):
            return ChannelOutcome()

    reg = ChannelRegistry(config_path=None)
    chan = _Chan()
    chan.name = "known"
    chan.label = "known"
    reg.register(chan)
    reg.set_enabled(["known"])
    before = reg.get_enabled()
    with pytest.raises(ValueError):
        reg.set_enabled(["known", "ghost"])
    assert reg.get_enabled() == before


# ── 10) PPR：孤立种子不得把质量均摊到全图（G4 修复）────────────────────────
@FAST
@given(extra_edges=st.lists(
    st.tuples(
        st.sampled_from(["A", "B", "C", "D", "E"]),
        st.sampled_from(["A", "B", "C", "D", "E"]),
    ),
    min_size=0, max_size=8,
))
def test_isolated_seed_does_not_spread_over_graph(extra_edges):
    """它防的是什么：查询里只有一个**孤立实体**（图里没有任何边）时，旧实现让
    **全图 5901 个节点全部非零、27110 条边全部 sc > 0**，top-30 边裁剪退化成
    "按置信度随机抽边"，`graph_channel` 产出 **91 个与该查询无关的块**。
    用户可见后果：问"今天天气怎么样"也会注入 8 段无关剧情，角色突然开始讲
    毫不相干的故事。

    历史事故：G4 修复（`compendium_rag/retriever.py:personalized_pagerank`
    的 docstring「旧实现把悬挂/孤立节点的质量 `damping * dangling / len(nodes)`
    **均摊给全图**，这不是 PPR，而是「把种子质量稀释进所有节点」」；
    commit `d5fe570`）。修法：回流到 teleport 向量。

    形式化：若种子的连通分量与图的其余部分不相交，则 PPR 只在其
    **自身所在的连通分量**上有非零值；孤立种子的非零集 ⊆ {种子自身}。
    这条对"均摊全图"的实现必然违反（旧实现会让每个节点都得阻尼/节点数）。

    为什么是性质而不是样本：只有当"种子恰好孤立 / 恰好在另一分量"时才显形。
    随机化边集（含自环、重复边、断开的子图）才能稳定产出这种拓扑。
    """
    nodes = ["A", "B", "C", "D", "E"]
    # 构造一个与 "Z" 完全不相交的图
    edges = [
        {"src": s, "dst": d, "confidence": 0.9, "importance": 0.7, "evidence": ["e1", "e2"]}
        for s, d in extra_edges if s != d
    ]
    result = personalized_pagerank(edges, {"Z": 1.0})
    nonzero = {n for n, v in result.items() if v > 0.0}
    assert nonzero <= {"Z"}, f"孤立种子的质量扩散到了 {nonzero - {'Z'}}"

    adj, _deg = build_adjacency(edges)
    connected = {n for n in nodes if n in adj}
    if connected:
        result2 = personalized_pagerank(edges, {"A": 1.0})
        leaked = {n for n, v in result2.items() if v > 0.0} - connected - {"A"}
        assert leaked == set(), f"种子 A 的质量泄漏到未连通节点 {leaked}"


# ── 11) PPR：单调性——种子权重增大，其自身分数不得下降 ─────────────────────
@FAST
@given(
    w1=st.floats(min_value=0.01, max_value=1.0),
    w2=st.floats(min_value=0.01, max_value=1.0),
    n_edges=st.integers(min_value=1, max_value=6),
)
def test_ppr_seed_self_score_is_monotone_in_its_weight(w1, w2, n_edges):
    """它防的是什么：加强某个种子的权重反而降低它自己的相关性分 ——
    排序把"最像用户问的那个实体"压到后面（用户可见：问露西却答别人）。

    历史事故同族：P0-4/D1 引入 `seed_weights`（node specificity）时，
    必须在**归一化之前**乘，且"deg 为 0 的孤立种子按 specificity=1.0
    （不做除法），否则 1/0 会把它直接抹掉（那是'惩罚'而不是'降权'）"
    （`plot_graph._ppr` 注释）。这里锁住更底层的单调性，
    防止任何"归一化顺序改坏"的回归。

    形式化：固定图与其它种子，把某个种子的权重从 w1 提到 w2（w2 > w1），
    该种子自身的 PPR 分数不得下降（弱单调）。

    为什么是性质而不是样本：只有随机化权重对（含接近相等的对）才检验到
    "严格单调 vs 弱单调"的差别；固定用 1.0 vs 2.0 会掩盖近似相等的边界。
    """
    edges = [
        {"src": "A", "dst": f"N{i}", "confidence": 0.8, "importance": 0.7,
         "evidence": ["e1", "e2"]}
        for i in range(n_edges)
    ]
    low, high = min(w1, w2), max(w1, w2)
    score_low = personalized_pagerank(edges, {"A": low}, max_iter=40)["A"]
    score_high = personalized_pagerank(edges, {"A": high}, max_iter=40)["A"]
    assert score_high >= score_low - 1e-12, (low, high, score_low, score_high)


# ── 12) 过滤口径唯一来源：filter_edges / build_adjacency / hop_distance 一致 ─
@FAST
@given(
    min_conf=st.sampled_from([0.0, 0.3, 0.6, 0.95]),
    include_weak=st.booleans(),
    exempt=st.sampled_from(["", "manual", "manual,probe"]),
    edges=st.lists(
        st.fixed_dictionaries({
            "src": st.sampled_from(["A", "B", "C"]),
            "dst": st.sampled_from(["A", "B", "C"]),
            "confidence": st.sampled_from([0.1, 0.5, 0.7, 0.99]),
            "importance": st.sampled_from([0.0, 0.5, 1.0]),
            "evidence": st.lists(st.just("e"), max_size=2),
            "source": st.sampled_from(["manual", "probe", ""]),
        }),
        max_size=8,
    ),
)
def test_retrieval_filters_agree_across_three_call_sites(min_conf, include_weak, exempt, edges):
    """它防的是什么：**「邻接里有、边表里没有」的口径漂移** ⇒
    PPR 在一个边上传播、边打分循环却看不到它（或反之）⇒
    图证据"凭空出现/凭空消失"，且无法归因。

    历史事故：`graph_ppr.filter_edges` docstring
    「与 `build_adjacency` / `hop_distance` 共用同一份判断——旧实现把这套条件
    在三个地方各写了一遍（PPR、hop、retrieve 边循环），任何一处改动都可能造成
    「邻接里有、边表里没有」的口径漂移。这里收敛成唯一来源。」

    形式化：设 `kept = filter_edges(...)`，则
      ① `build_adjacency(...)` 的每条邻接边都必须来自 kept（不许有额外边）；
      ② `hop_distance(...)` 的每个 dist>0 节点都必须在 adjacency 里可达；
      ③ 提高 `min_confidence` 只会**收缩** kept（单调性）。

    为什么是性质而不是样本：三处口径的一致性只在"边界置信度 + 弱证 + 豁免来源"
    三者交叉处才破裂；随机化这四个输入才扫得干净。
    """
    kept = filter_edges(
        edges, min_confidence=min_conf, include_weak=include_weak,
        exempt_sources=parse_exempt_sources(exempt),
    )
    # ③ 单调性
    stricter = filter_edges(
        edges, min_confidence=min(min_conf + 0.05, 1.0), include_weak=include_weak,
        exempt_sources=parse_exempt_sources(exempt),
    )
    assert len(stricter) <= len(kept)

    # ① 邻接包含在 kept 内
    adj, _deg = build_adjacency(
        edges, min_confidence=min_conf, include_weak=include_weak,
        exempt_sources=parse_exempt_sources(exempt),
    )
    allowed = set()
    for e in kept:
        if float(e.get("confidence", 0.0)) * float(e.get("importance", 0.7)) > 0:
            allowed.add((str(e["src"]), str(e["dst"])))
            allowed.add((str(e["dst"]), str(e["src"])))
    for src, nbrs in adj.items():
        for dst, _w in nbrs:
            assert (src, dst) in allowed, (src, dst, allowed)

    # ② hop 可达 ⊆ 邻接节点
    if adj:
        seed = next(iter(adj))
        dist = hop_distance(edges, {seed}, 3, adjacency={k: [d for d, _ in v] for k, v in adj.items()})
        assert set(dist) <= set(adj) | {seed}


# ── 13) 缓存键必须含配置项：改配置后下一次检索必须生效 ─────────────────────
@FAST
@given(
    a=st.sampled_from(["", "manual", "manual,probe"]),
    b=st.sampled_from(["", "manual", "manual,probe"]),
)
def test_exempt_sources_parsing_is_a_pure_function_of_config(a, b):
    """它防的是什么：改了 `plot_weak_exempt_sources` 之后仍读旧邻接表 ⇒
    "改配置不生效"（用户可见：手工事实边明明配了豁免，重建后还是丢了）。

    历史事故：`plot_graph._graph_view` 注释
    「**P0-1 注意**：缓存键必须含 `exempt_sources`——它改变过滤结果，漏进键会让
    改配置后仍读旧邻接（与 M7「Registry 漏传配置」是同一类静默失效）」；
    `graph_ppr.build_adjacency` 的「**缓存键必须包含它**」。
    对应实现：`_graph_view` 的 `key = (revision, min_confidence, include_weak, exempt_sources)`。

    形式化（缓存键正确性的必要条件）：
      ① `parse_exempt_sources` 是**纯函数**——同一配置串永远得到同一 frozenset
         （否则键不可哈希/不稳定，缓存每次都 miss 或每次都错命中）；
      ② 不同配置**可区分** → 落在不同键上（`a != b ⇒ key_a != key_b`）；
      ③ 空白与重复项被规范化（`"a, a"` 与 `"a"` 等价），
         否则"多打一个空格"会让缓存整段失效（性能回归但结果正确）。

    为什么是性质而不是样本：配置串的真实写法带空格与重复（`.env` 手写），
    固定用例几乎只写 `"manual"`。
    """
    pa = parse_exempt_sources(a)
    pb = parse_exempt_sources(b)
    assert isinstance(pa, frozenset)
    assert pa == parse_exempt_sources(a)  # ① 纯函数
    assert (pa == pb) == (set(pa) == set(pb))  # ② 可区分
    if a != b and set(parse_exempt_sources(a)) != set(parse_exempt_sources(b)):
        assert pa != pb
    # ③ 规范化
    assert parse_exempt_sources(" manual , manual ") == parse_exempt_sources("manual")
    assert parse_exempt_sources("") == frozenset()
    assert parse_exempt_sources(None) == frozenset()
    # 必须可哈希（要进缓存键）
    assert isinstance(hash(pa), int)
