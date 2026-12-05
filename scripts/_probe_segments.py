"""精确定位 retrieve 内部的 72ms self-time 到底花在哪。

cProfile 只报出一个 retrieve 函数，说明开销是**模块级语句**（循环/推导式），
没被归到子函数上。用行级插桩 + 手工分段计时。
"""
from __future__ import annotations

import statistics
import sys
import time
from pathlib import Path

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

    queries = ["露西女士是谁", "维尔汀和圣洛夫基金会是什么关系", "重塑之手的目的是什么",
               "芝诺军备学院在哪里", "暴雨是什么", "露西和维尔汀有什么关系"]
    r.retrieve(queries[0], top_chunks=6, lexical_fallback=2)

    # 逐段计时：复刻 retrieve 内的关键段落（用真实数据）
    print("=" * 70)
    print("retrieve 内部各段单独计时（真实图谱，6 条查询取中位）")
    print("=" * 70)

    seg = {k: [] for k in ("seeds", "_graph_view", "_ppr", "_hop",
                           "edge_loop", "scored_sort", "edge_items")}

    for q in queries:
        t0 = time.perf_counter()
        seeds = r.seed_gate(r.link_detailed(q))
        seg["seeds"].append((time.perf_counter() - t0) * 1000)

        t0 = time.perf_counter()
        edges_view, ppr_adj, hop_adj = r._graph_view()
        seg["_graph_view"].append((time.perf_counter() - t0) * 1000)

        if not seeds:
            continue

        t0 = time.perf_counter()
        ranks = r._ppr(seeds)
        seg["_ppr"].append((time.perf_counter() - t0) * 1000)

        t0 = time.perf_counter()
        dist = r._hop_distance(set(seeds), r.max_hops)
        seg["_hop"].append((time.perf_counter() - t0) * 1000)

        # 边循环（retrieve 里最大的一段纯 Python 逻辑）
        t0 = time.perf_counter()
        scored = []
        for e in edges_view:
            weak = len(e.get("evidence") or []) < WEAK_EVIDENCE_MIN
            s_, dd = str(e.get("src")), str(e.get("dst"))
            if s_ not in dist or dd not in dist:
                continue
            if max(dist[s_], dist[dd]) > r.max_hops:
                continue
            if weak and r._is_exempt_edge(e):
                pass
            score = (ranks.get(s_, 0.0) + ranks.get(dd, 0.0)) * float(
                e.get("confidence", 0.0))
            if weak:
                score *= 0.5
            if score > 0:
                scored.append((score, e))
        seg["edge_loop"].append((time.perf_counter() - t0) * 1000)

        t0 = time.perf_counter()
        scored.sort(key=lambda kv: kv[0], reverse=True)
        seg["scored_sort"].append((time.perf_counter() - t0) * 1000)

        t0 = time.perf_counter()
        n = 0
        seen = set()
        for score, e in scored[: r.max_edges]:
            for ev in e.get("evidence") or []:
                h = ev.get("hash")
                if not h or h in seen:
                    continue
                ch = r.corpus.by_hash(str(h), doc_id=ev.get("doc_id"))
                if ch is None:
                    continue
                seen.add(str(h))
                n += 1
                break
        seg["edge_items"].append((time.perf_counter() - t0) * 1000)

    total = 0.0
    for k, v in seg.items():
        if v:
            m = statistics.median(v)
            total += m
            print(f"  {k:<14} p50={m:7.2f} ms   (n={len(v)})")
    print(f"  {'合计':<14}     {total:7.2f} ms")

    # 端到端对照
    lat = []
    for _ in range(3):
        for q in queries:
            t0 = time.perf_counter()
            r.retrieve(q, top_chunks=6, lexical_fallback=2)
            lat.append((time.perf_counter() - t0) * 1000)
    lat.sort()
    print(f"\n  端到端 p50={statistics.median(lat):.1f} ms  "
          f"(上表只覆盖部分段落，差额=其余通道/融合/重排)")

    # 边数与 dist 规模
    print(f"\n  边表 {len(edges_view)} 条; dist 覆盖 {len(dist) if 'dist' in dir() else '?'} 节点")


if __name__ == "__main__":
    main()
