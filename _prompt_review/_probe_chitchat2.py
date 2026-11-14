"""看清「在吗」这类日常输入被塞进什么。"""
import asyncio
import io
import sys

sys.path.insert(0, 'src')

from roleplay.config import get_settings  # noqa: E402
from roleplay.core.knowledge.factory import build_knowledge_base  # noqa: E402
from roleplay.core.persona_prompt import resolve_knowledge_namespaces  # noqa: E402
from roleplay.models.character import CharacterCard  # noqa: E402


async def main() -> None:
    s = get_settings()
    kb = build_knowledge_base(s)
    card = CharacterCard.parse_raw_card(
        io.open('data/characters/wu_ming_zhe.json', encoding='utf-8').read()
    )
    ns = resolve_knowledge_namespaces(card, "wu_ming_zhe")

    for q in ("在吗", "晚安", "今天好累啊"):
        chunks = await kb.asearch(q, top_k=s.top_k, namespaces=ns,
                                  hybrid=s.rag_hybrid,
                                  hybrid_alpha=s.rag_hybrid_alpha,
                                  candidate_mult=s.rag_hybrid_candidates)
        print("=" * 70)
        print("Q:", q)
        for c in chunks:
            print("\n  [%.3f] %d 字" % (c.score, len(c.text)))
            print("  " + c.text.strip().replace("\n", "\n  ")[:420])
        print()


asyncio.run(main())
