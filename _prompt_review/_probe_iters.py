"""PPR 迭代次数敏感性：能否在不掉质量的前提下把 2.8s 压下来。

PPR 是纯 Python 幂迭代，50 轮 × 7033 节点是唯一的大头（实测 2.8s）。
tol=1e-6 在 7000 节点上几乎不会提前收敛，所以轮数直接决定耗时。
"""

from __future__ import annotations

import json
import sys
import time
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
    ("圣洛夫基金会是什么组织？", ["圣洛夫基金会"]),
]
N, POOL, CAP = 3, 24, 400


def usable(w: str) -> bool:
    return len(w) >= 2 and not w.isdigit()


def main() -> int:
    from roleplay.core.knowledge.compendium_adapter import (
        CompendiumRegistry,
        role_names_from_card,
    )

    card = CharacterCard.model_validate(json.loads(CARD.read_text(encoding="utf-8")))
    names = role_names_from_card(card)
    reg = CompendiumRegistry("./data/compendium_rag", max_chunks=N, rerank_pool=POOL)
    s = reg.get()
    if s is None:
        return 1
    r = s.kb.retriever
    cfg = s.kb.settings
    order_idx = {c.chunk_id: i for i, c in enumerate(s.kb.chunks)}

    for iters in (50, 25, 15, 10):
        pres = kw = tot = 0
        lat = []
        for q, keys in CASES:
            t0 = time.perf_counter()
            seeds = s.gate_seeds(q)
            words = [x.name for x in seeds if usable(x.name)]
            merged = [*seeds, *s._role_seeds(names)]
            g, _ = r.graph_channel(
                merged, damping=cfg.ppr_damping, max_iter=iters,
                max_edges=s.graph_max_edges,
            )
            m = r.mention_channel(merged, per_entity=3)
            pool = r.rrf_fuse({"graph": g, "mention": m}, k=cfg.rrf_k, top_n=POOL)
            ids = [e.chunk_id for e in pool]
            if not words:
                lat.append(time.perf_counter() - t0)
                continue
            chan = {}
            for cid, sc in g.items():
                chan[cid] = max(chan.get(cid, 0.0), sc)
            for cid, sc in m.items():
                chan[cid] = max(chan.get(cid, 0.0), sc)
            topical = [c.chunk_id for c in s.kb.chunks
                       if any(w in c.text for w in words)]
            if len(topical) > CAP:
                topical.sort(key=lambda cid: (-chan.get(cid, 0.0), order_idx[cid]))
                topical = topical[:CAP]
            gr = {cid: s.grade(r.chunks[cid], names) for cid in set(topical) | set(ids)}
            head = sorted(
                topical or ids,
                key=lambda cid: (-gr[cid], -chan.get(cid, 0.0), order_idx[cid]),
            )[:N]
            pres += sum(1 for cid in head if gr[cid] >= 1)
            kw += sum(1 for cid in head if any(k in r.chunks[cid].text for k in keys))
            tot += len(head)
            lat.append(time.perf_counter() - t0)
        print(
            f"max_iter={iters:<3} 在场={pres:>2} 关键字={kw:>2}/{tot} "
            f"| 检索 {min(lat) * 1000:.0f}–{max(lat) * 1000:.0f}ms "
            f"(均 {sum(lat) / len(lat) * 1000:.0f}ms)"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
