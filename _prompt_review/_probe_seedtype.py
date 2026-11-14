# -*- coding: utf-8 -*-
"""核验：门控规则可行性——闲聊查询链接到的种子实体「类型」是什么。只读。"""
import sys
from collections import Counter

sys.path.insert(0, "src")
from compendium_rag.pipeline import load_kb  # noqa: E402

kb = load_kb()
r = kb.retriever
s = kb.settings
E = r.graph.entities

print("=== 实体类型分布 ===")
tc = Counter(e.type for e in E.values())
for t, n in tc.most_common():
    print(f"  {t}: {n}")

QS = ["在吗", "晚安", "今天我什么都做不好", "推荐个电影呗", "苹果手机怎么充电",
      "1+1等于几", "帮我写个python快排", "明天天气怎么样",
      "77号公路那天发生了什么", "维尔汀是谁", "康斯坦丁对你来说是什么人",
      "飞蛾这个代号怎么来的", "暴雨是什么", "基金会是什么组织",
      "她最近怎么样", "你是谁", "你还记得我吗"]

print()
print("=== 各查询链接到的种子（名字/类型/分数/命中方式） ===")
for q in QS:
    seeds = r.link(q, top_k=s.entity_link_top)
    if not seeds:
        print(f"  {q:20s} 零种子")
        continue
    desc = ", ".join(
        f"{sd.name}[{E[sd.eid].type}:{sd.score:.2f}:{sd.how}]" for sd in seeds
    )
    print(f"  {q:20s} {desc}")
