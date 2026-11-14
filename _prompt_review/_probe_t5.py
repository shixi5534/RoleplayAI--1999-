"""T5（定稿候选）：切题候选集 + 连续次级键 + 候选上限 + 全链路计时。

T4 遗留问题：候选集可能很大（维尔汀 826 块 / 暴雨 504 块），若只用
「-grade, pool 名次」排序，池外候选的 key 全同，退化为语料顺序（任意）。
故引入次级键：通道分（graph ∪ mention 的原始分），再退到语料序号，保证确定性且有语义。

另加候选上限 TOPICAL_CAP，防病态放大；超限时按通道分截断。

对比 F5（现行）/ T4（无次级键）/ T5（本方案），并测 T5 全链路耗时。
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
    ("你还记得我吗？", []),
    ("推荐个电影呗。", []),
]

N = 3
POOL = 24
TOPICAL_CAP = 400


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

    tally = {k: [0, 0, 0] for k in ("F5 全池硬排", "T4 无次级键", "T5 通道分次级")}
    total_t = []

    for q, keys in CASES:
        t_start = time.perf_counter()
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

        if not words:
            total_t.append(time.perf_counter() - t_start)
            print("=" * 82)
            print(f"Q: {q}  种子={[]} -> 门控关门，0 块")
            continue

        chan = {}
        for cid, sc in g.items():
            chan[cid] = max(chan.get(cid, 0.0), sc)
        for cid, sc in m.items():
            chan[cid] = max(chan.get(cid, 0.0), sc)

        topical = [
            c.chunk_id for c in s.kb.chunks
            if any(w in c.text for w in words)
        ]
        if len(topical) > TOPICAL_CAP:
            topical.sort(key=lambda cid: (-chan.get(cid, 0.0), order_idx[cid]))
            topical = topical[:TOPICAL_CAP]

        gr = {cid: s.grade(r.chunks[cid], names) for cid in set(topical) | set(ids)}

        def order(cand, secondary):
            if secondary == "chan":
                key = lambda cid: (-gr[cid], -chan.get(cid, 0.0), order_idx[cid])
            else:
                key = lambda cid: (-gr[cid], rank.get(cid, 10**6))
            return sorted(cand, key=key)[:N]

        hot_pool = [cid for cid in ids if any(w in r.chunks[cid].text for w in words)]
        f5 = sorted(ids, key=lambda cid: -gr[cid])[:N]
        t4 = order(topical, "rank") if topical else f5
        t5 = order(topical, "chan") if topical else f5
        total_t.append(time.perf_counter() - t_start)

        print("=" * 82)
        print(f"Q: {q}  切题候选={len(topical)} 池内切题={len(hot_pool)}")
        for label, idx in (("F5 全池硬排", f5), ("T4 无次级键", t4),
                           ("T5 通道分次级", t5)):
            ps = sum(1 for cid in idx if gr[cid] >= 1)
            tp = sum(1 for cid in idx if any(k in r.chunks[cid].text for k in keys))
            t = tally[label]
            t[0] += ps
            t[1] += tp
            t[2] += len(idx)
            marks = " ".join(
                f"P{gr[cid]}@{r.chunks[cid].chapter_title[:7]}" for cid in idx
            )
            print(f"  {label:<15} 在场={ps} 关键字={tp}/{len(idx)}  {marks}")

    print("\n=== 汇总（6 查询 × 3 块 = 18）===")
    print(f"{'变体':<18}{'在场':>6}{'关键字':>10}")
    for k, t in tally.items():
        print(f"{k:<18}{t[0]:>6}{t[1]:>5}/{t[2]:<3}")
    print(f"\nT5 全链路耗时: {[f'{x * 1000:.1f}ms' for x in total_t]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
