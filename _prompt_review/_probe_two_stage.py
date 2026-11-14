"""批 3 重排定稿候选：两级排序 —— 先「切题」，再「在场」。

背景（_probe_topic_grade.py 实测）：
  - 77号公路：全语料仅 8 块提到它，7 块 grade=0、1 块 grade=1。
    即「讲这条公路的场景里她几乎从不在场」。
  - 康斯坦丁：全语料 64 块提到，58 块 grade=0。
  故 grade 当硬主键时，必然把切题块全部挤掉 -> 注入无关块 -> 模型用先验编造。

设计：切题（topic）是一道门，在场（grade）只在切题块内部做排序。
  1) pool = rrf_fuse(graph, mention)[:POOL]
  2) topic(c) = 1 若正文含任一「种子实体名或其别名」字面
  3) 若 pool 内存在切题块：只在切题块里排（-grade, rrf 原序），取前 N
     否则（模型无法从原文得到任何依据）：仍按 (-grade, 原序) 取前 N，由块头
     的「你当时不在场，只能当作听来的讲」兜住
  4) 分数按最终名次映射 0.6–1.0（保证不被 _filter_chunks 的 0.85 相对门砍掉）

对比变体：
  T1 切题门 + 场内在场排序（本方案）
  T2 切题门 + 场内纯 RRF（不看在场的对照）
  F5 现行（全池 grade 硬排）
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

    tally = {"T1 切题→在场": [0, 0, 0, 0], "T2 切题→RRF": [0, 0, 0, 0],
             "F5 全池硬排": [0, 0, 0, 0]}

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

        # 切题：正文含种子实体名或其任一别名
        topical_words = set()
        for sd in seeds:
            topical_words.add(sd.name)
            ent = graph.entities.get(sd.eid)
            if ent is not None:
                topical_words.update(a for a in ent.aliases if a)
        topical = [any(w and w in c.text for w in topical_words) for c in chunks]

        idx_all = list(range(len(chunks)))
        idx_topic = [i for i in idx_all if topical[i]]
        t1 = sorted(idx_topic, key=lambda i: (-grades[i], i))[:N] if idx_topic else \
            sorted(idx_all, key=lambda i: (-grades[i], i))[:N]
        t2 = idx_topic[:N] if idx_topic else idx_all[:N]
        f5 = sorted(idx_all, key=lambda i: (-grades[i], i))[:N]

        print("=" * 80)
        print(f"Q: {q}  切题块在 pool 内 {len(idx_topic)}/{len(chunks)}")
        for label, idx, key in (
            ("T1 切题→在场", t1, "T1 切题→在场"),
            ("T2 切题→RRF", t2, "T2 切题→RRF"),
            ("F5 全池硬排", f5, "F5 全池硬排"),
        ):
            ps = sum(1 for i in idx if grades[i] >= 1)
            tp = sum(1 for i in idx if any(k in chunks[i].text for k in keys))
            tv = sum(1 for i in idx if topical[i])
            t = tally[key]
            t[0] += ps
            t[1] += tv
            t[2] += tp
            t[3] += len(idx)
            marks = " ".join(
                f"{'T' if topical[i] else 'x'}{'P' if grades[i] >= 1 else '-'}"
                f"{grades[i]}@{chunks[i].chapter_title[:6]}"
                for i in idx
            )
            print(f"  {label:<12} 在场={ps} 切题={tv} 关键字={tp}/{len(idx)}  {marks}")

    print("\n=== 汇总（6 查询 × 3 块 = 18）===")
    print(f"{'变体':<14}{'在场':>6}{'切题':>6}{'关键字':>8}{'切题率':>9}")
    for k, t in tally.items():
        print(f"{k:<14}{t[0]:>6}{t[1]:>6}{t[2]:>5}/{t[3]:<3}{t[1] / t[3]:>9.1%}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
