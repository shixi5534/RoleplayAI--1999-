# -*- coding: utf-8 -*-
"""归因唯一的逐位差异行 C2-010-multi_role：是真图/影子图的分数差异，还是并列名次的
次级排序键翻动？（钉死 CBI 口径，两侧端到端各跑一遍并打印 RRF 分数）"""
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

SID = "C2-010-multi_role"
ts = json.loads((ROOT / "data/compendium_rag/reports/cbi_testset_500_v2_control.json")
                .read_text(encoding="utf-8"))
sm = next(s for s in ts["samples"] if s["sample_id"] == SID)
s = get_settings()


async def run(tag, data_dir):
    kb = load_kb(s.with_(data_dir=data_dir))
    res = await kb.retrieve(sm["prompt"], top_k=6)
    ev = res.get("evidence", [])
    print("--- %s ---" % tag)
    for i, e in enumerate(ev[:8], 1):
        print("  %2d  %.10f  %s" % (i, e.get("score", 0.0), e["chunk_id"]))
    print("  seeds =", [x["name"] for x in res.get("seeds", [])])
    return ev


async def main():
    a = await run("真图", ROOT / "data/compendium_rag")
    b = await run("影子", ROOT / "scratch_r12")
    sa = [(e["chunk_id"], round(e.get("score", 0.0), 10)) for e in a[:6]]
    sb = [(e["chunk_id"], round(e.get("score", 0.0), 10)) for e in b[:6]]
    print("\n真图 top6 (chunk,score):", sa)
    print("影子 top6 (chunk,score):", sb)
    print("集合相同:", {x[0] for x in sa} == {x[0] for x in sb})
    # 逐块比分
    da, db = dict(sa), dict(sb)
    print("\n逐块分数差:")
    for cid in sorted(set(da) | set(db)):
        print("  %-46s real=%.10f scratch=%.10f  Δ=%+.10f"
              % (cid, da.get(cid, -1), db.get(cid, -1), db.get(cid, 0) - da.get(cid, 0)))


asyncio.run(main())
