# -*- coding: utf-8 -*-
"""复盘真实聊天记录：这 10 轮里图 RAG 有没有真的注入、注入了什么。"""
from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

SESSION = ROOT / "data" / "sessions" / "de0688b5-77b6-4541-b5a8-b478f57f9dcc.json"


async def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    from roleplay.config import get_settings
    from roleplay.core.knowledge.compendium_adapter import role_names_from_card
    from roleplay.core.knowledge.factory import build_services
    from roleplay.models.character import CharacterCard

    msgs = json.loads(SESSION.read_text(encoding="utf-8"))
    user_turns = [m["content"] for m in msgs if m.get("role") == "user"]

    settings = get_settings()
    services = await asyncio.to_thread(build_services, settings)
    card_text = (ROOT / "data" / "characters" / "wu_ming_zhe.json").read_text(encoding="utf-8")
    card = CharacterCard.model_validate(json.loads(card_text))
    names = role_names_from_card(card)
    searcher = services.compendium.get()

    print(f"角色名变体 {len(names)} 个：{sorted(names)}\n")
    for i, q in enumerate(user_turns, 1):
        out = searcher.retrieve(q, names)
        print(f"[{i}] {q}")
        if not out:
            print("    → cmprag 0 块（门控关门 / 零种子）")
            continue
        print(f"    → cmprag {len(out)} 块")
        for c in out:
            md = c.metadata or {}
            print(
                f"       · {md.get('chapter_title')} / {md.get('scene_title')}"
                f" | grade={md.get('grade')} | score={round(c.score, 4)}"
                f" | {len(c.text)} 字"
            )
            print(f"         {c.text[:90].replace(chr(10), ' ')}")
        print()

    await services.aclose()
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
