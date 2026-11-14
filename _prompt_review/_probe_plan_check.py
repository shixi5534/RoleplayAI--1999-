# -*- coding: utf-8 -*-
"""计划验证探针：图 RAG 分数尺度 + 角色锚定效果（只读）。"""
import asyncio
import sys

sys.path.insert(0, "src")
from compendium_rag.pipeline import load_kb  # noqa: E402

kb = load_kb()

QS = ["在吗", "晚安", "我今天什么都做不好", "苹果手机怎么充电", "推荐个电影呗",
      "77号公路那天发生了什么", "维尔汀是谁", "康斯坦丁对你来说是什么人"]


async def main():
    print("=== A. 不加角色名 ===")
    for q in QS:
        res = await kb.retrieve(q, top_k=6)
        seeds = [(s["name"], round(s["score"], 2)) for s in res["seeds"][:4]]
        scores = [round(e["score"], 4) for e in res["evidence"]]
        print(f"{q:24s} seeds={seeds} ev={len(scores)} {scores}")

    print()
    print("=== B. 前置「无名者」 ===")
    for q in QS:
        res = await kb.retrieve("无名者 " + q, top_k=6)
        seeds = [(s["name"], round(s["score"], 2)) for s in res["seeds"][:4]]
        scores = [round(e["score"], 4) for e in res["evidence"]]
        print(f"{q:24s} seeds={seeds} ev={len(scores)} {scores}")


asyncio.run(main())
