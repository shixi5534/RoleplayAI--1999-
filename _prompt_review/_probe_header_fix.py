# -*- coding: utf-8 -*-
"""只重测「示例泄漏」受影响的两条查询，验证块头改法是否奏效。

检查两个词：`扇子` / `拿稳`（旧示例里的具象内容）。它们**不应**出现在注入块里，
改块头前模型却照搬了。改后重跑，看回答里是否还出现。
"""
from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

QUERIES = ["康斯坦丁对你来说是什么人？", "飞蛾这个代号怎么来的？"]
LEAK_WORDS = ["扇子", "拿稳"]


async def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    from roleplay.config import get_settings
    from roleplay.core.knowledge.compendium_adapter import (
        CompendiumRegistry,
        role_names_from_card,
    )
    from roleplay.core.persona_prompt import build_cmprag_context
    from roleplay.models.character import CharacterCard

    settings = get_settings()
    card = CharacterCard.model_validate(
        json.loads(
            (ROOT / "data" / "characters" / "wu_ming_zhe.json").read_text(
                encoding="utf-8"
            )
        )
    )
    names = role_names_from_card(card)
    header = (card.prompt_config or {}).get("header_templates", {}).get("cmprag")
    reg = CompendiumRegistry(settings.compendium_dir, max_chunks=3)
    searcher = reg.get()
    if searcher is None:
        print("[error] 注册表加载失败")
        return 1

    base = (settings.llm_base_url or "").replace("7863", "7864")
    api_key = settings.llm_api_key or ""
    results = []
    for q in QUERIES:
        chunks = await asyncio.to_thread(searcher.retrieve, q, names)
        block = build_cmprag_context(chunks, max_chars=2800, header=header)
        injected = "\n".join(c.text for c in chunks)
        payload = {
            "model": settings.llm_model,
            "messages": [
                {"role": "system", "content": card.system_prompt or "你是无名者。"},
                {
                    "role": "user",
                    "content": f"{block}\n\n（对方说：{q}）",
                },
            ],
            "temperature": 0.6,
            "max_tokens": 1200,
        }
        import httpx

        async with httpx.AsyncClient(timeout=180.0) as cli:
            r = await cli.post(
                f"{base}/chat/completions",
                json=payload,
                headers={"Authorization": f"Bearer {api_key}"} if api_key else {},
            )
            r.raise_for_status()
            data = r.json()
        answer = (data["choices"][0]["message"].get("content") or "").strip()
        leaks = [w for w in LEAK_WORDS if w in answer and w not in injected]
        results.append(
            {"query": q, "answer": answer, "injected_has_leakword": [
                w for w in LEAK_WORDS if w in injected
            ], "answer_leaks": leaks}
        )
        print("=" * 70)
        print("Q:", q)
        print("注入块含泄漏词:", results[-1]["injected_has_leakword"] or "无")
        print("回答里凭空出现的泄漏词:", leaks or "无 ✓")
        print(answer[:600])
        print()

    out = ROOT / "_prompt_review" / "_probe_header_fix.json"
    out.write_text(
        json.dumps({"base_url": base, "results": results}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    total = sum(len(r["answer_leaks"]) for r in results)
    print(f"[summary] 泄漏词总计 {total}（0 = 修复生效）")
    return 0 if total == 0 else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
