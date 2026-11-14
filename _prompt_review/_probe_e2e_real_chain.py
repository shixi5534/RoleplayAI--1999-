# -*- coding: utf-8 -*-
"""正式链路端到端验证：走 build_services + build_orchestrator 真实装配，
不手工拼装任何东西。

验证点：
1. services.compendium / services.graph_registry 是否真的建起来了
2. _gather_context 是否真的走 5 路（cmprag 有块、plot 恒空）
3. _build_prompt 产出的 prompt 是否含 cmprag 块头与来源标签
4. 门控查询是否零注入
"""
from __future__ import annotations

import asyncio
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

QUERIES = [
    "康斯坦丁对你来说是什么人？",
    "77号公路那天到底发生了什么？",
    "推荐个电影呗。",
]


async def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    from roleplay.api.deps import build_orchestrator
    from roleplay.config import get_settings
    from roleplay.core.knowledge.factory import build_services

    settings = get_settings()
    print("=== 1. 装配 ===")
    services = await asyncio.to_thread(build_services, settings)
    print(f"  plot_graph      = {type(services.plot_graph).__name__ if services.plot_graph else None}")
    print(f"  graph_registry  = {type(services.graph_registry).__name__ if services.graph_registry else None}")
    print(f"  compendium      = {type(services.compendium).__name__ if services.compendium else None}")
    if services.compendium is not None:
        print(f"  compendium.peek = {services.compendium.peek()}")

    orch = await asyncio.to_thread(build_orchestrator, settings, services)
    print(f"  orchestrator    = {type(orch).__name__}")
    print(f"  _plot_enabled      = {orch._plot_enabled}")
    print(f"  _graph_enabled     = {orch._graph_enabled}")
    print(f"  _compendium_enabled= {orch._compendium_enabled}")
    print(f"  cmprag 预算        = {orch._compendium_context_max_chars} 字")

    card_text = (ROOT / "data" / "characters" / "wu_ming_zhe.json").read_text(
        encoding="utf-8"
    )

    print("\n=== 2. 真实 _gather_context（5 路） ===")
    import json

    from roleplay.models.character import CharacterCard
    from roleplay.models.chat import ChatRequest

    card_obj = CharacterCard.model_validate(json.loads(card_text))
    for q in QUERIES:
        req = ChatRequest(
            session_id="probe-e2e",
            character_card=card_text,
            message=q,
        )
        rag, profile, plot, graph, cmprag = await orch._gather_context(
            req, card_obj, "wu_ming_zhe"
        )
        print(
            f"  Q={q[:20]:<22} rag={len(rag)} profile={len(profile)} "
            f"plot={len(plot)} graph={len(graph)} cmprag={len(cmprag)}"
        )
        if cmprag:
            print(
                f"      grades={[c.metadata.get('grade') for c in cmprag]} "
                f"scores={[round(c.score, 4) for c in cmprag]}"
            )

    print("\n=== 3. 真实 _build_prompt ===")
    q = QUERIES[0]
    req = ChatRequest(session_id="probe-e2e", character_card=card_text, message=q)
    rag, profile, plot, graph, cmprag = await orch._gather_context(req, card_obj, "wu_ming_zhe")
    prompt, layers = orch._build_prompt(
        req, card_text, card_obj, rag, profile, None, plot, graph, cmprag
    )
    print(f"  prompt 长度 = {len(prompt)}")
    print(f"  layers      = {'有' if layers else '无（单 system 字符串路径）'}")
    # message_layering 开启时，_build_prompt 返回的 prompt 只是 system_blocks[0]（人设），
    # 上下文块在 layers.system_blocks 里，尾部指令在 layers.user_prefix 里。
    if layers:
        full = "\n\n".join([*layers.system_blocks, layers.user_prefix])
        print(f"  system_blocks 数 = {len(layers.system_blocks)}，拼接后总长 = {len(full)}")
        for i, blk in enumerate(layers.system_blocks):
            head = blk.split("\n", 1)[0][:40]
            print(f"    block[{i}] {len(blk):>5} 字 | {head}")
    else:
        full = prompt
    checks = {
        "含 cmprag 块头": "【你亲历过的场景（剧本原文片段）】" in full,
        "含来源标签": "（亲历场景" in full,
        "含 graph 块头": "关系脉络" in full,
        "人设非默认": "乐于助人的私人助手" not in full,
    }
    for k, v in checks.items():
        print(f"  {'[OK]' if v else '[!!]'} {k}: {v}")

    print("\n=== 4. 门控（推荐个电影呗） ===")
    req2 = ChatRequest(session_id="probe-e2e", character_card=card_text, message=QUERIES[2])
    _, _, _, _, cmprag2 = await orch._gather_context(req2, card_obj, "wu_ming_zhe")
    print(f"  cmprag 块数 = {len(cmprag2)}（应为 0）")

    await services.aclose()
    print("\n[DONE]")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
