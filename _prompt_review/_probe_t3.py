"""T3：用图谱实体自带的 chunk_ids 当「切题候选集」，再在候选集内按在场排序。

与 T1 的区别：
  T1 切题词 = 种子名 + 别名，在全 pool 上做子串匹配 -> 短别名（如种子「77」）
     会造成假阳性，且受 pool=24 截断，取不到 pool 外的理想块。
  T3 切题候选 = ∪ graph.entities[eid].chunk_ids（图谱抽取时就记录了「哪些块提到
     该实体」），是 O(1) 取用、无假阳性；再并上 pool 内切题块以防遗漏。
     排序：先在场（grade desc），同 grade 按 RRF 名次（pool 外的排后）。

同时对种子做卫生过滤：剔除纯数字名与单字名（如「77」是误识别成角色的噪音）。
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
    ("圣洛夫基金会是什么组织？", ["圣洛夫基金会"]),
]

N = 3
POOL = 24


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
    graph = s.kb.graph

    tally = {"F5 全池硬排": [0, 0, 0], "T1 切题(词)": [0, 0, 0],
             "T3 切题(chunk_ids)": [0, 0, 0]}

    for q, keys in CASES:
        seeds = s.gate_seeds(q)
        clean = [x for x in seeds if len(x.name) >= 2 and not x.name.isdigit()]
        merged = seeds + s._role_seeds(names)
        g, _ = r.graph_channel(
            merged, damping=cfg.ppr_damping, max_iter=cfg.ppr_max_iter,
            max_edges=s.graph_max_edges,
        )
        m = r.mention_channel(merged, per_entity=3)
        pool = r.rrf_fuse({"graph": g, "mention": m}, k=cfg.rrf_k, top_n=POOL)
        pool_ids = [e.chunk_id for e in pool]
        rank = {cid: i for i, cid in enumerate(pool_ids)}

        # T3 切题候选：图谱 chunk_ids 并集 + pool 内字面命中
        topical_ids: list[str] = []
        seen = set()
        for sd in clean:
            ent = graph.entities.get(sd.eid)
            for cid in (ent.chunk_ids if ent is not None else []):
                if cid in r.chunks and cid not in seen:
                    seen.add(cid)
                    topical_ids.append(cid)
        words = set()
        for sd in clean:
            words.add(sd.name)
            ent = graph.entities.get(sd.eid)
            if ent is not None:
                words.update(a for a in ent.aliases if len(a) >= 2 and not a.isdigit())
        for cid in pool_ids:
            if cid not in seen and any(w in r.chunks[cid].text for w in words):
                seen.add(cid)
                topical_ids.append(cid)

        def order(ids):
            gs = {cid: s.grade(r.chunks[cid], names) for cid in ids}
            return sorted(
                ids, key=lambda cid: (-gs[cid], rank.get(cid, 10**6))
            )[:N]

        f5 = sorted(pool_ids, key=lambda cid: -s.grade(r.chunks[cid], names))[:N]
        t1_words = set()
        for sd in seeds:
            t1_words.add(sd.name)
        t1_ids = [cid for cid in pool_ids
                  if any(w in r.chunks[cid].text for w in t1_words)] or pool_ids
        t1 = sorted(t1_ids, key=lambda cid: -s.grade(r.chunks[cid], names))[:N]
        t3 = order(topical_ids) if topical_ids else f5

        print("=" * 82)
        print(f"Q: {q}")
        print(f"  种子={[(x.name) for x in seeds]} 清洁后={[x.name for x in clean]} "
              f"chunk_ids候选={len(topical_ids)}")
        for label, idx in (("F5 全池硬排", f5), ("T1 切题(词)", t1),
                           ("T3 切题(cid)", t3)):
            ps = sum(1 for cid in idx if s.grade(r.chunks[cid], names) >= 1)
            tp = sum(1 for cid in idx if any(k in r.chunks[cid].text for k in keys))
            t = tally[label]
            t[0] += ps
            t[1] += tp
            t[2] += len(idx)
            marks = " ".join(
                f"P{s.grade(r.chunks[cid], names)}#{rank.get(cid, 'out')}"
                f"@{r.chunks[cid].chapter_title[:6]}"
                for cid in idx
            )
            print(f"  {label:<16} 在场={ps} 关键字={tp}/{len(idx)}  {marks}")

    print("\n=== 汇总（6 查询 × 3 块 = 18）===")
    print(f"{'变体':<20}{'在场':>6}{'关键字':>9}")
    for k, t in tally.items():
        print(f"{k:<20}{t[0]:>6}{t[1]:>5}/{t[2]:<3}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
