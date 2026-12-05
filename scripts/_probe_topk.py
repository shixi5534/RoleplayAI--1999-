"""验证 §7 的断言：scored 用 argpartition 取 top-k 是否真能省 8-10ms。

我在文档里写了这个预期但没有实测。这个脚本补上——如果实测不成立，
文档必须改。这正是我在文档 §9 批评的"看起来能优化"。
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
    K = r.max_edges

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
               "基金会总部在哪", "小梅斯梅尔的能力"]
    r.retrieve(queries[0], top_chunks=6, lexical_fallback=2)

    print(f"max_edges(K) = {K}")
    print("=" * 78)
    print("排序 vs argpartition：只取 top-K 时")
    print("=" * 78)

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
        ok = (ds >= 0) & (dd >= 0) & (np.maximum(ds, dd) <= r.max_hops)
        score = (r_arr[E_src] + r_arr[E_dst]) * E_conf * E_w
        keep = ok & (score > 0)
        idx = np.nonzero(keep)[0]
        sc = score[idx]
        M = idx.size

        # 版本 1：全排序（现状）
        def full_sort():
            order = np.argsort(-sc, kind="stable")
            return idx[order[:K]]

        # 版本 2：argpartition（O(n) 取 top-K）
        def part_sort():
            if M <= K:
                order = np.argsort(-sc, kind="stable")
                return idx[order]
            part = np.argpartition(-sc, K)[:K]
            # 这 K 个内部还需按分数降序（K 很小，代价可忽略）
            fine = part[np.argsort(-sc[part], kind="stable")]
            return idx[fine]

        a = full_sort(); b = part_sort()
        same = np.array_equal(a[:K], b[:K])

        ta, tb = [], []
        for _ in range(15):
            t0 = time.perf_counter(); full_sort()
            ta.append((time.perf_counter() - t0) * 1000)
            t0 = time.perf_counter(); part_sort()
            tb.append((time.perf_counter() - t0) * 1000)
        ma, mb = statistics.median(ta), statistics.median(tb)
        print(f"  [{q[:16]:<18}] M={M:>5}  全排序 {ma:6.3f} -> argpartition "
              f"{mb:6.3f} ms ({ma/mb:5.2f}x)  一致={same}")

    # ── 也用 Python 原生对比（现状代码是 list.sort）──
    print()
    print("=" * 78)
    print("对照：现状是 Python list.sort（O(n log n)）")
    print("=" * 78)
    for q in queries[:4]:
        seeds = r.seed_gate(r.link_detailed(q))
        if not seeds:
            continue
        ranks = r._ppr(seeds)
        dist = r._hop_distance(set(seeds), r.max_hops)
        # 构造与现状相同的 list 结构
        scored = []
        for e in edges_view:
            weak = len(e.get("evidence") or []) < WEAK_EVIDENCE_MIN
            sx, dy = str(e.get("src")), str(e.get("dst"))
            if sx not in dist or dy not in dist:
                continue
            if max(dist[sx], dist[dy]) > r.max_hops:
                continue
            s_ = (ranks.get(sx, 0.0) + ranks.get(dy, 0.0)) * float(
                e.get("confidence", 0.0))
            if weak:
                s_ *= 0.5
            if s_ > 0:
                scored.append((s_, e))

        def py_sort():
            x = list(scored)
            x.sort(key=lambda kv: kv[0], reverse=True)
            return x[:K]

        def py_nlargest():
            import heapq
            return heapq.nlargest(K, scored, key=lambda kv: kv[0])

        ta, tb = [], []
        for _ in range(15):
            t0 = time.perf_counter(); py_sort()
            ta.append((time.perf_counter() - t0) * 1000)
            t0 = time.perf_counter(); py_nlargest()
            tb.append((time.perf_counter() - t0) * 1000)
        # 验证一致
        sa = [(round(x[0], 12), id(x[1])) for x in py_sort()]
        sb = [(round(x[0], 12), id(x[1])) for x in py_nlargest()]
        print(f"  [{q[:16]:<18}] n={len(scored):>5}  list.sort "
              f"{statistics.median(ta):6.3f} -> heapq.nlargest "
              f"{statistics.median(tb):6.3f} ms "
              f"({statistics.median(ta)/statistics.median(tb):4.2f}x) 一致={sa == sb}")


if __name__ == "__main__":
    main()
