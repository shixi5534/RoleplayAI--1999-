"""端到端验证：同一句日常输入，在「有噪声 RAG」和「无 RAG」两种提示词下各生成一次，对比输出。"""
import asyncio
import io
import sys

sys.path.insert(0, 'src')

from roleplay.config import get_settings  # noqa: E402
from roleplay.core.knowledge.factory import build_knowledge_base  # noqa: E402
from roleplay.core.llm.factory import build_llm  # noqa: E402
from roleplay.core.persona_prompt import (  # noqa: E402
    build_roleplay_messages, resolve_knowledge_namespaces,
)
from roleplay.models.character import CharacterCard  # noqa: E402

QS = ["在吗", "今天好累啊"]


async def run_one(llm, card, raw, q, chunks, blocks, prefix):
    msgs = []
    for b in blocks:
        msgs.append({"role": "system", "content": b})
    msgs.append({"role": "user", "content": prefix + "\n\n" + q})
    try:
        out = await llm.generate(messages=msgs, max_tokens=240, temperature=0.6)
        return out
    except TypeError:
        # 兼容不同签名
        try:
            out = await llm.generate(system="\n\n".join(blocks),
                                     user=prefix + "\n\n" + q)
            return out
        except Exception as exc:  # noqa: BLE001
            return "ERR: %r" % (exc,)
    except Exception as exc:  # noqa: BLE001
        return "ERR: %r" % (exc,)


async def main() -> None:
    s = get_settings()
    kb = build_knowledge_base(s)
    llm = build_llm(s)
    raw = io.open('data/characters/wu_ming_zhe.json', encoding='utf-8').read()
    card = CharacterCard.parse_raw_card(raw)
    ns = resolve_knowledge_namespaces(card, "wu_ming_zhe")
    print("LLM:", type(llm).__name__, "| model:", s.llm_model, "\n")

    for q in QS:
        chunks = await kb.asearch(q, top_k=s.top_k, namespaces=ns,
                                  hybrid=s.rag_hybrid,
                                  hybrid_alpha=s.rag_hybrid_alpha,
                                  candidate_mult=s.rag_hybrid_candidates)
        print("=" * 70)
        print("Q:", q, "| RAG 命中", len(chunks), "块")
        for label, ch in (("有噪声RAG", chunks), ("无RAG", [])):
            L = build_roleplay_messages(card_json=None, fallback_prompt=None,
                                        default_card=raw, message=q, chunks=ch,
                                        card=card, emotion='neutral', turn_count=8)
            tot = sum(len(b) for b in L.system_blocks) + len(L.user_prefix)
            print("\n--- %s（提示词 %d 字）---" % (label, tot))
            out = await run_one(llm, card, raw, q, ch,
                               L.system_blocks, L.user_prefix)
            print(out)
        print()


asyncio.run(main())
