"""真正的解法：用 CSR 节点索引做边数组的整数化，消除字典查表。

────────────────────────────────────────────────────────────────
为什么前面的向量化反而变慢
────────────────────────────────────────────────────────────────
上一轮实测：全向量化 0.67-1.00x（更慢）。原因是每个元素都走
    np.fromiter((ranks.get(x) for x in srcs))   # dict 查表 × 2N
    np.fromiter((dist.get(x)  for x in srcs))   # dict 查表 × 2N
即 4 × 23,345 ≈ 93k 次 dict 查表，和 Python 循环同数量级，还额外付了
数组物化 + argsort 的代价。**没减少查表，只增加了常数**。

────────────────────────────────────────────────────────────────
正确做法：把「节点名」提前映射成 CSR 行号（整数），之后全程整数索引
────────────────────────────────────────────────────────────────
_compile_csr 已经产出 node_index: {name -> row}。故可一次性把边表变成：

    E_src: int32[N]      # 每边的 src 行号
    E_dst: int32[N]      # 每边的 dst 行号
    E_conf: float64[N]
    E_weak: bool[N]
    E_hop:  int32[N]     # 每边独立，但 hop 依赖 seeds（每查询变）

每查询只需：
    r = np.zeros(n); r[seed_idx] = w          # 一次性散射
    dist_arr = np.full(n, -1); dist_arr[k]=v  # 一次性散射
    score = (r[E_src] + r[E_dst]) * E_conf * where(E_weak, .5, 1)
    ok = (dist_arr[E_src] >= 0) & (dist_arr[E_dst] >= 0)
    keep = ok & (np.maximum(dist_arr[E_src], dist_arr[E_dst]) <= max_hops) & (score > 0)

此时 **零次 dict 查表**，全是整数数组索引（O(1) 直接寻址）。

────────────────────────────────────────────────────────────────
本脚本
────────────────────────────────────────────────────────────────
1. 建整数化边数组（一次性，随 _graph_view 缓存）；
2. 每查询只做「散射 + 向量算术」；
3. 与 Python 循环逐条比对；4. 计时。
"""
from __future__ import annotations

import statistics
import sys
import time
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))


def main():
    from roleplay.config import get_settings
    from roleplay.core.knowledge.factory import build_plot_registry
    from roleplay.core.knowledge.graph_ppr import WEAK_EVIDENCE_MIN

    s = get_settings()
    r = build_plot_registry(s).get("wu_ming_zhe")
    if r is None:
        print("图谱未加载")
        return

    edges_view = r._graph_view()[0]
    csr = r._ppr_csr          # 已缓存的 CSR，其 node_index 就是全图节点表
    node_index = csr.node_index
    N = len(edges_view)
    n = len(csr)
    print(f"边 {N} 条, 图节点 {n} 个, max_edges={r.max_edges}")

    # ── 整数化边数组（一次性）──
    t0 = time.perf_counter()
    E_src = np.fromiter((node_index.get(str(e.get("src")), -1) for e in edges_view),
                        dtype=np.int32, count=N)
    E_dst = np.fromiter((node_index.get(str(e.get("dst")), -1) for e in edges_view),
                        dtype=np.int32, count=N)
    E_conf = np.fromiter((float(e.get("confidence", 0.0)) for e in edges_view),
                         dtype=np.float64, count=N)
    E_weak = np.fromiter((len(e.get("evidence") or []) < WEAK_EVIDENCE_MIN
                          for e in edges_view), dtype=bool, count=N)
    E_node_ok = (E_src >= 0) & (E_dst >= 0)
    t_build = (time.perf_counter() - t0) * 1000
    print(f"整数化边数组（一次，可随 _graph_view 缓存）{t_build:.1f} ms")
    print(f"  两端都在 CSR 里的边 {int(E_node_ok.sum())} / {N}")
    E_w = np.where(E_weak, 0.5, 1.0)

    queries = ["露西女士是谁", "维尔汀和圣洛夫基金会是什么关系", "重塑之手的目的是什么",
               "芝诺军备学院在哪里", "暴雨是什么", "露西和维尔汀有什么关系",
               "海盗船上的歌手是谁", "基金会总部在哪"]
    r.retrieve(queries[0], top_chunks=6, lexical_fallback=2)

    def python_loop(ranks, dist, max_hops):
        scored = []
        for e in edges_view:
            weak = len(e.get("evidence") or []) < WEAK_EVIDENCE_MIN
            sx, dy = str(e.get("src")), str(e.get("dst"))
            if sx not in dist or dy not in dist:
                continue
            if max(dist[sx], dist[dy]) > max_hops:
                continue
            sc = (ranks.get(sx, 0.0) + ranks.get(dy, 0.0)) * float(
                e.get("confidence", 0.0))
            if weak:
                sc *= 0.5
            if sc > 0:
                scored.append((sc, e))
        scored.sort(key=lambda kv: kv[0], reverse=True)
        return scored

    def int_vectorized(ranks, dist, max_hops):
        """零 dict 查表：全程整数索引。"""
        r_arr = np.zeros(n, dtype=np.float64)
        for k, v in ranks.items():
            i = node_index.get(k)
            if i is not None:
                r_arr[i] = v
        d_arr = np.full(n, -1, dtype=np.int32)
        for k, v in dist.items():
            i = node_index.get(k)
            if i is not None:
                d_arr[i] = v
        ds, dd = d_arr[E_src], d_arr[E_dst]
        ok = (ds >= 0) & (dd >= 0) & E_node_ok
        ok &= np.maximum(ds, dd) <= max_hops
        score = (r_arr[E_src] + r_arr[E_dst]) * E_conf * E_w
        keep = ok & (score > 0)
        idx = np.nonzero(keep)[0]
        order = idx[np.argsort(-score[idx], kind="stable")]
        return [(float(score[i]), edges_view[i]) for i in order]

    print()
    print("=" * 78)
    print("整数索引向量化（零 dict 查表）")
    print("=" * 78)
    all_ok = True
    for q in queries:
        seeds = r.seed_gate(r.link_detailed(q))
        if not seeds:
            print(f"  [{q[:16]}] 无种子，跳过")
            continue
        ranks = r._ppr(seeds)
        dist = r._hop_distance(set(seeds), r.max_hops)

        a = python_loop(ranks, dist, r.max_hops)
        b = int_vectorized(ranks, dist, r.max_hops)
        same = len(a) == len(b) and all(
            abs(x[0] - y[0]) < 1e-12 and id(x[1]) == id(y[1]) for x, y in zip(a, b))
        all_ok &= same

        ta, tb = [], []
        for _ in range(7):
            t0 = time.perf_counter(); python_loop(ranks, dist, r.max_hops)
            ta.append((time.perf_counter() - t0) * 1000)
            t0 = time.perf_counter(); int_vectorized(ranks, dist, r.max_hops)
            tb.append((time.perf_counter() - t0) * 1000)
        ma, mb = statistics.median(ta), statistics.median(tb)
        print(f"  [{q[:16]:<18}] 循环 {ma:6.2f} -> 整数向量 {mb:6.2f} ms "
              f"({ma/mb:5.2f}x)  条目 {len(a):>5}  一致={same}")

    print(f"\n全部一致: {all_ok}")


if __name__ == "__main__":
    main()
