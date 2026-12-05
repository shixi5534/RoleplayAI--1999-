"""把 178ms 拆开：每个通道各占多少，PPR 被调用几次。

数学优化只能作用在"有算力的地方"。先测清构成，再谈推导。
"""
from __future__ import annotations

import cProfile
import io
import pstats
import statistics
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))


def main():
    from roleplay.config import get_settings
    from roleplay.core.knowledge.factory import build_plot_registry

    s = get_settings()
    reg = build_plot_registry(s)
    r = reg.get("wu_ming_zhe")
    if r is None:
        print("图谱未加载")
        return

    queries = ["露西女士是谁", "维尔汀和圣洛夫基金会是什么关系", "重塑之手的目的是什么",
               "芝诺军备学院在哪里", "暴雨是什么", "露西和维尔汀有什么关系",
               "海盗船上的歌手是谁", "基金会总部在哪", "暴雨症候群的成因", "小梅斯梅尔的能力"]
    r.retrieve(queries[0], top_chunks=6, lexical_fallback=2)  # 预热

    # ── 1. 统计 PPR 被调用几次 ──
    print("=" * 66)
    print("1. 单次 retrieve 里 PPR 被调用几次？")
    print("=" * 66)
    import roleplay.core.knowledge.plot_graph as pg
    real_ppr = pg.personalized_pagerank
    calls = {"n": 0, "t": 0.0, "iters": []}

    def spy(*a, **kw):
        t0 = time.perf_counter()
        out = real_ppr(*a, **kw)
        calls["t"] += time.perf_counter() - t0
        calls["n"] += 1
        return out

    pg.personalized_pagerank = spy
    try:
        for q in queries:
            calls["n"] = 0
            calls["t"] = 0.0
            r.retrieve(q, top_chunks=6, lexical_fallback=2)
            print(f"  {q[:20]:<22} PPR 调用 {calls['n']} 次, 累计 {calls['t']*1000:.1f} ms")
    finally:
        pg.personalized_pagerank = real_ppr

    # ── 2. 通道级拆解 ──
    print()
    print("=" * 66)
    print("2. 通道级耗时拆解（每次 retrieve 内）")
    print("=" * 66)

    # 找到 retrieve 内部各阶段：先用 cProfile 看热点
    pr = cProfile.Profile()
    pr.enable()
    for q in queries:
        r.retrieve(q, top_chunks=6, lexical_fallback=2)
    pr.disable()
    st = pstats.Stats(pr)
    st.sort_stats("cumulative")
    buf = io.StringIO()
    st.stream = buf
    st.print_stats(35)
    txt = buf.getvalue()
    # 只打印关键行
    for line in txt.splitlines():
        if any(k in line for k in ("cumtime", "plot_graph.py", "graph_ppr",
                                   "bm25", "semantic", "mention", "rerank",
                                   "chapter", "lexical", "embed", "numpy",
                                   "function calls")):
            print(line[:150])

    # ── 3. 端到端 p50 ──
    print()
    print("=" * 66)
    print("3. 端到端延迟")
    print("=" * 66)
    lat = []
    for _ in range(3):
        for q in queries:
            t0 = time.perf_counter()
            r.retrieve(q, top_chunks=6, lexical_fallback=2)
            lat.append((time.perf_counter() - t0) * 1000)
    lat.sort()
    print(f"  p50={statistics.median(lat):.1f} ms  p90={lat[int(len(lat)*0.9)]:.1f}  "
          f"min={lat[0]:.1f}  max={lat[-1]:.1f}")


if __name__ == "__main__":
    main()
