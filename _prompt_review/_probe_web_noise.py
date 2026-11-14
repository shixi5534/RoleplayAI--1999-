# -*- coding: utf-8 -*-
"""量化 rag 臂里 web 噪声占多少字，以及它们在分数上是不是压过了人设记忆。"""
from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

SESSION = ROOT / "data" / "sessions" / "de0688b5-77b6-4541-b5a8-b478f57f9dcc.json"

# build_rag_context 里每条前面会加「（来源标签）」，按块正文长度估算占比更稳
def split(rag):
    web = [c for c in rag if str((c.metadata or {}).get("namespace", "")).startswith("web")]
    other = [c for c in rag if c not in web]
    return web, other


async def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    from roleplay.api.deps import build_orchestrator
    from roleplay.config import get_settings
    from roleplay.core.knowledge.factory import build_services
    from roleplay.core.persona_prompt import build_rag_context
    from roleplay.models.character import CharacterCard
    from roleplay.models.chat import ChatRequest

    msgs = json.loads(SESSION.read_text(encoding="utf-8"))
    user_turns = [m["content"] for m in msgs if m.get("role") == "user"]

    settings = get_settings()
    services = await asyncio.to_thread(build_services, settings)
    orch = await asyncio.to_thread(build_orchestrator, settings, services)
    card_text = (ROOT / "data" / "characters" / "wu_ming_zhe.json").read_text(encoding="utf-8")
    card = CharacterCard.model_validate(json.loads(card_text))

    print(f"enable_web={settings.enable_web} web_top_k={getattr(settings,'web_top_k','?')} top_k={settings.top_k}\n")
    print(f"{'轮':<3}{'web块':<6}{'web字':<7}{'记忆块':<7}{'记忆字':<7}{'web最高分':<10}{'记忆最高分':<10}")
    for i, q in enumerate(user_turns, 1):
        req = ChatRequest(session_id="replay", character_card=card_text, message=q)
        rag, *_ = await orch._gather_context(req, card, "wu_ming_zhe")
        web, other = split(rag)
        wc = sum(len(c.text) for c in web)
        oc = sum(len(c.text) for c in other)
        ws = max((c.score for c in web), default=0.0)
        os_ = max((c.score for c in other), default=0.0)
        print(f"{i:<3}{len(web):<6}{wc:<7}{len(other):<7}{oc:<7}{ws:<10.4f}{os_:<10.4f}")

    # 顺带看看只有记忆没有 web 时 rag 块长什么样（模拟把 web 从命名空间里摘掉）
    print("\n--- 若剔除 web 命名空间（同一轮）")
    q = user_turns[2]
    req = ChatRequest(session_id="replay", character_card=card_text, message=q)
    rag, *_ = await orch._gather_context(req, card, "wu_ming_zhe")
    _, other = split(rag)
    print(build_rag_context(other, max_chars=3200)[:600])

    await services.aclose()
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
