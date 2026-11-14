"""测试：强制把「无名者」当种子，看图谱 RAG 能不能给出她的视角。"""
import asyncio
import sys

sys.path.insert(0, 'src')

from compendium_rag.config import get_settings  # noqa: E402
from compendium_rag.pipeline import load_kb  # noqa: E402
from compendium_rag.retriever import Seed  # noqa: E402

QS = ["你到底是谁", "康斯坦丁对你来说是什么人", "77号公路那天发生了什么", "飞蛾这个代号怎么来的"]


async def main() -> None:
    s = get_settings().with_(lex_weight=1.0, lex_first=3)
    kb = load_kb(s)
    byid = {c.chunk_id: c for c in kb.chunks}
    r = kb.retriever

    # ── 她的 80 个块长什么样 ──
    eid = kb.graph.alias_index["无名者"]
    ent = kb.graph.entities[eid]
    print("无名者实体: %s / %s / 别名 %s" % (ent.name, ent.type, ent.aliases[:8]))
    print("块 %d 个，边 %d 条\n" % (len(ent.chunk_ids), sum(
        1 for x in kb.graph.edges if x.src == eid or x.dst == eid)))
    print("--- 她的块抽样（前 4 个）---")
    for cid in ent.chunk_ids[:4]:
        c = byid.get(cid)
        if c:
            print("  [%s] %s" % (c.chapter_title[:18], c.text.strip()[:130].replace("\n", " ")))
    print()

    # ── 强制锚定：无名者作为最高分种子 ──
    print("=" * 78)
    print("### 强制把无名者设为种子（score=1.0），其余照常链接")
    for q in QS:
        base = r.link(q, top_k=6)
        seeds = [Seed(eid, ent.name, 1.0, "exact")] + [x for x in base if x.eid != eid]
        gc, edges = r.graph_channel(seeds[:6], damping=s.ppr_damping,
                                    max_iter=s.ppr_max_iter,
                                    max_edges=s.graph_max_edges)
        print("\nQ: %s" % q)
        print("  检索种子: %s" % ", ".join(x.name for x in seeds[:6]))
        # 边里有多少条连着无名者
        myedges = [e for e in edges if e[0] == ent.name or e[2] == ent.name]
        print("  PPR 头部 %d 条边中，连到无名者的: %d" % (len(edges), len(myedges)))
        for a, rel, b, sc in myedges[:6]:
            print("     %s —%s→ %s (%.3f)" % (a, rel, b, sc))
        # 块里有多少提到她
        tops = sorted(gc.items(), key=lambda kv: -kv[1])[:6]
        hit = 0
        for cid, sc in tops:
            c = byid.get(cid)
            if not c:
                continue
            if "无名者" in c.text or "格蕾丝" in c.text or "飞蛾" in c.text:
                hit += 1
        print("  graph 通道前 6 块中，提及她的: %d" % hit)


asyncio.run(main())
