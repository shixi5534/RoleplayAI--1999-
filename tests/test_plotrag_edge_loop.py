"""P1-2：边打分循环整数化的等价性与接线契约。

被锁住的行为
    1. ``EdgeArrays`` 编译：行号映射、弱证权重、豁免标记、缺失节点兜底；
    2. **等价性**：整数化打分与旧「逐边 dict 查表」实现，在真实边表上给出
       完全相同的 top-max_edges 边序列（含等分边的顺序）；
    3. C4 计数口径：``c4_candidates`` 只统计「弱证且豁免」且**通过跳距过滤**的边；
    4. **接线**：``_graph_view`` 必须真的把 EdgeArrays 挂上缓存，且随
       store 版本 / exempt_sources 变化重建；
    5. 结果确定性：同一输入两次调用逐位相同。

为什么第 4 条单独列出来
    ``EdgeArrays`` 只是「另一种表示」。若某次重构把 retrieve 改回逐边 dict 查表，
    所有等价性测试仍会全绿（两条路径都对），但 p50 会静默回到旧值。
    P1 的教训：等价性测试抓不到「优化被撤销」，必须另有接线断言。
"""
from __future__ import annotations

import numpy as np
import pytest

from roleplay.core.knowledge.graph_ppr import (
    WEAK_EVIDENCE_MIN,
    _compile_csr,
    _compile_edge_arrays,
    build_adjacency,
    personalized_pagerank,
)

# ══════════════════════════════════════════════════════════════════════
# 工具
# ══════════════════════════════════════════════════════════════════════


def _edge(src, dst, *, conf=0.8, imp=0.7, n_ev=1, source="plot_transcript"):
    return {"src": src, "dst": dst, "relation": "关联", "confidence": conf,
            "importance": imp, "evidence": [{"hash": f"h{i}"} for i in range(n_ev)],
            "source": source}


def _legacy_scores(edges, ranks, dist, max_hops):
    """改动前的边打分实现（逐边 dict 查表 + list.sort）。"""
    scored = []
    for e in edges:
        weak = len(e.get("evidence") or []) < WEAK_EVIDENCE_MIN
        s, d = str(e.get("src")), str(e.get("dst"))
        if s not in dist or d not in dist:
            continue
        if max(dist[s], dist[d]) > max_hops:
            continue
        score = (ranks.get(s, 0.0) + ranks.get(d, 0.0)) * float(
            e.get("confidence", 0.0))
        if weak:
            score *= 0.5
        if score > 0:
            scored.append((score, e))
    scored.sort(key=lambda kv: kv[0], reverse=True)
    return scored


def _new_scores(edges, ea, node_index, ranks, dist, max_hops):
    """改动后的整数化实现。"""
    n = len(node_index)
    r_arr = np.zeros(n)
    d_arr = np.full(n, -1, np.int32)
    for k, v in ranks.items():
        i = node_index.get(k)
        if i is not None:
            r_arr[i] = v
    for k, v in dist.items():
        i = node_index.get(k)
        if i is not None:
            d_arr[i] = v
    ds, dd = d_arr[ea.src_row], d_arr[ea.dst_row]
    ok = ea.node_ok & (ds >= 0) & (dd >= 0) & (np.maximum(ds, dd) <= max_hops)
    scores = (r_arr[ea.src_row] + r_arr[ea.dst_row]) * ea.conf * ea.weight
    ci = np.nonzero(ok & (scores > 0))[0]
    order = ci[np.lexsort((ci, -scores[ci]))]
    return [(float(scores[i]), edges[i]) for i in order]


# ══════════════════════════════════════════════════════════════════════
# EdgeArrays 编译
# ══════════════════════════════════════════════════════════════════════


class TestCompileEdgeArrays:
    def test_shapes_and_rows(self):
        edges = [_edge("a", "b", conf=0.9), _edge("b", "c", conf=0.5)]
        adj, deg = build_adjacency(edges)
        csr = _compile_csr(adj, deg)
        ea = _compile_edge_arrays(edges, csr.node_index)
        assert len(ea) == 2
        assert len(ea.src_row) == len(ea.dst_row) == len(ea.conf) == len(ea.weight) == 2
        # 行号必须与 node_index 一致
        for i, e in enumerate(edges):
            assert ea.src_row[i] == csr.node_index[str(e["src"])]
            assert ea.dst_row[i] == csr.node_index[str(e["dst"])]
        assert np.all(ea.node_ok)

    def test_weak_weight_is_half(self):
        """弱证边降权 0.5；强证边 1.0。这是原循环 `score *= 0.5` 的等价编码。"""
        edges = [_edge("a", "b", n_ev=1), _edge("b", "c", n_ev=WEAK_EVIDENCE_MIN)]
        adj, deg = build_adjacency(edges)
        csr = _compile_csr(adj, deg)
        ea = _compile_edge_arrays(edges, csr.node_index)
        assert ea.weight[0] == 0.5, "弱证边应降权"
        assert ea.weight[1] == 1.0, "强证边不应降权"

    def test_is_exempt_only_for_weak_edges(self):
        """豁免标记只对弱证边有意义：强证边本就不受弱证门约束。"""
        edges = [
            _edge("a", "b", n_ev=1, source="manual"),        # 弱证 + 豁免
            _edge("b", "c", n_ev=1, source="plot_transcript"),  # 弱证 + 不豁免
            _edge("c", "d", n_ev=3, source="manual"),        # 强证 + 豁免来源
        ]
        adj, deg = build_adjacency(edges)
        csr = _compile_csr(adj, deg)
        ea = _compile_edge_arrays(edges, csr.node_index,
                                  exempt_sources=frozenset({"manual"}))
        assert ea.is_exempt[0] is np.True_ or ea.is_exempt[0]
        assert not ea.is_exempt[1]
        assert not ea.is_exempt[2], "强证边不该被标为豁免（无意义且会污染 C4 计数）"

    def test_no_exempt_sources_means_all_false(self):
        edges = [_edge("a", "b", n_ev=1, source="manual")]
        adj, deg = build_adjacency(edges)
        csr = _compile_csr(adj, deg)
        ea = _compile_edge_arrays(edges, csr.node_index, exempt_sources=None)
        assert not ea.is_exempt.any()

    def test_missing_node_marked_not_ok(self):
        """边端点不在 node_index 时 row=-1 且 node_ok=False（防御性兜底）。"""
        edges = [_edge("a", "b"), _edge("a", "zzz_not_in_index")]
        adj, deg = build_adjacency(edges)
        csr = _compile_csr(adj, deg)
        # "zzz_not_in_index" 只作为 dst 出现，_compile_csr 会把它补成节点，
        # 故这里手工构造一个缺失映射来验证兜底路径。
        truncated = {k: v for k, v in csr.node_index.items()
                     if k != "zzz_not_in_index"}
        ea = _compile_edge_arrays(edges, truncated)
        assert ea.dst_row[1] == -1
        assert not ea.node_ok[1], "缺失端点必须标为 not ok"
        assert ea.node_ok[0]

    def test_deterministic(self):
        edges = [_edge("a", "b"), _edge("b", "c"), _edge("c", "a")]
        adj, deg = build_adjacency(edges)
        csr = _compile_csr(adj, deg)
        a = _compile_edge_arrays(edges, csr.node_index)
        b = _compile_edge_arrays(edges, csr.node_index)
        assert np.array_equal(a.src_row, b.src_row)
        assert np.array_equal(a.conf, b.conf)
        assert np.array_equal(a.weight, b.weight)
        assert np.array_equal(a.is_exempt, b.is_exempt)


# ══════════════════════════════════════════════════════════════════════
# 等价性：整数化 vs 逐边 dict
# ══════════════════════════════════════════════════════════════════════


class TestEquivalence:
    def _setup(self, edges):
        adj, deg = build_adjacency(edges)
        csr = _compile_csr(adj, deg)
        ea = _compile_edge_arrays(edges, csr.node_index)
        return csr, ea

    def test_identical_sequence_on_synthetic(self):
        import random
        rng = random.Random(11)
        edges = []
        for _ in range(60):
            a, b = f"e{rng.randrange(20)}", f"e{rng.randrange(20)}"
            if a != b:
                edges.append(_edge(a, b, conf=round(rng.uniform(0.4, 1.0), 2),
                                   n_ev=rng.choice([1, 1, 2])))
        csr, ea = self._setup(edges)
        ranks = personalized_pagerank(edges, {"e1": 1.0, "e5": 0.6}, max_iter=10,
                                      vectorized=True, csr=csr)
        dist = {n: 0 if n in ("e1", "e5") else 1 for n in csr.nodes}
        old = _legacy_scores(edges, ranks, dist, 3)
        new = _new_scores(edges, ea, csr.node_index, ranks, dist, 3)
        assert len(old) == len(new)
        for (so, eo), (sn, en) in zip(old, new):
            assert sn == pytest.approx(so, rel=0, abs=1e-12)
            assert en is eo, "选中的边顺序不一致"

    def test_tie_order_matches_list_sort(self):
        """等分边必须保持边表原序——旧实现用稳定排序，新实现用 lexsort 复现它。

        注意本用例验证的是**数学等价性**（`_new_scores` 与 `_legacy_scores` 一致），
        它**抓不到** `plot_graph.retrieve` 内部把 lexsort 换成不稳定排序这类改动
        ——因为 `_new_scores` 是独立的参考实现，不走 retrieve 的代码路径。
        那条防线是 `TestWiring.test_retrieve_uses_stable_topk`（见下）。
        """
        n_tied = 40
        edges = [_edge("a", f"t{i}", conf=0.9) for i in range(n_tied)]
        for i in range(0, n_tied, 4):
            edges[i] = _edge("a", f"t{i}", conf=0.5)
        adj, deg = build_adjacency(edges)
        csr = _compile_csr(adj, deg)
        ea = _compile_edge_arrays(edges, csr.node_index)

        rng = np.random.default_rng(7)
        ranks = {"a": 1.0}
        for i in range(n_tied):
            ranks[f"t{i}"] = float(rng.choice([0.4, 0.6]))
        dist = {"a": 0}
        for i in range(n_tied):
            dist[f"t{i}"] = 1

        old = _legacy_scores(edges, ranks, dist, 1)
        new = _new_scores(edges, ea, csr.node_index, ranks, dist, 1)
        assert [id(e) for _, e in old] == [id(e) for _, e in new], (
            "等分边顺序不一致——list.sort 是稳定的，参考实现必须复现该行为"
        )
        scores = [s for s, _ in old]
        assert len(scores) != len(set(scores)), "构造失败：没有等分边，用例失去意义"

    def test_dist_filter_respected(self):
        """跳距过滤：端点不在 dist 内、或超 max_hops 的边必须被排除。"""
        edges = [_edge("a", "b"), _edge("b", "c"), _edge("c", "d")]
        csr, ea = self._setup(edges)
        ranks = {"a": 1.0}
        dist = {"a": 0, "b": 1}
        old = _legacy_scores(edges, ranks, dist, 1)
        new = _new_scores(edges, ea, csr.node_index, ranks, dist, 1)
        assert [id(e) for _, e in old] == [id(e) for _, e in new]
        assert len(new) == 1, "只有 a-b 应达标"

    def test_zero_score_excluded(self):
        edges = [_edge("a", "b", conf=0.0), _edge("b", "c", conf=0.9)]
        csr, ea = self._setup(edges)
        ranks = {"b": 1.0}
        dist = {"b": 0, "a": 1, "c": 1}
        old = _legacy_scores(edges, ranks, dist, 1)
        new = _new_scores(edges, ea, csr.node_index, ranks, dist, 1)
        assert [id(e) for _, e in old] == [id(e) for _, e in new]

    def test_rank_not_in_nodes_excluded(self):
        """种子/分数里的节点不在图里时，不能凭空产生边分数。"""
        edges = [_edge("a", "b")]
        csr, ea = self._setup(edges)
        ranks = {"a": 1.0, "ghost": 5.0}
        dist = {"a": 0, "b": 1, "ghost": 0}
        old = _legacy_scores(edges, ranks, dist, 1)
        new = _new_scores(edges, ea, csr.node_index, ranks, dist, 1)
        assert [id(e) for _, e in old] == [id(e) for _, e in new]


class TestC4Counting:
    def test_counts_only_weak_exempt_within_dist(self):
        """c4_candidates = 弱证 ∧ 豁免 ∧ 通过跳距过滤 的边数。"""
        edges = [
            _edge("a", "b", n_ev=1, source="manual"),           # 弱+豁免，在 dist 内
            _edge("b", "c", n_ev=1, source="manual"),           # 弱+豁免，c 不在 dist
            _edge("a", "d", n_ev=1, source="plot_transcript"),   # 弱，不豁免
            _edge("a", "e", n_ev=3, source="manual"),           # 强证，不算
        ]
        adj, deg = build_adjacency(edges)
        csr = _compile_csr(adj, deg)
        ea = _compile_edge_arrays(edges, csr.node_index,
                                  exempt_sources=frozenset({"manual"}))
        ranks = {"a": 1.0, "b": 0.5}
        dist = {"a": 0, "b": 1, "d": 1, "e": 1}   # 不含 c
        n = len(csr)
        r_arr = np.zeros(n)
        d_arr = np.full(n, -1, np.int32)
        for k, v in ranks.items():
            r_arr[csr.node_index[k]] = v
        for k, v in dist.items():
            d_arr[csr.node_index[k]] = v
        ds, dd = d_arr[ea.src_row], d_arr[ea.dst_row]
        ok = ea.node_ok & (ds >= 0) & (dd >= 0) & (np.maximum(ds, dd) <= 1)
        scores = (r_arr[ea.src_row] + r_arr[ea.dst_row]) * ea.conf * ea.weight
        cand = np.nonzero(ok & (scores > 0))[0]
        assert int(np.count_nonzero(ea.is_exempt[cand])) == 1


# ══════════════════════════════════════════════════════════════════════
# 真实图等价性
# ══════════════════════════════════════════════════════════════════════


@pytest.fixture(scope="module")
def real_retriever():
    from roleplay.config import get_settings
    from roleplay.core.knowledge.factory import build_plot_registry
    reg = build_plot_registry(get_settings())
    r = reg.get("wu_ming_zhe")
    if r is None:
        pytest.skip("剧情图谱未加载")
    r._graph_view()
    return r


class TestRealGraphEquivalence:
    QUERIES = ("露西女士是谁", "维尔汀和圣洛夫基金会是什么关系", "重塑之手的目的是什么",
               "暴雨是什么", "海盗船上的歌手是谁", "露西", "那个戴帽子的女人后来怎么样了")

    @pytest.mark.parametrize("query", QUERIES)
    def test_edge_items_identical(self, real_retriever, query):
        """真实边表 + 真实查询：旧逐边实现与新整数化实现选出**同一批边、同一顺序**。"""
        r = real_retriever
        seeds = r.seed_gate(r.link_detailed(query))
        if not seeds:
            pytest.skip("该查询无种子")
        ranks = r._ppr(seeds)
        dist = r._hop_distance(set(seeds), r.max_hops)
        edges_view = r._graph_view()[0]
        ea = r._edge_arrays
        csr = r._ppr_csr

        old = _legacy_scores(edges_view, ranks, dist, r.max_hops)[: r.max_edges]
        new = _new_scores(edges_view, ea, csr.node_index, ranks, dist,
                          r.max_hops)[: r.max_edges]

        assert len(old) == len(new), f"候选数不同：{len(old)} vs {len(new)}"
        for i, ((so, eo), (sn, en)) in enumerate(zip(old, new)):
            assert en is eo, f"第 {i} 位选中的边不同"
            assert sn == pytest.approx(so, rel=0, abs=1e-12), f"第 {i} 位分数不同"

    def test_c4_candidates_matches_legacy(self, real_retriever):
        """C4 计数必须与旧逐边判断完全一致（这是 P0-1 的可观测契约）。"""
        r = real_retriever
        for query in ["露西女士是谁", "暴雨是什么", "基金会总部在哪"]:
            seeds = r.seed_gate(r.link_detailed(query))
            if not seeds:
                continue
            ranks = r._ppr(seeds)
            dist = r._hop_distance(set(seeds), r.max_hops)
            edges_view = r._graph_view()[0]
            ea = r._edge_arrays
            csr = r._ppr_csr
            n = len(csr)
            r_arr = np.zeros(n)
            d_arr = np.full(n, -1, np.int32)
            for k, v in ranks.items():
                i2 = csr.node_index.get(k)
                if i2 is not None:
                    r_arr[i2] = v
            for k, v in dist.items():
                i2 = csr.node_index.get(k)
                if i2 is not None:
                    d_arr[i2] = v
            ds, dd = d_arr[ea.src_row], d_arr[ea.dst_row]
            ok = ea.node_ok & (ds >= 0) & (dd >= 0) & (np.maximum(ds, dd) <= r.max_hops)
            scores = (r_arr[ea.src_row] + r_arr[ea.dst_row]) * ea.conf * ea.weight
            cand = np.nonzero(ok & (scores > 0))[0]
            got = int(np.count_nonzero(ea.is_exempt[cand]))

            # 旧口径：逐边 weak and _is_exempt_edge
            want = 0
            for i2 in cand:
                e = edges_view[i2]
                if (len(e.get("evidence") or []) < WEAK_EVIDENCE_MIN
                        and r._is_exempt_edge(e)):
                    want += 1
            assert got == want, f"[{query}] c4_candidates 不一致：{got} vs {want}"


# ══════════════════════════════════════════════════════════════════════
# 接线：确保优化没被静默撤销
# ══════════════════════════════════════════════════════════════════════


class TestWiring:
    """``_graph_view`` 必须真的编译并缓存 EdgeArrays。

    这一类断言的存在理由：EdgeArrays 只是「另一种表示」，若 retrieve 被改回
    逐边 dict 查表，**所有等价性测试仍会全绿**（两条路径都对），而性能静默退化。
    """

    def _retriever(self, tmp_path, exempt=frozenset()):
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
        return PlotGraphRetriever(corpus, store, min_confidence=0.5,
                                  include_weak=True, exempt_sources=exempt)

    def test_edge_arrays_built_on_graph_view(self, tmp_path):
        r = self._retriever(tmp_path)
        assert r._edge_arrays is None, "构造时不应编译"
        r._graph_view()
        assert r._edge_arrays is not None, "_graph_view 没编译 EdgeArrays"
        assert len(r._edge_arrays) == len(r._graph_view()[0])

    def test_edge_arrays_cached(self, tmp_path):
        r = self._retriever(tmp_path)
        r._graph_view()
        first = r._edge_arrays
        r._graph_view()
        assert r._edge_arrays is first, "同一图版本下 EdgeArrays 被重复编译"

    def test_edge_arrays_invalidated_on_store_change(self, tmp_path):
        r = self._retriever(tmp_path)
        r._graph_view()
        old = r._edge_arrays
        assert len(old) == 2
        g = r.store
        g.upsert_entities([{"name": "丁"}])
        d = g.link_exact("丁")
        g.upsert_edge(src=g.link_exact("甲"), dst=d, relation="关联",
                      confidence=0.9, evidence=[{"ns": "plot", "doc_id": "d", "hash": "h3"}])
        r._graph_view()
        assert r._edge_arrays is not old, "store 变更后 EdgeArrays 未重建"
        assert len(r._edge_arrays) == 3

    def test_edge_arrays_rebuilt_on_exempt_change(self, tmp_path):
        """豁免配置变化必须重建（is_exempt 编进了数组），否则 C4 计数读到旧值。"""
        r = self._retriever(tmp_path, exempt=frozenset())
        r._graph_view()
        old = r._edge_arrays
        assert not old.is_exempt.any()
        r.exempt_sources = frozenset({"manual"})
        r._graph_view()
        assert r._edge_arrays is not old, "改 exempt_sources 后 EdgeArrays 未重建"

    def test_edge_arrays_same_node_index_as_csr(self, tmp_path):
        """EdgeArrays 的行号空间必须与 CSR 的 node_index 相同，否则索引全错。"""
        r = self._retriever(tmp_path)
        r._graph_view()
        assert r._edge_arrays is not None and r._ppr_csr is not None
        assert r._edge_arrays.src_row.max() < len(r._ppr_csr)
        assert r._edge_arrays.dst_row.max() < len(r._ppr_csr)

    def test_retrieve_uses_stable_topk(self, tmp_path):
        """`retrieve` 内部必须用**稳定**排序取 top-max_edges。

        为什么这条必要：`TestEquivalence` 里的参考实现（`_new_scores`）是**独立
        代码**，把 `plot_graph.py` 里的 `np.lexsort` 换成不稳定的
        `np.argsort(kind="quicksort")` 时，等价性测试**不会红**（参考实现没变）。
        但真实检索结果会变——PPR 分数大量平铺，等分边顺序改变会改变选中的证据块。

        实现手段：用 **AST** 提取 retrieve 里真实调用的 numpy 函数名，
        而不是在源码文本里 grep——注释里出现过 "argsort" 字样，
        文本匹配会误报（这个坑我踩过）。
        """
        import ast
        import inspect
        import textwrap

        from roleplay.core.knowledge import plot_graph as pg
        tree = ast.parse(textwrap.dedent(
            inspect.getsource(pg.PlotGraphRetriever.retrieve)))

        calls = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                f = node.func
                if isinstance(f, ast.Attribute):
                    calls.add(f.attr)

        assert "lexsort" in calls, (
            "retrieve 里的 top-k 选择不再是稳定排序——等分边顺序会变，"
            "检索结果将不可复现（PPR 分数大量平铺，平局极常见）"
        )
        assert "argsort" not in calls, (
            "retrieve 里出现了 argsort：等分边顺序不再由边表原序决定"
        )
        assert "argpartition" not in calls, (
            "retrieve 里出现了 argpartition：平局时会选到不同的边（见推导文档 §7.1）"
        )

    def test_retrieve_uses_edge_arrays_not_per_edge_dict(self, tmp_path):
        """`retrieve` 必须走 EdgeArrays 向量化，而不是退回逐边 dict 查表。

        旧写法特征：`for e in edges_view:` 里做 `str(e.get("src"))` + `dist[...]`
        + `ranks.get(...)`。若某次重构改回去，性能静默退回（边循环 +25 ms），
        但所有**等价性**测试仍全绿（两条路径都对）。

        同样用 AST 而非文本 grep：`_edge_arrays` 在注释里也出现，文本匹配会误报。
        """
        import ast
        import inspect
        import textwrap

        from roleplay.core.knowledge import plot_graph as pg
        tree = ast.parse(textwrap.dedent(
            inspect.getsource(pg.PlotGraphRetriever.retrieve)))

        attrs = {n.attr for n in ast.walk(tree)
                 if isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name)
                 and n.value.id == "self"}
        assert "_edge_arrays" in attrs, (
            "retrieve 没读 self._edge_arrays —— 向量化可能被撤销"
        )

        # 反向断言：不应存在「在 edges_view 上逐边调用 _is_exempt_edge」的循环。
        # 旧实现的特征是 `for e in edges_view` 内部有 `self._is_exempt_edge(e)`。
        for node in ast.walk(tree):
            if not isinstance(node, ast.For):
                continue
            it = node.iter
            if not (isinstance(it, ast.Name) and it.id == "edges_view"):
                continue
            inner_calls = {n.func.attr for n in ast.walk(node)
                           if isinstance(n, ast.Call)
                           and isinstance(n.func, ast.Attribute)}
            assert "_is_exempt_edge" not in inner_calls, (
                "retrieve 里又出现了「逐边扫 edges_view 并调 _is_exempt_edge」的循环"
                "——C4 计数已改为向量化（ea.is_exempt[cand_idx]），退回会慢 9 ms"
            )
