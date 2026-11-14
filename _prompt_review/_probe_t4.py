"""T4：切题候选 = 全语料中含种子名的块（不是只看 pool=24），再按在场排序。

动机（_probe_topic_grade.py 实测）：
  「77号公路」全语料 8 块提到，只有 4 块进了 pool/24；全语料里唯一的
  grade>=1 块（77号往事）恰好落在池外，所以只看 pool 时无论如何选
  都拿不到「她在场的 77号公路 场景」。

代价：每轮要扫全语料 3695 块；本探针顺带计时，判断可否进生产。

对比：
  F5   全池 grade 硬排（现行，有编造风险）
  T1s  池内切题门（卫生种子、仅种子名）
  T4   全语料切题候选 + 在场排序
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

N = 3
POOL = 24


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

    tally = {k: [0, 0, 0] for k in ("F5 全池硬排", "T1s 池内切题", "T4 全语料切题")}
    scan_times = []

    for q, keys in CASES:
        seeds = s.gate_seeds(q)
        words = [x.name for x in seeds if usable(x.name)]
        merged = seeds + s._role_seeds(names)
        g, _ = r.graph_channel(
            merged, damping=cfg.ppr_damping, max_iter=cfg.ppr_max_iter,
            max_edges=s.graph_max_edges,
        )
        m = r.mention_channel(merged, per_entity=3)
        pool = r.rrf_fuse({"graph": g, "mention": m}, k=cfg.rrf_k, top_n=POOL)
        ids = [e.chunk_id for e in pool]
        rank = {cid: i for i, cid in enumerate(ids)}

        t0 = time.perf_counter()
        # 全语料切题候选
        topical = [
            c.chunk_id for c in s.kb.chunks
            if any(w in c.text for w in words)
        ] if words else []
        scan_times.append(time.perf_counter() - t0)

        def order(cand):
            return sorted(
                cand, key=lambda cid: (-s.grade(r.chunks[cid], names), rank.get(cid, 10**6))
            )[:N]

        f5 = sorted(ids, key=lambda cid: -s.grade(r.chunks[cid], names))[:N]
        hot_pool = [cid for cid in ids if any(w in r.chunks[cid].text for w in words)]
        t1s = order(hot_pool or ids)
        t4 = order(topical) if topical else f5

        print("=" * 82)
        print(f"Q: {q}  词={words}  全语料切题候选={len(topical)}")
        for label, idx in (("F5 全池硬排", f5), ("T1s 池内切题", t1s),
                           ("T4 全语料切题", t4)):
            ps = sum(1 for cid in idx if s.grade(r.chunks[cid], names) >= 1)
            tp = sum(1 for cid in idx if any(k in r.chunks[cid].text for k in keys))
            t = tally[label]
            t[0] += ps
            t[1] += tp
            t[2] += len(idx)
            marks = " ".join(
                f"P{s.grade(r.chunks[cid], names)}@{r.chunks[cid].chapter_title[:7]}"
                for cid in idx
            )
            print(f"  {label:<16} 在场={ps} 关键字={tp}/{len(idx)}  {marks}")

    print("\n=== 汇总（6 查询 × 3 块 = 18）===")
    print(f"{'变体':<20}{'在场':>6}{'关键字':>10}")
    for k, t in tally.items():
        print(f"{k:<20}{t[0]:>6}{t[1]:>6}/{t[2]:<3}")
    print(f"\n全语料切题扫描耗时: {[f'{x * 1000:.1f}ms' for x in scan_times]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
