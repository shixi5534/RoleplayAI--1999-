"""批 3 重排融合：把「话题相关（RRF 名次）」与「她在场（grade）」做成连续分数，
而不是把 grade 当硬主键。

背景：V0（全池 -grade 硬排）把 77号公路 的 RRF 1/2/3 名块（讲这条公路）全跳过，
改取池底第 13 名 grade=2 的「复乐园」，导致注入块里连「77号公路」三个字都没有。

变体（都先取 pool=24）：
  F0 rrf_only            : 纯 RRF
  F1 mul_g              : rrf_score * (1 + w*grade)
  F2 rank_lin           : 0.7*rrf_rank_norm + 0.3*grade_norm（越小越好）
  F3 grade_gate         : 先按 RRF 取前 K 个合格块，其中 grade>=1 的优先，其余按序补
                          （K=12，等价「窗口 12 + 在场优先」）
  F4 bounded4（对照）    : 现行 V4 受限提升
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
    ("维尔汀是谁？", ["维尔汀"]),
    ("康斯坦丁对你来说是什么人？", ["康斯坦丁"]),
    ("77号公路那天到底发生了什么？", ["77号公路"]),
    ("飞蛾这个代号怎么来的？", ["飞蛾"]),
    ("暴雨是什么？", ["暴雨"]),
    ("圣洛夫基金会是什么组织？", ["圣洛夫", "基金会"]),
]

N = 3
POOL = 24


def f_rrf(pool_scores, grades, n):
    return list(range(n))


def f_mul(pool_scores, grades, n, w=0.6):
    order = sorted(
        range(len(pool_scores)),
        key=lambda i: (-(pool_scores[i] * (1.0 + w * grades[i])), i),
    )
    return order[:n]


def f_rank_lin(pool_scores, grades, n, alpha=0.3):
    m = len(pool_scores)
    order = sorted(
        range(m),
        key=lambda i: (alpha * (i / max(1, m - 1)) + (1 - alpha) * (1 - grades[i] / 2.0), i),
    )
    return order[:n]


def f_gate(pool_scores, grades, n, K=12):
    head = list(range(min(K, len(pool_scores))))
    present = [i for i in head if grades[i] >= 1]
    picked = present[:n]
    if len(picked) < n:
        for i in head:
            if i not in picked:
                picked.append(i)
                if len(picked) == n:
                    break
    return picked


def f_bounded(pool_scores, grades, n, hop=4):
    order = list(range(len(pool_scores)))
    for i in range(len(order)):
        best = i
        for j in range(i, min(i + hop + 1, len(order))):
            if grades[order[j]] > grades[order[best]]:
                best = j
        if best != i:
            order.insert(i, order.pop(best))
    return order[:n]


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

    variants = {
        "F0 rrf_only": lambda sc, g: f_rrf(sc, g, N),
        "F1 mul_w0.6": lambda sc, g: f_mul(sc, g, N, 0.6),
        "F2 rank_lin0.3": lambda sc, g: f_rank_lin(sc, g, N, 0.3),
        "F3 gate_K12": lambda sc, g: f_gate(sc, g, N, 12),
        "F4 bounded4": lambda sc, g: f_bounded(sc, g, N, 4),
        "F5 V0硬排": lambda sc, g: sorted(range(len(sc)), key=lambda i: (-g[i], i))[:N],
    }
    tally = {k: {"pres": 0, "g2": 0, "top": 0, "tot": 0} for k in variants}

    for q, keys in CASES:
        seeds = s.gate_seeds(q)
        merged = seeds + s._role_seeds(names)
        g, _ = r.graph_channel(
            merged, damping=cfg.ppr_damping, max_iter=cfg.ppr_max_iter,
            max_edges=s.graph_max_edges,
        )
        m = r.mention_channel(merged, per_entity=3)
        pool = r.rrf_fuse({"graph": g, "mention": m}, k=cfg.rrf_k, top_n=POOL)
        chunks = [r.chunks[e.chunk_id] for e in pool]
        scores = [e.score for e in pool]
        grades = [s.grade(c, names) for c in chunks]

        print("=" * 78)
        print(f"Q: {q}")
        for vname, fn in variants.items():
            idx = fn(scores, grades)
            ps = sum(1 for i in idx if grades[i] >= 1)
            g2 = sum(1 for i in idx if grades[i] == 2)
            tp = sum(1 for i in idx if any(k in chunks[i].text for k in keys))
            t = tally[vname]
            t["pres"] += ps
            t["g2"] += g2
            t["top"] += tp
            t["tot"] += len(idx)
            marks = " ".join(
                f"{'O' if any(k in chunks[i].text for k in keys) else 'x'}g{grades[i]}"
                f"@{chunks[i].chapter_title[:5]}"
                for i in idx
            )
            print(f"  {vname:<16} 在场={ps} g2={g2} 主题={tp}/{len(idx)}  {marks}")

    print("\n=== 汇总（6 查询 × 3 块 = 18）===")
    print(f"{'变体':<18}{'在场':>6}{'g2':>6}{'主题':>8}{'主题率':>9}")
    for vname, t in tally.items():
        print(
            f"{vname:<18}{t['pres']:>6}{t['g2']:>6}{t['top']:>5}/{t['tot']:<3}"
            f"{t['top'] / t['tot']:>9.1%}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
