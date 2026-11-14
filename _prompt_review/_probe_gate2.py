import sys
sys.path.insert(0, "src")
from roleplay.core.knowledge.compendium_adapter import CompendiumRegistry, GATE_ENTITY_TYPES
from compendium_rag.retriever import Seed

reg = CompendiumRegistry("./data/compendium_rag")
sc = reg.get()
r = sc.retriever
ent = r.graph.entities
names = {"无名者", "“无名者”", "无名者&槲寄生", "凯拉", "塞西莉", "无名者小姐", "格蕾丝", "淑女格蕾丝"}
for q in ("飞蛾这个代号怎么来的", "推荐个电影呗", "苹果手机怎么充电", "暴雨是什么"):
    qs = r.link(q, top_k=6)
    print(f"\n### {q} raw_seeds={[(s.name, ent[s.eid].type, ent[s.eid].mentions) for s in qs]}")
    seeds = list(qs) + sc._role_seeds(names)
    s = sc.settings
    g, _ = r.graph_channel(seeds, damping=s.ppr_damping, max_iter=s.ppr_max_iter, max_edges=100)
    ch = {"graph": g, "mention": r.mention_channel(seeds)}
    fused = r.rrf_fuse(ch, k=s.rrf_k, top_n=24)
    pool = fused[:24]
    ranked = sorted(enumerate(pool), key=lambda t: (-sc.grade(r.chunks.get(t[1].chunk_id), names), t[0]))
    for _, ev in ranked[:3]:
        c = r.chunks[ev.chunk_id]
        print(f"  grade={sc.grade(c, names)} ch={c.chapter_title!r} spk={c.speakers} :: {c.text[:60]!r}")
