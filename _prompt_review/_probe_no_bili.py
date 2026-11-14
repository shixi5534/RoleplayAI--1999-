# -*- coding: utf-8 -*-
"""线上服务的真实提示词体检：确认 lore（含 92 块 B 站转写）与 web 都不再进入上下文，
只保留长期记忆 + 图 RAG + 关系图谱。"""
from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

CARD = ROOT / "data" / "characters" / "wu_ming_zhe.json"
QS = ["晚上好", "维尔汀是谁？", "康斯坦丁对你来说是什么人？", "77号公路那天到底发生了什么？", "推荐个电影呗。"]

BAD = ("bilibili", "B站", "UP主", "万年历", "黄历", "汉语国学", "字的笔顺", "儒略日")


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

    all_ok = True
    for q in QS:
        req = ChatRequest(session_id="probe", character_card=card_text, message=q)
        rag, profile, plot, graph, cmprag = await orch._gather_context(req, card, "wu_ming_zhe")
        prompt, layers = orch._build_prompt(req, card_text, card, rag, profile, None, plot, graph, cmprag)
        full = "\n\n".join([*layers.system_blocks, layers.user_prefix]) if layers else prompt

        ns = sorted({str((c.metadata or {}).get("namespace") or "?") for c in rag})
        hits = [w for w in BAD if w in full]
        ok = not hits
        all_ok &= ok
        print(f"{'[OK] ' if ok else '[!!] '}{q}")
        print(f"     rag={len(rag)} ns={ns} graph={len(graph)} cmprag={len(cmprag)} prompt={len(full)} 字")
        if hits:
            print(f"     ⚠ 命中脏词: {hits}")
        if cmprag:
            print(f"     cmprag 章节: {[c.metadata.get('chapter_title') for c in cmprag]}")

    print(f"\n{'全部干净：没有 B 站转写 / 网页垃圾进入提示词' if all_ok else '仍有脏数据进入提示词'}")
    await services.aclose()
    return 0 if all_ok else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
