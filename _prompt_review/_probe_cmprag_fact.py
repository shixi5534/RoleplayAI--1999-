"""图谱 RAG 召回的块里，到底有没有「事实」？全文打印，人工判断。"""
import asyncio
import sys

sys.path.insert(0, 'src')

from compendium_rag.config import get_settings  # noqa: E402
from compendium_rag.pipeline import load_kb  # noqa: E402
from compendium_rag.retriever import Seed  # noqa: E402

QS = ["康斯坦丁对你来说是什么人", "77号公路那天发生了什么", "飞蛾这个代号怎么来的", "暴雨是什么"]


async def main() -> None:
    s = get_settings().with_(lex_weight=1.0, lex_first=3)
    kb = load_kb(s)
    r = kb.retriever
    byid = {c.chunk_id: c for c in kb.chunks}
    eid = kb.graph.alias_index["无名者"]
    ent = kb.graph.entities[eid]

    for q in QS:
        seeds = [Seed(eid, ent.name, 1.0, "exact")]
        seeds += [x for x in r.link(q, top_k=6) if x.eid != eid]
        gc, _ = r.graph_channel(seeds[:6], damping=s.ppr_damping,
                                max_iter=s.ppr_max_iter,
                                max_edges=s.graph_max_edges)
        lex = dict(r.lex_index.search(q, 30)) if r.lex_index else {}
        ch = {"graph": gc, "mention": r.mention_channel(seeds)}
        if lex:
            ch["lex"] = lex
        evs = r.rrf_fuse(ch, k=60, top_n=12)
        print("#" * 78)
        print("Q: %s" % q)
        for e in evs[:3]:
            c = byid.get(e.chunk_id)
            if not c:
                continue
            print("\n--- %s [%s] %.4f ---" % (
                c.chapter_title[:24], e.channels, e.score))
            print(c.text.strip())
        print()


asyncio.run(main())
