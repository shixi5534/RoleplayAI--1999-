"""把 compendium_rag（图谱 RAG）接进 roleplay 的提示词管线，实测三件事：
1. 分数尺度能不能过 persona_prompt 的过滤门（MIN_CONTEXT_SCORE / RELATIVE_SCORE_GATE）
2. 换掉坏 RAG 后，同一份人设提示词长什么样、多少字
3. 端到端模型输出是否更贴人设（对比：坏 RAG / 图谱 RAG / 无 RAG）
"""
import asyncio
import io
import sys

sys.path.insert(0, 'src')

from compendium_rag.config import get_settings as cm_settings  # noqa: E402
from compendium_rag.pipeline import load_kb  # noqa: E402
from roleplay.config import get_settings as rp_settings  # noqa: E402
from roleplay.core.knowledge.factory import build_knowledge_base  # noqa: E402
from roleplay.core.llm.factory import build_llm  # noqa: E402
from roleplay.core.persona_prompt import (  # noqa: E402
    _filter_chunks, build_roleplay_messages, resolve_knowledge_namespaces,
)
from roleplay.core.rag.base import RetrievedChunk  # noqa: E402
from roleplay.models.character import CharacterCard  # noqa: E402

QS = ["在吗", "今天好累啊", "你是谁", "康斯坦丁对你来说是什么人？", "77号公路那天发生了什么？"]


async def graph_chunks(kb, q, top_k=3):
    """compendium_rag 检索 → roleplay 的 RetrievedChunk（原样分数 / 归一化分数各一份）。"""
    res = await kb.retrieve(q, top_k=top_k, use_vector=False)   # use_vector=False 更快，图谱+词面足够
    evs = res["evidence"]
    raw = []
    for e in evs:
        c = next((x for x in kb.chunks if x.chunk_id == e["chunk_id"]), None)
        if c is None:
            continue
        raw.append(RetrievedChunk(
            text=c.text.strip(),
            score=e["score"],
            metadata={"namespace": "lore_wu_ming_zhe_graph", "section": c.chapter_title},
        ))
    return raw, res


def normalize(chunks):
    """把 RRF 分（0.016~0.06）映射到 roleplay 习惯的 0.6~1.0 带。"""
    if not chunks:
        return []
    mx = max(c.score for c in chunks)
    out = []
    for i, c in enumerate(chunks):
        s = 1.0 if mx == 0 else c.score / mx
        out.append(RetrievedChunk(text=c.text, score=0.6 + 0.4 * s,
                                  metadata=dict(c.metadata)))
    return out


async def gen(llm, card, raw_card, q, chunks, label, emotion="neutral"):
    L = build_roleplay_messages(card_json=None, fallback_prompt=None,
                                default_card=raw_card, message=q, chunks=chunks,
                                card=card, emotion=emotion, turn_count=8)
    tot = sum(len(b) for b in L.system_blocks) + len(L.user_prefix)
    out = await llm.generate(
        system="\n\n".join(L.system_blocks),
        user=L.user_prefix + "\n\n" + q,
        temperature=0.6,
        system_blocks=L.system_blocks,
        user_prefix=L.user_prefix,
    )
    return tot, out


async def main() -> None:
    cs = cm_settings().with_(lex_weight=1.0, lex_first=3)
    ckb = load_kb(cs)
    rs = rp_settings()
    rkb = build_knowledge_base(rs)
    llm = build_llm(rs)
    raw_card = io.open('data/characters/wu_ming_zhe.json', encoding='utf-8').read()
    card = CharacterCard.parse_raw_card(raw_card)
    ns = resolve_knowledge_namespaces(card, "wu_ming_zhe")
    print("模型: %s | 坏RAG ns: %s\n" % (rs.llm_model, ns))

    for q in QS:
        print("=" * 76)
        print("Q:", q)
        # ── ① 坏 RAG（data/knowledge 向量库）──
        bad = await rkb.asearch(q, top_k=rs.top_k, namespaces=ns,
                                hybrid=rs.rag_hybrid,
                                hybrid_alpha=rs.rag_hybrid_alpha,
                                candidate_mult=rs.rag_hybrid_candidates)
        # ── ② 图谱 RAG ──
        graw, gres = await graph_chunks(ckb, q)
        gnorm = normalize(graw)

        print("  坏RAG     命中 %d 分 [%s] -> 过滤后 %d" % (
            len(bad), ", ".join("%.3f" % c.score for c in bad), len(_filter_chunks(bad))))
        print("  图谱RAG   命中 %d 分 [%s] -> 原分过滤后 %d / 归一分过滤后 %d" % (
            len(graw), ", ".join("%.3f" % c.score for c in graw),
            len(_filter_chunks(graw)), len(_filter_chunks(gnorm))))
        print("  图谱种子: %s" % ", ".join(s["name"] for s in gres["seeds"][:6]))

        for label, ch in (("坏RAG", bad), ("图谱RAG", gnorm), ("无RAG", [])):
            tot, out = await gen(llm, card, raw_card, q, ch, label)
            print("\n  --- %s（提示词 %d 字）---" % (label, tot))
            print("  " + out.replace("\n", "\n  "))
        print()


asyncio.run(main())
