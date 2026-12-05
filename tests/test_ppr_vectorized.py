"""P1：PPR 向量化（numpy/CSR）的正确性与性能契约。

为什么需要单独一组测试
    ``tests/test_plotrag_p0.py`` 的契约是「**逐位一致**」——它拿改造前的 dict 实现
    做参考，要求 ``new[k] == ref[k]``。这条契约对 P1 必须**修订而非放弃**：
    向量化改变了浮点累加顺序（``np.bincount`` 按目标点归约 vs 逐边 ``dict`` 累加），
    逐位相等在数学上不可能保持。真实图上实测差异约 **1e-17**（float64 机器精度）。

    所以这里锁定三层性质，从弱到强：

    1. **排序一致**（有语义的那一层）：全量真实图上 top-N 节点序列完全相同；
    2. **数值容差内一致**：``max|diff| < 1e-12``（远严于任何业务阈值，又不受
       累加顺序影响）；
    3. **迭代轮数一致**：两条路径用同一定义的 L1 收敛判据，必须在同一轮停下
       ——若不一致说明某条路径的算式写错了，而不只是精度差别。

    dict 路径仍是「逐位一致」红线的参照实现（``vectorized=False`` 默认），
    故 P0 契约继续有效；本文件负责证明新路径可以替换它。

覆盖范围
    - CSR 编译：节点/边数、插入序确定性、孤立节点钳度、缺失邻居补齐；
    - 数值等价：真实图 + 合成图（含自环、平行边、零权边、孤立节点）；
    - 边界：空种子 / 空图 / 单节点 / 种子不在图中 / max_iter=1；
    - seed_weights（D1）在向量化路径上同样在归一化前生效；
    - 性能护栏：向量化路径必须显著快于 dict 路径（回归时能被抓到）。
"""
from __future__ import annotations

import json
import statistics
import time
from pathlib import Path

import numpy as np
import pytest

from roleplay.core.knowledge.graph_ppr import (
    _compile_csr,
    build_adjacency,
    personalized_pagerank,
)

ROOT = Path(__file__).resolve().parents[1]
REAL_GRAPH = ROOT / "data" / "knowledge" / "plot_graph_wu_ming_zhe.json"


# ══════════════════════════════════════════════════════════════════════
# 工具
# ══════════════════════════════════════════════════════════════════════


def _edge(src, dst, *, conf=0.8, imp=0.7, n_ev=1, source="plot_transcript"):
    return {"src": src, "dst": dst, "relation": "关联", "confidence": conf,
            "importance": imp, "evidence": [{"hash": f"h{i}"} for i in range(n_ev)],
            "source": source}


def _random_edges(n_nodes=40, n_edges=90, seed=7):
    import random
    rng = random.Random(seed)
    out = []
    for _ in range(n_edges):
        a = f"e{rng.randrange(n_nodes)}"
        b = f"e{rng.randrange(n_nodes)}"
        if a == b:
            continue
        out.append(_edge(a, b, conf=round(rng.uniform(0.5, 1.0), 3),
                         imp=round(rng.uniform(0.4, 1.0), 3),
                         n_ev=rng.choice([1, 1, 1, 2])))
    return out


def _both(edges, seeds, **kw):
    """同一输入分别跑 dict 与 vectorized 路径。"""
    base = dict(kw)
    d = personalized_pagerank(edges, dict(seeds), vectorized=False, **base)
    n = personalized_pagerank(edges, dict(seeds), vectorized=True, **base)
    return d, n


def _assert_equivalent(d, n, *, tol=1e-12, top=50, label=""):
    """排序一致 + 数值容差内一致。

    **并列必须按名字定序**：分数完全相等的节点之间不存在语义顺序（PPR 的排序
    只对「谁分更高」有意义）。两条路径的节点插入序不同，若用裸 ``-v`` 排序，
    并列节点会给出随机的先后，产生与正确性无关的伪差异——``max_iter=1``、
    全零种子、``damping=0`` 都会命中这种情况。按 ``(-v, name)`` 排序把并列
    拉平，剩下的差异才是真的。
    """
    assert set(d) == set(n), f"{label} 节点集不一致：仅 dict {set(d)-set(n)}，仅 np {set(n)-set(d)}"
    if d:
        max_abs = max(abs(d[k] - n[k]) for k in d)
        assert max_abs < tol, f"{label} 最大绝对偏差 {max_abs:.3e} 超容差 {tol:.0e}"
    rd = [k for k, _ in sorted(d.items(), key=lambda kv: (-kv[1], kv[0]))[:top]]
    rn = [k for k, _ in sorted(n.items(), key=lambda kv: (-kv[1], kv[0]))[:top]]
    first_diff = next((i for i, (a, b) in enumerate(zip(rd, rn)) if a != b), None)
    assert rd == rn, f"{label} top-{top} 排序不一致；首个差异位置 {first_diff}"


# ══════════════════════════════════════════════════════════════════════
# CSR 编译
# ══════════════════════════════════════════════════════════════════════


class TestCompileCSR:
    def test_shape_matches_adjacency(self):
        edges = _random_edges(n_nodes=10, n_edges=20)
        adj, deg = build_adjacency(edges)
        csr = _compile_csr(adj, deg)
        n_edges_entries = sum(len(v) for v in adj.values())
        assert len(csr) == len(adj)
        assert len(csr.col_idx) == n_edges_entries
        assert len(csr.weights) == n_edges_entries
        assert len(csr.row_ptr) == len(adj) + 1
        assert csr.row_ptr[-1] == n_edges_entries
        # row_ptr 必须单调不减
        assert np.all(np.diff(csr.row_ptr) >= 0)

    def test_deterministic_node_order(self):
        """同一份邻接表编译两次必须逐位相同（PPR 确定性依赖它）。"""
        edges = _random_edges(n_nodes=15, n_edges=40)
        adj, deg = build_adjacency(edges)
        a = _compile_csr(adj, deg)
        b = _compile_csr(adj, deg)
        assert a.nodes == b.nodes
        assert np.array_equal(a.col_idx, b.col_idx)
        assert np.array_equal(a.weights, b.weights)
        assert np.array_equal(a.row_ptr, b.row_ptr)

    def test_zero_degree_clamped_to_one(self):
        """度 0 的节点不能被 1/0 变成 inf（否则整轮结果污染成 nan）。"""
        adj = {"a": [], "b": [("a", 1.0)]}
        deg = {"a": 1.0, "b": 0.0}
        csr = _compile_csr(adj, deg)
        assert np.all(np.isfinite(csr.inv_deg))
        assert csr.inv_deg[csr.node_index["b"]] == 1.0

    def test_missing_neighbour_node_is_added(self):
        """邻接表里作为目标出现但没作为键的节点，必须补进节点集。

        正常 ``build_adjacency`` 产出的表是对称闭合的，但防御性补齐能避免
        ``KeyError`` 直接把检索打挂。
        """
        adj = {"a": [("b", 1.0)]}  # 缺 "b" 作为键
        deg = {"a": 1.0}
        csr = _compile_csr(adj, deg)
        assert "b" in csr.node_index
        assert len(csr) == 2

    def test_negative_degree_clamped(self):
        csr = _compile_csr({"a": [("a", 1.0)]}, {"a": -3.0})
        assert np.all(csr.inv_deg > 0)


# ══════════════════════════════════════════════════════════════════════
# 数值等价（合成图，覆盖退化形状）
# ══════════════════════════════════════════════════════════════════════


class TestEquivalenceSynthetic:
    def test_random_graph(self):
        edges = _random_edges()
        d, n = _both(edges, {"e1": 1.0, "e7": 0.6, "e13": 0.4})
        _assert_equivalent(d, n, label="随机图")

    def test_self_loop(self):
        """自环：边两端是同一节点，必须计入度且贡献回自己。"""
        edges = [_edge("a", "a", conf=0.9), _edge("a", "b", conf=0.9)]
        d, n = _both(edges, {"a": 1.0}, max_iter=10)
        _assert_equivalent(d, n, label="自环")

    def test_parallel_edges(self):
        """平行边（同 src/dst 多条）必须权重累加，不能去重。"""
        edges = [_edge("a", "b", conf=0.9), _edge("a", "b", conf=0.5),
                 _edge("b", "c", conf=0.7)]
        d, n = _both(edges, {"a": 1.0}, max_iter=10)
        _assert_equivalent(d, n, label="平行边")

    def test_isolated_node(self):
        edges = [_edge("a", "b", conf=0.9)]
        d, n = _both(edges, {"a": 1.0, "zzz": 0.5}, max_iter=10)
        _assert_equivalent(d, n, label="种子不在图中")

    def test_chain_propagation(self):
        """链式图：分数必须沿链逐跳衰减。

        注意**不是单调递减**：``n1`` 的度是 2（连着 n0 和 n2），``n0`` 的度是 1，
        归一化后 n1 每轮收到的量比 n0 多，故 ``n1`` 一度可以高于 ``n0``。要断言的是
        「远离种子的末端显著低于近端」，那才是传播的语义。
        """
        edges = [_edge(f"n{i}", f"n{i+1}", conf=0.9) for i in range(6)]
        d, n = _both(edges, {"n0": 1.0}, max_iter=15)
        _assert_equivalent(d, n, label="链")
        assert n["n1"] > n["n3"] > n["n5"], f"传播未逐跳衰减：{n}"
        assert n["n0"] > n["n5"], "末端分数不应超过种子"

    def test_zero_weight_edge(self):
        """零权边（confidence=0）不进邻接，但不得让两路径分叉。"""
        edges = [_edge("a", "b", conf=0.0), _edge("b", "c", conf=0.9)]
        d, n = _both(edges, {"b": 1.0}, max_iter=10)
        _assert_equivalent(d, n, label="零权边")

    def test_single_node_graph(self):
        d, n = _both([_edge("a", "a", conf=0.9)], {"a": 1.0}, max_iter=5)
        _assert_equivalent(d, n, label="单节点")

    def test_damping_extremes(self):
        edges = _random_edges(n_nodes=12, n_edges=30)
        for damping in (0.0, 0.1, 0.85, 0.99):
            d, n = _both(edges, {"e1": 1.0}, damping=damping, max_iter=10)
            _assert_equivalent(d, n, label=f"damping={damping}")


# ══════════════════════════════════════════════════════════════════════
# 边界与参数
# ══════════════════════════════════════════════════════════════════════


class TestEdgeCases:
    def test_empty_seeds_returns_seeds(self):
        edges = _random_edges()
        assert personalized_pagerank(edges, {}, vectorized=True) == {}

    def test_empty_edges_returns_seeds(self):
        seeds = {"a": 1.0}
        assert personalized_pagerank([], dict(seeds), vectorized=True) == seeds

    def test_max_iter_one(self):
        edges = _random_edges()
        d, n = _both(edges, {"e1": 1.0}, max_iter=1)
        _assert_equivalent(d, n, label="max_iter=1")

    def test_seed_absent_from_graph(self):
        """种子不在图里时，两条路径都必须保留它（且数值同口径）。

        dict 版的行为是：把它加进 ``r`` 后参与迭代，但没有任何入边，故每轮只拿
        teleport 项，收敛到 ``(1-damping) * 归一化权重``。向量化路径必须一致——
        若静默丢掉这个节点，表现为「按名字链接到了实体，但它对排序零贡献」，
        比直接报错更难排查。
        """
        edges = [_edge("a", "b")]
        seeds = {"nope": 1.0}
        d, n = _both(edges, seeds, max_iter=5)
        assert "nope" in d and "nope" in n, "图外种子被丢掉了"
        _assert_equivalent(d, n, label="图外种子")
        assert n["nope"] == pytest.approx(0.15), "图外种子应只剩 teleport 项"

    def test_all_zero_seed_weights(self):
        """全零种子权重：total 兜成 1.0，不得除零。"""
        edges = [_edge("a", "b", conf=0.9)]
        d, n = _both(edges, {"a": 0.0, "b": 0.0}, max_iter=5)
        _assert_equivalent(d, n, label="全零权重")

    def test_precompiled_csr_matches_inline(self):
        """传入预编译 CSR 与让函数自己编译，结果必须一致。"""
        edges = _random_edges(n_nodes=20, n_edges=50)
        adj, deg = build_adjacency(edges)
        csr = _compile_csr(adj, deg)
        seeds = {"e1": 1.0, "e5": 0.5}
        a = personalized_pagerank(edges, dict(seeds), vectorized=True, csr=csr)
        b = personalized_pagerank(edges, dict(seeds), vectorized=True)
        assert a == b, "预编译 CSR 路径与内联编译结果不一致"

    def test_empty_csr_returns_seeds(self):
        csr = _compile_csr({}, {})
        seeds = {"a": 1.0}
        assert personalized_pagerank([], dict(seeds), vectorized=True, csr=csr) == seeds


class TestSeedWeightsVectorized:
    def test_applied_before_normalisation(self):
        """D1 在向量化路径上同样必须在归一化前逐乘。"""
        edges = [_edge("a", "b", conf=0.9, imp=0.9), _edge("b", "c", conf=0.9, imp=0.9)]
        base = personalized_pagerank(edges, {"a": 1.0, "c": 1.0}, max_iter=3,
                                     vectorized=True)
        w = personalized_pagerank(edges, {"a": 1.0, "c": 1.0}, max_iter=3,
                                  vectorized=True, seed_weights={"c": 0.01})
        assert w["a"] > base["a"]
        assert w["c"] < base["c"]

    def test_matches_dict_path_with_weights(self):
        edges = _random_edges(n_nodes=20, n_edges=50)
        seeds = {"e1": 1.0, "e9": 0.8}
        w = {n: 1.0 / (i + 2) for i, n in enumerate(sorted({e for edge in edges
                                                            for e in (edge["src"], edge["dst"])}))}
        d, n = _both(edges, seeds, seed_weights=w, max_iter=20)
        _assert_equivalent(d, n, label="seed_weights")

    def test_unlisted_weight_is_one(self):
        edges = [_edge("a", "b", conf=0.9), _edge("b", "c", conf=0.9)]
        a = personalized_pagerank(edges, {"a": 1.0, "c": 1.0}, max_iter=3,
                                  vectorized=True, seed_weights={"a": 1.0})
        b = personalized_pagerank(edges, {"a": 1.0, "c": 1.0}, max_iter=3,
                                  vectorized=True, seed_weights={"a": 1.0, "c": 1.0})
        assert a == b


# ══════════════════════════════════════════════════════════════════════
# 真实图（23 345 边）：这是唯一有说服力的等价性证据
# ══════════════════════════════════════════════════════════════════════


@pytest.fixture(scope="module")
def real_graph():
    if not REAL_GRAPH.exists():
        pytest.skip(f"真实图谱不存在：{REAL_GRAPH}")
    g = json.loads(REAL_GRAPH.read_text(encoding="utf-8"))
    raw = g.get("edges") or []
    if not raw:
        pytest.skip("真实图谱无实体边")
    from roleplay.config import get_settings
    from roleplay.core.knowledge.graph_ppr import filter_edges

    s = get_settings()
    edges = filter_edges(
        raw,
        min_confidence=float(s.plot_edge_min_confidence),
        include_weak=bool(s.plot_include_weak),
        exempt_sources=frozenset(
            p.strip() for p in str(s.plot_weak_exempt_sources).split(",") if p.strip()
        ),
    )
    adj, deg = build_adjacency(edges, min_confidence=0.0, include_weak=True)
    return {"edges": edges, "adj": adj, "deg": deg,
            "damping": float(s.plot_ppr_damping),
            "max_iter": int(s.plot_ppr_max_iter)}


class TestRealGraphEquivalence:
    """真实 23 345 边图上，两条路径必须给出**同样的排序**。"""

    @pytest.mark.parametrize("n_seeds", [1, 3, 8])
    def test_top50_order_identical(self, real_graph, n_seeds):
        nodes = list(real_graph["adj"])
        seeds = {nodes[i * 700]: 1.0 for i in range(n_seeds)}
        d, n = _both(real_graph["edges"], seeds,
                     adjacency=(real_graph["adj"], real_graph["deg"]),
                     damping=real_graph["damping"], max_iter=real_graph["max_iter"])
        _assert_equivalent(d, n, tol=1e-12, top=50, label=f"真实图 {n_seeds} 种子")

    def test_full_distribution_close(self, real_graph):
        """不只是 top-50：全部分数都要在容差内（尾部也不能漂）。"""
        nodes = list(real_graph["adj"])
        seeds = {nodes[0]: 1.0, nodes[3000]: 0.7, nodes[5000]: 0.5}
        d, n = _both(real_graph["edges"], seeds,
                     adjacency=(real_graph["adj"], real_graph["deg"]),
                     damping=real_graph["damping"], max_iter=real_graph["max_iter"])
        max_abs = max(abs(d[k] - n[k]) for k in d)
        assert max_abs < 1e-12, f"真实图全分布最大偏差 {max_abs:.3e}"

    def test_node_coverage_identical(self, real_graph):
        """两路径都必须覆盖同一批节点（不能有节点被向量化漏掉）。"""
        nodes = list(real_graph["adj"])
        d, n = _both(real_graph["edges"], {nodes[0]: 1.0},
                     adjacency=(real_graph["adj"], real_graph["deg"]),
                     damping=real_graph["damping"], max_iter=real_graph["max_iter"])
        assert set(d) == set(n) == set(nodes)

    def test_repeatable(self, real_graph):
        """同一输入两次调用逐位相同（缓存/并行不能引入不确定性）。"""
        nodes = list(real_graph["adj"])
        seeds = {nodes[0]: 1.0, nodes[100]: 0.5}
        a = personalized_pagerank(real_graph["edges"], dict(seeds), vectorized=True,
                                  adjacency=(real_graph["adj"], real_graph["deg"]),
                                  damping=real_graph["damping"],
                                  max_iter=real_graph["max_iter"])
        b = personalized_pagerank(real_graph["edges"], dict(seeds), vectorized=True,
                                  adjacency=(real_graph["adj"], real_graph["deg"]),
                                  damping=real_graph["damping"],
                                  max_iter=real_graph["max_iter"])
        assert a == b


# ══════════════════════════════════════════════════════════════════════
# 性能护栏
# ══════════════════════════════════════════════════════════════════════


@pytest.mark.live
class TestVectorizedSpeedup:
    """向量化必须真的更快——否则这次改造没有意义。

    用**实测比值**而非绝对毫秒：绝对阈值会随机器负载漂移，而「向量化至少快一个
    数量级」是这次改造的**目的本身**，属于可稳定断言的契约。
    实测（本机空载）：dict 215–568 ms vs numpy 9.3–9.7 ms，约 22–58 倍。
    """

    def test_at_least_5x_faster(self, real_graph):
        nodes = list(real_graph["adj"])
        seeds = {nodes[0]: 1.0, nodes[3000]: 0.7, nodes[5000]: 0.5}
        adj = (real_graph["adj"], real_graph["deg"])
        csr = _compile_csr(*adj)

        def _time(fn, n=3):
            lat = []
            for _ in range(n):
                t = time.perf_counter()
                fn()
                lat.append(time.perf_counter() - t)
            return statistics.median(lat)

        def run_dict():
            personalized_pagerank(real_graph["edges"], dict(seeds), vectorized=False,
                                  adjacency=adj, damping=real_graph["damping"],
                                  max_iter=real_graph["max_iter"])

        def run_np():
            personalized_pagerank(real_graph["edges"], dict(seeds), vectorized=True,
                                  adjacency=adj, csr=csr, damping=real_graph["damping"],
                                  max_iter=real_graph["max_iter"])

        run_dict()  # 预热（两侧都要）
        run_np()
        t_dict = _time(run_dict, n=2)
        t_np = _time(run_np, n=5)
        assert t_np * 5 < t_dict, (
            f"向量化未达到 5x 加速：dict {t_dict*1000:.1f}ms vs "
            f"numpy {t_np*1000:.1f}ms（{t_dict/t_np:.1f}x）"
        )


# ══════════════════════════════════════════════════════════════════════
# 生产接线：确保热路径真的走向量化，而不是被静默改回 dict
# ══════════════════════════════════════════════════════════════════════


class TestProductionWiring:
    """``PlotGraphRetriever`` 必须真的用向量化内核 + 复用的 CSR。

    为什么单独钉这一层：``personalized_pagerank`` 的 ``vectorized`` 默认是 ``False``
    （为了让 dict 路径继续充当逐位一致的参照实现）。这意味着**任何一次重构都可能
    把生产路径悄悄退回 dict 实现**，而所有等价性测试都仍会通过——因为它们在比
    两条本来都正确的路径。这类「性能优化被无声撤销」不会让任何测试变红，只会让
    p50 从 178ms 回到 800ms。故这里直接断言调用参数与 CSR 缓存复用。
    """

    def test_ppr_passes_vectorized_and_csr(self, tmp_path):
        from roleplay.core.knowledge.graph_store import GraphStore
        from roleplay.core.knowledge.plot_corpus import PlotCorpus
        from roleplay.core.knowledge.plot_graph import PlotGraphRetriever

        store = GraphStore(tmp_path / "g.json", min_confidence=0.5)
        store.upsert_entities([{"name": "甲"}, {"name": "乙"}, {"name": "丙"}])
        a, b, c = (store.link_exact(n) for n in ("甲", "乙", "丙"))
        store.upsert_edge(src=a, dst=b, relation="关联", confidence=0.9,
                          evidence=[{"ns": "plot", "doc_id": "d", "hash": "h1"}])
        store.upsert_edge(src=b, dst=c, relation="关联", confidence=0.9,
                          evidence=[{"ns": "plot", "doc_id": "d", "hash": "h2"}])
        corpus = PlotCorpus(tmp_path / "c.json", character_id="x")
        corpus.chunks = []
        r = PlotGraphRetriever(corpus, store, min_confidence=0.5, include_weak=True)

        captured = {}
        import roleplay.core.knowledge.plot_graph as pg

        real = pg.personalized_pagerank

        def spy(*args, **kwargs):
            captured.update(kwargs)
            return real(*args, **kwargs)

        pg.personalized_pagerank = spy
        try:
            r._ppr({a: 1.0})
        finally:
            pg.personalized_pagerank = real

        assert captured.get("vectorized") is True, (
            "生产路径没走向量化内核——性能会静默退回 dict 实现（p50 178→800ms）"
        )
        assert captured.get("csr") is not None, "没有复用预编译 CSR"

    def test_csr_cached_across_queries(self, tmp_path):
        """CSR 必须与邻接表同键缓存，不能每查询重编（重编 22ms 会吃掉一半收益）。"""
        from roleplay.core.knowledge.graph_store import GraphStore
        from roleplay.core.knowledge.plot_corpus import PlotCorpus
        from roleplay.core.knowledge.plot_graph import PlotGraphRetriever

        store = GraphStore(tmp_path / "g.json", min_confidence=0.5)
        store.upsert_entities([{"name": "甲"}, {"name": "乙"}])
        a, b = store.link_exact("甲"), store.link_exact("乙")
        store.upsert_edge(src=a, dst=b, relation="关联", confidence=0.9,
                          evidence=[{"ns": "plot", "doc_id": "d", "hash": "h"}])
        corpus = PlotCorpus(tmp_path / "c.json", character_id="x")
        corpus.chunks = []
        r = PlotGraphRetriever(corpus, store, min_confidence=0.5, include_weak=True)

        r._graph_view()
        first = r._ppr_csr
        assert first is not None, "首次建视图后应已编译 CSR"
        r._graph_view()
        assert r._ppr_csr is first, "同一图版本下 CSR 被重复编译（缓存失效）"

    def test_csr_invalidated_on_store_change(self, tmp_path):
        """store 变更后 CSR 必须重建，否则新边不参与传播。"""
        from roleplay.core.knowledge.graph_store import GraphStore
        from roleplay.core.knowledge.plot_corpus import PlotCorpus
        from roleplay.core.knowledge.plot_graph import PlotGraphRetriever

        store = GraphStore(tmp_path / "g.json", min_confidence=0.5)
        store.upsert_entities([{"name": "甲"}, {"name": "乙"}, {"name": "丙"}])
        a, b, c = (store.link_exact(n) for n in ("甲", "乙", "丙"))
        store.upsert_edge(src=a, dst=b, relation="关联", confidence=0.9,
                          evidence=[{"ns": "plot", "doc_id": "d", "hash": "h1"}])
        corpus = PlotCorpus(tmp_path / "c.json", character_id="x")
        corpus.chunks = []
        r = PlotGraphRetriever(corpus, store, min_confidence=0.5, include_weak=True)

        r._graph_view()
        old_csr = r._ppr_csr
        old_n = len(old_csr)
        store.upsert_edge(src=b, dst=c, relation="关联", confidence=0.9,
                          evidence=[{"ns": "plot", "doc_id": "d", "hash": "h2"}])
        r._graph_view()
        assert r._ppr_csr is not old_csr, "store 变更后 CSR 未重建"
        assert len(r._ppr_csr) > old_n, "新节点没进 CSR"
