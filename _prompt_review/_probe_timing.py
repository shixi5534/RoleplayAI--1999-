"""耗时分解：确认 2.8s 花在哪一段（决定 T5 能否进生产）。"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from roleplay.models.character import CharacterCard  # noqa: E402

CARD = ROOT / "data" / "characters" / "wu_ming_zhe.json"


def main() -> int:
    from roleplay.core.knowledge.compendium_adapter import (
        CompendiumRegistry,
        role_names_from_card,
    )

    card = CharacterCard.model_validate(json.loads(CARD.read_text(encoding="utf-8")))
    names = role_names_from_card(card)

    t0 = time.perf_counter()
    reg = CompendiumRegistry("./data/compendium_rag", max_chunks=3, rerank_pool=24)
    s = reg.get()
    print(f"加载 KB: {(time.perf_counter() - t0) * 1000:.1f}ms")
    if s is None:
        return 1
    r = s.kb.retriever
    cfg = s.kb.settings

    for q in ("77号公路那天到底发生了什么？", "维尔汀是谁？", "暴雨是什么？"):
        print("=" * 60)
        print("Q:", q)
        t = time.perf_counter()
        seeds = s.gate_seeds(q)
        t_link = time.perf_counter() - t

        merged = [*seeds, *s._role_seeds(names)]
        t = time.perf_counter()
        g, _ = r.graph_channel(
            merged, damping=cfg.ppr_damping, max_iter=cfg.ppr_max_iter,
            max_edges=s.graph_max_edges,
        )
        t_ppr = time.perf_counter() - t

        t = time.perf_counter()
        m = r.mention_channel(merged, per_entity=3)
        t_men = time.perf_counter() - t

        t = time.perf_counter()
        pool = r.rrf_fuse({"graph": g, "mention": m}, k=cfg.rrf_k, top_n=24)
        t_rrf = time.perf_counter() - t

        words = [x.name for x in seeds if len(x.name) >= 2 and not x.name.isdigit()]
        t = time.perf_counter()
        topical = [c.chunk_id for c in s.kb.chunks if any(w in c.text for w in words)]
        t_scan = time.perf_counter() - t

        t = time.perf_counter()
        _ = [s.grade(r.chunks[cid], names) for cid in topical[:400]]
        t_grade = time.perf_counter() - t

        print(
            f"  link={t_link * 1000:.1f}ms ppr={t_ppr * 1000:.1f}ms "
            f"mention={t_men * 1000:.1f}ms rrf={t_rrf * 1000:.1f}ms "
            f"scan={t_scan * 1000:.1f}ms grade(≤400)={t_grade * 1000:.1f}ms "
            f"| topical={len(topical)} pool={len(pool)}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
