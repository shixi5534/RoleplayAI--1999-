"""验证剧情图谱层（plot_graph_enabled=true）与 lore RAG 的联动。"""
import asyncio
import io
import sys

sys.path.insert(0, 'src')

from roleplay.config import get_settings  # noqa: E402
from roleplay.core.knowledge.factory import build_plot_registry  # noqa: E402
from roleplay.core.persona_prompt import build_plot_context  # noqa: E402

QS = [
    "77号公路那天发生了什么？",
    "康斯坦丁对你来说是什么人？",
    "我今天什么都做不好",
]


async def main() -> None:
    s = get_settings()
    print("plot_graph_enabled =", s.plot_graph_enabled)
    print("plot_max_chunks    =", s.plot_max_chunks)
    print("plot_context_max_chars =", s.plot_context_max_chars)
    print("plot_semantic_enabled  =", s.plot_semantic_enabled)
    print("graph_enabled          =", s.graph_enabled)
    print()
    try:
        reg = build_plot_registry(s)
    except Exception as exc:  # noqa: BLE001
        print("build_plot_registry FAILED:", exc)
        return
    retr = reg.get("wu_ming_zhe")
    print("retriever:", type(retr).__name__ if retr else None, "\n")
    if retr is None:
        return
    for q in QS:
        try:
            chunks = await asyncio.to_thread(
                retr.retrieve, q,
                top_chunks=s.plot_max_chunks,
                lexical_fallback=s.plot_lexical_fallback,
            )
        except Exception as exc:  # noqa: BLE001
            print("Q:", q, "-> ERR", exc)
            continue
        print("=" * 60)
        print("Q:", q, "-> %d 块" % len(chunks))
        for c in chunks:
            print("   [%.3f] via=%s | %s" % (
                c.score, (c.metadata or {}).get("via"),
                c.text.strip().replace("\n", " ")[:90]))
        blk = build_plot_context(chunks, max_chars=s.plot_context_max_chars)
        print("   剧情块字符数:", len(blk))
        print()


asyncio.run(main())
