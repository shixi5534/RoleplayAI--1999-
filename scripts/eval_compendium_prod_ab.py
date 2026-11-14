"""按**生产真实路径**评测 compendium 的图通道 vs 向量通道。

为什么必须重写上一版消融脚本（诚实记录踩坑）：
    上一版直接调 `GraphRetriever.retrieve(q, weights={...})`。但读源码发现：
        `if qvec is not None: channels["vector"] = self.vector_channel(qvec, ...)`
    不传 qvec 时**向量通道被整段跳过**。于是 `no_vector` 与 `all` 结果完全相同，
    看起来像"向量零贡献"，实际是脚本没喂 qvec 造成的假象。

    更关键的是：**生产路径根本不走 GraphRetriever.retrieve**。
    `roleplay.core.knowledge.compendium_adapter.CompendiumSearcher.retrieve`
    手工组装了 graph + mention 两路 RRF，**完全没有向量路**，也不计算 qvec。
    全仓检索 `retrieve(..., qvec=` 零命中，证实这一点。

    所以「图 RAG 有没有加成」这个问题，在本项目里的真实答案是：
    **compendium 目前就是纯图 RAG（graph + mention），向量索引建了但没接。**
    本脚本量化的是「接入向量路能带来多少增量」——这才是可决策的问题。

做法：
    绕过 GraphRetriever 的默认分支，用与生产**完全相同**的两路（graph + mention）
    作为基线，再叠加向量路做对比。qvec 用 compendium 现成的 chunk 嵌入器算。

用法：
    python scripts/eval_compendium_prod_ab.py --limit 339
"""
from __future__ import annotations

import argparse
import asyncio
import json
import statistics
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from compendium_rag.embedder import OllamaEmbedder  # noqa: E402

EVAL_SET = ROOT / "data" / "eval_set_i" / "annotated.jsonl"


def load_rows(limit: int | None) -> list[dict]:
    rows = []
    for line in EVAL_SET.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            o = json.loads(line)
        except ValueError:
            continue
        if o.get("q"):
            rows.append(o)
        if limit and len(rows) >= limit:
            break
    return rows


def texts_of(retriever, evidences, top_k: int) -> list[str]:
    """Evidence 只有 chunk_id，文本要回 `.chunks` 表取（实测形状）。"""
    out = []
    for e in evidences[:top_k]:
        cid = getattr(e, "chunk_id", None)
        ch = retriever.chunks.get(cid) if cid else None
        if ch is not None:
            out.append(getattr(ch, "text", "") or "")
    return out


def evaluate(retriever, searcher, rows: list[dict], mode: str, top_k: int, qvec_map: dict) -> dict:
    """mode:
        'prod'      —— 生产默认：graph + mention（无向量）
        'with_vec'  —— graph + mention + vector（本次要评估的增量）
        'graph_only'—— 只 graph
        'vec_only'  —— 只 vector
    """
    ranks: list[int | None] = []
    empties = 0
    lat: list[float] = []
    cfg = searcher.settings

    for row in rows:
        ans = (row.get("answer") or "").strip()
        t0 = time.perf_counter()
        try:
            seeds = searcher.gate_seeds(row["q"])
            if not seeds:
                items = []
            else:
                channels: dict[str, dict] = {}
                if mode in ("prod", "with_vec", "graph_only"):
                    g, _ = retriever.graph_channel(
                        seeds,
                        damping=cfg.ppr_damping,
                        max_iter=min(int(cfg.ppr_max_iter), 76),
                        max_edges=searcher.graph_max_edges,
                    )
                    channels["graph"] = g
                    channels["mention"] = retriever.mention_channel(seeds)
                if mode in ("with_vec", "vec_only"):
                    qvec = qvec_map.get(row["q"])
                    if qvec is not None:
                        channels = (
                            {"vector": retriever.vector_channel(qvec, 30)}
                            if mode == "vec_only"
                            else {**channels, "vector": retriever.vector_channel(qvec, 30)}
                        )
                fused = retriever.rrf_fuse(
                    channels, k=cfg.rrf_k, top_n=max(searcher.rerank_pool, searcher.max_chunks)
                ) if channels else []
                items = texts_of(retriever, fused, top_k)
        except Exception as exc:  # noqa: BLE001
            print(f"  [warn] {exc}")
            items = []
        lat.append((time.perf_counter() - t0) * 1000)

        if not items:
            empties += 1
            ranks.append(None)
            continue
        rank = None
        for i, text in enumerate(items, 1):
            if ans and ans in text:
                rank = i
                break
        ranks.append(rank)

    n = max(1, len(rows))
    return {
        "n": len(rows),
        "recall@1": round(sum(1 for r in ranks if r == 1) / n, 4),
        "recall@3": round(sum(1 for r in ranks if r and r <= 3) / n, 4),
        "mrr": round(sum(1.0 / r for r in ranks if r) / n, 4),
        "empty_rate": round(empties / n, 4),
        "p50_ms": round(statistics.median(lat), 1),
    }


_EMB = None


def _get_embedder():
    """构造与建索引时同源的嵌入器（compendium_rag.embedder.OllamaEmbedder）。

    为什么必须同源：chunk 向量是用哪个模型/维度建的，query 就必须用同一个，
    否则余弦相似度没有意义（维度不符还会直接抛错）。
    """
    global _EMB
    if _EMB is not None:
        return _EMB
    from compendium_rag.config import get_settings as cmp_settings

    s = cmp_settings()
    _EMB = OllamaEmbedder(
        base_url=getattr(s, "ollama_base_url", "") or "http://localhost:11434",
        model=getattr(s, "embed_model", "nomic-embed-text"),
    )
    return _EMB


def embed_queries_sync(queries: list[str]) -> dict[str, list[float]]:
    """**在同一个事件循环内批量**算 query 向量。

    为什么不能在循环里逐条 asyncio.run：
        OllamaEmbedder 内部持有一个 httpx.AsyncClient，它绑定创建时的事件循环。
        `asyncio.run` 每次新建并关闭一个 loop，第二次调用时客户端绑的是已关闭的
        loop，会直接 `assert self._client is not None` 失败（实测）。
        批量 + 单 loop 既避开该问题，也把 N 次 HTTP 往返压成 1 次分批。
    """
    if not queries:
        return {}

    async def _run() -> dict[str, list[float]]:
        emb = _get_embedder()
        # OllamaEmbedder 是 **async context manager**：不进 `async with` 则
        # `self._client` 恒为 None，embed() 会在 `assert self._client is not None`
        # 处失败（实测踩到）。它不是普通对象，必须这样用。
        async with emb:
            vecs = await emb.embed(queries)
        return {q: list(v) for q, v in zip(queries, vecs)}

    try:
        return asyncio.run(_run())
    except Exception as exc:  # noqa: BLE001
        print(f"  [warn] 批量嵌入失败（向量路将不可用）：{exc}")
        return {}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=339)
    ap.add_argument("--top-k", type=int, default=5)
    ap.add_argument("--json", default="")
    args = ap.parse_args()

    rows = load_rows(args.limit)
    print(f"评测集：{len(rows)} 条\n")

    from roleplay.config import get_settings
    from roleplay.core.knowledge.factory import build_services

    svc = build_services(get_settings())
    searcher = svc.compendium.get()
    if searcher is None:
        raise SystemExit("compendium 未装配")
    retriever = searcher.retriever

    modes = [
        ("prod（生产默认：图+提及）", "prod"),
        ("with_vec（图+提及+向量）", "with_vec"),
        ("graph_only（只图）", "graph_only"),
        ("vec_only（只向量）", "vec_only"),
    ]
    print("预计算 query 向量（批量）…")
    qvecs = embed_queries_sync([r["q"] for r in rows])
    print(f"  得到 {len(qvecs)}/{len(rows)} 条向量")

    results = {}
    for label, mode in modes:
        print(f"跑 {label} …")
        results[label] = evaluate(retriever, searcher, rows, mode, args.top_k, qvecs)

    cols = [("", "配置", 28), ("n", "样本", 6), ("recall@1", "R@1", 8),
            ("recall@3", "R@3", 8), ("mrr", "MRR", 8),
            ("empty_rate", "空返回", 8), ("p50_ms", "P50(ms)", 9)]
    header = "".join(f"{lb:<{w}}" for _, lb, w in cols)
    print("\n" + header)
    print("-" * len(header))
    for label, r in results.items():
        line = f"{label:<28}"
        for k, _, w in cols[1:]:
            line += f"{str(r.get(k,'')):<{w}}"
        print(line)

    prod = results["prod（生产默认：图+提及）"]
    wv = results["with_vec（图+提及+向量）"]
    print("\n" + "=" * 64)
    d3 = wv["recall@3"] - prod["recall@3"]
    dm = wv["mrr"] - prod["mrr"]
    print(f"接入向量路的增量：R@3 {d3:+.3f}、MRR {dm:+.3f}")
    print("  → " + (
        "值得接入向量路" if d3 > 0.02
        else "增量很小，接入收益有限" if abs(d3) <= 0.02
        else "接入反而变差（不应接）"
    ))
    print("=" * 64)

    if args.json:
        Path(args.json).write_text(
            json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        print(f"\n已写入 {args.json}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
