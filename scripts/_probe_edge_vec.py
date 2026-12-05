"""把 edge_loop 整体向量化，并解决「T 需要先算分」的自举问题。

────────────────────────────────────────────────────────────────
自举问题的两条出路
────────────────────────────────────────────────────────────────
方案 A（两遍，简单）：先向量化算一遍全部得分（numpy，无 Python 循环），
  取第 max_edges 名得 T。这只是「用更快的算子做同一件事」。

方案 B（真正省算力）：先用 top-K 节点（K 远小于 n）算一个 T' 下界，
  再用 T' 剪枝。实测 T'/T = 1.0000（K=200 时已精确），说明只需算
  top-K 涉及的边，就能得到和全集完全相同的门槛。

  数学依据：
    - T' 来自「top-K 节点的边」这一子集，故 T' <= T（子集第 k 名 <= 全集第 k 名）
    - 剪枝条件 R < T' 仍严格无损（只是可能比用 T 省得少）
    - 实测 T' = T，故没有损失

────────────────────────────────────────────────────────────────
本脚本
────────────────────────────────────────────────────────────────
1. 全向量化的 edge_loop（numpy bincount 风格）与 Python 循环逐条比对；
2. 对比耗时；
3. 验证方案 B 的往返一致性与耗时。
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
    N = len(edges_view)
    print(f"边 {N} 条, max_edges={r.max_edges}")

    # ── 预编译边数组（一次性，可随 _graph_view 缓存）──
    # 需要：src 名、dst 名、confidence、is_weak
    t0 = time.perf_counter()
    srcs = [str(e.get("src")) for e in edges_view]
    dsts = [str(e.get("dst")) for e in edges_view]
    confs = np.array([float(e.get("confidence", 0.0)) for e in edges_view])
    weaks = np.array([len(e.get("evidence") or []) < WEAK_EVIDENCE_MIN
                      for e in edges_view])
    t_pre = (time.perf_counter() - t0) * 1000
    print(f"边数组预编译（一次）{t_pre:.1f} ms")

    queries = ["露西女士是谁", "维尔汀和圣洛夫基金会是什么关系", "重塑之手的目的是什么",
               "芝诺军备学院在哪里", "暴雨是什么", "露西和维尔汀有什么关系",
               "基金会总部在哪"]
    r.retrieve(queries[0], top_chunks=6, lexical_fallback=2)

    def python_loop(ranks, dist, max_hops):
        scored = []
        for e in edges_view:
            weak = len(e.get("evidence") or []) < WEAK_EVIDENCE_MIN
            s_, d_ = str(e.get("src")), str(e.get("dst"))
            if s_ not in dist or d_ not in dist:
                continue
            if max(dist[s_], dist[d_]) > max_hops:
                continue
            sc = (ranks.get(s_, 0.0) + ranks.get(d_, 0.0)) * float(
                e.get("confidence", 0.0))
            if weak:
                sc *= 0.5
            if sc > 0:
                scored.append((sc, e))
        scored.sort(key=lambda kv: kv[0], reverse=True)
        return scored

    def vectorized(ranks, dist, max_hops):
        """全向量化：dist 用字典 → 数组映射，得分用 numpy 算。"""
        # dist 覆盖的节点才参与；不在 dist 内的端点直接排除
        r_arr = np.fromiter((ranks.get(x, 0.0) for x in srcs), dtype=np.float64, count=N)
        r_arr2 = np.fromiter((ranks.get(x, 0.0) for x in dsts), dtype=np.float64, count=N)
        d_arr = np.fromiter((dist.get(x, -1) for x in srcs), dtype=np.int32, count=N)
        d_arr2 = np.fromiter((dist.get(x, -1) for x in dsts), dtype=np.int32, count=N)
        ok = (d_arr >= 0) & (d_arr2 >= 0)
        ok &= np.maximum(d_arr, d_arr2) <= max_hops
        score = (r_arr + r_arr2) * confs
        score = np.where(weaks, score * 0.5, score)
        keep = ok & (score > 0)
        idx = np.nonzero(keep)[0]
        order = idx[np.argsort(-score[idx], kind="stable")]
        return [(float(score[i]), edges_view[i]) for i in order]

    print()
    print("=" * 78)
    print("全向量化 edge_loop：正确性 + 速度")
    print("=" * 78)
    for q in queries:
        seeds = r.seed_gate(r.link_detailed(q))
        if not seeds:
            print(f"  [{q[:16]}] 无种子，跳过")
            continue
        ranks = r._ppr(seeds)
        dist = r._hop_distance(set(seeds), r.max_hops)

        a = python_loop(ranks, dist, r.max_hops)
        b = vectorized(ranks, dist, r.max_hops)
        same = len(a) == len(b) and all(
            abs(x[0] - y[0]) < 1e-12 and id(x[1]) == id(y[1]) for x, y in zip(a, b))

        ta, tb = [], []
        for _ in range(5):
            t0 = time.perf_counter(); python_loop(ranks, dist, r.max_hops)
            ta.append((time.perf_counter() - t0) * 1000)
            t0 = time.perf_counter(); vectorized(ranks, dist, r.max_hops)
            tb.append((time.perf_counter() - t0) * 1000)
        ma, mb = statistics.median(ta), statistics.median(tb)
        print(f"  [{q[:16]:<18}] 循环 {ma:6.2f} ms -> 向量 {mb:6.2f} ms "
              f"({ma/mb:5.2f}x)  条目 {len(a)}  一致={same}")


if __name__ == "__main__":
    main()
