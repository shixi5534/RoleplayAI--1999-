"""修正版：验证 character_book 与 RAG 双事实源冲突。"""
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

QS = ["你是谁", "康斯坦丁对你来说是什么人？", "你杀过人吗"]


async def main() -> None:
    s = get_settings()
    kb = build_knowledge_base(s)
    raw = io.open('data/characters/wu_ming_zhe.json', encoding='utf-8').read()
    card = CharacterCard.parse_raw_card(raw)
    ns = resolve_knowledge_namespaces(card, "wu_ming_zhe")

    entries = (card.character_book or {})
    if isinstance(entries, dict):
        entries = entries.get("entries", [])
    print("character_book 条目 %d 条" % len(entries))
    for i, e in enumerate(entries):
        print("  [%d] keys=%s | %d 字" % (i, e.get("keys"), len(e.get("content", ""))))
    print()

    for q in QS:
        chunks = await kb.asearch(q, top_k=s.top_k, namespaces=ns,
                                  hybrid=s.rag_hybrid,
                                  hybrid_alpha=s.rag_hybrid_alpha,
                                  candidate_mult=s.rag_hybrid_candidates)
        L = build_roleplay_messages(card_json=None, fallback_prompt=None,
                                    default_card=raw, message=q, chunks=chunks,
                                    card=card, emotion='neutral', turn_count=8)
        full = "\n".join(L.system_blocks) + "\n" + L.user_prefix
        has_book = '【角色设定补充】' in full
        has_rag = '你记得的事' in full
        print("Q: %-22s  character_book=%-5s  RAG=%-5s  chunks=%d"
              % (q, has_book, has_rag, len(chunks)))
        if has_book and has_rag:
            print("   ⚠ 双事实源同时注入 → RAG 头部「唯一事实来源」措辞不成立")
            print("     顺序：设定补充@%d  RAG@%d  → 设定补充在前"
                  % (full.find('【角色设定补充】'), full.find('你记得的事')))
        print()

    print("── 具体冲突：问「你是谁」时两源都说名字 ──")
    q = "你是谁"
    chunks = await kb.asearch(q, top_k=s.top_k, namespaces=ns, hybrid=s.rag_hybrid,
                              hybrid_alpha=s.rag_hybrid_alpha,
                              candidate_mult=s.rag_hybrid_candidates)
    L = build_roleplay_messages(card_json=None, fallback_prompt=None,
                                default_card=raw, message=q, chunks=chunks,
                                card=card, emotion='neutral', turn_count=8)
    for i, b in enumerate(L.system_blocks):
        for tag in ('【角色设定补充】', '你记得的事'):
            if tag in b:
                j = b.find(tag)
                print("\n  block%d 的 %s:\n    %s" % (
                    i + 1, tag, b[j:j + 220].replace("\n", " ")))

    io.open('_prompt_review/_dualsource_render.txt', 'w', encoding='utf-8').write(
        "\n".join(L.system_blocks) + "\n\n==USER PREFIX==\n" + L.user_prefix)
    print("\n完整渲染已写 _prompt_review/_dualsource_render.txt")


asyncio.run(main())
