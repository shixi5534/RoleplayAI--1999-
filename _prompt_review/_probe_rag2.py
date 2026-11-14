"""验证：混合重排把分数相对归一化后，绝对相关性下限是否失效。"""
import asyncio
import io
import sys

sys.path.insert(0, 'src')

from roleplay.config import get_settings  # noqa: E402
from roleplay.core.knowledge.factory import build_knowledge_base  # noqa: E402
from roleplay.core.persona_prompt import resolve_knowledge_namespaces  # noqa: E402
from roleplay.models.character import CharacterCard  # noqa: E402

QUERY = "我今天什么都做不好"


async def main() -> None:
    s = get_settings()
    kb = build_knowledge_base(s)
    raw = io.open('data/characters/wu_ming_zhe.json', encoding='utf-8').read()
    card = CharacterCard.parse_raw_card(raw)
    ns = resolve_knowledge_namespaces(card, "wu_ming_zhe")
    print("ns =", ns, "\n")

    print("── 关闭 hybrid（纯余弦，绝对分） ──")
    dense = await kb.asearch(QUERY, top_k=5, namespaces=ns, hybrid=False)
    for c in dense:
        print("   %.4f  %s" % (c.score, c.text.strip().replace("\n", " ")[:80]))

    print("\n── 开启 hybrid（归一化分，线上默认） ──")
    hyb = await kb.asearch(QUERY, top_k=5, namespaces=ns, hybrid=True,
                           hybrid_alpha=s.rag_hybrid_alpha,
                           candidate_mult=s.rag_hybrid_candidates)
    for c in hyb:
        print("   %.4f  %s" % (c.score, c.text.strip().replace("\n", " ")[:80]))

    print("\n── 极端无关查询（纯噪声测试） ──")
    for q in ("苹果手机怎么充电", "xyzzy 无关词汇 qwerty", "1+1等于几"):
        h = await kb.asearch(q, top_k=3, namespaces=ns, hybrid=True,
                             hybrid_alpha=s.rag_hybrid_alpha,
                             candidate_mult=s.rag_hybrid_candidates)
        d = await kb.asearch(q, top_k=3, namespaces=ns, hybrid=False)
        print("  Q: %s" % q)
        print("    hybrid   :", ["%.3f" % c.score for c in h])
        print("    dense    :", ["%.3f" % c.score for c in d])

    print("\n── 各命名空间条数 ──")
    print(" ", kb.count())


asyncio.run(main())
