"""查 77号公路 这个种子为什么召回的块里一个字都不提它。

步骤：
 1. 看实体本身的 mentions / chunk_ids / type
 2. 看 link() 出什么种子
 3. 看 mention_channel 给了哪些块、graph_channel 给了哪些块
 4. 看 RRF 合并后排序
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from compendium_rag.config import get_settings  # noqa: E402
from compendium_rag.pipeline import load_kb  # noqa: E402
from compendium_rag.retriever import Seed  # noqa: E402


def show(seeds, kb, tag):
    print(f"--- {tag}: {[(s.eid, s.name, s.score, s.source if hasattr(s,'source') else '') for s in seeds]}")


def main() -> int:
    s = get_settings().with_(data_dir=Path("./data/compendium_rag").resolve())
    kb = load_kb(s)
    r = kb.retriever

    for name in ("77号公路", "飞蛾", "康斯坦丁"):
        ent = kb.graph.entities.get(name)
        print("=" * 70)
        print(f"entity {name}: ", end="")
        if ent is None:
            # 可能是 eid 不是 name
            hit = [e for e in kb.graph.entities.values() if e.name == name]
            print("not-keyed; by-name:", len(hit))
            ent = hit[0] if hit else None
        if ent:
            print(
                f"type={ent.type} mentions={ent.mentions} "
                f"chunk_ids={len(ent.chunk_ids)} aliases={ent.aliases}"
            )
            print("  chunk_ids[:5]:", ent.chunk_ids[:5])

    q = "77号公路那天到底发生了什么？"
    seeds = r.link(q, top_k=6)
    show(seeds, kb, f"link({q!r})")

    # graph_channel / mention_channel 分别看
    for sd in seeds:
        ent = kb.graph.entities.get(sd.eid)
        print(f"  seed {sd.name}({sd.eid}) type={getattr(ent,'type',None)} score={sd.score}")

    g_chunks, edges = r.graph_channel(seeds, damping=s.ppr_damping, max_iter=s.ppr_max_iter, max_edges=100)
    print(f"\ngraph_channel -> {len(g_chunks)} chunks")
    for cid, sc in sorted(g_chunks.items(), key=lambda kv: -kv[1])[:8]:
        ch = r.chunks.get(cid)
        has = "77号公路" in (ch.text if ch else "")
        print(f"  {sc:.5f} {'O' if has else 'x'} {ch.chapter_title if ch else '?'}")

    m_chunks = r.mention_channel(seeds, per_entity=3)
    print(f"\nmention_channel -> {len(m_chunks)} chunks")
    for cid, sc in sorted(m_chunks.items(), key=lambda kv: -kv[1])[:8]:
        ch = r.chunks.get(cid)
        has = "77号公路" in (ch.text if ch else "")
        print(f"  {sc:.5f} {'O' if has else 'x'} {ch.chapter_title if ch else '?'}")

    fused = r.rrf_fuse({"graph": g_chunks, "mention": m_chunks}, k=s.rrf_k, top_n=24)
    print(f"\nrrf -> {len(fused)}")
    for i, e in enumerate(fused[:10]):
        ch = r.chunks.get(e.chunk_id)
        has = "77号公路" in (ch.text if ch else "")
        print(f"  [{i}] {e.score:.6f} {'O' if has else 'x'} {ch.chapter_title if ch else '?'} via={e.channels}")

    # 语料里到底有没有提到 77号公路 的块？
    print("\n=== 全语料含「77号公路」的块:")
    n = 0
    for cid, ch in r.chunks.items():
        if "77号公路" in ch.text:
            n += 1
            if n <= 6:
                print(f"  {ch.chapter_title} | {cid[:24]}")
    print("total:", n)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
