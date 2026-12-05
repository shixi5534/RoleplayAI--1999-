"""从数学结构上找优化空间：稀疏性、无损代数变换、收敛界。

三个独立问题：
A. PPR 向量有多稀疏？（决定局部算法是否值得）
B. 有没有无损的代数等价变形能减少每轮运算量？
C. 收敛因子实测值 vs 理论界，能推出什么？
"""
from __future__ import annotations

import json
import statistics
import sys
import time
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from roleplay.core.knowledge.graph_ppr import (  # noqa: E402
    _compile_csr,
    build_adjacency,
    filter_edges,
)

GRAPH = ROOT / "data" / "knowledge" / "plot_graph_wu_ming_zhe.json"


def get_csr():
    g = json.loads(GRAPH.read_text(encoding="utf-8"))
    from roleplay.config import get_settings
    s = get_settings()
    edges = filter_edges(g["edges"],
                         min_confidence=float(s.plot_edge_min_confidence),
                         include_weak=bool(s.plot_include_weak),
                         exempt_sources=frozenset(
                             p.strip() for p in str(s.plot_weak_exempt_sources).split(",")
                             if p.strip()))
    adj, deg = build_adjacency(edges, min_confidence=0.0, include_weak=True)
    csr = _compile_csr(adj, deg)
    return csr, list(adj), float(s.plot_ppr_damping), int(s.plot_ppr_max_iter)


def run_ppr(csr, seeds, damping, max_iter):
    n = len(csr)
    total = sum(seeds.values()) or 1.0
    seed_vec = np.zeros(n, dtype=np.float64)
    for name, w in seeds.items():
        i = csr.node_index.get(name)
        if i is not None:
            seed_vec[i] = float(w) / total
    r = seed_vec.copy()
    teleport = (1.0 - damping) * seed_vec
    edge_src = np.repeat(np.arange(n), np.diff(csr.row_ptr))
    col_idx, weights, inv_deg = csr.col_idx, csr.weights, csr.inv_deg
    for _ in range(max_iter):
        contrib = np.where(r > 0.0, damping * r * inv_deg, 0.0)
        out = np.bincount(col_idx, weights=contrib[edge_src] * weights, minlength=n)
        r = teleport + out
    return r


def run_ppr_precomputed(csr, seeds, damping, max_iter):
    """无损代数变形：把 inv_deg 与 weights 预乘成单一边权 W = w / deg[src]。

    原式每轮: contrib = d * r * inv_deg;  out = bincount(col, contrib[src] * w)
    展开:     d * r[src] * inv_deg[src] * w
    令 W = w * inv_deg[src]（只依赖图，可预计算），则
              out = d * bincount(col, r[src] * W)

    省掉：contrib 数组分配、np.where 全扫、inv_deg 乘法、一次多余乘法。
    数学上完全等价（乘法结合律），逐位可能有 1 ulp 差异。
    """
    n = len(csr)
    total = sum(seeds.values()) or 1.0
    seed_vec = np.zeros(n, dtype=np.float64)
    for name, w in seeds.items():
        i = csr.node_index.get(name)
        if i is not None:
            seed_vec[i] = float(w) / total
    r = seed_vec.copy()
    teleport = (1.0 - damping) * seed_vec
    edge_src = np.repeat(np.arange(n), np.diff(csr.row_ptr))
    col_idx = csr.col_idx
    W = csr.weights * csr.inv_deg[edge_src]   # 预计算一次
    for _ in range(max_iter):
        out = np.bincount(col_idx, weights=r[edge_src] * W, minlength=n)
        r = teleport + damping * out
    return r


def main():
    csr, nodes, damping, max_iter = get_csr()
    n = len(csr)
    print(f"图: {n} 节点 / {len(csr.col_idx)} 边\n")

    seeds = {nodes[0]: 1.0, nodes[3000]: 0.7, nodes[5000]: 0.5}

    # ── A. 稀疏性 ──
    print("=" * 60)
    print("A. PPR 向量的稀疏结构（决定局部算法价值）")
    print("=" * 60)
    r = run_ppr(csr, dict(seeds), damping, max_iter)
    r_sorted = np.sort(r)[::-1]
    total_mass = r.sum()
    print(f"总质量 {total_mass:.6f}（应≈1）")
    for thr in (1e-2, 1e-3, 1e-4, 1e-5, 1e-6, 1e-8):
        cnt = int((r > thr).sum())
        mass = float(r[r > thr].sum())
        print(f"  分数 > {thr:.0e}: {cnt:>5} 个节点 ({100*cnt/n:5.2f}%)   "
              f"承载质量 {100*mass/total_mass:6.2f}%")
    # 需要多少节点才能覆盖 95% / 99% 质量
    cum = np.cumsum(r_sorted) / total_mass
    for target in (0.90, 0.95, 0.99, 0.999):
        k = int(np.searchsorted(cum, target) + 1)
        print(f"  覆盖 {100*target:.1f}% 质量需 top-{k} 节点 ({100*k/n:.2f}%)")

    # 越界质量（截断到 top-K 会漏掉多少）
    print()
    for K in (50, 100, 200, 500, 1000):
        kept = float(r_sorted[:K].sum()) / total_mass
        print(f"  若只保留 top-{K:>4}: 覆盖 {100*kept:6.3f}% 质量 "
              f"(漏 {100*(1-kept):.4f}%)")

    # ── B. 无损代数变形 ──
    print()
    print("=" * 60)
    print("B. 无损代数变形：预乘 W = w/deg[src]")
    print("=" * 60)
    a = run_ppr(csr, dict(seeds), damping, max_iter)
    b = run_ppr_precomputed(csr, dict(seeds), damping, max_iter)
    max_abs = float(np.abs(a - b).max())
    sa = sorted(range(n), key=lambda i: (-a[i], csr.nodes[i]))[:50]
    sb = sorted(range(n), key=lambda i: (-b[i], csr.nodes[i]))[:50]
    print(f"max|差| = {max_abs:.3e}   top-50 排序一致 = {sa == sb}")

    def bench(fn, label, reps=9):
        fn()  # 预热
        lat = []
        for _ in range(reps):
            t = time.perf_counter()
            fn()
            lat.append((time.perf_counter() - t) * 1000)
        lat.sort()
        print(f"  {label:<22} p50={statistics.median(lat):6.2f} ms  min={lat[0]:6.2f}")
        return statistics.median(lat)

    t_old = bench(lambda: run_ppr(csr, dict(seeds), damping, max_iter), "原式")
    t_new = bench(lambda: run_ppr_precomputed(csr, dict(seeds), damping, max_iter), "预乘 W")
    print(f"  → 提速 {t_old/t_new:.2f}x")

    # ── C. 收敛界 ──
    print()
    print("=" * 60)
    print("C. 收敛因子实测 vs 理论界")
    print("=" * 60)
    edge_src = np.repeat(np.arange(n), np.diff(csr.row_ptr))
    total = sum(seeds.values()) or 1.0
    seed_vec = np.zeros(n)
    for name, w in seeds.items():
        seed_vec[csr.node_index[name]] = w / total
    teleport = (1 - damping) * seed_vec
    W = csr.weights * csr.inv_deg[edge_src]
    r = seed_vec.copy()
    l1s = []
    for _ in range(60):
        out = np.bincount(csr.col_idx, weights=r[edge_src] * W, minlength=n)
        nr = teleport + damping * out
        l1s.append(float(np.abs(nr - r).sum()))
        r = nr
    tail = [l1s[i+1] / l1s[i] for i in range(25, 55)]
    print(f"理论收敛因子下界 |λ2| <= damping = {damping}")
    print(f"实测稳定段收敛因子 = {statistics.median(tail):.4f}")
    print(f"→ 实际比理论界快 {damping/statistics.median(tail):.2f} 倍")
    # 真正收敛到 1e-6 需要多少轮
    need = next((i+1 for i, v in enumerate(l1s) if v < 1e-6), None)
    print(f"真正收敛到 L1<1e-6 需 {need} 轮（当前 max_iter={max_iter}，"
          f"是{'欠' if need > max_iter else '过'}收敛）")
    for target in (1e-2, 1e-3, 1e-4):
        k = next((i+1 for i, v in enumerate(l1s) if v < target), None)
        print(f"  达到 L1<{target:.0e} 需 {k} 轮")


if __name__ == "__main__":
    main()
