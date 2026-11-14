"""批 3 专题相关性核查：在场率上去了，但「块是否真的在讲你问的那件事」需要单独量。

对每条查询取关键词（查询中的实体名），检查 cmprag 各块正文是否真的包含它。
同时对比 cmprag 与 vector 臂的「主题命中」差异。

用法：
    python _prompt_review/_probe_topical.py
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

# (查询, 主题关键词列表) —— 关键词取该查询真正在问的那个东西
CASES = [
    ("维尔汀是谁？", ["维尔汀"]),
    ("康斯坦丁对你来说是什么人？", ["康斯坦丁"]),
    ("77号公路那天到底发生了什么？", ["77号公路", "公路"]),
    ("飞蛾这个代号怎么来的？", ["飞蛾"]),
    ("暴雨是什么？", ["暴雨"]),
    ("圣洛夫基金会是什么组织？", ["圣洛夫", "基金会"]),
]


def main() -> int:
    from roleplay.core.knowledge.compendium_adapter import (
        CompendiumRegistry,
        role_names_from_card,
    )

    card = CharacterCard.model_validate(json.loads(CARD.read_text(encoding="utf-8")))
    names = role_names_from_card(card)
    reg = CompendiumRegistry("./data/compendium_rag", max_chunks=3, rerank_pool=24)
    searcher = reg.get()
    if searcher is None:
        print("KB 未加载")
        return 1

    rows = []
    for q, keys in CASES:
        chunks = asyncio.run(asyncio.to_thread(searcher.retrieve, q, names))
        hits = []
        for c in chunks:
            hit = any(k in c.text for k in keys)
            hits.append("Y" if hit else ".")
        topical = sum(1 for h in hits if h == "Y")
        rows.append((q, topical, len(chunks), "".join(hits)))
        print("#" * 74)
        print(f"Q: {q}  主题命中 {topical}/{len(chunks)}  [{''.join(hits)}]")
        for i, c in enumerate(chunks):
            m = c.metadata
            mark = "O" if any(k in c.text for k in keys) else "x"
            print(
                f"  {mark} [{i}] {m.get('chapter_title')} grade={m.get('grade')} "
                f"keys={keys}"
            )

    print("\n=== 汇总 ===")
    tot_hit = sum(r[1] for r in rows)
    tot = sum(r[2] for r in rows)
    print(f"主题命中率 {tot_hit}/{tot} = {tot_hit / tot:.1%}")
    for q, t, n, h in rows:
        print(f"  {q}: {t}/{n} [{h}]")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
