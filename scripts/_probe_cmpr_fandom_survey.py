# -*- coding: utf-8 -*-
"""P10 第 6 项（Fandom 来源隔离）compendium 侧只读盘点。

回答三个问题（只读，不写图、不写任何既有文件）：
  Q1 compendium 语料里到底有没有「UP 主文案 / 分析」这类非正典来源的块？
  Q2 图侧 entity.desc / edge.evidence 里有没有这种来源的文字？
  Q3 若有，能否用 doc_id / category 机械地把它们标出来（即 source: fandom 的可标注面有多大）？

输出到 stdout，另存 data/compendium_rag/reports/cbi/_probe_cmpr_fandom_survey.json。
"""
import json
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data" / "compendium_rag"
OUT = DATA / "reports" / "cbi" / "_probe_cmpr_fandom_survey.json"


def load_json(p: Path):
    return json.loads(p.read_text(encoding="utf-8"))


def main():
    chunks_obj = load_json(DATA / "chunks.json")
    chunks = chunks_obj["chunks"]
    items = chunks.values() if isinstance(chunks, dict) else chunks
    items = list(items)
    print(f"== Q1 语料结构 ==")
    print(f"块数 = {len(items)}")
    keysets = Counter(tuple(sorted(c.keys())) for c in items)
    for ks, n in keysets.most_common(6):
        print(f"  keys n={n}: {list(ks)}")

    doc_ids = Counter(str(c.get("doc_id")) for c in items)
    print(f"\ndoc_id 去重 = {len(doc_ids)}")
    print("  doc_id 前缀（按 __ 前段）分布：")
    pref = Counter(str(c.get("doc_id", "")).split("__", 1)[0] for c in items)
    for k, v in pref.most_common(20):
        print(f"    {k}: {v}")

    cats = Counter(str(c.get("category")) for c in items)
    print(f"\ncategory 分布：")
    for k, v in cats.most_common(20):
        print(f"    {k}: {v}")

    # Q1: 找「非正典」痕迹：来源类字段 / UP 主 / 分析 / 解读 / 二创
    src_fields = defaultdict(Counter)
    for c in items:
        for k, v in c.items():
            if k in ("text", "speakers", "speakers_text", "chunk_id", "doc_id"):
                continue
            if isinstance(v, (str, int, float, bool)) or v is None:
                src_fields[k][str(v)] += 1
    print(f"\n非文本字段（前 25）：")
    for k in sorted(src_fields):
        vals = src_fields[k]
        print(f"    {k}: distinct={len(vals)} top={vals.most_common(3)}")

    # 全文关键词命中（宽口径）
    pats = {
        "分析": re.compile(r"分析"),
        "解读": re.compile(r"解读"),
        "UP主": re.compile(r"UP主|up主|UP 主"),
        "视频": re.compile(r"视频"),
        "解说": re.compile(r"解说"),
        "攻略": re.compile(r"攻略"),
        "同人": re.compile(r"同人"),
        "二创": re.compile(r"二创"),
        "评测": re.compile(r"评测"),
        "玩家": re.compile(r"玩家"),
        "灰机": re.compile(r"灰机"),
        "wiki": re.compile(r"wiki|Wiki|WIKI"),
        "官方": re.compile(r"官方"),
    }
    print(f"\n== Q1b 全文宽口径关键词（块级命中数 / 块数）==")
    kw_hits = {}
    for name, pat in pats.items():
        hit_blocks = [c for c in items if pat.search(str(c.get("text", "")))]
        total = sum(len(pat.findall(str(c.get("text", "")))) for c in items)
        kw_hits[name] = {"blocks": len(hit_blocks), "occurrences": total}
        print(f"    {name}: 命中块 {len(hit_blocks)} / 出现 {total}")
        for c in hit_blocks[:3]:
            t = str(c.get("text", "")).replace("\n", " ")
            i = pat.search(t).start()
            print(f"        [{c.get('chunk_id')}] …{t[max(0,i-30):i+40]}…")

    # Q2 图侧
    g = load_json(DATA / "graph.json")
    ents = g["entities"]
    edges = g["edges"]
    print(f"\n== Q2 图侧 ==")
    ents_list = list(ents.values()) if isinstance(ents, dict) else list(ents)
    print(f"实体 {len(ents_list)} 边 {len(edges)}  (entities 容器类型={type(ents).__name__})")
    desc_hits = {}
    for name, pat in pats.items():
        hits = [(e.get("name"), e.get("desc", "")) for e in ents_list if pat.search(str(e.get("desc", "")))]
        if hits:
            desc_hits[name] = len(hits)
            print(f"    entity.desc 命中 {name}: {len(hits)}  {[h[0] for h in hits[:5]]}")
    ev_hits = {}
    for name, pat in pats.items():
        n = sum(1 for e in edges if pat.search(str(e.get("evidence", ""))))
        if n:
            ev_hits[name] = n
            print(f"    edge.evidence 命中 {name}: {n}")

    # Q3 可标注面：块是否带任何来源类字段
    print(f"\n== Q3 可标注面 ==")
    has_source = [c for c in items if any(k in c for k in ("source", "provenance", "origin", "tier", "visibility", "owner"))]
    print(f"    含 source/provenance/origin/tier/visibility/owner 任一字段的块 = {len(has_source)}")

    result = {
        "schema": "compendium_rag._probe_cmpr_fandom_survey/v1",
        "n_chunks": len(items),
        "n_entities": len(ents),
        "n_edges": len(edges),
        "doc_id_prefix": dict(pref),
        "category": dict(cats),
        "keyword_blocks": kw_hits,
        "entity_desc_hits": desc_hits,
        "edge_evidence_hits": ev_hits,
        "chunks_with_source_field": len(has_source),
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n[written] {OUT}")


if __name__ == "__main__":
    sys.exit(main())
