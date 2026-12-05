"""最终组合验证：整数索引 + 阈值剪枝 能否叠加。

前面两个独立结论：
  1. 整数索引向量化（零 dict 查表）：2.0-2.5x
  2. 阈值剪枝 R<T（严格无损）：1.8-3.1x

它们作用于不同环节：
  - 整数化消除**查表**开销
  - 剪枝减少**候选**数量
数学上可叠加：先用整数索引算出 R = r[E_src]+r[E_dst]（向量化，无循环），
再用 R < T 掩码掉大半，只对幸存者算完整得分。

但剪枝需要 T。而 T 来自「全部候选的第 max_edges 名」。
用部分和技巧：R < T 的边 score <= R < T 必不入围，
故 T 可先用「R 的 top-max_edges」代替 —— 因为 score = R*c*w <= R，
所以 score 的 top-k 一定来自 R 的某个有限前缀。

严格做法（本脚本采用）：
  T_R = (R 降序第 max_edges 名)   # R 的第 k 名 >= score 的第 k 名
  实际上 score<=R 故 score_k <= R_k，用 T_R 剪枝是**保守**的（剪得更少，绝不会错）。
  要精确无损则需先算 score 全量——但那正是想省的。

故本脚本给两个版本：
  A. 精确版：全量算 score（向量化），取真实 T，再掩码。用于验证正确性。
  B. 快速版：用 R 的前缀估算 T，验证是否仍得到同样 top-k。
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
    r._graph_view()
    edges_view = r._graph_view()[0]
    csr = r._ppr_csr
    node_index = csr.node_index
    n, N = len(csr), len(edges_view)

    E_src = np.fromiter((node_index.get(str(e.get("src")), -1) for e in edges_view),
                        dtype=np.int32, count=N)
    E_dst = np.fromiter((node_index.get(str(e.get("dst")), -1) for e in edges_view),
                        dtype=np.int32, count=N)
    E_conf = np.fromiter((float(e.get("confidence", 0.0)) for e in edges_view),
                         dtype=np.float64, count=N)
    E_weak = np.fromiter((len(e.get("evidence") or []) < WEAK_EVIDENCE_MIN
                          for e in edges_view), dtype=bool, count=N)
    E_w = np.where(E_weak, 0.5, 1.0)

    queries = ["露西女士是谁", "维尔汀和圣洛夫基金会是什么关系", "重塑之手的目的是什么",
               "芝诺军备学院在哪里", "暴雨是什么", "露西和维尔汀有什么关系",
               "基金会总部在哪"]
    r.retrieve(queries[0], top_chunks=6, lexical_fallback=2)

    print(f"max_edges={r.max_edges}  边={N}  节点={n}")
    print("=" * 80)
    print("整数索引（A=全量 / B=阈值剪枝）vs 原 Python 循环")
    print("=" * 80)

    def python_loop(ranks, dist):
        scored = []
        for e in edges_view:
            weak = len(e.get("evidence") or []) < WEAK_EVIDENCE_MIN
            sx, dy = str(e.get("src")), str(e.get("dst"))
            if sx not in dist or dy not in dist:
                continue
            if max(dist[sx], dist[dy]) > r.max_hops:
                continue
            sc = (ranks.get(sx, 0.0) + ranks.get(dy, 0.0)) * float(
                e.get("confidence", 0.0))
            if weak:
                sc *= 0.5
            if sc > 0:
                scored.append((sc, e))
        scored.sort(key=lambda kv: kv[0], reverse=True)
        return scored

    for q in queries:
        seeds = r.seed_gate(r.link_detailed(q))
        if not seeds:
            continue
        ranks = r._ppr(seeds)
        dist = r._hop_distance(set(seeds), r.max_hops)

        r_arr = np.zeros(n); d_arr = np.full(n, -1, np.int32)
        for k, v in ranks.items():
            i = node_index.get(k)
            if i is not None:
                r_arr[i] = v
        for k, v in dist.items():
            i = node_index.get(k)
            if i is not None:
                d_arr[i] = v
        ds, dd = d_arr[E_src], d_arr[E_dst]
        base_ok = (ds >= 0) & (dd >= 0) & (np.maximum(ds, dd) <= r.max_hops)

        def ver_a():
            score = (r_arr[E_src] + r_arr[E_dst]) * E_conf * E_w
            keep = base_ok & (score > 0)
            idx = np.nonzero(keep)[0]
            order = idx[np.argsort(-score[idx], kind="stable")]
            return order, score

        def ver_b():
            R = r_arr[E_src] + r_arr[E_dst]
            score = R * E_conf * E_w
            keep = base_ok & (score > 0)
            idx = np.nonzero(keep)[0]
            # 阈值剪枝：只对 score >= T 的排序（T = 第 max_edges 名）
            if idx.size > r.max_edges:
                sc_idx = score[idx]
                T = np.partition(sc_idx, -r.max_edges)[-r.max_edges]
                sel = idx[sc_idx >= T]
            else:
                sel = idx
            order = sel[np.argsort(-score[sel], kind="stable")]
            return order, score

        a_list = python_loop(ranks, dist)
        oa, sa = ver_a()
        ob, sb = ver_b()
        top_a = [(float(sa[i]), id(edges_view[i])) for i in oa[: r.max_edges]]
        top_b = [(float(sb[i]), id(edges_view[i])) for i in ob[: r.max_edges]]
        ref = [(sc, id(e)) for sc, e in a_list[: r.max_edges]]
        same_a = ref == top_a
        same_b = ref == top_b

        ta, tb, tc = [], [], []
        for _ in range(7):
            t0 = time.perf_counter(); python_loop(ranks, dist)
            ta.append((time.perf_counter() - t0) * 1000)
            t0 = time.perf_counter(); ver_a()
            tb.append((time.perf_counter() - t0) * 1000)
            t0 = time.perf_counter(); ver_b()
            tc.append((time.perf_counter() - t0) * 1000)
        print(f"  [{q[:16]:<18}] 循环{statistics.median(ta):6.2f} | "
              f"A全量{statistics.median(tb):6.2f} | B剪枝{statistics.median(tc):6.2f} ms | "
              f"A一致={same_a} B一致={same_b}")


if __name__ == "__main__":
    main()
