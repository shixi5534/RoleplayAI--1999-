"""用 compendium_rag（图谱 RAG）跑同一批查询，对比默认值 vs 生产值。"""
import asyncio
import sys

sys.path.insert(0, 'src')

from compendium_rag.config import get_settings  # noqa: E402
from compendium_rag.pipeline import load_kb  # noqa: E402

QUERIES = [
    ("相关", "康斯坦丁对你来说是什么人？"),
    ("相关", "维尔汀是谁"),
    ("相关", "77号公路那天发生了什么？"),
    ("相关", "你是谁"),
    ("相关", "暴雨是什么"),
    ("无关", "我今天什么都做不好"),
    ("无关", "苹果手机怎么充电"),
    ("无关", "帮我写个 python 快排"),
    ("无关", "明天天气怎么样"),
    ("无关", "1+1等于几"),
    ("无关", "推荐一部好看的电影"),
    ("闲聊", "在吗"),
    ("闲聊", "晚安"),
    ("无关", "曲娘是谁"),
]


async def run(tag: str, s) -> list[tuple[str, str, list[float]]]:
    kb = load_kb(s)
    print("=" * 78)
    print("【%s】 lex_weight=%.2f lex_first=%d top_k=%d" % (
        tag, s.lex_weight, s.lex_first, s.top_k))
    print("  graph: %d 实体 / %d 边 / %d 块" % (
        len(kb.graph.entities), len(kb.graph.edges), len(kb.chunks)))

    rows = []
    for kind, q in QUERIES:
        res = await kb.retrieve(q, top_k=s.top_k)
        scores = [round(e["score"], 4) for e in res["evidence"]]
        seeds = [sd["name"] for sd in res["seeds"]]
        rows.append((kind, q, scores))
        print("\n  [%s] Q: %s" % (kind, q))
        print("    种子: %s" % (", ".join(seeds[:6]) or "（零命中）"))
        print("    分数: %s" % scores)
        if res.get("note"):
            print("    注: %s" % res["note"])
        ctx = kb.context(res, top_k=s.top_k)
        print("    上下文: %d 字" % len(ctx))
        # 打印第一条证据的开头，判断相关性
        if res["evidence"]:
            cid = res["evidence"][0]["chunk_id"]
            ch = {c.chunk_id: c for c in kb.chunks}.get(cid)
            if ch:
                head = ch.text.strip().replace("\n", " ")[:90]
                print("    首条[%s]: %s" % (ch.chapter_title[:20], head))
    return rows


async def main() -> None:
    base = get_settings()
    await run("默认值", base)
    await run("生产值", base.with_(lex_weight=1.0, lex_first=3))


asyncio.run(main())
