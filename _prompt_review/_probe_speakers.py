# -*- coding: utf-8 -*-
"""核验：说话人里「无名者」的所有名字变体 + 按章节建倒排的可行性。只读。"""
import sys
from collections import Counter

sys.path.insert(0, "src")
from compendium_rag.pipeline import load_kb  # noqa: E402

kb = load_kb()

print("=== 1. 全库说话人名里含「无名」/「飞蛾」/化名的所有变体 ===")
c = Counter()
variants = {"无名", "飞蛾", "凯拉", "塞西莉", "格蕾丝", "淑女格蕾丝",
            "Ms. Stranger", "Ms Stranger", "Pupa", "普帕"}
for ch in kb.chunks:
    for sp in (ch.speakers or []):
        if any(v in str(sp) for v in variants):
            c[str(sp)] += 1
for name, n in c.most_common(20):
    print(f"  {name!r}: {n} 块")

print()
print("=== 2. 若把全部变体算作「她在场」，占比 ===")
allv = set(c.keys()) | {"无名者"}
ins = sum(1 for ch in kb.chunks if set(ch.speakers or []) & allv)
print(f"  她在场 {ins} / {len(kb.chunks)} = {ins/len(kb.chunks)*100:.2f}%")

print()
print("=== 3. 她在场块的章节分布（倒排可行性） ===")
chap = Counter()
for ch in kb.chunks:
    if set(ch.speakers or []) & allv:
        chap[ch.chapter_title] += 1
for name, n in chap.most_common(12):
    print(f"  {name}: {n} 块")

print()
print("=== 4. 各章节总块数（看她主场章节的集中度） ===")
allc = Counter(ch.chapter_title for ch in kb.chunks)
for name, n in allc.most_common(8):
    mine = chap.get(name, 0)
    print(f"  {name}: 总 {n} 块，她在场 {mine} 块（{mine/n*100:.0f}%）")
