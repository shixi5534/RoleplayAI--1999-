"""验证 P0-A：把 lore_wu_ming_zhe_spoken 加进 scope 后，
事实类查询是否被口吻库挤掉？——不能只测「语气更好」就推荐。"""
import asyncio
import io
import sys

sys.path.insert(0, 'src')

from roleplay.config import get_settings  # noqa: E402
from roleplay.core.knowledge.factory import build_knowledge_base  # noqa: E402

BASE = ['lore_wu_ming_zhe', 'events:wu_ming_zhe', 'episodic']
WITH_SPOKEN = ['lore_wu_ming_zhe', 'lore_wu_ming_zhe_spoken', 'events:wu_ming_zhe']

FACT = [
    "维尔汀是谁",
    "康斯坦丁对你来说是什么人？",
    "77号公路那天发生了什么？",
    "暴雨是什么",
    "你的代号是什么",
    "神秘术是什么",
]
TONE = ["说说你自己", "你是谁", "你长什么样", "你平时喜欢什么"]


async def run(qs, ns, kb, s, label):
    print("\n" + "=" * 70)
    print("scope =", label)
    rows = []
    for q in qs:
        ch = await kb.asearch(q, top_k=s.top_k, namespaces=ns, hybrid=s.rag_hybrid,
                              hybrid_alpha=s.rag_hybrid_alpha,
                              candidate_mult=s.rag_hybrid_candidates)
        nsp = [(c.metadata or {}).get('namespace', '?') for c in ch]
        spoken = sum(1 for n in nsp if 'spoken' in str(n))
        rows.append((q, nsp, spoken))
        print("  %-24s spoken占%d/%d  %s" % (
            q, spoken, len(ch),
            " | ".join(str(n).replace('lore_wu_ming_zhe', 'L').replace('_spoken', '+S')
                       for n in nsp)))
    return rows


async def main() -> None:
    s = get_settings()
    kb = build_knowledge_base(s)

    a1 = await run(FACT, BASE, kb, s, "现用（无 spoken）")
    b1 = await run(FACT, WITH_SPOKEN, kb, s, "加 spoken")
    print("\n── 事实类查询：spoken 挤占情况 ──")
    tot_a = sum(x[2] for x in a1)
    tot_b = sum(x[2] for x in b1)
    print("  现用 spoken 命中总数: %d" % tot_a)
    print("  加后 spoken 命中总数: %d" % tot_b)
    print("  → 事实类查询被 spoken 挤占的比例: %.0f%%"
          % (100.0 * tot_b / max(1, sum(len(x[1]) for x in b1))))

    a2 = await run(TONE, BASE, kb, s, "现用（无 spoken）")
    b2 = await run(TONE, WITH_SPOKEN, kb, s, "加 spoken")
    print("\n── 口吻类查询：spoken 收益 ──")
    print("  现用 spoken 命中总数: %d" % sum(x[2] for x in a2))
    print("  加后 spoken 命中总数: %d" % sum(x[2] for x in b2))


asyncio.run(main())
