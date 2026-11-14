"""批 3 重排定稿候选（第二轮）：种子卫生 + 两级排序（先切题，再在场）。

第一轮实测结论：
  - 全池 grade 硬排（F5）：在场 18/18 但切题仅 13/18；77号公路 三条注入块
    全不提 77号公路，模型于是用人设先验编造「死了一个女孩，叫凯拉」——
    正是 cmprag 块头明令禁止的。
  - 切题门 + 场内在场排序（T1）：切题 18/18，在场 14/18。77号公路 落到
    grade=0 是正确的（全语料仅 1 块 grade>=1 提到它，她那几章确实不在场），
    由块头「你当时不在场，只能当作听来的讲」兜住。
  - 图谱 chunk_ids 不能当候选集：维尔汀 有 829 个 chunk_ids（≈全语料）。
  - 种子需卫生过滤：`77` 被识别成实体，会把含「77」的无关章节判为切题。

本探针对比：
  F5  全池 grade 硬排（现行）
  T1  切题门（原始种子词）
  T1h 切题门（卫生种子词：剔纯数字/单字，含别名）
指标：在场块数、切题块数（正文含种子名或别名）、关键字命中数。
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


def usable(word: str) -> bool:
    return len(word) >= 2 and not word.isdigit()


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

    tally = {k: [0, 0, 0] for k in ("F5 全池硬排", "T1 切题(原词)", "T1h 切题(卫生词)")}

    for q, keys in CASES:
        seeds = s.gate_seeds(q)
        clean = [x for x in seeds if usable(x.name)]
        merged = seeds + s._role_seeds(names)
        g, _ = r.graph_channel(
            merged, damping=cfg.ppr_damping, max_iter=cfg.ppr_max_iter,
            max_edges=s.graph_max_edges,
        )
        m = r.mention_channel(merged, per_entity=3)
        pool = r.rrf_fuse({"graph": g, "mention": m}, k=cfg.rrf_k, top_n=POOL)
        ids = [e.chunk_id for e in pool]

        def words_of(sd_list, with_alias: bool):
            ws = set()
            for sd in sd_list:
                if not usable(sd.name):
                    continue
                ws.add(sd.name)
                if with_alias:
                    ent = graph.entities.get(sd.eid)
                    if ent is not None:
                        ws.update(a for a in ent.aliases if usable(a))
            return ws

        def pick(ws):
            hot = [cid for cid in ids if any(w in r.chunks[cid].text for w in ws)]
            base = hot or ids
            return sorted(base, key=lambda cid: -s.grade(r.chunks[cid], names))[:N]

        f5 = sorted(ids, key=lambda cid: -s.grade(r.chunks[cid], names))[:N]
        t1 = pick(words_of(seeds, False))
        t1h = pick(words_of(clean, True))

        print("=" * 82)
        print(f"Q: {q}")
        print(f"  种子={[x.name for x in seeds]}  卫生后={[x.name for x in clean]}")
        for label, idx in (("F5 全池硬排", f5), ("T1 切题(原词)", t1),
                           ("T1h 切题(卫生词)", t1h)):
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
            print(f"  {label:<18} 在场={ps} 关键字={tp}/{len(idx)}  {marks}")

    print("\n=== 汇总（6 查询 × 3 块 = 18）===")
    print(f"{'变体':<20}{'在场':>6}{'关键字':>10}")
    for k, t in tally.items():
        print(f"{k:<20}{t[0]:>6}{t[1]:>6}/{t[2]:<3}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
