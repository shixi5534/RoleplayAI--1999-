"""compendium 适配层检索变体评测（走**真实生产** `CompendiumSearcher.retrieve`）。

口径：本地 `data/eval_set_i/annotated.jsonl`（339 条），gold = `ref` 块文本出现在
`retrieve(q, set(), qvec=...)` 返回的 max_chunks=3 里。**不是**官方 300 题口径。

用法：
    .venv\\Scripts\\python.exe scripts\\eval_compendium_vector_channel.py ^
        --qvec-cache data\\_cache_qvecs_339.json ^
        --json data\\knowledge\\_audit\\compendium_lex_vector_339_20261222.json

一次跑多个对照（同一个已加载的 retriever，只换 settings + 是否传 qvec）：
  1. ``gm_only_rrf``      graph+mention，rrf_k=60，排序次级键 = RRF 融合分
  2. ``gm_vec_k60``       再开向量 w=3
  3. ``env_now``          **当前 .env 生效的适配层配置**（2026-12-22：+lex w=4, k=1）
  4. ``env_now_no_vec``   同 3 但不传 qvec（看向量还贡献多少）

qvec 由 roleplay 共享嵌入器（build_embedder）算，与线上同一实例、同一模型。
给了 ``--qvec-cache`` 且文件在 → 直接复用（跳过 339 次嵌入）。
"""
from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

EVAL = ROOT / "data" / "eval_set_i" / "annotated.jsonl"


def _load_rows(path: Path):
    return [json.loads(l) for l in path.read_text(encoding="utf-8").splitlines() if l.strip()]


async def _qvecs(queries, cache: Path | None):
    if cache is not None and cache.is_file():
        return json.loads(cache.read_text(encoding="utf-8"))
    from roleplay.core.knowledge.embedder import build_embedder, get_settings

    emb = build_embedder(get_settings())
    out = []
    t0 = time.perf_counter()
    for i, q in enumerate(queries):
        out.append(list(await emb.aembed_query(q)))
        if i % 50 == 0:
            print(f"  embed {i}/{len(queries)} ({time.perf_counter() - t0:.0f}s)", flush=True)
    if cache is not None:
        cache.write_text(json.dumps(out), encoding="utf-8")
    return out


def _clone(searcher, **kw):
    """同一 retriever，换一份 settings（frozen dataclass → replace）。"""
    from roleplay.core.knowledge.compendium_adapter import CompendiumSearcher

    st = replace(searcher.settings, **kw)
    kb = SimpleNamespace(retriever=searcher.retriever, settings=st)
    return CompendiumSearcher(kb, max_chunks=3, role_weight=0.3,
                              graph_max_edges=100, rerank_pool=24)


def _evaluate(searcher, rows, qvecs, use_qvec: bool):
    """gold 按块文本逐字比对（chunk_id 在 RetrievedChunk 里不暴露）。"""
    hits = hit1 = n = empty = 0
    rr = 0.0
    for i, r in enumerate(rows):
        cid = r.get("ref")
        gold = searcher.retriever.chunks.get(cid) if cid else None
        gold_text = str(getattr(gold, "text", "") or "").strip()
        out = searcher.retrieve(r["q"], set(), qvec=(qvecs[i] if use_qvec else None))
        if not out:
            empty += 1
            continue
        n += 1
        rank = next((k for k, c in enumerate(out) if c.text == gold_text), None)
        if rank is not None:
            hits += 1
            rr += 1.0 / (rank + 1)
            if rank == 0:
                hit1 += 1
    return {
        "n": n, "empty": empty, "hit@3": hits, "hit@3_pct": round(hits / max(n, 1) * 100, 1),
        "hit@1": hit1, "hit@1_pct": round(hit1 / max(n, 1) * 100, 1),
        "mrr": round(rr / max(n, 1), 4),
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--json", default="")
    ap.add_argument("--qvec-cache", default="")
    ap.add_argument("--limit", type=int, default=0)
    args = ap.parse_args()

    from compendium_rag.config import get_settings as cmp_settings
    from roleplay.core.knowledge.compendium_adapter import CompendiumRegistry

    cs = cmp_settings()
    rows = _load_rows(EVAL)
    if args.limit:
        rows = rows[: args.limit]
    cache = Path(args.qvec_cache) if args.qvec_cache else None
    qvecs = asyncio.run(_qvecs([r["q"] for r in rows], cache))

    reg = CompendiumRegistry("data/compendium_rag", max_chunks=3, role_weight=0.3,
                             graph_max_edges=100, rerank_pool=24)
    searcher = reg.get()

    gm = _clone(searcher, adapter_vector_weight=0.0, adapter_lex_weight=0.0,
                adapter_rrf_k=60)
    gmv = _clone(searcher, adapter_vector_weight=3.0, adapter_lex_weight=0.0,
                 adapter_rrf_k=60)

    variants = {
        "gm_only_rrf": (gm, False),
        "gm_vec_k60": (gmv, True),
        "env_now": (searcher, True),
        "env_now_no_vec": (searcher, False),
    }
    res = {
        "dataset": str(EVAL).replace("\\", "/"),
        "note": "本地 339 集，gold=ref 块文本进 top3；非官方 300 题口径",
        "cfg_notes": "adapter_* 是适配层专用旋钮（不动 KnowledgeBase.retrieve 的冻结口径）",
        "config": {
            "adapter_vector_enabled": cs.adapter_vector_enabled,
            "vector_top": cs.vector_top,
            "adapter_vector_weight": cs.adapter_vector_weight,
            "adapter_lex_weight": cs.adapter_lex_weight,
            "adapter_rrf_k": cs.adapter_rrf_k,
            "graph_weight": cs.graph_weight,
            "embed_model": cs.embed_model,
            "chunks": len(searcher.retriever.chunks),
            "index_rows": int(searcher.retriever.chunk_index.size)
            if searcher.retriever.chunk_index is not None else 0,
        },
        "variants": {},
    }
    for name, (sc, use_qvec) in variants.items():
        res["variants"][name] = _evaluate(sc, rows, qvecs, use_qvec)
        print(name, res["variants"][name], flush=True)

    if args.json:
        p = Path(args.json)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(res, ensure_ascii=False, indent=2), encoding="utf-8")
        print("wrote", p)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
