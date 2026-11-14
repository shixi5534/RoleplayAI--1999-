"""秩稳定性：max_iter 从 50 降到 10/15，最终 3 块是否逐块一致？
另用 12 条查询（含更多实体类型）扩大样本，避免只凭 6 条下结论。
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from roleplay.models.character import CharacterCard  # noqa: E402

CARD = ROOT / "data" / "characters" / "wu_ming_zhe.json"

QUERIES = [
    "维尔汀是谁？",
    "康斯坦丁对你来说是什么人？",
    "77号公路那天到底发生了什么？",
    "飞蛾这个代号怎么来的？",
    "暴雨是什么？",
    "圣洛夫基金会是什么组织？",
    "露西在哪？",
    "什么是神秘学家？",
    "卡卡尼亚怎么样？",
    "阿德勒·霍夫曼是谁？",
    "牙仙精灵是什么？",
    "自由海风号是什么船？",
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

    def head_for(q: str, iters: int) -> tuple[str, ...]:
        seeds = s.gate_seeds(q)
        words = [x.name for x in seeds if usable(x.name)]
        if not words:
            return ()
        merged = [*seeds, *s._role_seeds(names)]
        g, _ = r.graph_channel(merged, damping=cfg.ppr_damping, max_iter=iters,
                               max_edges=s.graph_max_edges)
        m = r.mention_channel(merged, per_entity=3)
        pool = r.rrf_fuse({"graph": g, "mention": m}, k=cfg.rrf_k, top_n=POOL)
        ids = [e.chunk_id for e in pool]
        chan = {}
        for cid, sc in g.items():
            chan[cid] = max(chan.get(cid, 0.0), sc)
        for cid, sc in m.items():
            chan[cid] = max(chan.get(cid, 0.0), sc)
        topical = [c.chunk_id for c in s.kb.chunks if any(w in c.text for w in words)]
        if len(topical) > CAP:
            topical.sort(key=lambda cid: (-chan.get(cid, 0.0), order_idx[cid]))
            topical = topical[:CAP]
        gr = {cid: s.grade(r.chunks[cid], names) for cid in set(topical) | set(ids)}
        return tuple(sorted(
            topical or ids, key=lambda cid: (-gr[cid], -chan.get(cid, 0.0), order_idx[cid])
        )[:N])

    for iters in (25, 15, 10, 5):
        same = 0
        diff = []
        for q in QUERIES:
            a, b = head_for(q, 50), head_for(q, iters)
            if a == b:
                same += 1
            else:
                diff.append((q, len(a), len(b)))
        print(f"max_iter={iters:<3} 与 50 轮结果一致: {same}/{len(QUERIES)}")
        for d in diff:
            print(f"   差异: {d[0]} (50轮={d[1]}块, {iters}轮={d[2]}块)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
