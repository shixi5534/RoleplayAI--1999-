"""量化：日常闲聊（最常见输入）是否也被塞满噪声。"""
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

QS = ["在吗", "你好", "今天好累啊", "哈哈哈", "晚安", "我回来了"]


async def main() -> None:
    s = get_settings()
    kb = build_knowledge_base(s)
    raw = io.open('data/characters/wu_ming_zhe.json', encoding='utf-8').read()
    card = CharacterCard.parse_raw_card(raw)
    ns = resolve_knowledge_namespaces(card, "wu_ming_zhe")

    L0 = build_roleplay_messages(card_json=None, fallback_prompt=None,
                                 default_card=raw, message="在吗", chunks=[],
                                 card=card, emotion='neutral', turn_count=8)
    t0 = sum(len(b) for b in L0.system_blocks) + len(L0.user_prefix)

    print("基线（无 RAG）提示词 = %d 字\n" % t0)
    print("%-10s %-6s %-8s %-8s %s" % ("查询", "命中", "RAG字", "总量", "噪声占比"))
    print("-" * 52)
    for q in QS:
        chunks = await kb.asearch(q, top_k=s.top_k, namespaces=ns,
                                  hybrid=s.rag_hybrid,
                                  hybrid_alpha=s.rag_hybrid_alpha,
                                  candidate_mult=s.rag_hybrid_candidates)
        L = build_roleplay_messages(card_json=None, fallback_prompt=None,
                                    default_card=raw, message=q, chunks=chunks,
                                    card=card, emotion='neutral', turn_count=8)
        tot = sum(len(b) for b in L.system_blocks) + len(L.user_prefix)
        rag = sum(len(b) for b in L.system_blocks if '你记得的事' in b)
        print("%-10s %-6d %-8d %-8d %.0f%%" % (
            q, len(chunks), rag, tot, 100.0 * (tot - t0) / tot))

    print("\n── max_tokens_per_reply 与句数指令的匹配 ──")
    print("max_tokens_per_reply =", s.max_tokens_per_reply)
    print("【本轮长度】最高档 = 3-6 句")
    print("中文 1 字 ≈ 1 token 量级（DeepSeek 分词），240 token ≈ 150-240 汉字")
    print("→ 3-6 句 × 20-40 字 = 60-240 字，恰好顶到上限，长回复有被截断风险")


asyncio.run(main())
