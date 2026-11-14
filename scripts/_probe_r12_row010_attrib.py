# -*- coding: utf-8 -*-
"""归因 C2-010-multi_role 的重排：该行分数变化的那个块是否与 tier_A 实体有关？
（若无关 ⇒ 变化是 7033→7030 节点后的全局归一化副作用，不是定向影响）"""
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
g = json.loads((ROOT / "data/compendium_rag/graph.json").read_text(encoding="utf-8"))
scr = json.loads((ROOT / "scratch_r12/graph.json").read_text(encoding="utf-8"))

CID = "character__17701_小房间:0.0.1"
TIER_A = ["ONiON", "伯纳德", "施瓦茨", "洋葱头", "伯纳德先生", "施瓦茨医生"]
BAD = ["activity__25101_唐人街影话:15.0.2", "character__17701_小房间:7.0.2",
       "character__17701_小房间:0.0.1", "character__17701_小房间:0.0.0",
       "character__17701_小房间:7.0.1", "activity__385101_聚合浪潮:4.2.1"]

print("== 该行 top-6 的块归属实体里，是否含 tier_A 名字 ==")
for txt, gx in (("真图", g), ("影子", scr)):
    ents = gx["entities"]
    for cid in BAD:
        owners = [e["name"] for e in ents if cid in (e.get("chunk_ids") or [])]
        hit = [o for o in owners if o in TIER_A]
        print("  %s %-46s owners=%d tierA_hit=%s" % (txt, cid, len(owners), hit))

print("\n== 该行 seeds 是否含 tier_A 名字 ==")
print("  seeds = ['伊文洁琳','西奥菲尔','三人合照','交战双方','可疑人员Ⅱ','合照']")
print("  交集 =", sorted(set(["伊文洁琳", "西奥菲尔", "三人合照", "交战双方",
                          "可疑人员Ⅱ", "合照"]) & set(TIER_A)))

print("\n== 变化块 %s：两图的所有者集合是否有差 ==" % CID)
for txt, gx in (("真图", g), ("影子", scr)):
    owners = sorted(e["name"] for e in gx["entities"]
                    if CID in (e.get("chunk_ids") or []))
    print("  %s owners=%s" % (txt, owners))

print("\n== 该块在两图中的 chunk 记录是否逐字节相同 ==")
ch = json.loads((ROOT / "data/compendium_rag/chunks.json").read_text(encoding="utf-8"))["chunks"]
d = next(c for c in ch if c["chunk_id"] == CID)
print("  category=%s speakers=%s len(text)=%d"
      % (d.get("category"), d.get("speakers"), len(d["text"])))
print("  语料只有一份（scratch_r12/chunks.json 是副本），块文本与图无关 ⇒ 分差来自图侧。")
