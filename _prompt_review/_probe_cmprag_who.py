"""检查无名者本人是否在 compendium 图谱里；顺带看 roleplay 有没有接这个库。"""
import sys

sys.path.insert(0, 'src')

from compendium_rag.config import get_settings  # noqa: E402
from compendium_rag.graph_store import GraphStore  # noqa: E402

s = get_settings()
g = GraphStore.load(s.graph_path)

print("实体 %d / 边 %d" % (len(g.entities), len(g.edges)))

# 1) 别名索引里找无名者相关名
NAMES = ["无名者", "Ms. Stranger", "飞蛾", "格蕾丝", "凯拉", "普帕", "Pupa",
         "莉莉", "塞西莉", "淑女格蕾丝", "Lady Grace"]
print("\n=== 别名索引精确命中 ===")
for n in NAMES:
    eid = g.alias_index.get(n)
    if eid:
        e = g.entities[eid]
        print("  ✓ %-14s -> %s (%s) 出现块 %d / 边 %d" % (
            n, e.name, e.type, len(e.chunk_ids),
            sum(1 for x in g.edges if x.src == eid or x.dst == eid)))
    else:
        print("  ✗ %-14s 不在别名索引" % n)

# 2) 子串搜索实体名
print("\n=== 实体名含关键字 ===")
for kw in ["无名", "Stranger", "飞蛾", "普帕", "凯拉", "格蕾丝"]:
    hits = [e for e in g.entities.values() if kw.lower() in e.name.lower()]
    print("  %-10s -> %d 个: %s" % (kw, len(hits),
                                    ", ".join(e.name for e in hits[:8])))

# 3) 别名里含关键字
print("\n=== 别名含关键字 ===")
for kw in ["无名", "Stranger", "普帕"]:
    hits = [k for k in g.alias_index if kw.lower() in k.lower()]
    print("  %-10s -> %d 个: %s" % (kw, len(hits), ", ".join(hits[:10])))

# 4) 块文本里提到「无名者」的块数
print("\n=== 块文本出现次数 ===")
for kw in ["无名者", "Ms. Stranger", "飞蛾", "普帕", "凯拉", "格蕾丝", "淑女格蕾丝"]:
    n = sum(1 for c in __import__('compendium_rag.pipeline', fromlist=['x']).load_chunks(s)
            if kw in c.text)
    print("  %-14s 出现于 %d 块" % (kw, n))

# 5) 无名者实体本身有多少条边、连到谁
eid = g.alias_index.get("无名者")
if eid:
    print("\n=== 无名者的边 ===")
    for x in g.edges:
        if x.src == eid:
            print("  → %-20s [%s] conf=%.2f" % (g.entities[x.dst].name, x.relation, x.confidence))
        elif x.dst == eid:
            print("  ← %-20s [%s] conf=%.2f" % (g.entities[x.src].name, x.relation, x.confidence))
