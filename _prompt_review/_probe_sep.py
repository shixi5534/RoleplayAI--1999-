"""量化：相关 vs 无关查询在 dense 分数上可分，但 hybrid 归一化后不可分。"""
import asyncio
import io
import sys

sys.path.insert(0, 'src')

from roleplay.config import get_settings  # noqa: E402
from roleplay.core.knowledge.factory import build_knowledge_base  # noqa: E402
from roleplay.core.persona_prompt import resolve_knowledge_namespaces  # noqa: E402
from roleplay.models.character import CharacterCard  # noqa: E402

RELATED = [
    "康斯坦丁对你来说是什么人？",
    "维尔汀是谁",
    "77号公路那天发生了什么？",
    "你是谁",
    "神秘术是什么",
]
UNRELATED = [
    "我今天什么都做不好",
    "苹果手机怎么充电",
    "帮我写个 python 快排",
    "明天天气怎么样",
    "1+1等于几",
    "推荐一部好看的电影",
]


async def main() -> None:
    s = get_settings()
    kb = build_knowledge_base(s)
    card = CharacterCard.parse_raw_card(
        io.open('data/characters/wu_ming_zhe.json', encoding='utf-8').read()
    )
    ns = resolve_knowledge_namespaces(card, "wu_ming_zhe")

    async def probe(q):
        d = await kb.asearch(q, top_k=1, namespaces=ns, hybrid=False)
        h = await kb.asearch(q, top_k=s.top_k, namespaces=ns, hybrid=True,
                             hybrid_alpha=s.rag_hybrid_alpha,
                             candidate_mult=s.rag_hybrid_candidates)
        return (d[0].score if d else 0.0), [c.score for c in h]

    print("── 相关查询 ──")
    rel_d, rel_h = [], []
    for q in RELATED:
        d, h = await probe(q)
        rel_d.append(d)
        rel_h.extend(h)
        print("  dense_top1=%.4f  hybrid=%s   %s" % (
            d, ["%.3f" % x for x in h], q))

    print("\n── 无关查询 ──")
    un_d, un_h = [], []
    for q in UNRELATED:
        d, h = await probe(q)
        un_d.append(d)
        un_h.extend(h)
        print("  dense_top1=%.4f  hybrid=%s   %s" % (
            d, ["%.3f" % x for x in h], q))

    print("\n── 可分性结论 ──")
    print("  dense  相关 min=%.4f  max=%.4f" % (min(rel_d), max(rel_d)))
    print("  dense  无关 min=%.4f  max=%.4f" % (min(un_d), max(un_d)))
    print("  → dense 是否可分（无关 max < 相关 min）:", max(un_d) < min(rel_d))
    print("  hybrid 相关 min=%.4f  max=%.4f" % (min(rel_h), max(rel_h)))
    print("  hybrid 无关 min=%.4f  max=%.4f" % (min(un_h), max(un_h)))
    print("  → hybrid 是否可分:", max(un_h) < min(rel_h))

    # 若 dense 可分，找一个能切开的阈值
    if max(un_d) < min(rel_d):
        th = (max(un_d) + min(rel_d)) / 2
        print("\n  可行阈值 (dense) ≈ %.3f，能完美切分" % th)
        print("  当前 MIN_CONTEXT_SCORE=0.05 / RELATIVE_SCORE_GATE=0.85 都作用在 hybrid 归一化分上 → 失效")
    else:
        print("\n  dense 也不可分 → 需要换嵌入器或加 rerank 模型")
        for t in (0.5, 0.55, 0.6):
            fn = sum(1 for x in un_d if x >= t)
            tp = sum(1 for x in rel_d if x >= t)
            print("    阈值 %.2f：无关误召 %d/%d，相关命中 %d/%d"
                  % (t, fn, len(un_d), tp, len(rel_d)))


asyncio.run(main())
