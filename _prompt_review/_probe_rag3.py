"""验证三个结构性怀疑：
1. events 在 top_k 竞争中被 lore 完全压制（长期记忆永远召不回）
2. episodic 命名空间是空的，占着 scope 名额
3. lore_wu_ming_zhe_spoken（口吻库，54 条）不在 knowledge_scope 里
"""
import asyncio
import io
import sys

sys.path.insert(0, 'src')

from roleplay.config import get_settings  # noqa: E402
from roleplay.core.knowledge.factory import build_knowledge_base  # noqa: E402
from roleplay.models.character import CharacterCard  # noqa: E402

Q = "维尔汀是谁"


async def main() -> None:
    s = get_settings()
    kb = build_knowledge_base(s)
    card = CharacterCard.parse_raw_card(
        io.open('data/characters/wu_ming_zhe.json', encoding='utf-8').read()
    )
    print("scope =", card.knowledge_scope)
    print("counts =", kb.count(), "\n")

    print("── 1. events 单独检索（库里确实有 4 条） ──")
    ev = await kb.asearch(Q, top_k=4, namespaces=["events:wu_ming_zhe"], hybrid=True,
                          hybrid_alpha=s.rag_hybrid_alpha,
                          candidate_mult=s.rag_hybrid_candidates)
    for c in ev:
        print("   %.4f  %s" % (c.score, c.text[:70]))

    print("\n── 2. 混合 scope（线上真实路径，top_k=%d） ──" % s.top_k)
    mixed = await kb.asearch(Q, top_k=s.top_k, namespaces=card.knowledge_scope and
                             ["lore_wu_ming_zhe", "events:wu_ming_zhe", "episodic"],
                             hybrid=True, hybrid_alpha=s.rag_hybrid_alpha,
                             candidate_mult=s.rag_hybrid_candidates)
    for c in mixed:
        print("   %.4f  ns=%-22s %s" % (
            c.score, (c.metadata or {}).get("namespace"), c.text[:60]))
    print("   → 出现 events 了吗:", any(
        str((c.metadata or {}).get("namespace", "")).startswith("events") for c in mixed))

    print("\n── 3. 口吻库 lore_wu_ming_zhe_spoken 加入后对比 ──")
    with_spoken = await kb.asearch(
        "说说你自己", top_k=5,
        namespaces=["lore_wu_ming_zhe", "lore_wu_ming_zhe_spoken"],
        hybrid=True, hybrid_alpha=s.rag_hybrid_alpha,
        candidate_mult=s.rag_hybrid_candidates)
    for c in with_spoken:
        print("   %.4f  ns=%-24s %s" % (
            c.score, (c.metadata or {}).get("namespace"), c.text[:60]))

    print("\n── 4. episodic 有内容吗 ──")
    print("   kb.count('episodic') =", kb.count("episodic"))
    print("   kb.count('docs')     =", kb.count("docs"))
    print("   kb.count('web')      =", kb.count("web"))


asyncio.run(main())
