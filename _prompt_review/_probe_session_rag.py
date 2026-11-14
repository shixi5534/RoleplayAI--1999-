# -*- coding: utf-8 -*-
"""看清楚真实聊天里 rag 臂注入了什么正文——这段聊天 cmprag 全程没触发，
但 rag 臂仍然注入了 6 块（含 3 块 web），需要确认它们到底是什么、有没有害。"""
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
    from roleplay.api.deps import build_orchestrator
    from roleplay.config import get_settings
    from roleplay.core.knowledge.factory import build_services
    from roleplay.models.character import CharacterCard
    from roleplay.models.chat import ChatRequest

    msgs = json.loads(SESSION.read_text(encoding="utf-8"))
    user_turns = [m["content"] for m in msgs if m.get("role") == "user"]

    settings = get_settings()
    services = await asyncio.to_thread(build_services, settings)
    orch = await asyncio.to_thread(build_orchestrator, settings, services)
    card_text = (ROOT / "data" / "characters" / "wu_ming_zhe.json").read_text(encoding="utf-8")
    card = CharacterCard.model_validate(json.loads(card_text))

    q = user_turns[2]  # 「不要，这么说可以不，明天要体测的」——信息量最大的一轮
    req = ChatRequest(session_id="replay", character_card=card_text, message=q)
    rag, _, _, _, _ = await orch._gather_context(req, card, "wu_ming_zhe")
    print(f"查询：{q}\nrag={len(rag)} 块\n")
    for i, c in enumerate(rag, 1):
        md = c.metadata or {}
        print(f"--- [{i}] ns={md.get('namespace')} section={md.get('section')} score={round(c.score,4)} len={len(c.text)}")
        print("   ", c.text[:260].replace("\n", " "))
        print()

    await services.aclose()
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
