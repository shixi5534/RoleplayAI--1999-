# -*- coding: utf-8 -*-
"""用改卡前的原始卡（_prompt_review/wu_ming_zhe.json.orig-20261023）回放这 5 轮，
与现卡对比：rag 臂来源、prompt 长度。用来确认 web 噪声是不是改卡引入的。"""
from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

SESSION = ROOT / "data" / "sessions" / "de0688b5-77b6-4541-b5a8-b478f57f9dcc.json"
ORIG = ROOT / "_prompt_review" / "wu_ming_zhe.json.orig-20261023"
CUR = ROOT / "data" / "characters" / "wu_ming_zhe.json"


async def run(label: str, card_text: str, orch, turns) -> None:
    from roleplay.models.character import CharacterCard
    from roleplay.models.chat import ChatRequest
    from roleplay.core.persona_prompt import resolve_knowledge_namespaces

    card = CharacterCard.model_validate(json.loads(card_text))
    print(f"\n===== {label}")
    print(f"  knowledge_scope={card.knowledge_scope} → ns={resolve_knowledge_namespaces(card, 'wu_ming_zhe')}")
    for i, q in enumerate(turns, 1):
        req = ChatRequest(session_id="replay", character_card=card_text, message=q)
        rag, profile, plot, graph, cmprag = await orch._gather_context(req, card, "wu_ming_zhe")
        prompt, layers = orch._build_prompt(req, card_text, card, rag, profile, None, plot, graph, cmprag)
        full = "\n\n".join([*layers.system_blocks, layers.user_prefix]) if layers else prompt
        tags = [str((c.metadata or {}).get("namespace") or "?") for c in rag]
        wchars = sum(len(c.text) for c in rag
                     if str((c.metadata or {}).get("namespace", "")).startswith("web"))
        print(f"  [{i}] {q[:22]:<24} rag={tags} web字={wchars} cmprag={len(cmprag)} prompt={len(full)}")


async def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    from roleplay.api.deps import build_orchestrator
    from roleplay.config import get_settings
    from roleplay.core.knowledge.factory import build_services

    msgs = json.loads(SESSION.read_text(encoding="utf-8"))
    turns = [m["content"] for m in msgs if m.get("role") == "user"]

    settings = get_settings()
    services = await asyncio.to_thread(build_services, settings)
    orch = await asyncio.to_thread(build_orchestrator, settings, services)

    await run("改卡前（orig 备份卡）", ORIG.read_text(encoding="utf-8"), orch, turns)
    await run("现状（批 1 改后）", CUR.read_text(encoding="utf-8"), orch, turns)

    await services.aclose()
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
