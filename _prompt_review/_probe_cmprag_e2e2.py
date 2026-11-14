"""端到端：坏 RAG / 图谱 RAG（锚定无名者）/ 无 RAG 三路对比。

关键：图谱 RAG 必须以「无名者」为固定种子，否则它把「你是谁」当成
「找一个叫『认识你自己』的实体」——那是世界观问答库的语义，不是角色记忆。
"""
import asyncio
import io
import sys

sys.path.insert(0, 'src')

from compendium_rag.config import get_settings as cm_settings  # noqa: E402
from compendium_rag.pipeline import load_kb  # noqa: E402
from compendium_rag.retriever import Seed  # noqa: E402
from roleplay.config import get_settings as rp_settings  # noqa: E402
from roleplay.core.knowledge.factory import build_knowledge_base  # noqa: E402
from roleplay.core.llm.factory import build_llm  # noqa: E402
from roleplay.core.persona_prompt import (  # noqa: E402
    _filter_chunks, build_roleplay_messages, resolve_knowledge_namespaces,
)
from roleplay.core.rag.base import RetrievedChunk  # noqa: E402
from roleplay.models.character import CharacterCard  # noqa: E402

QS = [
    ("你是谁", "neutral"),
    ("你到底是谁？这些年你都在做什么？", "sad"),
    ("康斯坦丁对你来说是什么人？", "neutral"),
    ("77号公路那天发生了什么？", "anxious"),
    ("飞蛾这个代号怎么来的", "neutral"),
    ("在吗", "neutral"),
    ("今天好累啊", "sad"),
]


class AnchorKB:
    """图谱 RAG 的角色向适配：无名者恒为最高分种子 + 分数归一到 roleplay 的门限之上。"""

    def __init__(self, kb):
        self.kb = kb
        self.r = kb.retriever
        self.eid = kb.graph.alias_index["无名者"]
        self.ent = kb.graph.entities[self.eid]
        self.byid = {c.chunk_id: c for c in kb.chunks}

    def retrieve(self, q, top_k=3, anchor_weight=1.0):
        base = self.r.link(q, top_k=6)
        seeds = [Seed(self.eid, self.ent.name, anchor_weight, "exact")]
        seeds += [s for s in base if s.eid != self.eid]
        seeds = seeds[:6]
        gc, edges = self.r.graph_channel(
            seeds, damping=self.kb.settings.ppr_damping,
            max_iter=self.kb.settings.ppr_max_iter,
            max_edges=self.kb.settings.graph_max_edges)
        lex = dict(self.r.lex_index.search(q, 30)) if self.r.lex_index else {}
        ch = {"graph": gc, "mention": self.r.mention_channel(seeds)}
        if lex:
            ch["lex"] = lex
        evs = self.r.rrf_fuse(ch, k=60, top_n=max(top_k * 4, 24))
        out = []
        for e in evs[:top_k]:
            c = self.byid.get(e.chunk_id)
            if not c:
                continue
            out.append((e, c, edges))
        return out, seeds


def to_chunks(items):
    """RRF 分（0.016~0.08）→ roleplay 过滤门习惯的 0.6~1.0 带。"""
    if not items:
        return []
    mx = max(e.score for e, _, _ in items) or 1.0
    out = []
    for e, c, _ in items:
        out.append(RetrievedChunk(
            text=c.text.strip(), score=0.6 + 0.4 * (e.score / mx),
            metadata={"namespace": "lore_wu_ming_zhe_graph",
                      "section": c.chapter_title}))
    return out


async def gen(llm, card, raw_card, q, chunks, emotion):
    L = build_roleplay_messages(card_json=None, fallback_prompt=None,
                                default_card=raw_card, message=q, chunks=chunks,
                                card=card, emotion=emotion, turn_count=8)
    tot = sum(len(b) for b in L.system_blocks) + len(L.user_prefix)
    out = await llm.generate(system="\n\n".join(L.system_blocks),
                             user=L.user_prefix + "\n\n" + q,
                             temperature=0.6,
                             system_blocks=L.system_blocks,
                             user_prefix=L.user_prefix)
    return tot, out


async def main() -> None:
    cs = cm_settings().with_(lex_weight=1.0, lex_first=3)
    akb = AnchorKB(load_kb(cs))
    rs = rp_settings()
    rkb = build_knowledge_base(rs)
    llm = build_llm(rs)
    raw_card = io.open('data/characters/wu_ming_zhe.json', encoding='utf-8').read()
    card = CharacterCard.parse_raw_card(raw_card)
    ns = resolve_knowledge_namespaces(card, "wu_ming_zhe")

    log = []
    for q, emo in QS:
        print("=" * 78)
        print("Q: %s   (emotion=%s)" % (q, emo))
        bad = await rkb.asearch(q, top_k=rs.top_k, namespaces=ns,
                                hybrid=rs.rag_hybrid,
                                hybrid_alpha=rs.rag_hybrid_alpha,
                                candidate_mult=rs.rag_hybrid_candidates)
        items, seeds = akb.retrieve(q, top_k=3)
        good = to_chunks(items)
        print("  坏RAG   %d 块 %s" % (len(bad), [round(c.score, 3) for c in bad]))
        print("  图谱RAG %d 块 %s | 种子:%s" % (
            len(good), [round(c.score, 3) for c in good],
            ",".join(s.name for s in seeds)))

        for label, ch in (("坏RAG", bad), ("图谱RAG", good), ("无RAG", [])):
            tot, out = await gen(llm, card, raw_card, q, ch, emo)
            print("\n  --- %s（%d 字）---" % (label, tot))
            print("  " + out.replace("\n", "\n  "))
            log.append((q, emo, label, tot, out))
        print()

    with io.open('_prompt_review/_cmprag_ablog.txt', 'w', encoding='utf-8') as f:
        for q, emo, label, tot, out in log:
            f.write("Q: %s (%s) [%s %d字]\n%s\n\n" % (q, emo, label, tot, out))
    print("已写入 _prompt_review/_cmprag_ablog.txt")


asyncio.run(main())
