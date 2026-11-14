"""compendium 内部三通道消融：图 / 向量 / 词法各自的净贡献。

为什么要做这个（而不只是"图 RAG vs 向量 RAG"）：
    compendium 本身已经是**三路 RRF**（graph_channel + vector_channel + lex_index），
    所以"换成图 RAG"这个问题在它的语境里不是二选一，而是**图这一路的边际贡献有多大**。
    直接把 compendium 整体和 lore_vector 比，只能说明"它语料对"，
    不能说明"图结构有用"——后者才是架构决策真正需要的证据。

做法：
    调 compendium_rag.retriever.retrieve 的 weights 参数把某一路权重置 0，
    其他路保持不变，在同一批 query 上对比。这是**受控消融**：
    语料、切块、嵌入、融合公式全部相同，唯一变量是通道权重。

口径：
    答案文本是否出现在 top_k 块里（确定性，无需 judge）。
    本评测集的 ref 是 compendium 的 doc id，所以这里的 id 命中也是有效的，
    但仍以答案文本为主口径，与前一个脚本保持一致。

用法：
    python scripts/eval_compendium_ablation.py --limit 339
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

EVAL_SET = ROOT / "data" / "eval_set_i" / "annotated.jsonl"

#: 消融配置：名字 → weights 覆盖（未列出的通道用默认权重）
#: compendium 的默认权重见 retriever.DEFAULT_WEIGHTS；这里用"关掉某一路"的方式，
#: 比"只留某一路"更贴近真实使用（融合公式与 rrf_k 都不变）。
ABLATIONS: dict[str, dict | None] = {
    "all（图+向量+词法，生产默认）": None,
    "no_graph（关掉图这一路）": {"graph": 0.0},
    "no_vector（关掉向量这一路）": {"vector": 0.0},
    "graph_only（只留图）": {"vector": 0.0, "lex": 0.0},
    "vector_only（只留向量）": {"graph": 0.0, "lex": 0.0},
}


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


def evaluate(searcher, rows: list[dict], weights: dict | None, top_k: int) -> dict:
    ranks: list[int | None] = []
    empties = 0
    lat: list[float] = []

    for row in rows:
        ans = (row.get("answer") or "").strip()
        t0 = time.perf_counter()
        try:
            res = searcher.retriever.retrieve(
                row["q"], top_k=top_k, weights=weights
            )
            # RetrievalResult 的实际形状（实测，别猜）：
            #   .evidence: list[Evidence]，每条只有 chunk_id / score / channels，**不带文本**
            #   .retriever.chunks: dict[chunk_id -> Chunk]，Chunk 才有 .text
            # 所以必须经 chunk_id 回表取文本——直接读 res.chunks 会拿到「字典」
            # 并因 len>0 而误判为有结果，实际一个文本都没有（这就是第一次跑出
            # 全部空返回率=1.0 的原因）。
            ev = getattr(res, "evidence", None) or []
            items = []
            for e in ev[:top_k]:
                cid = getattr(e, "chunk_id", None) or (
                    e.get("chunk_id") if isinstance(e, dict) else None
                )
                ch = searcher.retriever.chunks.get(cid) if cid else None
                items.append(ch if ch is not None else e)
        except Exception as exc:  # noqa: BLE001
            print(f"  [warn] {exc}")
            items = []
        lat.append((time.perf_counter() - t0) * 1000)

        if not items:
            empties += 1
            ranks.append(None)
            continue

        rank = None
        for i, c in enumerate(items[:top_k], 1):
            text = getattr(c, "text", "") or (
                c.get("text", "") if isinstance(c, dict) else ""
            )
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
        raise SystemExit("compendium 未装配（检查 ROLEPLAY_COMPENDIUM_ENABLED）")

    results = {}
    for label, w in ABLATIONS.items():
        print(f"跑 {label} …")
        results[label] = evaluate(searcher, rows, w, args.top_k)

    cols = [("", "配置", 30), ("n", "样本", 6), ("recall@1", "R@1", 8),
            ("recall@3", "R@3", 8), ("mrr", "MRR", 8),
            ("empty_rate", "空返回", 8), ("p50_ms", "P50(ms)", 9)]
    header = "".join(f"{lb:<{w}}" for _, lb, w in cols)
    print("\n" + header)
    print("-" * len(header))
    for label, r in results.items():
        line = f"{label:<30}"
        for k, _, w in cols[1:]:
            line += f"{str(r.get(k,'')):<{w}}"
        print(line)

    # 核心结论：图的边际贡献 = all - no_graph
    full = results.get("all（图+向量+词法，生产默认）")
    nog = results.get("no_graph（关掉图这一路）")
    gon = results.get("graph_only（只留图）")
    von = results.get("vector_only（只留向量）")
    print("\n" + "=" * 64)
    if full and nog:
        d3 = full["recall@3"] - nog["recall@3"]
        dm = full["mrr"] - nog["mrr"]
        print(f"图的边际贡献（all vs no_graph）：R@3 {d3:+.3f}、MRR {dm:+.3f}")
        print("  → " + (
            "图结构有正贡献" if d3 > 0.01 and dm > 0.005
            else "图结构贡献不显著（可能是向量已覆盖）" if abs(d3) <= 0.01
            else "图结构拖累整体（R@3 反而下降）"
        ))
    if gon and von:
        d3 = gon["recall@3"] - von["recall@3"]
        print(f"纯图 vs 纯向量：R@3 {gon['recall@3']:.3f} vs {von['recall@3']:.3f}（{d3:+.3f}）")
        print("  → " + (
            "纯图更强" if d3 > 0.01 else "纯向量更强" if d3 < -0.01 else "两者相当"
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
