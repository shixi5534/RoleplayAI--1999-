# -*- coding: utf-8 -*-
"""核验：锚定策略对比（只锚角色 / 角色+query / 只query）以及 edges 预算的影响。只读。"""
import sys

sys.path.insert(0, "src")
from compendium_rag.retriever import Seed  # noqa: E402
from compendium_rag.pipeline import load_kb  # noqa: E402

kb = load_kb()
r = kb.retriever
s = kb.settings
ents = r.graph.entities
me = r.graph.alias_index["无名者"]
my = set(ents[me].aliases) | {"无名者", "“无名者”", "无名者&槲寄生"}

QS = ["77号公路那天发生了什么", "维尔汀是谁", "康斯坦丁对你来说是什么人",
      "飞蛾这个代号怎么来的", "她最近怎么样"]


def presence(cid):
    c = r.chunks.get(cid)
    if not c:
        return False
    return bool(set(c.speakers or []) & my) or any(a in (c.text or "") for a in my)


def run(query, mode, max_edges):
    qseeds = r.link(query, top_k=s.entity_link_top)
    if mode == "query" and not qseeds:
        return None
    seeds = []
    if mode in ("query", "both"):
        seeds += qseeds
    if mode in ("role", "both"):
        seeds.append(Seed(me, ents[me].name, 1.0, "forced"))
    if not seeds:
        return None
    g, edges = r.graph_channel(seeds, damping=s.ppr_damping,
                               max_iter=s.ppr_max_iter, max_edges=max_edges)
    ch = {"graph": g, "mention": r.mention_channel(seeds)}
    evs = r.rrf_fuse(ch, k=s.rrf_k, top_n=max(s.top_k * 4, 24))
    head = list(evs)[: s.top_k]
    return {
        "n": len(head),
        "pres": sum(1 for e in head if presence(e.chunk_id)),
        "scores": [round(e.score, 4) for e in head],
    }


print("=== edges 预算对「她在场」命中的影响（mode=both）===")
for me_edges in (30, 100, 300):
    print(f"\\n-- graph_max_edges={me_edges} --")
    for q in QS:
        out = run(q, "both", me_edges)
        if out is None:
            print(f"  {q:22s} 零种子")
            continue
        print(f"  {q:22s} 前{out['n']}块中涉及她 {out['pres']}/{out['n']}  {out['scores']}")

print("\\n=== 三种锚定模式对比（graph_max_edges=100）===")
for mode in ("query", "role", "both"):
    print(f"\\n-- mode={mode} --")
    for q in QS:
        out = run(q, mode, 100)
        if out is None:
            print(f"  {q:22s} 零种子 -> 门控跳过")
            continue
        print(f"  {q:22s} 涉及她 {out['pres']}/{out['n']}  {out['scores']}")
