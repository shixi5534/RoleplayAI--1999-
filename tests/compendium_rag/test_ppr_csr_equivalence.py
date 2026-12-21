"""PPR numpy 内核算术等价性——性质测试（property-based）。

**为什么需要这个文件**

2026-12-08 把 ``compendium_rag.retriever`` 的 PPR 从「纯 Python dict 幂迭代」
换成「CSR + ``np.bincount`` 内核」。实测单次查询 930–1050 ms → 9.7–11.6 ms
（**约 97×**），占总检索耗时的 95% → 12%。

提速幅度大到必须回答一个问题：**它还是同一个算法吗？**

朴素的做法是「拿 10 条真实查询跑一遍，top-20 一致就收工」。这是**样本测试**：
它能证明这 10 条查询没坏，不能证明换个图/换组种子不会坏。而 PPR 的失败模式
恰恰是"大部分查询看起来对，个别拓扑上悄悄变了序"。

因此本文件用**性质测试**（hypothesis）表达契约——对**随机生成的图**断言：

============================  ==================================================
性质                            断言
============================  ==================================================
P1 排序契约                    top-N 节点**完全同序**（这是下游唯一消费的东西）
P2 数值契约                    ``max|Δ| < 1e-9``（实测 1e-14；留 5 个数量级余量）
P3 归一化契约                  ``max == 1.0``（种子分被归一到 1，下游依赖它）
P4 悬挂质量去向               孤立种子的质量**不泄漏**到不相连分量（G4 回归）
P5 确定性                      同输入两次调用逐位相同（可缓存、可复现）
P6 图外种子                    "种子里有、图里没有"的实体不会被静默吞掉
P7 单调性                      更长的冷启动迭代不改变已收敛的排序
============================  ==================================================

P1–P7 里 **P1/P3/P4/P6 是"会静默改输出"的那几条**，也是本文件存在的理由。
P4 特别重要：G4（2026-10-21）修的就是"悬挂质量均摊全图"，那次修复前一个孤立
种子查询会伪造出 91 个无关块。向量化很容易把这个语义丢掉（它藏在
``for n in nodes: nxt[n] += share*tp`` 这个不起眼的循环里），所以用性质钉住。
"""
from __future__ import annotations

import math

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from compendium_rag.retriever import (
    _PPRAdjacencyCSR,
    _ppr_on_csr,
    personalized_pagerank,
)

# ── 随机图生成 ──
#
# 刻意生成**病态图**，而不是只测漂亮的连通图。dict 版与向量版的分歧几乎只
# 出现在边界情形：悬挂节点、孤立节点、自环、重复边、零权边。随机均匀图
# （每个节点度数相同、全部连通）恰恰测不出这些。


@st.composite
def random_graphs(draw):
    """生成 (adj, node_names)。

    覆盖面按"最可能出分歧"排序：
      - 节点数 1–12（小到能穷举，大到能出多跳）；
      - 允许**孤立节点**（度 0，走 dangling 分支）；
      - 允许**自环**（src == dst，行权重和含自身）；
      - 允许**重复边**（同一对节点多条，权重累加）；
      - 允许**零权边**（w=0，dict 版仍会 += 0，不改值但改时间）；
      - 权重取 0.0–5.0（含 0，覆盖 `sum(...) or 1.0` 的兜底分支）。
    """
    n = draw(st.integers(min_value=1, max_value=12))
    names = [f"n{i}" for i in range(n)]
    adj: dict[str, list[tuple[str, float]]] = {name: [] for name in names}
    n_edges = draw(st.integers(min_value=0, max_value=n * 3))
    for _ in range(n_edges):
        u = draw(st.sampled_from(names))
        v = draw(st.sampled_from(names))
        w = draw(st.floats(min_value=0.0, max_value=5.0,
                           allow_nan=False, allow_infinity=False))
        adj[u].append((v, w))
    return adj, names


@st.composite
def random_seeds(draw, names):
    """生成种子字典：非空、权重正、可选择图外名字。"""
    k = draw(st.integers(min_value=1, max_value=min(3, len(names))))
    picked = draw(st.lists(st.sampled_from(names), min_size=k, max_size=k,
                           unique=True))
    seeds = {
        name: draw(st.floats(min_value=1e-3, max_value=10.0,
                             allow_nan=False, allow_infinity=False))
        for name in picked
    }
    if draw(st.booleans()):  # 一半概率掺一个图外种子（P6）
        seeds["ghost"] = draw(st.floats(min_value=1e-3, max_value=10.0,
                                        allow_nan=False, allow_infinity=False))
    return seeds


def _topn(scores: dict[str, float], n: int) -> list[str]:
    """取 top-N 节点名。次级键用名字，使并列时结果与插入序无关。"""
    return [k for k, _ in sorted(scores.items(), key=lambda kv: (-kv[1], kv[0]))[:n]]


# ── P1 / P2 / P3：排序、数值、归一化 ──

@settings(max_examples=300, deadline=None,
          suppress_health_check=[HealthCheck.too_slow, HealthCheck.function_scoped_fixture])
@given(data=random_graphs())
def test_p1_topn_order_identical(data):
    """P1：top-N **完全同序**。这是下游唯一消费的东西（graph_channel 取前 max_edges）。"""
    adj, names = data
    csr = _PPRAdjacencyCSR(adj)
    # 从图里挑一个真实节点做种子，保证走主路径
    seeds = {names[0]: 1.0}
    ref = personalized_pagerank(adj, seeds)
    got = _ppr_on_csr(csr, seeds)
    assert _topn(got, 10) == _topn(ref, 10)


@settings(max_examples=300, deadline=None,
          suppress_health_check=[HealthCheck.too_slow])
@given(data=random_graphs())
def test_p2_numeric_agreement(data):
    """P2：``max|Δ| < 1e-9``。

    实测差 1e-14 量级（``np.bincount`` 与逐次 ``+=`` 的累加顺序不同，是浮点
    结合律的正常后果）。这里留 5 个数量级余量：既能挡住真正的算法改动，
    又不会因平台/CPU 的 FMA 差异变成 flaky。
    """
    adj, names = data
    csr = _PPRAdjacencyCSR(adj)
    seeds = {names[0]: 1.0}
    ref = personalized_pagerank(adj, seeds)
    got = _ppr_on_csr(csr, seeds)
    assert set(got) == set(ref), "节点集合都不同，说明图外种子的处理语义变了"
    worst = max(abs(got[k] - ref[k]) for k in ref)
    assert worst < 1e-9, f"max|Δ|={worst:.3e} 超过契约"


@settings(max_examples=300, deadline=None,
          suppress_health_check=[HealthCheck.too_slow])
@given(data=random_graphs())
def test_p3_max_normalized_to_one(data):
    """P3：``max(score) == 1.0``（种子分被归一到 1）。

    下游 ``graph_channel`` 用 ``ppr[src] + ppr[dst]`` 直接当边分，与绝对量级
    无关；但 ``seed_score = 1.0`` 是既有契约（多处文档与测试引用它）。
    """
    adj, names = data
    csr = _PPRAdjacencyCSR(adj)
    got = _ppr_on_csr(csr, {names[0]: 1.0})
    assert math.isclose(max(got.values()), 1.0, rel_tol=1e-12)


# ── P4：悬挂质量不泄漏（G4 回归，最重要的一条）──

def test_p4_isolated_seed_does_not_leak():
    """P4：孤立种子的质量**不得**泄漏到不相连分量。

    这是 G4（2026-10-21）修复的那个 bug 的直接回归。修之前，孤立种子会把
    ``damping * dangling`` 均摊给**全图**，本仓库 7033 实体里 1133 个孤立节点
    于是让任意一次孤立种子查询都命中 5901 个节点、27110 条边全部 ``sc > 0``，
    top-30 边裁剪退化成"按置信度随机抽边"，``graph_channel`` 产出 91 个与该
    查询无关的块。修之后同一查询 ``nonzero == 1``、``edges == 0``。

    向量化最容易在这里出问题：``dangling`` 的处理藏在
    ``new_r = new_r + (damping * dangling) * tp`` 一行里，``tp`` 用错（比如
    误用单位向量而非 teleport 向量）就会重新引入均摊。
    """
    adj = {"A": [], "X": [("Y", 1.0)], "Y": [("X", 1.0)]}
    csr = _PPRAdjacencyCSR(adj)
    got = _ppr_on_csr(csr, {"A": 1.0})
    assert math.isclose(got["A"], 1.0, rel_tol=1e-12)
    assert got.get("X", 0.0) == 0.0, "孤立种子的质量泄漏到了不相连分量（G4 重现）"
    assert got.get("Y", 0.0) == 0.0, "孤立种子的质量泄漏到了不相连分量（G4 重现）"


@settings(max_examples=200, deadline=None,
          suppress_health_check=[HealthCheck.too_slow])
@given(data=random_graphs())
def test_p4b_unreachable_components_stay_zero(data):
    """P4 的一般化：**入边不可达**的节点必须恒为 0，不因图形状而例外。"""
    adj, names = data
    csr = _PPRAdjacencyCSR(adj)
    seeds = {names[0]: 1.0}
    got = _ppr_on_csr(csr, seeds)
    # 从 seeds 出发沿 adj 做 BFS，得到可达集
    reachable = {names[0]}
    frontier = [names[0]]
    while frontier:
        nxt = []
        for u in frontier:
            for v, _w in adj.get(u, ()):
                if v not in reachable:
                    reachable.add(v)
                    nxt.append(v)
        frontier = nxt
    for name, score in got.items():
        if name not in reachable:
            assert score == 0.0, f"{name} 入边不可达却拿到了 {score:.3e}"


# ── P5：确定性 ──

@settings(max_examples=200, deadline=None,
          suppress_health_check=[HealthCheck.too_slow])
@given(data=random_graphs())
def test_p5_deterministic(data):
    """P5：同输入两次调用**逐位**相同。

    CSR 的节点序用 ``sorted`` 而非 dict 插入序，正是为了让这条性质成立：
    dict 序依赖 JSON 解析顺序，跨平台/跨 Python 版本不保证。
    """
    adj, names = data
    csr = _PPRAdjacencyCSR(adj)
    seeds = {names[0]: 1.0}
    a = _ppr_on_csr(csr, seeds)
    b = _ppr_on_csr(csr, seeds)
    assert a == b


# ── P6：图外种子 ──

def test_p6_outside_seed_not_swallowed():
    """P6：种子里有、图里没有的实体**不得被静默吞掉**。

    失败模式很难查：``link()`` 按名字搜到了实体（用户看到"已识别"），但这个
    实体不在图里 → 若向量化把它丢了，它会贡献零 PPR、零边、零证据，表现为
    "识别对了却什么都没召回"，比直接报错更难归因。

    dict 版的行为是把它补进 ``score`` 并让它走 dangling 分支（每轮按 teleport
    回流），最终收敛到大于 ``(1-d)*t`` 的不动点，并参与 ``max`` 归一化。
    """
    adj = {"A": [("B", 1.0)], "B": [("A", 1.0)]}
    csr = _PPRAdjacencyCSR(adj)
    ref = personalized_pagerank(adj, {"ghost": 1.0})
    got = _ppr_on_csr(csr, {"ghost": 1.0})
    assert "ghost" in got, "图外种子被吞掉了"
    assert "ghost" in ref
    assert math.isclose(got["ghost"], ref["ghost"], rel_tol=1e-9)
    # 归一化基数含图外种子 → 图内节点不应被整体放大
    assert math.isclose(got["A"], ref["A"], rel_tol=1e-9, abs_tol=1e-12)


@settings(max_examples=200, deadline=None,
          suppress_health_check=[HealthCheck.too_slow])
@given(data=random_graphs())
def test_p6b_outside_seed_matches_reference(data):
    """P6 的随机版：掺入图外种子后，全量数值仍须与 dict 版一致。"""
    adj, names = data
    csr = _PPRAdjacencyCSR(adj)
    seeds = {names[0]: 1.0, "ghost": 0.5}
    ref = personalized_pagerank(adj, seeds)
    got = _ppr_on_csr(csr, seeds)
    assert set(got) == set(ref)
    worst = max(abs(got[k] - ref[k]) for k in ref)
    assert worst < 1e-9, f"max|Δ|={worst:.3e}"


# ── P7：迭代轮数单调性 ──

def test_p7_more_iterations_do_not_reorder_converged_top():
    """P7：**真正收敛之后**继续迭代，top-N 不重排、数值不再移动。

    PPR 是 ``r ← (1-d)t + d·P·r`` 的收缩映射（``d < 1``），存在唯一不动点。
    这条性质保证"把 max_iter 调大只花时间、不改输出"——若它不成立，说明实现里
    的 dangling 处理或归一化在引入非收缩项。

    ⚠️ **这条测试顺带揭示了一个生产事实**（不是本次改动引入的）：收敛判据是
    ``sum|Δ| < 1e-6``（L1），在 5 个节点的图上要跑到 **约 60–80 轮**才满足；
    实测该图 ``max_iter=80`` 起逐位冻结。而生产配置是 ``max_iter=50``，
    真实图上实测迭代 46–50 轮即触顶——**即生产 PPR 是"未完全收敛的截断解"**，
    与 ``docs/refactor-2026/数学优化空间推导_2026-12-05.md`` §5 的结论一直。
    这是既有的、被 300 题实测标定接受的行为；本次向量化**逐位保住了它**
    （CSR 内核对同一 max_iter 给出同一截断结果），这里用 P2 的差分测试锁住。
    """
    adj = {
        "A": [("B", 1.0), ("C", 0.5)],
        "B": [("C", 1.0)],
        "C": [("D", 0.7)],
        "D": [("A", 0.3)],
        "E": [],
    }
    csr = _PPRAdjacencyCSR(adj)
    seeds = {"A": 1.0}
    converged = _ppr_on_csr(csr, seeds, max_iter=80)
    longer = _ppr_on_csr(csr, seeds, max_iter=400)
    assert _topn(converged, 5) == _topn(longer, 5)
    worst = max(abs(converged[k] - longer[k]) for k in converged)
    assert worst == 0.0, f"已收敛后仍在移动：max|Δ|={worst:.3e}"


def test_p7b_truncation_is_preserved_not_silently_fixed():
    """P7b：**截断行为必须被保真**，不能"顺手修好"。

    向量化最大的隐性风险不是算错，而是"意外变准"：如果新内核在自己内部多跑
    几轮、或用了不同的启动条件，输出就会与 dict 版不同——而 300 题评测集是
    在**截断解**上标定的。本题断言：``max_iter=40`` 时两版给出同一个截断结果
    （差值仍 < 1e-9），即"该截断就截断"，没有偷偷跑到收敛。
    """
    adj = {
        "A": [("B", 1.0), ("C", 0.5)],
        "B": [("C", 1.0)],
        "C": [("D", 0.7)],
        "D": [("A", 0.3)],
        "E": [],
    }
    csr = _PPRAdjacencyCSR(adj)
    seeds = {"A": 1.0}
    ref = personalized_pagerank(adj, seeds, max_iter=40)
    got = _ppr_on_csr(csr, seeds, max_iter=40)
    worst = max(abs(got[k] - ref[k]) for k in ref)
    assert worst < 1e-9, f"截断轮数下的结果不一致：max|Δ|={worst:.3e}"
    # 并且它**确实**与完全收敛解不同（证明这是"保真截断"，不是"其实早收敛了"）
    full = _ppr_on_csr(csr, seeds, max_iter=400)
    assert max(abs(got[k] - full[k]) for k in full) > 1e-6


# ── 边界：空种子 / 空图 ──

def test_p4c_asymmetric_adjacency_matches_dict_version():
    """P4c：**非对称邻接表**必须与 dict 版给出同一结果（性质测试找到的反例）。

    性质测试发现 ``_PPRAdjacencyCSR({"A": [("B", 1.0)]})`` 直接抛 ``KeyError``
    ——因为 ``B`` 是被指向的节点却不是键。``build_adjacency`` 不会产出这种表
    （它给 src 和 dst 都建条目），但本类可以被单独调用，而且 dict 版**不会抛**：
    它用 ``set(adj.keys())`` 当节点集，于是 ``B`` 每轮收到一份贡献、就地定住、
    并参与 ``max`` 归一化，但不参与下一轮传播、也不计入 dangling。

    这条行为的实际后果值得记下（实测值）：单边图上 ``B`` 的分数会**等于 1.0**，
    与种子 ``A`` 并列，归一化基数因此被抬高、``A`` 自身不再是 1.0。
    数值上可疑，但它是**既有语义**——向量化必须保真，不能顺手改成"更合理"的样子，
    否则会悄悄改变下游 ``graph_channel`` 的边分排序。
    """
    adj = {"A": [("B", 1.0), ("C", 1.0)], "B": [("C", 1.0)]}  # C 不是键
    csr = _PPRAdjacencyCSR(adj)
    seeds = {"A": 1.0}
    ref = personalized_pagerank(adj, seeds)
    got = _ppr_on_csr(csr, seeds)
    assert set(got) == set(ref), f"节点集合不同：{sorted(got)} vs {sorted(ref)}"
    worst = max(abs(got[k] - ref[k]) for k in ref)
    assert worst < 1e-9, f"max|Δ|={worst:.3e}"


def test_p4d_subnormal_edge_weight_does_not_produce_nan():
    """P4d：次正规边权不得产生 NaN（性质测试找到的反例）。

    hypothesis 生成出 ``w = 2.2e-311``（次正规数）。第一版内核存
    ``inv_wsum = 1/wsum``，``1/2.2e-311`` 溢出成 ``inf``，``inf * 0`` → ``nan``，
    整条查询的分数全变 NaN——而 dict 版算 ``w/wsum``，单边行恒等于 ``1.0``，
    永远不溢出。

    修法是**把边权在编译期归一化**（``wnorm = w / wsum(src)``），把除法从
    「每轮每节点」降到「编译期每边」，同时消掉这个溢出面。
    """
    adj = {"n0": [("n0", 2.225073858507e-311)]}
    csr = _PPRAdjacencyCSR(adj)
    got = _ppr_on_csr(csr, {"n0": 1.0})
    assert not any(math.isnan(v) for v in got.values()), f"出现 NaN：{got}"
    assert math.isclose(got["n0"], 1.0, rel_tol=1e-12)


@pytest.mark.parametrize("tiny", [0.0, 1e-320, 1e-300, 5e-324])
def test_p4e_degenerate_weights(tiny):
    """P4e：退化边权（0 / 次正规 / 极小正规）下与 dict 版一致且无 NaN。"""
    adj = {"A": [("B", tiny)], "B": [("A", 1.0)]}
    csr = _PPRAdjacencyCSR(adj)
    seeds = {"A": 1.0}
    ref = personalized_pagerank(adj, seeds)
    got = _ppr_on_csr(csr, seeds)
    assert set(got) == set(ref)
    for k in ref:
        assert not math.isnan(got[k]), f"{k} 是 NaN"
        assert abs(got[k] - ref[k]) < 1e-9, f"{k}: {got[k]} vs {ref[k]}"


def test_empty_seeds_returns_empty():
    """空种子 → 空结果（不是全零字典）。调用方据此判断图谱路是否可用。"""
    csr = _PPRAdjacencyCSR({"A": [("A", 1.0)], "B": [("A", 1.0)]})
    assert _ppr_on_csr(csr, {}) == {}
    assert personalized_pagerank({"A": [("A", 1.0)], "B": [("A", 1.0)]}, {}) == {}


def test_single_node_self_loop():
    """单节点自环：行权重和含自环，种子分仍归一到 1。"""
    csr = _PPRAdjacencyCSR({"A": [("A", 2.0)]})
    got = _ppr_on_csr(csr, {"A": 1.0})
    assert math.isclose(got["A"], 1.0, rel_tol=1e-12)


@pytest.mark.parametrize("damping", [0.0, 0.5, 0.85, 0.99])
def test_damping_parameter_agrees(damping):
    """阻尼参数与 dict 版同口径（0.0 是退化情形：只留 teleport）。"""
    adj = {"A": [("B", 1.0)], "B": [("C", 1.0)], "C": []}
    csr = _PPRAdjacencyCSR(adj)
    seeds = {"A": 1.0}
    ref = personalized_pagerank(adj, seeds, damping=damping)
    got = _ppr_on_csr(csr, seeds, damping=damping)
    worst = max(abs(got[k] - ref[k]) for k in ref)
    assert worst < 1e-9
