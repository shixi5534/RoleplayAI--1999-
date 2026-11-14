import sys
sys.path.insert(0, "src")
from compendium_rag.pipeline import load_kb
kb = load_kb()
g = kb.graph
for n in ("暴雨", "电影", "苹果", "飞蛾", "77号公路", "维尔汀", "康斯坦丁", "圣洛夫基金会", "无名者"):
    eid = g.alias_index.get(n)
    if not eid:
        print(f"{n}: <no entity>"); continue
    e = g.entities[eid]
    print(f"{n}: type={e.type} mentions={e.mentions} chunks={len(e.chunk_ids)} aliases={e.aliases[:4]}")
