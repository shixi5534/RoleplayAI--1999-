"""验证「豁免边预计算」的等价性与收益。

问题：retrieve 的边循环里对每条边调 _is_exempt_edge(e)，而它只是
    str(edge.get("source") or "") in exempt_sources
——一次 dict 查 + 一次字符串转换。23,345 条边 × 每查询 = 79,156 次调用（实测）。

数学上这是纯函数：给定 (source, exempt_sources) 结果恒定，且 exempt_sources
在 _graph_view 缓存生命周期内不变。故可在建视图时**一次性**算好每条边的布尔值，
循环里退化为查表（甚至直接把 weak&exempt 的边标记进边字典）。

本脚本量化：调用次数、耗时占比、以及预计算后的等价性/速度。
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
    from roleplay.core.knowledge.graph_ppr import (
        _is_exempt,
        build_adjacency,
        filter_edges,
    )
    from roleplay.core.knowledge.plot_graph import _edges_of_store

    from roleplay.core.knowledge.factory import build_plot_registry

    s = get_settings()
    reg = build_plot_registry(s)
    r = reg.get("wu_ming_zhe")
    if r is None:
        print("图谱未加载")
        return

    edges = _edges_of_store(r.store)
    ex = r.exempt_sources
    print(f"边 {len(edges)} 条, exempt_sources={ex}")

    # ── 当前做法：逐边函数调用 ──
    def current():
        n = 0
        for e in edges:
            weak = len(e.get("evidence") or []) < 2
            if weak and _is_exempt(e, ex):
                n += 1
        return n

    # ── 预计算：把 source 是否为豁免值先算成集合 ──
    # 关键观察：_is_exempt 只依赖 e["source"]。故可先扫一遍统计哪些 source 值
    # 命中豁免，但更直接的是：缓存里存 (edges, exempt_mask)。
    def precomputed():
        mask = [str(e.get("source") or "") in ex for e in edges]
        n = 0
        for e, hit in zip(edges, mask):
            weak = len(e.get("evidence") or []) < 2
            if weak and hit:
                n += 1
        return n

    # ── 更强的做法：建视图时直接算出「这条边是否 weak&exempt」并存入边表副本 ──
    def with_annotation():
        # 等价于：建视图时一次性标注，循环里零调用
        ann = []
        for e in edges:
            weak = len(e.get("evidence") or []) < 2
            ann.append(weak and str(e.get("source") or "") in ex)
        n = 0
        for hit in ann:
            if hit:
                n += 1
        return n

    for fn, label in ((current, "当前(逐边 _is_exempt)"),
                      (precomputed, "预计算 mask"),
                      (with_annotation, "建视图时标注")):
        v = fn()
        lat = []
        for _ in range(20):
            t = time.perf_counter()
            fn()
            lat.append((time.perf_counter() - t) * 1000)
        lat.sort()
        print(f"  {label:<24} 结果={v}  p50={statistics.median(lat):6.2f} ms  min={lat[0]:6.2f}")

    # ── 等价性：三种算法结果必须一致 ──
    a, b, c = current(), precomputed(), with_annotation()
    print(f"\n等价性: current={a} precomputed={b} annotated={c} -> "
          f"{'一致' if a == b == c else '不一致!'}")

    # ── 实际 retrieve 中该循环占多少 ──
    print("\n=== 该边循环在真实 retrieve 中的占比 ===")
    import cProfile
    import io
    import pstats
    queries = ["露西女士是谁", "维尔汀和圣洛夫基金会是什么关系", "重塑之手的目的是什么",
               "芝诺军备学院在哪里", "暴雨是什么"]
    r.retrieve(queries[0], top_chunks=6, lexical_fallback=2)
    pr = cProfile.Profile()
    pr.enable()
    for q in queries:
        r.retrieve(q, top_chunks=6, lexical_fallback=2)
    pr.disable()
    st = pstats.Stats(pr)
    for key, val in sorted(st.stats.items(), key=lambda kv: -kv[1][3])[:12]:
        fn_name, line, func = key
        cc, nc, tt, ct = val[0], val[1], val[2], val[3]
        if "plot_graph" in fn_name or "graph_ppr" in fn_name:
            print(f"  {ct:6.3f}s cum  {tt:6.3f}s self  n={nc:>7}  "
                  f"{Path(fn_name).name}:{line}({func})")


if __name__ == "__main__":
    main()
