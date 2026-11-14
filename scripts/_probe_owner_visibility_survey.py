# -*- coding: utf-8 -*-
"""P10 第 5 项（角色边界标注：每条边标 owner 与 visibility）的**只读**现状盘点。

目的：在向用户请示写图之前，先把「要标多少条边、可不可自动推导、推导规则会覆盖多大范围」
量清楚。不写任何文件。
"""
import json
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
G = ROOT / "data/compendium_rag/graph.json"

g = json.loads(G.read_text(encoding="utf-8"))
ents = {e["eid"]: e for e in g["entities"]}
edges = g["edges"]
print("entities=%d edges=%d" % (len(ents), len(edges)))

# 1) edge 现有键
keysets = Counter(tuple(sorted(e.keys())) for e in edges)
print("\n[1] edge keysets:")
for k, v in keysets.most_common():
    print("   %s  ×%d" % (list(k), v))
print("   已含 owner 的边: %d" % sum(1 for e in edges if "owner" in e))
print("   已含 visibility 的边: %d" % sum(1 for e in edges if "visibility" in e))

# 2) relation 分布
print("\n[2] relation 分布 top20:")
for r, v in Counter(e["relation"] for e in edges).most_common(20):
    print("   %-24s %d" % (r, v))

# 3) 自环 vs 跨实体
loops = [e for e in edges if e["src"] == e["dst"]]
print("\n[3] 自环 src==dst: %d (%.1f%%)" % (len(loops), 100.0 * len(loops) / len(edges)))
print("    跨实体: %d" % (len(edges) - len(loops)))

# 4) 度数：有多少实体在跨实体边里当作 src / dst
outd = Counter(e["src"] for e in edges if e["src"] != e["dst"])
ind = Counter(e["dst"] for e in edges if e["src"] != e["dst"])
print("\n[4] 跨实体 src 去重 %d / dst 去重 %d / 全部实体 %d"
      % (len(outd), len(ind), len(ents)))
print("    无跨实体出边且无入边的实体: %d"
      % sum(1 for k in ents if k not in outd and k not in ind))

# 5) 实体 type 分布（owner 推导可能依赖类型）
print("\n[5] entity type 分布:")
for t, v in Counter(e.get("type") for e in g["entities"]).most_common(30):
    print("   %-20s %d" % (t, v))

# 6) 被引用的 chunk 归属：一条边的 chunk_ids 是否只属于 src
print("\n[6] 边的 chunk_ids 归属抽样（前 5 条跨实体边）:")
n_foreign = 0
for e in edges[:0]:
    pass
for i, e in enumerate(edges):
    if e["src"] == e["dst"]:
        continue
    cids = e.get("chunk_ids") or []
    src_c = set(ents.get(e["src"], {}).get("chunk_ids") or [])
    dst_c = set(ents.get(e["dst"], {}).get("chunk_ids") or [])
    if any(c not in src_c for c in cids):
        n_foreign += 1
    if i < 0:
        break
print("    （见 [7] 全量统计）")

# 7) 全量：边 chunk_ids 是否 ⊆ src.chunk_ids
sub_src = sum(1 for e in edges
              if set(e.get("chunk_ids") or [])
              <= set(ents.get(e["src"], {}).get("chunk_ids") or []))
print("[7] 边 chunk_ids ⊆ src.chunk_ids 的条数: %d / %d" % (sub_src, len(edges)))

# 8) confidence 分布（visibility 可能按置信度分层）
cf = Counter(round(float(e.get("confidence") or 0), 2) for e in edges)
print("\n[8] confidence 分布:")
for c, v in sorted(cf.items()):
    print("   %.2f  %d" % (c, v))

# 9) 是否存在任何能被读作「私有/可见性」的现成字段
interesting = set()
for e in edges:
    interesting |= set(e.keys())
for en in g["entities"]:
    interesting |= {"ent." + k for k in en.keys()}
print("\n[9] 全图出现过的字段名: %s" % sorted(interesting))
