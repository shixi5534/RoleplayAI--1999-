# -*- coding: utf-8 -*-
"""核验两条候选策略：①角色种子降权 0.4 ②召回后按「她在场」重排。只读。"""
import sys

sys.path.insert(0, "src")
from compendium_rag.retriever import Seed  # noqa: E402
from compendium_rag.pipeline import load_kb  # noqa: E402

kb = load_kb()
r = kb.retriever
s = kb.settings
ents = r.graph.entities
me = r.graph.alias_index["无名者"]
my = {"无名者", "“无名者”", "无名者&槲寄生", "凯拉", "塞西莉",
      "无名者小姐", "格蕾丝", "淑女格蕾丝"}

QS = ["77号公路那天发生了什么", "维尔汀是谁", "康斯坦丁对你来说是什么人",
      "飞蛾这个代号怎么来的", "她最近怎么样", "在吗",
      "今天我什么都做不好", "推荐个电影呗"]


def grade(cid):
    """0=无关 1=仅提及 2=她在场"""
    c = r.chunks.get(cid)
    if not c:
        return 0
    if set(c.speakers or []) & my:
        return 2
    if any(a in (c.text or "") for a in my):
        return 1
    return 0


def retrieve(query, role_weight):
    qs = r.link(query, top_k=s.entity_link_top)
    if not qs:
        return None
    seeds = list(qs)
    if role_weight > 0:
        seeds.append(Seed(me, ents[me].name, role_weight, "forced"))
    g, edges = r.graph_channel(seeds, damping=s.ppr_damping,
                               max_iter=s.ppr_max_iter, max_edges=100)
    ch = {"graph": g, "mention": r.mention_channel(seeds)}
    evs = r.rrf_fuse(ch, k=s.rrf_k, top_n=max(s.top_k * 4, 24))
    return list(evs)


for w in (0.0, 0.3, 0.5, 0.8, 1.0):
    print(f"\n=== 角色种子权重 {w} ===")
    for q in QS:
        evs = retrieve(q, w)
        if evs is None:
            print(f"  {q:22s} 零种子 -> 门控跳过")
            continue
        head = evs[: s.top_k]
        gr = [grade(e.chunk_id) for e in head]
        print(f"  {q:22s} 在场{gr.count(2)} 提及{gr.count(1)} 无关{gr.count(0)}"
              f"  score={[round(e.score,4) for e in head]}")

print("\n=== 权重 0.3 + 召回后按在场重排（池 24）===")
for q in QS:
    evs = retrieve(q, 0.3)
    if evs is None:
        print(f"  {q:22s} 零种子 -> 门控跳过")
        continue
    pool = evs[:24]
    # 稳定重排：grade 降序，同档保留原 RRF 序
    ranked = sorted(enumerate(pool), key=lambda t: (-grade(t[1].chunk_id), t[0]))
    head = [e for _, e in ranked[: s.top_k]]
    gr = [grade(e.chunk_id) for e in head]
    print(f"  {q:22s} 在场{gr.count(2)} 提及{gr.count(1)} 无关{gr.count(0)}")
