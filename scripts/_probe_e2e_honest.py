"""诚实度量：把 edge_loop 优化真正接进去，测端到端 retrieve()。

前面各探针的计时互相不可比：
  - "全数组热路径 24-35ms" 含 PPR+hop 重建
  - "整数全量 1.7-2.9ms" 把 r_arr/d_arr 预计算放在计时外

本脚本做**同一口径**的对照：monkeypatch 替换 retrieve 内的边循环，
其余一切不变，测完整 retrieve() 端到端 p50。

两版本：
  V0 = 现状（Python 循环扫 23,345 条边）
  V1 = 整数索引向量化（预编译边数组挂在 _graph_view 缓存上）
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
    import roleplay.core.knowledge.plot_graph as pg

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

    # 预编译整数化边数组（模拟挂在 _graph_view 缓存上）
    t0 = time.perf_counter()
    E_src = np.fromiter((node_index.get(str(e.get("src")), -1) for e in edges_view),
                        dtype=np.int32, count=N)
    E_dst = np.fromiter((node_index.get(str(e.get("dst")), -1) for e in edges_view),
                        dtype=np.int32, count=N)
    E_conf = np.fromiter((float(e.get("confidence", 0.0)) for e in edges_view),
                         dtype=np.float64, count=N)
    E_weak = np.fromiter((len(e.get("evidence") or []) < WEAK_EVIDENCE_MIN
                          for e in edges_view), dtype=bool, count=N)
    E_w = np.where(E_weak, 0.5, 1.0)
    print(f"边数组预编译（一次性）{1000*(time.perf_counter()-t0):.1f} ms\n")

    queries = ["露西女士是谁", "维尔汀和圣洛夫基金会是什么关系", "重塑之手的目的是什么",
               "芝诺军备学院在哪里", "暴雨是什么", "露西和维尔汀有什么关系",
               "海盗船上的歌手是谁", "基金会总部在哪", "暴雨症候群的成因", "小梅斯梅尔的能力"]

    # ── V0：现状端到端 ──
    r.retrieve(queries[0], top_chunks=6, lexical_fallback=2)  # 预热
    v0 = []
    for _ in range(4):
        for q in queries:
            t0 = time.perf_counter()
            r.retrieve(q, top_chunks=6, lexical_fallback=2)
            v0.append((time.perf_counter() - t0) * 1000)

    # ── V1：替换边循环为整数索引向量化 ──
    # 做法：patch _ppr 让它同时缓存数组；patch 一个 helper 供 retrieve 用。
    # 为了不改 retrieve 源码，这里用「预计算 + 替换 _graph_view 返回的边表顺序」
    # 不可行（retrieve 内部有自己的循环）。
    # 故改为：临时给 PlotGraphRetriever 挂一个 _scored_edges 方法，
    # 并通过 monkeypatch 让 retrieve 内部走它——但 retrieve 是单一函数，
    # 无法局部替换。**因此这里只能测「等价工作量」的理论值，不是真实端到端。**

    print("注意：retrieve() 是单一 1000+ 行函数，内部循环无法从外部局部替换。")
    print("故 V1 的真实端到端必须改源码。本脚本改为测「可归因部分」：\n")

    # 可归因部分：边循环本体的耗时（同口径，都含输入准备）
    def loop_v0(ranks, dist):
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

    def loop_v1(ranks, dist):
        # 含 dict→array 散射（诚实计入）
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
        order = idx[np.argsort(-score[idx], kind="stable")]
        return [(float(score[i]), edges_view[i]) for i in order]

    sa, sb = [], []
    ok_all = True
    for q in queries:
        seeds = r.seed_gate(r.link_detailed(q))
        if not seeds:
            continue
        ranks = r._ppr(seeds)
        dist = r._hop_distance(set(seeds), r.max_hops)
        a = loop_v0(ranks, dist); b = loop_v1(ranks, dist)
        same = len(a) == len(b) and all(
            abs(x[0]-y[0]) < 1e-12 and id(x[1]) == id(y[1]) for x, y in zip(a, b))
        ok_all &= same
        ta, tb = [], []
        for _ in range(7):
            t0 = time.perf_counter(); loop_v0(ranks, dist)
            ta.append((time.perf_counter()-t0)*1000)
            t0 = time.perf_counter(); loop_v1(ranks, dist)
            tb.append((time.perf_counter()-t0)*1000)
        sa.append(statistics.median(ta)); sb.append(statistics.median(tb))
        print(f"  [{q[:16]:<18}] V0 {statistics.median(ta):6.2f} -> V1 "
              f"{statistics.median(tb):6.2f} ms  一致={same}")

    v0.sort()
    print()
    print(f"端到端现状 p50 = {statistics.median(v0):.1f} ms")
    print(f"边循环 V0 p50 = {statistics.median(sa):.2f} ms")
    print(f"边循环 V1 p50 = {statistics.median(sb):.2f} ms "
          f"({statistics.median(sa)/statistics.median(sb):.2f}x)")
    saved = statistics.median(sa) - statistics.median(sb)
    print(f"可归因节省 = {saved:.2f} ms "
          f"→ 端到端预计 {statistics.median(v0):.1f} -> "
          f"{statistics.median(v0)-saved:.1f} ms "
          f"(-{100*saved/statistics.median(v0):.0f}%)")
    print(f"全部一致: {ok_all}")


if __name__ == "__main__":
    main()
