# -*- coding: utf-8 -*-
"""复盘真实聊天：五路分别注入了什么，以及最终提示词有多长。"""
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

    print(f"开关: plot={orch._plot_enabled} graph={orch._graph_enabled} cmprag={orch._compendium_enabled}\n")

    for i, q in enumerate(user_turns, 1):
        req = ChatRequest(session_id="replay", character_card=card_text, message=q)
        rag, profile, plot, graph, cmprag = await orch._gather_context(req, card, "wu_ming_zhe")
        prompt, layers = orch._build_prompt(req, card_text, card, rag, profile, None, plot, graph, cmprag)
        if layers:
            full = "\n\n".join([*layers.system_blocks, layers.user_prefix])
            nblk = len(layers.system_blocks)
        else:
            full, nblk = prompt, 1
        print(f"[{i}] {q}")
        print(
            f"    rag={len(rag)} profile={len(profile)} plot={len(plot)} "
            f"graph={len(graph)} cmprag={len(cmprag)} | blocks={nblk} prompt={len(full)} 字"
        )
        # 各臂的来源分布，便于判断注入了什么
        for label, chunks in (("rag", rag), ("graph", graph)):
            if chunks:
                tags = [(c.metadata or {}).get("namespace") or (c.metadata or {}).get("chapter_title")
                        or (c.metadata or {}).get("section") or "?" for c in chunks]
                print(f"      {label}: {tags}")
        print()

    await services.aclose()
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
