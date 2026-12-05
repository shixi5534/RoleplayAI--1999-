"""P1 后续：PPR 收敛轨迹实测，为数学推导提供真实数据。

回答三个问题：
1. 当前 max_iter=20 是否真的被截断（还是早就收敛了）？
2. L1 delta 的衰减率是多少，与理论 (damping)^k 界差多远？
3. 若把 tol 放宽到某个值，能省几轮？质量影响多大？
"""
from __future__ import annotations

import json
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


def trace_iterations(csr, seeds, damping, max_iter, tol=0.0):
    """跑满 max_iter，记录每轮的 L1 delta 与 abs delta。"""
    n = len(csr)
    total = sum(seeds.values()) or 1.0
    seed_vec = np.zeros(n, dtype=np.float64)
    for name, w in seeds.items():
        i = csr.node_index.get(name)
        if i is not None:
            seed_vec[i] = float(w) / total

    r = seed_vec.copy()
    teleport = (1.0 - damping) * seed_vec
    row_ptr, col_idx, weights, inv_deg = (
        csr.row_ptr, csr.col_idx, csr.weights, csr.inv_deg,
    )
    edge_src = np.repeat(np.arange(n), np.diff(row_ptr))

    hist = []
    for k in range(max_iter):
        contrib = np.where(r > 0.0, damping * r * inv_deg, 0.0)
        out = np.bincount(col_idx, weights=contrib[edge_src] * weights, minlength=n)
        new_r = teleport + out
        l1 = float(np.abs(new_r - r).sum())
        linf = float(np.abs(new_r - r).max())
        hist.append((k + 1, l1, linf))
        r = new_r
        if tol > 0 and l1 < tol:
            break
    return r, hist


def main():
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
    nodes = list(adj)
    damping = float(s.plot_ppr_damping)
    max_iter = int(s.plot_ppr_max_iter)
    print(f"图: {len(csr)} 节点 / {len(csr.col_idx)} 边   damping={damping}  max_iter={max_iter}")
    print(f"谱半径上界: damping^k = {damping}^{max_iter} = {damping**max_iter:.3e}")
    print(f"当前 tol=1e-6\n")

    for label, seeds in [
        ("1种子", {nodes[0]: 1.0}),
        ("3种子", {nodes[0]: 1.0, nodes[3000]: 0.7, nodes[5000]: 0.5}),
        ("8种子", {nodes[i]: 1.0 for i in range(8)}),
    ]:
        t0 = time.perf_counter()
        r, hist = trace_iterations(csr, dict(seeds), damping, max_iter)
        elapsed = (time.perf_counter() - t0) * 1000
        final_l1 = hist[-1][1]
        print(f"[{label}] {elapsed:.2f} ms / {len(hist)} 轮, 末轮 L1={final_l1:.3e}"
              f"  {'★未收敛(被max_iter截断)' if final_l1 >= 1e-6 else '已收敛'}")
        # 打印衰减轨迹（前几轮 + 后几轮）
        print("   轮次: L1delta        L1/damping^k (应≈常数则纯线性衰减)")
        for k, l1, linf in hist:
            ratio = l1 / (damping ** k) if damping ** k > 0 else float("nan")
            if k <= 8 or k >= len(hist) - 3 or k % 5 == 0:
                print(f"   {k:>3}: {l1:.6e}   {ratio:.6e}")
        # 实测衰减率（几何均值）
        if len(hist) >= 6:
            rates = [hist[i+1][1] / hist[i][1] for i in range(2, min(len(hist)-1, 12))
                     if hist[i][1] > 0]
            if rates:
                import statistics
                print(f"   实测后段平均收敛因子 ≈ {statistics.median(rates):.4f}"
                      f"  (理论下界 damping={damping})")

        # 提前停止的收益：若 tol 放宽到 1e-4 / 1e-3
        for relaxed in (1e-4, 1e-3, 1e-2):
            r2, h2 = trace_iterations(csr, dict(seeds), damping, max_iter, tol=relaxed)
            # 与满 20 轮结果的排序一致性
            a = sorted(zip(nodes, r.tolist()), key=lambda kv: (-kv[1], kv[0]))[:20]
            b = sorted(zip(nodes, r2.tolist()), key=lambda kv: (-kv[1], kv[0]))[:20]
            same = [x[0] for x in a] == [x[0] for x in b]
            maxd = max(abs(x - y) for x, y in zip(r.tolist(), r2.tolist()))
            print(f"   tol={relaxed:.0e}: {len(h2)} 轮 (省 {len(hist)-len(h2)}), "
                  f"top20一致={same}, max|差|={maxd:.2e}")
        print()


if __name__ == "__main__":
    main()
