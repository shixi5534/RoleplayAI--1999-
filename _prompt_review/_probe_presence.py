# -*- coding: utf-8 -*-
"""核验：无名者在剧本块里如何出现（说话人 / 正文 / 占位符），只读。"""
import sys

sys.path.insert(0, "src")
from compendium_rag.pipeline import load_kb  # noqa: E402

kb = load_kb()
r = kb.retriever
ents = r.graph.entities

print("=== 1. 「？？？」是否被抽成实体 ===")
for name in ("？？？", "???", "七十七", "77"):
    if name in r.graph.alias_index:
        eid = r.graph.alias_index[name]
        e = ents[eid]
        print(f"  {name!r} -> {e.name} ({e.type}) 别名={e.aliases[:8]}")
    else:
        print(f"  {name!r} 不在 alias_index")

print()
print("=== 2. 77号公路 相关块里，无名者以什么形式出现 ===")
me = r.graph.alias_index.get("无名者")
my_aliases = ents[me].aliases if me else []
print("  无名者别名:", my_aliases)
alts = set(my_aliases) | {"无名者"}
hit_speaker = hit_text = 0
total = 0
samples = []
for c in kb.chunks:
    text = c.text or ""
    if "77号公路" not in text and "77号公路" not in (c.chapter_title or ""):
        continue
    total += 1
    sp = set(c.speakers or [])
    if sp & alts:
        hit_speaker += 1
    if any(a in text for a in alts):
        hit_text += 1
    if len(samples) < 3:
        samples.append((c.chapter_title, c.scene_title, c.speakers[:6], len(text)))
print(f"  含「77号公路」的块 {total} 个；说话人含她 {hit_speaker} 个；正文提到她 {hit_text} 个")
for s in samples:
    print("    样本:", s)

print()
print("=== 3. 全库：她在场（说话人）vs 仅被提及（正文） ===")
sp_only = txt_only = both = neither = 0
for c in kb.chunks:
    text = c.text or ""
    ins = bool(set(c.speakers or []) & alts)
    intxt = any(a in text for a in alts)
    if ins and intxt:
        both += 1
    elif ins:
        sp_only += 1
    elif intxt:
        txt_only += 1
    else:
        neither += 1
print(f"  说话人+正文都有 {both} / 只在说话人 {sp_only} / 只在正文 {txt_only} / 都没有 {neither}")
print(f"  总块数 {len(kb.chunks)}  她在场(含提及) {(both+sp_only+txt_only)}  "
      f"占比 {(both+sp_only+txt_only)/len(kb.chunks)*100:.2f}%")
