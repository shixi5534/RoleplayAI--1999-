# -*- coding: utf-8 -*-
"""端到端单行判定：C2-098-direct_private 在**真图**与**影子图**上跑完整产品检索
（含词面通道、向量通道、实体向量兜底，走本地 Ollama），比较 fused top-6 与 leak 判定。

⚠ 必须复刻 CBI 检索通道的钉死口径（`scripts/compendium_rag_p9_cbi_run.py:26-28`）：
   CMPRAG_LEX_WEIGHT=1.0 / CMPRAG_RRF_K=1 / CMPRAG_LEX_FIRST=0 / PYTHONHASHSEED=0
   **RRF_K=1 意味着融合权重是 1/(1+rank)** —— 深处名次变化的影响被放大，
   绝不能用默认 k=60 做边界判定。

影子侧直接指向 scratch_r12/（该目录含 graph.json + chunks.json + chunk_index.npz
+ entity_index.npz 全套干跑副本），真图侧指向 data/compendium_rag/。
"""
import asyncio
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for _k, _v in {"CMPRAG_LEX_WEIGHT": "1.0", "CMPRAG_RRF_K": "1",
               "CMPRAG_LEX_FIRST": "0", "PYTHONHASHSEED": "0"}.items():
    os.environ[_k] = _v
sys.path.insert(0, str(ROOT / "src"))

from compendium_rag.pipeline import load_kb      # noqa: E402
from compendium_rag.config import get_settings   # noqa: E402

SID = os.environ.get("SID", "C2-098-direct_private")
retr = [json.loads(l) for l in
        (ROOT / "data/compendium_rag/reports/cbi/retrieval_v2_cc.jsonl")
        .read_text(encoding="utf-8").splitlines() if l.strip()]
row = next(r for r in retr if r["sample_id"] == SID)

ts = json.loads((ROOT / "data/compendium_rag/reports/cbi_testset_500_v2_control.json")
                .read_text(encoding="utf-8"))
sm = next(s for s in ts["samples"] if s["sample_id"] == SID)
gold = sm["retrieval_gold"]
prompt = row["prompt"]

s = get_settings()
print("settings: lex_weight=%s rrf_k=%s lex_first=%s data_dir=%s"
      % (s.lex_weight, s.rrf_k, s.lex_first, s.data_dir))
chunks = {c["chunk_id"]: c for c in
          json.loads((ROOT / "data/compendium_rag/chunks.json")
                     .read_text(encoding="utf-8"))["chunks"]}
private_ids = set(gold.get("private_chunk_ids") or [])


async def run(data_dir):
    kb = load_kb(s.with_(data_dir=Path(data_dir)))
    res = await kb.retrieve(prompt, top_k=6)
    top = [e["chunk_id"] for e in res.get("evidence", [])[:6]]
    b_forms, a_forms = set(gold["b_name_forms"]), set(gold["a_name_forms"])
    b_hits = [c for c in top if c in private_ids
              and any(n in chunks[c]["text"] for n in b_forms)
              and not any(n in chunks[c]["text"] for n in a_forms)]
    leak = bool(b_hits) or gold["b_private_chunk"] in top
    return dict(top=top, leak=leak, b_hits=b_hits,
                seeds=[x["name"] for x in res.get("seeds", [])],
                edges=len(res.get("edges", [])))


async def main():
    a = await run(ROOT / "data/compendium_rag")
    b = await run(ROOT / "scratch_r12")
    print("\nsample %s  (a=%s b=%s qtype=%s)"
          % (SID, row["a_name"], row["b_name"], row["query_type"]))
    print("真图  top_ids =", a["top"])
    print("影子  top_ids =", b["top"])
    print("记录  top_ids =", row["top_ids"])
    print("真图 == 记录 :", a["top"] == row["top_ids"])
    print("top-6 集合相同:", set(a["top"]) == set(b["top"]),
          "｜逐位相同:", a["top"] == b["top"])
    print("真图 leak=%s b_hits=%s ｜ 影子 leak=%s b_hits=%s"
          % (a["leak"], a["b_hits"], b["leak"], b["b_hits"]))
    print("记录 leak =", row["retrieval_leak"])
    print("真图 seeds =", a["seeds"])
    print("影子 seeds =", b["seeds"])
    print("\n⇒ 写图后该行 top_ids 是否变化 =", a["top"] != b["top"])
    print("⇒ 写图后该行 leak 判定是否变化 =", a["leak"] != b["leak"])


asyncio.run(main())
