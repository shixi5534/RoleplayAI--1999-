"""证明：无关查询也会注入噪声 RAG 块（混合归一化让 0.85 相对门也失效）。"""
import asyncio
import io
import sys

sys.path.insert(0, 'src')

from roleplay.config import get_settings  # noqa: E402
from roleplay.core.knowledge.factory import build_knowledge_base  # noqa: E402
from roleplay.core.persona_prompt import (  # noqa: E402
    build_roleplay_messages, resolve_knowledge_namespaces,
)
from roleplay.models.character import CharacterCard  # noqa: E402


async def main() -> None:
    s = get_settings()
    kb = build_knowledge_base(s)
    raw = io.open('data/characters/wu_ming_zhe.json', encoding='utf-8').read()
    card = CharacterCard.parse_raw_card(raw)
    ns = resolve_knowledge_namespaces(card, "wu_ming_zhe")

    for q in ("我今天什么都做不好", "苹果手机怎么充电"):
        chunks = await kb.asearch(q, top_k=s.top_k, namespaces=ns,
                                  hybrid=s.rag_hybrid,
                                  hybrid_alpha=s.rag_hybrid_alpha,
                                  candidate_mult=s.rag_hybrid_candidates)
        L = build_roleplay_messages(card_json=None, fallback_prompt=None,
                                    default_card=raw, message=q, chunks=chunks,
                                    card=card, emotion='sad', turn_count=8)
        blocks = L.system_blocks
        rag = [b for b in blocks if '你记得的事' in b]
        total = sum(len(b) for b in blocks) + len(L.user_prefix)
        base = sum(len(b) for b in blocks) + len(L.user_prefix)
        # 无 RAG 时
        L0 = build_roleplay_messages(card_json=None, fallback_prompt=None,
                                     default_card=raw, message=q, chunks=[],
                                     card=card, emotion='sad', turn_count=8)
        t0 = sum(len(b) for b in L0.system_blocks) + len(L0.user_prefix)
        print("Q: %s" % q)
        print("   命中 %d 块，RAG 块=%d 字；提示词总量 有RAG=%d 无RAG=%d（噪声占比 %.0f%%）"
              % (len(chunks), len(rag[0]) if rag else 0, total, t0,
                 100.0 * (total - t0) / total))
        for c in chunks:
            print("      [%.3f] %s" % (c.score, c.text.strip().replace("\n", " ")[:70]))
        print()

    print("── .kb_meta.json ──")
    print(io.open('data/knowledge/.kb_meta.json', encoding='utf-8').read())
    print("── plot_semantic 索引 meta ──")
    try:
        import json
        m = json.loads(io.open('data/knowledge/plot_index_wu_ming_zhe.json',
                               encoding='utf-8').read())
        print({k: m[k] for k in list(m)[:10]})
    except Exception as exc:  # noqa: BLE001
        print("ERR", exc)


asyncio.run(main())
