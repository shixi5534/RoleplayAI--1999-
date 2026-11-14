"""决定性测试：现用卡 vs 完整版优化卡，同一批输入，端到端对比输出质量。"""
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

CASES = [
    ("在吗", "neutral"),
    ("今天好累啊", "sad"),
    ("你到底是谁？", "confused"),
    ("你杀过人吗", "angry"),
    ("推荐点好玩的", "neutral"),
    ("康斯坦丁对你来说是什么人？", "neutral"),
]

CARDS = [
    ('data/characters/wu_ming_zhe.json', '现用'),
    ('_prompt_review/wu_ming_zhe.optimized.json', '完整版'),
    ('_prompt_review/wu_ming_zhe.lean.json', '精简版'),
]


async def main() -> None:
    s = get_settings()
    kb = build_knowledge_base(s)
    llm = build_llm(s)

    loaded = []
    for path, label in CARDS:
        raw = io.open(path, encoding='utf-8').read()
        card = CharacterCard.parse_raw_card(raw)
        loaded.append((label, raw, card,
                       resolve_knowledge_namespaces(card, "wu_ming_zhe")))

    for q, emo in CASES:
        print("=" * 74)
        print("Q: %s   (emotion=%s)" % (q, emo))
        for label, raw, card, ns in loaded:
            chunks = await kb.asearch(q, top_k=s.top_k, namespaces=ns,
                                      hybrid=s.rag_hybrid,
                                      hybrid_alpha=s.rag_hybrid_alpha,
                                      candidate_mult=s.rag_hybrid_candidates)
            L = build_roleplay_messages(card_json=None, fallback_prompt=None,
                                        default_card=raw, message=q, chunks=chunks,
                                        card=card, emotion=emo, turn_count=8)
            tot = sum(len(b) for b in L.system_blocks) + len(L.user_prefix)
            t = time.time()
            out = await llm.generate(system="", user=q,
                                    system_blocks=L.system_blocks,
                                    user_prefix=L.user_prefix,
                                    temperature=0.6)
            dt = time.time() - t
            print("\n  【%s】提示词 %d 字 / %.2fs / 输出 %d 字"
                  % (label, tot, dt, len(out)))
            print("  " + out.replace("\n", "\n  "))
        print()


asyncio.run(main())
