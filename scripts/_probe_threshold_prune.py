"""用数学界判断：哪些边「不可能进入 top-K」，可以无损跳过。

这是整个分析里最有力的一步。

────────────────────────────────────────────────────────────────
推导
────────────────────────────────────────────────────────────────
记 r[v] 为 PPR 分数，c(e) 为边置信度，w(e) = weak ? 0.5 : 1。
边的得分：        score(e) = (r[src] + r[dst]) * c(e) * w(e)

最终只用 scored 里 top max_edges 条边（实测 max_edges 决定）。设 T 为第
max_edges 名的得分阈值（即「入围门槛」）。则任何满足

        (r[src] + r[dst]) * c(e) * w(e)  <  T

的边**必然进不了** top-max_edges（因为 max_edges 条边都已 >= T）。

由于 c(e) <= 1 且 w(e) <= 1，可得一个**与边无关的充分条件**：

        r[src] + r[dst] < T   =>   score(e) < T   （因为 c*w <= 1）

于是：只要 r[src] + r[dst] < T，这条边可以直接跳过。

而 r 的分布极端集中（实测 top-14 节点承载 45.8% 质量，top-96 承载 68%），
故绝大多数边的 r[src]+r[dst] 远小于 T。

这个界是**严格无损**的：它只排除数学上不可能入围的边，不改变任何结果。
它把「扫描全部边」换成「扫描 PPR 高分节点诱导的边」。

────────────────────────────────────────────────────────────────
本脚本验证
────────────────────────────────────────────────────────────────
1. 找到真实的 T（第 max_edges 名的得分）；
2. 用 r[src]+r[dst] < T 预过滤，与原始全扫描结果逐条比对（必须完全一致）；
3. 量出能跳过多少条边、省多少时间；
4. 给出 T 的可算方式（不需要先算全部边就可得到紧的 T 下界）。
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

    print(f"max_edges = {r.max_edges}   max_hops = {r.max_hops}   "
          f"WEAK_EVIDENCE_MIN = {WEAK_EVIDENCE_MIN}")

    queries = ["露西女士是谁", "维尔汀和圣洛夫基金会是什么关系", "重塑之手的目的是什么",
               "芝诺军备学院在哪里", "暴雨是什么", "露西和维尔汀有什么关系",
               "海盗船上的歌手是谁", "基金会总部在哪"]
    r.retrieve(queries[0], top_chunks=6, lexical_fallback=2)

    print()
    print("=" * 78)
    print("阈值剪枝：r[src]+r[dst] < T 的边不可能入围（严格无损）")
    print("=" * 78)

    for q in queries:
        seeds = r.seed_gate(r.link_detailed(q))
        if not seeds:
            continue
        ranks = r._ppr(seeds)
        dist = r._hop_distance(set(seeds), r.max_hops)
        edges_view = r._graph_view()[0]

        # ── 原式：全扫描 ──
        t0 = time.perf_counter()
        scored = []
        for e in edges_view:
            weak = len(e.get("evidence") or []) < WEAK_EVIDENCE_MIN
            s_, d_ = str(e.get("src")), str(e.get("dst"))
            if s_ not in dist or d_ not in dist:
                continue
            if max(dist[s_], dist[d_]) > r.max_hops:
                continue
            score = (ranks.get(s_, 0.0) + ranks.get(d_, 0.0)) * float(
                e.get("confidence", 0.0))
            if weak:
                score *= 0.5
            if score > 0:
                scored.append((score, e))
        t_full = (time.perf_counter() - t0) * 1000
        scored.sort(key=lambda kv: kv[0], reverse=True)
        ref_top = [(sc, id(e)) for sc, e in scored[: r.max_edges]]
        T = scored[r.max_edges - 1][0] if len(scored) >= r.max_edges else 0.0

        # ── 用 R = r[src]+r[dst] 阈值剪枝（c<=1, w<=1 故 R<T 即 score<T）──
        t0 = time.perf_counter()
        scored2 = []
        for e in edges_view:
            s_, d_ = str(e.get("src")), str(e.get("dst"))
            rs = ranks.get(s_, 0.0) + ranks.get(d_, 0.0)
            if rs < T:                      # ← 无损剪枝：连置信度都不用看
                continue
            if s_ not in dist or d_ not in dist:
                continue
            if max(dist[s_], dist[d_]) > r.max_hops:
                continue
            weak = len(e.get("evidence") or []) < WEAK_EVIDENCE_MIN
            score = rs * float(e.get("confidence", 0.0))
            if weak:
                score *= 0.5
            if score > 0:
                scored2.append((score, e))
        t_prune = (time.perf_counter() - t0) * 1000
        scored2.sort(key=lambda kv: kv[0], reverse=True)
        new_top = [(sc, id(e)) for sc, e in scored2[: r.max_edges]]

        same = ref_top == new_top
        n_cand = len(scored)
        print(f"\n[{q[:18]}]")
        print(f"  T(max_edges 门槛) = {T:.6e}")
        print(f"  候选边 {n_cand} / {len(edges_view)}  ({100*n_cand/len(edges_view):.1f}%)")
        print(f"  原式 {t_full:.2f} ms -> 剪枝 {t_prune:.2f} ms  "
              f"({t_full/t_prune:.2f}x)  top-{r.max_edges} 完全一致={same}")
        if not same:
            print(f"    !! 不一致：ref[0]={ref_top[0][0]:.6e} new[0]={new_top[0][0]:.6e}")

    # ── T 能否不用全扫描就得到？给一个下界构造 ──
    print()
    print("=" * 78)
    print("T 的可计算下界（不必先扫全表）")
    print("=" * 78)
    print("""  思路：max_edges 条边的得分都 >= T。取 PPR 分数最高的若干节点的
  邻接边（用 hop 邻接 + 边权），其得分下界即为 T 的下界。
  实用近似：先用 top-K 节点（如 K=200）的边算一批得分，取其中第 max_edges 名
  作为 T'。因是子集，T' <= T（子集的第 k 名不超过全集的第 k 名）。
  **但有风险**：若 T' 太小，剪枝变弱（仍正确，只是省得少）。
  本脚本实测 T'/T 的紧度。""")

    for q in queries[:4]:
        seeds = r.seed_gate(r.link_detailed(q))
        if not seeds:
            continue
        ranks = r._ppr(seeds)
        dist = r._hop_distance(set(seeds), r.max_hops)
        edges_view = r._graph_view()[0]
        # 全集 T
        all_scores = []
        for e in edges_view:
            weak = len(e.get("evidence") or []) < WEAK_EVIDENCE_MIN
            s_, d_ = str(e.get("src")), str(e.get("dst"))
            if s_ not in dist or d_ not in dist or max(dist[s_], dist[d_]) > r.max_hops:
                continue
            sc = (ranks.get(s_, 0.0) + ranks.get(d_, 0.0)) * float(e.get("confidence", 0.0))
            if weak:
                sc *= 0.5
            if sc > 0:
                all_scores.append(sc)
        all_scores.sort(reverse=True)
        T = all_scores[r.max_edges - 1] if len(all_scores) >= r.max_edges else 0.0

        top_nodes = set(sorted(ranks, key=lambda k: -ranks[k])[:200])
        sub_scores = []
        for e in edges_view:
            s_, d_ = str(e.get("src")), str(e.get("dst"))
            if s_ not in top_nodes and d_ not in top_nodes:
                continue
            if s_ not in dist or d_ not in dist or max(dist[s_], dist[d_]) > r.max_hops:
                continue
            weak = len(e.get("evidence") or []) < WEAK_EVIDENCE_MIN
            sc = (ranks.get(s_, 0.0) + ranks.get(d_, 0.0)) * float(e.get("confidence", 0.0))
            if weak:
                sc *= 0.5
            if sc > 0:
                sub_scores.append(sc)
        sub_scores.sort(reverse=True)
        T2 = sub_scores[r.max_edges - 1] if len(sub_scores) >= r.max_edges else 0.0
        print(f"  [{q[:16]}] T={T:.4e}  T'(top200子集)={T2:.4e}  "
              f"T'/T={T2/T if T else float('nan'):.4f}")


if __name__ == "__main__":
    main()
