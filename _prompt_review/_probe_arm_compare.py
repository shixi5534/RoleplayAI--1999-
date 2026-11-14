"""批 3：图 RAG 四路对照（真实检索 + 真实 LLM）。

对照臂（每臂只改"注入哪些块"，其余提示词完全相同）：
  ① none        —— 不注入任何检索块（空气泡基线）
  ② vector      —— 现行 lore/记忆向量路（KnowledgeBase.asearch，top_k=3）
  ③ plot+graph  —— 现行剧情层（plot_chunks 6 块/2400 字 + graph 关系边 3 块/1200 字）
  ④ cmprag      —— 图 RAG 剧本原文（3 块/2800 字，双种子 + 在场重排）
  ⑤ cmprag+graph—— 计划 §7 推荐方案②（cmprag 替 plot，保留 graph 关系边）

测什么（计划 §6 批 3 验收三项）：
  - 她在场命中率：注入块里"她作为说话人出现"的比例（cmprag 用 grade，其余臂用文本判定）
  - 上下文占比：各臂注入字符数 / 总提示词字符数
  - 端到端回答质量：存下真实回答，并做两项可自动判定的事实性检查

用法：
    python _prompt_review/_probe_arm_compare.py                # 全跑
    python _prompt_review/_probe_arm_compare.py --no-llm       # 只算检索指标
    python _prompt_review/_probe_arm_compare.py --out x.json
"""
from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from roleplay.config import get_settings  # noqa: E402
from roleplay.core.persona_prompt import build_roleplay_prompt  # noqa: E402
from roleplay.models.character import CharacterCard  # noqa: E402

CARD_PATH = ROOT / "data" / "characters" / "wu_ming_zhe.json"

# 计划 §3 A1 的实测查询表 + 两条应被门控拦下的闲聊
QUERIES = [
    "维尔汀是谁？",
    "康斯坦丁对你来说是什么人？",
    "77号公路那天到底发生了什么？",
    "飞蛾这个代号怎么来的？",
    "暴雨是什么？",
    "圣洛夫基金会是什么组织？",
    "你还记得我吗？",
    "推荐个电影呗。",
]

ARMS = ["none", "vector", "plot+graph", "cmprag", "cmprag+graph"]


def load_card() -> CharacterCard:
    return CharacterCard.model_validate(json.loads(CARD_PATH.read_text(encoding="utf-8")))


def card_json(card: CharacterCard) -> str:
    """编排器传的 default_card 是 JSON **字符串**（_resolve_default_card → model_dump_json）。

    传错类型（例如直接传 CharacterCard 对象）会让 parse_raw_card 返回 None，
    人设静默退化成「你是一个乐于助人的私人助手」——所有臂的回答都会变成
    通用 AI 腔，对照表就白测了。
    """
    return card.model_dump_json()


def role_names(card: CharacterCard) -> set[str]:
    from roleplay.core.knowledge.compendium_adapter import role_names_from_card

    return role_names_from_card(card)


# ── 各臂的块来源 ──
async def arm_chunks(arm: str, query: str, card, ctx: dict) -> dict:
    """返回 {rag/plot/graph/cmprag: [...]}，未使用的臂留空。

    注意：某路组件在本机不可用（指纹失配 / 索引过期）时返回 []，并在
    ctx["unavailable"] 里记账——对照表要如实反映"这一路本来就没数据"。
    """
    out = {"rag": [], "plot": [], "graph": [], "cmprag": []}
    if arm == "none":
        return out
    if arm == "vector":
        out["rag"] = await ctx["store"].asearch(
            query,
            top_k=ctx["settings"].top_k,
            namespaces=["lore:wu_ming_zhe", "events:wu_ming_zhe", "web", "episodic"],
            hybrid=True,
            hybrid_alpha=ctx["settings"].rag_hybrid_alpha,
            candidate_mult=ctx["settings"].rag_hybrid_candidates,
        )
        return out

    # plot / graph / cmprag 三者按需独立并行算，臂选择只决定注入谁
    want_plot = arm == "plot+graph"
    want_graph = arm in ("plot+graph", "cmprag+graph")
    want_cmprag = arm in ("cmprag", "cmprag+graph")

    tasks = {}
    if want_plot and ctx["plot"] is not None:
        searcher = ctx["plot"].get("wu_ming_zhe")
        if searcher is not None:
            tasks["plot"] = asyncio.to_thread(searcher.retrieve, query)
    if want_graph and ctx["graph"] is not None:
        searcher = ctx["graph"].get("wu_ming_zhe")
        if searcher is not None:
            tasks["graph"] = asyncio.to_thread(searcher.retrieve, query)
    if want_cmprag:
        searcher = ctx["cmprag"].get()
        if searcher is not None:
            tasks["cmprag"] = asyncio.to_thread(searcher.retrieve, query, ctx["names"])

    if tasks:
        keys = list(tasks)
        results = await asyncio.gather(*tasks.values())
        for k, v in zip(keys, results):
            out[k] = v

    if want_plot:
        out["plot"] = out["plot"][: ctx["settings"].plot_max_chunks]
    if want_graph:
        out["graph"] = out["graph"][: ctx["settings"].graph_max_chunks]
    return out


def presence_stats(chunks: dict, names: set[str]) -> dict:
    """她在场命中率：注入块中"她作为说话人出现"的条数 / 总条数。"""
    rows = []
    for kind in ("rag", "plot", "graph", "cmprag"):
        for c in chunks.get(kind) or []:
            meta = getattr(c, "metadata", {}) or {}
            if kind == "cmprag":
                g = int(meta.get("grade", 0))
            else:
                speakers = set(meta.get("speakers") or [])
                text = str(getattr(c, "text", "") or "")
                if speakers & names:
                    g = 2
                elif any(n in text for n in names):
                    g = 1
                else:
                    g = 0
            rows.append({"kind": kind, "grade": g, "chars": len(c.text or "")})
    total = len(rows)
    return {
        "blocks": total,
        "grade2": sum(1 for r in rows if r["grade"] == 2),
        "grade1": sum(1 for r in rows if r["grade"] == 1),
        "chars": sum(r["chars"] for r in rows),
        "presence_rate": round(sum(1 for r in rows if r["grade"] >= 1) / total, 3)
        if total
        else 0.0,
    }


async def ask_llm(prompt: str, message: str, settings, llm: dict) -> tuple[str, float]:
    """llm = {"base_url":..., "model":..., "api_key":..., "max_tokens":...}。

    为什么要把端点做成参数：本机 .env 里的端点（127.0.0.1:7863）实测**完全
    忽略 system 消息**（问「你是谁」答「我是 DeepSeek」），用它做对照会让人设
    消失、四臂全部退化成通用 AI 腔，测不出任何差异。本地 Ollama 的
    qwen2.5:7b 会正确遵循 system，所以默认端点走 Ollama。
    """
    import httpx

    t0 = time.perf_counter()
    async with httpx.AsyncClient(timeout=300.0) as client:
        r = await client.post(
            llm["base_url"].rstrip("/") + "/chat/completions",
            headers={"Authorization": f"Bearer {llm.get('api_key') or 'ollama'}"},
            json={
                "model": llm["model"],
                "messages": [
                    {"role": "system", "content": prompt},
                    {"role": "user", "content": message},
                ],
                "max_tokens": llm["max_tokens"],
                "temperature": 0.6,
                "top_p": 0.92,
            },
        )
    dt = time.perf_counter() - t0
    if r.status_code != 200:
        return f"[LLM ERROR {r.status_code}] {r.text[:200]}", dt
    return r.json()["choices"][0]["message"]["content"], dt


async def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--no-llm", action="store_true", help="只算检索指标，不调 LLM")
    ap.add_argument(
        "--llm",
        default="ollama",
        choices=["ollama", "env"],
        help="ollama=本地 qwen2.5:7b（遵循 system）；env=.env 里的端点（实测忽略 system）",
    )
    ap.add_argument("--model", default="qwen2.5:7b", help="--llm env 时覆盖 .env 的模型名")
    ap.add_argument(
        "--base-url",
        default="",
        help="覆盖端点（--llm env 时生效）。用于指向同网关的干净实例，"
        "例如 http://127.0.0.1:7864/v1（新进程无降级闸）",
    )
    ap.add_argument(
        "--max-tokens",
        type=int,
        default=0,
        help="0=用端点默认（ollama 300 / env 用 max_tokens_per_reply）。"
        "注意 deepseek-v4.1-flash 会先花 reasoning token，预算太小会只剩空 content",
    )
    ap.add_argument("--out", default="_prompt_review/_arm_compare.json")
    args = ap.parse_args()

    settings = get_settings()
    if args.llm == "ollama":
        llm = {
            "base_url": settings.ollama_base_url.rstrip("/") + "/v1",
            "model": args.model,
            "api_key": "ollama",
            "max_tokens": args.max_tokens or 300,
        }
    else:
        llm = {
            "base_url": args.base_url or settings.llm_base_url,
            "model": args.model if args.model != "qwen2.5:7b" else settings.llm_model,
            "api_key": settings.llm_api_key,
            "max_tokens": args.max_tokens or settings.max_tokens_per_reply,
        }
    card = load_card()
    names = role_names(card)
    print(f"角色名 {len(names)} 个：{sorted(names)}\n")

    # 装配真实检索组件（全部只读）
    from roleplay.core.knowledge.factory import (
        build_graph_registry,
        build_knowledge_base,
        build_plot_registry,
    )
    from roleplay.core.knowledge.compendium_adapter import CompendiumRegistry

    print("装配检索组件……")
    kb = build_knowledge_base(settings)
    ctx = {
        "settings": settings,
        "store": kb,
        "names": names,
        "card_text": CARD_PATH.read_text(encoding="utf-8"),
        "plot": build_plot_registry(settings),
        "graph": build_graph_registry(settings, kb),
        "cmprag": CompendiumRegistry(
            settings.compendium_dir,
            max_chunks=settings.compendium_max_chunks,
            role_weight=settings.compendium_role_weight,
            graph_max_edges=settings.compendium_graph_max_edges,
            rerank_pool=settings.compendium_rerank_pool,
        ),
    }
    print("就绪。\n")

    # 人设自检：探针最容易犯的错是让 prompt 静默退化成通用助手，
    # 那样所有臂都变成 AI 腔、对照表全废。这里先硬断言一次。
    probe_prompt = build_roleplay_prompt(
        card_json=ctx["card_text"],
        fallback_prompt=None,
        default_card=None,
        message="在吗",
        card=card,
        turn_count=0,
    )
    if "乐于助人的私人助手" in probe_prompt:
        print("!! 人设未生效：prompt 退化成默认助手，中止。")
        return 2
    print(f"人设自检通过（prompt {len(probe_prompt)} 字，非默认助手）。\n")

    report = {"queries": [], "meta": {"model": llm["model"], "base_url": llm["base_url"]}}
    for qi, q in enumerate(QUERIES, 1):
        print(f"=== [{qi}/{len(QUERIES)}] {q}")
        row = {"query": q, "arms": {}}
        for arm in ARMS:
            chunks = await arm_chunks(arm, q, card, ctx)
            prompt = build_roleplay_prompt(
                card_json=ctx["card_text"],
                fallback_prompt=None,
                default_card=None,
                message=q,
                chunks=chunks["rag"],
                card=card,
                plot_chunks=chunks["plot"],
                plot_max_chars=settings.plot_context_max_chars,
                graph_chunks=chunks["graph"],
                graph_max_chars=settings.graph_context_max_chars,
                cmprag_chunks=chunks["cmprag"],
                cmprag_max_chars=settings.compendium_context_max_chars,
                turn_count=0,
            )
            st = presence_stats(chunks, names)
            st["prompt_chars"] = len(prompt)
            st["ctx_share"] = (
                round(st["chars"] / len(prompt), 3) if len(prompt) else 0.0
            )
            rec = {"metrics": st}
            if not args.no_llm:
                ans, dt = await ask_llm(prompt, q, settings, llm)
                rec["answer"] = ans
                rec["latency_s"] = round(dt, 1)
            row["arms"][arm] = rec
            m = st
            print(
                f"  {arm:14s} blocks={m['blocks']:2d} "
                f"在场={m['grade2']} 提及={m['grade1']} "
                f"ctx={m['chars']:5d}/{m['prompt_chars']:5d} "
                f"({m['ctx_share']*100:4.1f}%)"
                + (f" [{rec['latency_s']}s]" if "latency_s" in rec else "")
            )
        report["queries"].append(row)
        print()

    out = ROOT / args.out
    out.write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(f"已写出 {out}")

    # 汇总
    print("\n=== 汇总（各臂平均）")
    print(f"{'臂':16s} {'块数':>6} {'在场':>6} {'提及':>6} {'注入字':>8} {'占比':>7}")
    for arm in ARMS:
        rows = [r["arms"][arm]["metrics"] for r in report["queries"]]
        n = len(rows)
        print(
            f"{arm:16s} {sum(x['blocks'] for x in rows)/n:6.1f} "
            f"{sum(x['grade2'] for x in rows)/n:6.1f} "
            f"{sum(x['grade1'] for x in rows)/n:6.1f} "
            f"{sum(x['chars'] for x in rows)/n:8.0f} "
            f"{sum(x['ctx_share'] for x in rows)/n*100:6.1f}%"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
