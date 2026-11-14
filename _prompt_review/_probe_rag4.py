"""最终验证：带真实 RAG 命中，渲染现用卡 vs 优化卡的完整提示词，看块序与冲突。"""
import asyncio
import io
import sys

sys.path.insert(0, 'src')

from roleplay.config import get_settings  # noqa: E402
from roleplay.core.knowledge.factory import build_knowledge_base  # noqa: E402
from roleplay.core.persona_prompt import (  # noqa: E402
    build_roleplay_messages,
    resolve_knowledge_namespaces,
)
from roleplay.models.character import CharacterCard  # noqa: E402

Q = "康斯坦丁对你来说是什么人？"


async def main() -> None:
    s = get_settings()
    kb = build_knowledge_base(s)

    for path, label in (
        ('data/characters/wu_ming_zhe.json', '现用'),
        ('_prompt_review/wu_ming_zhe.optimized.json', '完整版'),
    ):
        raw = io.open(path, encoding='utf-8').read()
        card = CharacterCard.parse_raw_card(raw)
        ns = resolve_knowledge_namespaces(card, "wu_ming_zhe")
        chunks = await kb.asearch(Q, top_k=s.top_k, namespaces=ns,
                                  hybrid=s.rag_hybrid,
                                  hybrid_alpha=s.rag_hybrid_alpha,
                                  candidate_mult=s.rag_hybrid_candidates)
        layers = build_roleplay_messages(
            card_json=None, fallback_prompt=None, default_card=raw,
            message=Q, chunks=chunks, card=card, emotion='neutral',
            turn_count=8,
        )
        out = ['#' * 70, '# %s（%s）  chunks=%d' % (label, path, len(chunks)), '#' * 70]
        for i, b in enumerate(layers.system_blocks):
            out.append('\n=== SYSTEM BLOCK %d（%d 字） ===' % (i + 1, len(b)))
            out.append(b)
        out.append('\n=== USER PREFIX（%d 字） ===' % len(layers.user_prefix))
        out.append(layers.user_prefix)
        total = sum(len(b) for b in layers.system_blocks) + len(layers.user_prefix)
        out.append('\n>>> 总计 %d 字符；RAG 块存在=%s' % (
            total, '【你记得的事' in ''.join(layers.system_blocks)))
        fn = '_prompt_review/_ragrender_%s.txt' % label
        io.open(fn, 'w', encoding='utf-8').write('\n'.join(out))
        print('wrote', fn, '| total', total, '| chunks', len(chunks))

    # 块序检查：RAG 在 post_history 之前还是之后
    raw = io.open('data/characters/wu_ming_zhe.json', encoding='utf-8').read()
    card = CharacterCard.parse_raw_card(raw)
    ns = resolve_knowledge_namespaces(card, "wu_ming_zhe")
    chunks = await kb.asearch(Q, top_k=s.top_k, namespaces=ns, hybrid=s.rag_hybrid,
                              hybrid_alpha=s.rag_hybrid_alpha,
                              candidate_mult=s.rag_hybrid_candidates)
    L = build_roleplay_messages(card_json=None, fallback_prompt=None,
                               default_card=raw, message=Q, chunks=chunks,
                               card=card, emotion='neutral', turn_count=8)
    full = '\n'.join(L.system_blocks) + '\n' + L.user_prefix
    i_rag = full.find('【你记得的事')
    i_ph = full.find('【说话方式')
    print('\n块序：RAG@%d  说话方式@%d  → RAG 在前=%s（后者更靠近生成点，优先级更高）'
          % (i_rag, i_ph, i_rag < i_ph))


asyncio.run(main())
