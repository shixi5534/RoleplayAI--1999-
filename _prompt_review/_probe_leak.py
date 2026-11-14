"""修正版：用真实签名 system_blocks/user_prefix 跑，验证噪声泄漏与成本。"""
import asyncio
import io
import sys
import time

sys.path.insert(0, 'src')

from roleplay.config import get_settings  # noqa: E402
from roleplay.core.knowledge.factory import build_knowledge_base  # noqa: E402
from roleplay.core.llm.factory import build_llm  # noqa: E402
from roleplay.core.persona_prompt import (  # noqa: E402
    build_roleplay_messages, resolve_knowledge_namespaces,
)
from roleplay.models.character import CharacterCard  # noqa: E402

QS = ["曲娘是谁", "你是谁", "在吗"]


async def gen(llm, blocks, prefix, q):
    t = time.time()
    out = await llm.generate(system="", user=q, system_blocks=blocks,
                            user_prefix=prefix, temperature=0.6)
    return out, time.time() - t


async def main() -> None:
    s = get_settings()
    kb = build_knowledge_base(s)
    llm = build_llm(s)
    raw = io.open('data/characters/wu_ming_zhe.json', encoding='utf-8').read()
    card = CharacterCard.parse_raw_card(raw)
    ns = resolve_knowledge_namespaces(card, "wu_ming_zhe")

    cost = []
    for q in QS:
        chunks = await kb.asearch(q, top_k=s.top_k, namespaces=ns,
                                  hybrid=s.rag_hybrid,
                                  hybrid_alpha=s.rag_hybrid_alpha,
                                  candidate_mult=s.rag_hybrid_candidates)
        print("=" * 72)
        print("Q:", q, "| 命中", len(chunks), "块")
        for c in chunks:
            print("   [%.3f] %s" % (c.score, c.text.strip().replace("\n", " ")[:95]))
        for label, ch in (("有RAG", chunks), ("无RAG", [])):
            L = build_roleplay_messages(card_json=None, fallback_prompt=None,
                                        default_card=raw, message=q, chunks=ch,
                                        card=card, emotion='neutral', turn_count=8)
            tot = sum(len(b) for b in L.system_blocks) + len(L.user_prefix)
            out, dt = await gen(llm, L.system_blocks, L.user_prefix, q)
            cost.append((label, tot, dt, len(out)))
            print("\n  --- %s（%d 字，%.2fs，输出 %d 字）---" % (label, tot, dt, len(out)))
            print("  " + out.replace("\n", "\n  "))
        print()

    print("=" * 72)
    for lab in ("有RAG", "无RAG"):
        g = [x for x in cost if x[0] == lab]
        print("  %s 平均：提示词 %.0f 字 / 耗时 %.2fs / 输出 %.0f 字" % (
            lab, sum(x[1] for x in g) / len(g),
            sum(x[2] for x in g) / len(g), sum(x[3] for x in g) / len(g)))


asyncio.run(main())
