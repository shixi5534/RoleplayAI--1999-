"""批 3 重排策略止损：对比「全池 grade 硬排」与「限定窗口内 grade 重排」。

问题：grade 作为全池主排序键时，grade=2 的块会从池底（如第 13、20 名）跳到最前，
把 RRF 的 Top 名次整段作废 —— 77号公路 的 3 块 Topic 命中块排 1/2/3 名却全被跳过。

变体：
  V0 现状：全池 stable_sort(-grade, 原序)[:max_chunks]
  V1 窗口 8：pool[:8] 内重排，不够则按 RRF 原序补
  V2 窗口 12
  V3 纯 RRF（不重排），作为对照下界
  V4 窗口 8 + grade 只用来在 RRF 名次差 <= 4 内换位（受限提升）

指标：在场块数(grade>=1)、grade2 块数、主题命中率。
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

MAX_CHUNKS = 3
POOL = 24


def pick_v0(pool, grades, n):
    order = sorted(range(len(pool)), key=lambda i: (-grades[i], i))
    return order[:n]


def pick_window(pool, grades, n, window):
    head = list(range(min(window, len(pool))))
    head.sort(key=lambda i: (-grades[i], i))
    picked = head[:n]
    if len(picked) < n:
        for i in range(len(pool)):
            if i not in picked:
                picked.append(i)
                if len(picked) == n:
                    break
    return picked


def pick_rrf(pool, grades, n):
    return list(range(n))


def pick_bounded(pool, grades, n, hop=4):
    """grade=2 的块最多向前提 hop 位。"""
    order = list(range(len(pool)))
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
    reg = CompendiumRegistry("./data/compendium_rag", max_chunks=MAX_CHUNKS, rerank_pool=POOL)
    s = reg.get()
    if s is None:
        return 1
    r = s.kb.retriever
    cfg = s.kb.settings

    variants = {
        "V0 全池硬排(现状)": lambda p, g: pick_v0(p, g, MAX_CHUNKS),
        "V1 窗口8": lambda p, g: pick_window(p, g, MAX_CHUNKS, 8),
        "V2 窗口12": lambda p, g: pick_window(p, g, MAX_CHUNKS, 12),
        "V3 纯RRF": lambda p, g: pick_rrf(p, g, MAX_CHUNKS),
        "V4 受限提升4": lambda p, g: pick_bounded(p, g, MAX_CHUNKS, 4),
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
        grades = [s.grade(c, names) for c in chunks]

        print("=" * 76)
        print(f"Q: {q}   seeds={[x.name for x in seeds]}")
        for vname, fn in variants.items():
            idx = fn(pool, grades)
            ps = sum(1 for i in idx if grades[i] >= 1)
            g2 = sum(1 for i in idx if grades[i] == 2)
            tp = sum(1 for i in idx if any(k in chunks[i].text for k in keys))
            t = tally[vname]
            t["pres"] += ps
            t["g2"] += g2
            t["top"] += tp
            t["tot"] += len(idx)
            marks = "".join(
                f"{'O' if any(k in chunks[i].text for k in keys) else 'x'}{grades[i]}"
                for i in idx
            )
            print(f"  {vname:<18} 在场={ps} g2={g2} 主题={tp}/{len(idx)}  [{marks}]")

    print("\n=== 汇总（6 查询 × 3 块 = 18）===")
    print(f"{'变体':<20}{'在场':>6}{'g2':>6}{'主题命中':>10}{'主题率':>9}")
    for vname, t in tally.items():
        print(
            f"{vname:<20}{t['pres']:>6}{t['g2']:>6}{t['top']:>7}/{t['tot']:<3}"
            f"{t['top'] / t['tot']:>9.1%}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
