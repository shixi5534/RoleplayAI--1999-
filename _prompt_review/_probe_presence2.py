# -*- coding: utf-8 -*-
"""核验：无名者实体的关联块中，她在场的比例；以及「按说话人建倒排」能拿到什么。只读。"""
import sys

sys.path.insert(0, "src")
from compendium_rag.pipeline import load_kb  # noqa: E402

kb = load_kb()
r = kb.retriever
ents = r.graph.entities
me = r.graph.alias_index.get("无名者")
my = set(ents[me].aliases) | {"无名者"}

print("=== 1. 无名者实体关联的块（图谱证据）中，她在场比例 ===")
cids = set()
for e in r._edges:
    if me in (e.src, e.dst):
        cids.update(e.chunk_ids)
print(f"  关联边块数 {len(cids)}")
if cids:
    ins = sum(1 for cid in cids
              if cid in r.chunks and set(r.chunks[cid].speakers or []) & my)
    print(f"  其中说话人含她 {ins} 个（{ins/len(cids)*100:.1f}%）")

print()
print("=== 2. 她在场的 63 块分布（章节 / 类别） ===")
from collections import Counter  # noqa: E402
cat = Counter()
chap = Counter()
for c in kb.chunks:
    if set(c.speakers or []) & my:
        cat[c.category] += 1
        chap[c.chapter_title] += 1
print("  类别:", dict(cat))
print("  章节 top10:", chap.most_common(10))

print()
print("=== 3. 只在正文被提及的 47 块（她不在场，只能「听说」） ===")
n = 0
for c in kb.chunks:
    if set(c.speakers or []) & my:
        continue
    if any(a in (c.text or "") for a in my):
        n += 1
        if n <= 5:
            print(f"  - {c.chapter_title} / {c.scene_title} | 说话人 {c.speakers[:4]}")

print()
print("=== 4. 每块平均字数与 top_k 预算 ===")
tot = sum(len(c.text or "") for c in kb.chunks)
print(f"  平均 {tot/len(kb.chunks):.0f} 字/块；graph_context_max_chars=1200 → 只能装 1 块")
