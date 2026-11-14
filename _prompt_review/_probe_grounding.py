"""核查回答里的事实是否真的出自注入的块（防「在场率很高但内容是编的」）。

对 77号公路 这条：注入的块是 复乐园 / 疯癫与文明×2（刘不提 77号公路）。
但模型答「那天死了一个女孩，叫凯拉」。
-> 检查「凯拉」是否出现在注入块里；若不在，说明模型用的是人设先验，
   这正是 cmprag 块头明令禁止的行为（「只能讲片段里谁说了什么」）。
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


def main() -> int:
    from roleplay.core.knowledge.compendium_adapter import (
        CompendiumRegistry,
        role_names_from_card,
    )

    card = CharacterCard.model_validate(json.loads(CARD.read_text(encoding="utf-8")))
    names = role_names_from_card(card)
    reg = CompendiumRegistry("./data/compendium_rag", max_chunks=3, rerank_pool=24)
    s = reg.get()
    if s is None:
        return 1

    checks = [
        ("77号公路那天到底发生了什么？", ["凯拉", "77号公路", "女孩", "名字"]),
        ("飞蛾这个代号怎么来的？", ["飞蛾", "光", "代号"]),
        ("暴雨是什么？", ["暴雨", "手术", "倒"]),
        ("康斯坦丁对你来说是什么人？", ["康斯坦丁", "扇子", "拿稳", "养"]),
    ]
    for q, facts in checks:
        chunks = asyncio.run(asyncio.to_thread(s.retrieve, q, names))
        blob = "\n".join(c.text for c in chunks)
        print("=" * 74)
        print("Q:", q, f"blocks={len(chunks)}")
        for f in facts:
            print(f"  {'O' if f in blob else 'x'} 「{f}」 in injected blocks")
        print(f"  注入块章节: {[c.metadata.get('chapter_title') for c in chunks]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
