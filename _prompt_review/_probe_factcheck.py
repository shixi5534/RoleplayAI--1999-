"""批 3 事实核查：打印 cmprag 臂实际注入的块（章节/在场/正文），核对回答是否有据。

用法：
    python _prompt_review/_probe_factcheck.py "77号公路那天到底发生了什么？"
    python _prompt_review/_probe_factcheck.py            # 跑默认 4 条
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

DEFAULT_QUERIES = [
    "77号公路那天到底发生了什么？",
    "飞蛾这个代号怎么来的？",
    "暴雨是什么？",
    "康斯坦丁对你来说是什么人？",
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
        print("KB 未加载：", reg.peek())
        return 1

    queries = sys.argv[1:] or DEFAULT_QUERIES
    for q in queries:
        chunks = asyncio.run(asyncio.to_thread(searcher.retrieve, q, names))
        print("#" * 82)
        print("Q:", q, f"| blocks={len(chunks)}")
        for i, c in enumerate(chunks):
            m = c.metadata
            print(
                f"  [{i}] chapter={m.get('chapter_title')} scene={m.get('scene_title')} "
                f"grade={m.get('grade')} score={c.score:.4f} "
                f"speakers={m.get('speakers')}"
            )
            print("      >>>", c.text.replace("\n", " ⏎ ")[:900])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
