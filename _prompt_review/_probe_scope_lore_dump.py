# -*- coding: utf-8 -*-
"""看 B（原卡 scope：lore+events+episodic）下 rag 臂实际注入的正文，
以及三种 scope 下最终 prompt 的长度差。"""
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
    base = json.loads(card_text)

    raw = dict(base)
    raw["knowledge_scope"] = ["lore_wu_ming_zhe", "events", "episodic"]
    card = CharacterCard.model_validate(raw)

    for i, q in enumerate(user_turns, 1):
        req = ChatRequest(session_id="replay", character_card=card_text, message=q)
        rag, profile, plot, graph, cmprag = await orch._gather_context(req, card, "wu_ming_zhe")
        prompt, layers = orch._build_prompt(req, card_text, card, rag, profile, None, plot, graph, cmprag)
        full = "\n\n".join([*layers.system_blocks, layers.user_prefix]) if layers else prompt
        print(f"===== [{i}] {q}  (prompt {len(full)} 字)")
        for c in rag:
            md = c.metadata or {}
            ns = md.get("namespace")
            print(f"  · ns={ns} score={round(c.score,4)} len={len(c.text)}")
            print(f"    {c.text[:150].replace(chr(10),' ')}")
        print()

    await services.aclose()
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
