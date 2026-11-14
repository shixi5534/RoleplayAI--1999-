# -*- coding: utf-8 -*-
"""看最终真正渲染进提示词的 rag 块内容（_filter_chunks + build_rag_context 之后）。"""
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

    for i, q in enumerate(user_turns[:3], 1):
        req = ChatRequest(session_id="replay", character_card=card_text, message=q)
        rag, profile, plot, graph, cmprag = await orch._gather_context(req, card, "wu_ming_zhe")
        prompt, layers = orch._build_prompt(req, card_text, card, rag, profile, None, plot, graph, cmprag)
        blocks = layers.system_blocks if layers else [prompt]
        print(f"===== [{i}] {q}")
        for blk in blocks:
            head = blk.split("\n", 1)[0][:46]
            if "联网" in blk or "资料" in head or "记忆" in head:
                print(f"  --- block {len(blk)} 字 | {head}")
                print("      " + blk[:700].replace("\n", "\n      "))
        print()

    await services.aclose()
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
