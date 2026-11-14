# -*- coding: utf-8 -*-
"""确认 scope 改成 events+episodic 后，世界观类问题是否仍被图 RAG / 关系图谱覆盖。"""
from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

CARD = ROOT / "data" / "characters" / "wu_ming_zhe.json"
QS = [
    "维尔汀是谁？",
    "康斯坦丁对你来说是什么人？",
    "77号公路那天到底发生了什么？",
    "飞蛾这个代号怎么来的？",
    "暴雨是什么？",
    "圣洛夫基金会是什么组织？",
    "你还记得我吗？",
    "推荐个电影呗。",
]


async def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    from roleplay.api.deps import build_orchestrator
    from roleplay.config import get_settings
    from roleplay.core.knowledge.factory import build_services
    from roleplay.models.character import CharacterCard
    from roleplay.models.chat import ChatRequest

    settings = get_settings()
    services = await asyncio.to_thread(build_services, settings)
    orch = await asyncio.to_thread(build_orchestrator, settings, services)
    card_text = CARD.read_text(encoding="utf-8")
    card = CharacterCard.model_validate(json.loads(card_text))
    print(f"knowledge_scope={card.knowledge_scope}\n")

    print(f"{'问题':<22}{'rag':<5}{'graph':<7}{'cmprag':<8}{'prompt':<8}")
    for q in QS:
        req = ChatRequest(session_id="probe", character_card=card_text, message=q)
        rag, profile, plot, graph, cmprag = await orch._gather_context(req, card, "wu_ming_zhe")
        prompt, layers = orch._build_prompt(req, card_text, card, rag, profile, None, plot, graph, cmprag)
        full = "\n\n".join([*layers.system_blocks, layers.user_prefix]) if layers else prompt
        print(f"{q[:20]:<22}{len(rag):<5}{len(graph):<7}{len(cmprag):<8}{len(full):<8}")
        if cmprag:
            print(f"    cmprag 章节: {[c.metadata.get('chapter_title') for c in cmprag]}"
                  f" grades={[c.metadata.get('grade') for c in cmprag]}")
        if graph:
            print(f"    graph 实体: {[ (c.metadata or {}).get('edge','')[:40] for c in graph][:2]}")

    await services.aclose()
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
