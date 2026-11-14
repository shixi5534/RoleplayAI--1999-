"""适配器 retrieve() 端到端延迟（含 PPR_MAX_ITER=15 封顶），确认主链路等得起。"""

from __future__ import annotations

import json
import sys
import time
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
    "你还记得我吗？",
    "推荐个电影呗。",
]


def main() -> int:
    from roleplay.core.knowledge.compendium_adapter import (
        CompendiumRegistry,
        role_names_from_card,
    )

    card = CharacterCard.model_validate(json.loads(CARD.read_text(encoding="utf-8")))
    names = role_names_from_card(card)
    reg = CompendiumRegistry("./data/compendium_rag")
    t0 = time.perf_counter()
    s = reg.get()
    print(f"首次加载（进程级一次性）: {(time.perf_counter() - t0) * 1000:.0f}ms")
    if s is None:
        return 1

    lat = []
    for q in QUERIES:
        t = time.perf_counter()
        out = s.retrieve(q, names)
        dt = (time.perf_counter() - t) * 1000
        lat.append(dt)
        print(f"  {q:<24} {len(out)} 块 {dt:7.0f}ms")
    print(f"检索延迟: 均 {sum(lat) / len(lat):.0f}ms / 最大 {max(lat):.0f}ms")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
