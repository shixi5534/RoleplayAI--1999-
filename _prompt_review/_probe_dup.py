"""检查 RAG 头部与 post_history 的指令重复，以及三处「不要编造」的冗余。"""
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

Q = "康斯坦丁对你来说是什么人？"


async def main() -> None:
    s = get_settings()
    kb = build_knowledge_base(s)
    for path, label in (('data/characters/wu_ming_zhe.json', '现用'),
                        ('_prompt_review/wu_ming_zhe.optimized.json', '完整版')):
        raw = io.open(path, encoding='utf-8').read()
        card = CharacterCard.parse_raw_card(raw)
        ns = resolve_knowledge_namespaces(card, "wu_ming_zhe")
        chunks = await kb.asearch(Q, top_k=s.top_k, namespaces=ns,
                                  hybrid=s.rag_hybrid,
                                  hybrid_alpha=s.rag_hybrid_alpha,
                                  candidate_mult=s.rag_hybrid_candidates)
        L = build_roleplay_messages(card_json=None, fallback_prompt=None,
                                    default_card=raw, message=Q, chunks=chunks,
                                    card=card, emotion='neutral', turn_count=8)
        full = "\n".join(L.system_blocks) + "\n" + L.user_prefix
        print("=" * 60)
        print(label, "总计", len(full), "字")
        rules = {
            "不要编造人名/地名/时间/剧情": ["不要编", "别编", "不编"],
            "不要提到资料/检索/设定集": ["不要提到资料", "别提资料", "资料、检索"],
            "记不清就承认": ["记不清", "说不知道"],
            "不要念稿/列条目": ["念稿", "照搬条目", "不要按条目"],
            "只挑一两点": ["一两点"],
        }
        for name, keys in rules.items():
            cnt = sum(full.count(k) for k in keys)
            print("  「%s」出现 %d 次" % (name, cnt))
        print()

    # 精确统计现用卡里重复的措辞
    raw = io.open('data/characters/wu_ming_zhe.json', encoding='utf-8').read()
    card = CharacterCard.parse_raw_card(raw)
    ns = resolve_knowledge_namespaces(card, "wu_ming_zhe")
    chunks = await kb.asearch(Q, top_k=s.top_k, namespaces=ns, hybrid=s.rag_hybrid,
                              hybrid_alpha=s.rag_hybrid_alpha,
                              candidate_mult=s.rag_hybrid_candidates)
    L = build_roleplay_messages(card_json=None, fallback_prompt=None,
                                default_card=raw, message=Q, chunks=chunks,
                                card=card, emotion='neutral', turn_count=8)
    full = "\n".join(L.system_blocks) + "\n" + L.user_prefix
    print("── 现用卡：关键短语的每一次出现所在块 ──")
    import re
    for kw in ("不要编人名、地名、时间和剧情", "不要提到资料、检索、设定集",
               "只挑和眼前", "一两点", "用自己的口气"):
        positions = [m.start() for m in re.finditer(re.escape(kw), full)]
        print("\n  「%s」共 %d 次" % (kw, len(positions)))
        for p in positions:
            # 判断在哪个块
            acc = 0
            where = "USER_PREFIX"
            for i, b in enumerate(L.system_blocks):
                if acc <= p < acc + len(b) + 1:
                    where = "SYSTEM_BLOCK%d" % (i + 1)
                    break
                acc += len(b) + 1
            print("     @%d in %s" % (p, where))


asyncio.run(main())
