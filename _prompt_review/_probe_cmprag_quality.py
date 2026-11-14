"""图谱 RAG 召回质量 + 分数尺度问题，逐条打印召回正文。"""
import asyncio
import sys

sys.path.insert(0, 'src')

from compendium_rag.config import get_settings  # noqa: E402
from compendium_rag.pipeline import load_kb  # noqa: E402

QUERIES = [
    ("相关", "你是谁"),
    ("相关", "康斯坦丁对你来说是什么人？"),
    ("相关", "77号公路那天发生了什么？"),
    ("相关", "飞蛾这个代号怎么来的"),
    ("相关", "暴雨是什么"),
    ("无关", "我今天什么都做不好"),
    ("无关", "苹果手机怎么充电"),
    ("无关", "1+1等于几"),
    ("闲聊", "在吗"),
    ("闲聊", "晚安"),
]


async def main() -> None:
    s = get_settings().with_(lex_weight=1.0, lex_first=3, top_k=3)
    kb = load_kb(s)
    byid = {c.chunk_id: c for c in kb.chunks}

    for usevec in (False, True):
        print("#" * 78)
        print("### use_vector = %s" % usevec)
        for kind, q in QUERIES:
            res = await kb.retrieve(q, top_k=3, use_vector=usevec)
            seeds = [x["name"] for x in res["seeds"]]
            print("\n[%s] %s" % (kind, q))
            print("  种子 %d: %s" % (len(seeds), ", ".join(seeds[:6]) or "（零）"))
            for e in res["evidence"]:
                c = byid.get(e["chunk_id"])
                if not c:
                    continue
                txt = c.text.strip().replace("\n", " ")
                print("  %.4f ch=%s %s" % (e["score"], ",".join(sorted(e["channels"])),
                                           c.chapter_title[:16]))
                print("      %s" % txt[:110])
            print("  note: %s" % (res.get("note") or "-"))


asyncio.run(main())
