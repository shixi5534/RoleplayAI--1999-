# -*- coding: utf-8 -*-
"""强制锚定当前角色为种子（不改 query 文本）的效果模拟（只读）。

模拟计划中的方案 B：seeds = link(query) + Seed(当前角色实体, 1.0)，
并且**只在 link(query) 非空时才检索**（门控）。
"""
import sys

sys.path.insert(0, "src")
from compendium_rag.pipeline import load_kb  # noqa: E402
from compendium_rag.retriever import Seed  # noqa: E402

kb = load_kb()
r = kb.retriever
s = kb.settings

# 找无名者实体
alias = r.graph.alias_index
target = None
for name in ("无名者", "Ms. Stranger", "飞蛾"):
    if name in alias:
        target = alias[name]
        print("锚定实体:", name, "->", target,
              "| 正规名:", r.graph.entities[target].name,
              "| 别名:", r.graph.entities[target].aliases[:6])
        break

QS = ["77号公路那天发生了什么", "维尔汀是谁", "康斯坦丁对你来说是什么人",
      "飞蛾这个代号怎么来的", "在吗", "晚安", "我今天什么都做不好", "推荐个电影呗"]


def run(query, force):
    seeds = r.link(query, top_k=s.entity_link_top)
    if not seeds:
        return None, [], []
    if force and target:
        if not any(x.eid == target for x in seeds):
            seeds = seeds + [Seed(target, r.graph.entities[target].name, 1.0, "forced")]
    g, edges = r.graph_channel(seeds, damping=s.ppr_damping,
                               max_iter=s.ppr_max_iter,
                               max_edges=s.graph_max_edges)
    ch = {"graph": g, "mention": r.mention_channel(seeds)}
    evs = r.rrf_fuse(ch, k=s.rrf_k, top_n=max(s.top_k * 4, 24))
    head = list(evs)[:s.top_k]
    hits = 0
    for e in head:
        c = r.chunks.get(e.chunk_id)
        if c and "无名者" in (c.speakers or []):
            hits += 1
    return head, edges, [round(e.score, 4) for e in head], hits


for q in QS:
    a = run(q, False)
    b = run(q, True)
    print()
    print("Q:", q)
    if a[0] is None:
        print("  不锚定: 零种子 -> 门控跳过")
    else:
        print(f"  不锚定: 分数 {a[2]} | 前{s.top_k}块中她在场 {a[3]}/{len(a[0])}")
    if b[0]:
        print(f"  强制锚定: 分数 {b[2]} | 前{s.top_k}块中她在场 {b[3]}/{len(b[0])}")
        for e in b[0][:3]:
            c = r.chunks[e.chunk_id]
            print(f"      - {c.chapter_title} / {c.scene_title} | 说话人 {c.speakers[:4]}")
