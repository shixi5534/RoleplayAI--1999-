# -*- coding: utf-8 -*-
"""怀疑：批 1 把 knowledge_scope 清成 [] 后，检索回退到 DEFAULT_RETRIEVAL_NAMESPACES
（events/web/episodic），于是 lore_wu_ming_zhe（461 块角色资料）不再被检索，
反而把 web（70 条历史网页垃圾）拉了进来。这里做三组对照验证。"""
from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

SESSION = ROOT / "data" / "sessions" / "de0688b5-77b6-4541-b5a8-b478f57f9dcc.json"

SCOPES = {
    "A 现状 []（回退默认 events/web/episodic）": [],
    "B 原卡 lore+events+episodic": ["lore_wu_ming_zhe", "events", "episodic"],
    "C 去掉 web 的默认 events/episodic": ["events", "episodic"],
}


async def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    from roleplay.api.deps import build_orchestrator
    from roleplay.config import get_settings
    from roleplay.core.knowledge.factory import build_services
    from roleplay.core.persona_prompt import resolve_knowledge_namespaces
    from roleplay.models.character import CharacterCard
    from roleplay.models.chat import ChatRequest

    msgs = json.loads(SESSION.read_text(encoding="utf-8"))
    user_turns = [m["content"] for m in msgs if m.get("role") == "user"]

    settings = get_settings()
    services = await asyncio.to_thread(build_services, settings)
    orch = await asyncio.to_thread(build_orchestrator, settings, services)
    card_text = (ROOT / "data" / "characters" / "wu_ming_zhe.json").read_text(encoding="utf-8")
    base = json.loads(card_text)

    for label, scope in SCOPES.items():
        raw = dict(base)
        raw["knowledge_scope"] = scope
        card = CharacterCard.model_validate(raw)
        ns = resolve_knowledge_namespaces(card, "wu_ming_zhe")
        print(f"\n===== {label}")
        print(f"  实际命名空间: {ns}")
        total_web = total_lore = 0
        for i, q in enumerate(user_turns, 1):
            req = ChatRequest(session_id="replay", character_card=card_text, message=q)
            rag, *_ = await orch._gather_context(req, card, "wu_ming_zhe")
            tags = [str((c.metadata or {}).get("namespace") or "?") for c in rag]
            web = sum(1 for t in tags if t.startswith("web"))
            lore = sum(1 for t in tags if t.startswith("lore"))
            ev = sum(1 for t in tags if t.startswith("events"))
            total_web += web
            total_lore += lore
            wchars = sum(len(c.text) for c in rag if str((c.metadata or {}).get("namespace", "")).startswith("web"))
            print(f"  [{i}] rag={len(rag)} web={web}({wchars}字) lore={lore} events={ev}")
        print(f"  → 5 轮合计 web={total_web} 块 / lore={total_lore} 块")

    await services.aclose()
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
