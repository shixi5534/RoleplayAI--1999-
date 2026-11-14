"""实测 RAG 联动：真实检索 → 真实渲染，对比现用卡与优化卡。

只读：不写 data/，不调 LLM。
"""
import asyncio
import io
import sys

sys.path.insert(0, 'src')

from roleplay.config import get_settings  # noqa: E402
from roleplay.core.knowledge.factory import build_knowledge_base  # noqa: E402
from roleplay.core.persona_prompt import (  # noqa: E402
    build_roleplay_messages,
    build_rag_context,
    build_plot_context,
)
from roleplay.models.character import CharacterCard  # noqa: E402

QUERIES = [
    "你到底是谁？这些年你都在做什么？",          # 身份类
    "康斯坦丁对你来说是什么人？",                 # 关系类
    "77号公路那天发生了什么？",                   # 剧情事件类
    "我今天什么都做不好",                        # 情绪/无关类
]


async def main() -> None:
    s = get_settings()
    print("rag_impl =", s.rag_impl, "| top_k =", s.top_k,
          "| hybrid =", s.rag_hybrid,
          "| alpha =", s.rag_hybrid_alpha,
          "| cand =", s.rag_hybrid_candidates)
    print("knowledge_dir =", s.knowledge_dir, "| embed =", s.embed_model,
          "| ollama =", s.ollama_base_url)
    print()

    kb = build_knowledge_base(s)
    # 列出已加载命名空间
    namespaces = getattr(kb, "_collections", None) or getattr(kb, "_stores", None)
    print("KB type:", type(kb).__name__)
    for attr in ("list_namespaces", "namespaces", "stats"):
        if hasattr(kb, attr):
            try:
                v = getattr(kb, attr)
                v = v() if callable(v) else v
                print("  %s ->" % attr, str(v)[:400])
            except Exception as exc:  # noqa: BLE001
                print("  %s -> ERR %s" % (attr, exc))
    print()

    raw_current = io.open('data/characters/wu_ming_zhe.json', encoding='utf-8').read()
    card = CharacterCard.parse_raw_card(raw_current)

    from roleplay.core.persona_prompt import resolve_knowledge_namespaces
    ns = resolve_knowledge_namespaces(card, "wu_ming_zhe")
    print("knowledge_scope =", card.knowledge_scope)
    print("resolved ns     =", ns)
    print()

    for q in QUERIES:
        print("=" * 70)
        print("QUERY:", q)
        chunks = await kb.asearch(q, top_k=s.top_k, namespaces=ns,
                                  hybrid=s.rag_hybrid,
                                  hybrid_alpha=s.rag_hybrid_alpha,
                                  candidate_mult=s.rag_hybrid_candidates)
        print("  命中 %d 条" % len(chunks))
        for c in chunks:
            print("   - [%.3f] ns=%s | %s" % (
                c.score, (c.metadata or {}).get("namespace", "?"),
                c.text.strip().replace("\n", " ")[:110]))
        # 渲染 RAG 块（用卡内覆盖的头部模板）
        cfg = card.prompt_config
        header = None
        if cfg and getattr(cfg, "header_templates", None):
            header = cfg.header_templates.get("rag")
        block = build_rag_context(chunks, header=header)
        print("  RAG 块字符数:", len(block))
        print()


asyncio.run(main())
