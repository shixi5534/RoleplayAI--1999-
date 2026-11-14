"""诊断：为什么「主题」与「在场」在 77号公路 上互斥。

对每条查询，列出：
  A) mention 通道给了哪些块（这些块按定义「提到了种子实体」）、其 grade
  B) 全语料中「正文含种子实体字面」的块、其 grade 分布
  C) 这些块的 RRF 名次
目的：判断能否用「主题锚定（正文含种子名）→ 再用 grade 排序」既保主题又保在场。
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from roleplay.models.character import CharacterCard  # noqa: E402

CARD = ROOT / "data" / "characters" / "wu_ming_zhe.json"

CASES = [
    ("维尔汀是谁？", ["维尔汀"]),
    ("康斯坦丁对你来说是什么人？", ["康斯坦丁"]),
    ("77号公路那天到底发生了什么？", ["77号公路"]),
    ("飞蛾这个代号怎么来的？", ["飞蛾"]),
    ("暴雨是什么？", ["暴雨"]),
    ("圣洛夫基金会是什么组织？", ["圣洛夫基金会", "圣洛夫", "基金会"]),
]


def main() -> int:
    from roleplay.core.knowledge.compendium_adapter import (
        CompendiumRegistry,
        role_names_from_card,
    )

    card = CharacterCard.model_validate(json.loads(CARD.read_text(encoding="utf-8")))
    names = role_names_from_card(card)
    reg = CompendiumRegistry("./data/compendium_rag", max_chunks=3, rerank_pool=24)
    s = reg.get()
    if s is None:
        return 1
    r = s.kb.retriever
    cfg = s.kb.settings

    for q, keys in CASES:
        seeds = s.gate_seeds(q)
        merged = seeds + s._role_seeds(names)
        g, _ = r.graph_channel(
            merged, damping=cfg.ppr_damping, max_iter=cfg.ppr_max_iter,
            max_edges=s.graph_max_edges,
        )
        m = r.mention_channel(merged, per_entity=3)
        pool = r.rrf_fuse({"graph": g, "mention": m}, k=cfg.rrf_k, top_n=24)
        rank = {e.chunk_id: i for i, e in enumerate(pool)}

        print("=" * 80)
        print(f"Q: {q}  seeds={[(x.name, getattr(x, 'source', None)) for x in seeds]}")

        # A) mention 通道块
        print(f"  A) mention 通道 {len(m)} 块:")
        for cid, sc in sorted(m.items(), key=lambda kv: -kv[1])[:8]:
            c = r.chunks[cid]
            gr = s.grade(c, names)
            top = any(k in c.text for k in keys)
            print(
                f"     grade={gr} rrf#{rank.get(cid, '-')} "
                f"top={'O' if top else 'x'} {c.chapter_title[:10]} sc={sc:.4f}"
            )

        # B) 全语料正文含种子名
        topical = [
            c for c in s.kb.chunks
            if any(k in c.text for k in keys)
        ]
        dist = {}
        for c in topical:
            dist[s.grade(c, names)] = dist.get(s.grade(c, names), 0) + 1
        in_pool = [c for c in topical if c.chunk_id in rank]
        print(
            f"  B) 全语料含主题字面 {len(topical)} 块, grade 分布={dist}, "
            f"其中在 pool/24 内 {len(in_pool)} 块"
        )
        for c in in_pool[:8]:
            print(
                f"     grade={s.grade(c, names)} rrf#{rank[c.chunk_id]} "
                f"{c.chapter_title[:10]}"
            )
        # 全语料中 topic+grade>=1 的存在性
        both = [c for c in topical if s.grade(c, names) >= 1]
        print(f"  C) 全语料 topic∩(grade>=1) 共 {len(both)} 块: "
              f"{[(c.chapter_title[:8], s.grade(c, names)) for c in both[:6]]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
