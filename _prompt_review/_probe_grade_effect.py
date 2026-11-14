"""确认 grade 硬排序是否把「话题相关但她在场」的块挤掉了。

打印 pool（RRF 前 24）里每块的：原 RRF 名次、grade、章节、是否含查询主题词，
以及重排后最终取走的 3 块。
"""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from roleplay.models.character import CharacterCard  # noqa: E402

CARD = ROOT / "data" / "characters" / "wu_ming_zhe.json"

CASES = [
    ("77号公路那天到底发生了什么？", ["77号公路"]),
    ("康斯坦丁对你来说是什么人？", ["康斯坦丁"]),
    ("飞蛾这个代号怎么来的？", ["飞蛾"]),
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
        print("=" * 78)
        print("Q:", q)
        seeds = s.gate_seeds(q)
        merged = seeds + s._role_seeds(names)
        g, _ = r.graph_channel(merged, damping=cfg.ppr_damping, max_iter=cfg.ppr_max_iter, max_edges=s.graph_max_edges)
        m = r.mention_channel(merged, per_entity=3)
        pool = r.rrf_fuse({"graph": g, "mention": m}, k=cfg.rrf_k, top_n=24)
        print(f"  seeds={[sd.name for sd in seeds]}  pool={len(pool)}")
        print("  rrf# | grade | 主题 | 章节 | 最终")
        order = sorted(enumerate(pool), key=lambda t: (-s.grade(r.chunks[t[1].chunk_id], names), t[0]))
        picked = {id(t) for t in order[:3]}
        for rank, ev in enumerate(pool):
            ch = r.chunks[ev.chunk_id]
            gr = s.grade(ch, names)
            top = any(k in ch.text for k in keys)
            is_pick = any(t[0] == rank for t in order[:3])
            print(
                f"  {rank:>4} | {gr}     | {'O' if top else 'x'}   | {ch.chapter_title[:14]:<16} |"
                f" {'<<<' if is_pick else ''}"
            )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
