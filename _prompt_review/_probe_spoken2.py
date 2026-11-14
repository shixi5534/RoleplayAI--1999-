"""判断 spoken 挤占事实位是「丢失」还是「换个说法」——看 spoken 条目是否含同等事实。"""
import asyncio
import io
import sys

sys.path.insert(0, 'src')

from roleplay.config import get_settings  # noqa: E402
from roleplay.core.knowledge.factory import build_knowledge_base  # noqa: E402

NS = ['lore_wu_ming_zhe', 'lore_wu_ming_zhe_spoken', 'events:wu_ming_zhe']


async def main() -> None:
    s = get_settings()
    kb = build_knowledge_base(s)

    for q in ("你的代号是什么", "77号公路那天发生了什么？", "暴雨是什么"):
        ch = await kb.asearch(q, top_k=s.top_k, namespaces=NS, hybrid=s.rag_hybrid,
                              hybrid_alpha=s.rag_hybrid_alpha,
                              candidate_mult=s.rag_hybrid_candidates)
        print("=" * 72)
        print("Q:", q)
        for c in ch:
            ns = (c.metadata or {}).get('namespace', '?')
            tag = "【口吻库】" if 'spoken' in str(ns) else "【主库】"
            print("\n  %s [%.3f] %d 字" % (tag, c.score, len(c.text)))
            print("  " + c.text.strip().replace("\n", "\n  ")[:400])
        print()


asyncio.run(main())
