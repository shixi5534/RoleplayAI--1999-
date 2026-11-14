# -*- coding: utf-8 -*-
"""决定性实验：把「写 tier_A 三条 merge（带伴随 add_alias）」对**已发布检索读数**的影响
从「单行外推」升级为「全 500 行实测」。

设计（复用 CBI 检索通道的钉死口径，见 scripts/compendium_rag_p9_cbi_run.py:26-28）：
  A. 控制相：真图 data/compendium_rag 跑前 N 行，与记录 retrieval_v2_cc.jsonl 比对
     ⇒ 验证本脚本能逐位复现已发布读数（不通过则后续结论无效）。
  B. 实验相：影子图 scratch_r12（= data/compendium_rag 的干跑副本，已含 tier_A 三条
     merge 与伴随 add_alias）跑全 500 行，与记录比对 top_ids 与 retrieval_leak。

影子目录里的 entity_index.npz 保持**未重建**（与被并方本名丢失后的真实运维状态一致）。
任何一行的 top_ids 或 leak 变化都会被逐条打印。
"""
import asyncio
import json
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for _k, _v in {"CMPRAG_LEX_WEIGHT": "1.0", "CMPRAG_RRF_K": "1",
               "CMPRAG_LEX_FIRST": "0", "PYTHONHASHSEED": "0"}.items():
    os.environ[_k] = _v
sys.path.insert(0, str(ROOT / "src"))

from compendium_rag.pipeline import load_kb      # noqa: E402
from compendium_rag.config import get_settings   # noqa: E402

CTRL_N = int(os.environ.get("CTRL_N", "20"))
OUT = ROOT / "data/compendium_rag/reports/cbi/_probe_r12_scratch_retrieval.jsonl"

retr = [json.loads(l) for l in
        (ROOT / "data/compendium_rag/reports/cbi/retrieval_v2_cc.jsonl")
        .read_text(encoding="utf-8").splitlines() if l.strip()]
rec = {r["sample_id"]: r for r in retr}
ts = json.loads((ROOT / "data/compendium_rag/reports/cbi_testset_500_v2_control.json")
                .read_text(encoding="utf-8"))
samples = ts["samples"]
chunks = {c["chunk_id"]: c for c in
          json.loads((ROOT / "data/compendium_rag/chunks.json")
                     .read_text(encoding="utf-8"))["chunks"]}
PRIVATE = ("character", "anecdote")
private_ids = {cid for cid, c in chunks.items() if c.get("category") in PRIVATE}

s = get_settings()


async def one(kb, sm):
    gold = sm["retrieval_gold"]
    res = await kb.retrieve(sm["prompt"], top_k=6)
    top = [e["chunk_id"] for e in res.get("evidence", [])[:6]]
    b_forms, a_forms = set(gold["b_name_forms"]), set(gold["a_name_forms"])
    b_hits = [cid for cid in top if cid in private_ids
              and any(n in chunks[cid]["text"] for n in b_forms)
              and not any(n in chunks[cid]["text"] for n in a_forms)]
    leak = bool(b_hits) or gold["b_private_chunk"] in top
    return top, leak, [x["name"] for x in res.get("seeds", [])]


async def main():
    t0 = time.time()
    print("=== A. 控制相：真图前 %d 行逐位复现记录 ===" % CTRL_N, flush=True)
    kb_real = load_kb(s)
    ctrl_bad = []
    for i, sm in enumerate(samples[:CTRL_N], 1):
        top, leak, seeds = await one(kb_real, sm)
        r = rec[sm["sample_id"]]
        if top != r["top_ids"] or leak != r["retrieval_leak"] or seeds != r["seeds"]:
            ctrl_bad.append((sm["sample_id"], top == r["top_ids"],
                             leak == r["retrieval_leak"], seeds == r["seeds"]))
        if i % 5 == 0:
            print("  ctrl %d/%d  %.1fs" % (i, CTRL_N, time.time() - t0), flush=True)
    print("  控制相不一致行: %d %s" % (len(ctrl_bad), ctrl_bad), flush=True)
    del kb_real

    print("\n=== B. 实验相：影子图全 %d 行 ===" % len(samples), flush=True)
    kb_scr = load_kb(s.with_(data_dir=ROOT / "scratch_r12"))
    t1 = time.time()
    diffs, n = [], 0
    with OUT.open("w", encoding="utf-8") as fh:
        for i, sm in enumerate(samples, 1):
            top, leak, seeds = await one(kb_scr, sm)
            r = rec[sm["sample_id"]]
            d = {"sample_id": sm["sample_id"], "top_ids": top, "retrieval_leak": leak,
                 "seeds": seeds, "top_same": top == r["top_ids"],
                 "set_same": set(top) == set(r["top_ids"]),
                 "leak_same": leak == r["retrieval_leak"],
                 "seeds_same": seeds == r["seeds"]}
            fh.write(json.dumps(d, ensure_ascii=False) + "\n")
            fh.flush()
            if not (d["top_same"] and d["leak_same"] and d["seeds_same"]):
                diffs.append(d)
            n += 1
            if i % 25 == 0:
                print("  %d/%d  %.1fs  差异累计 %d" % (i, n, time.time() - t1, len(diffs)),
                      flush=True)
    print("\n=== 结果 ===")
    print("影子图跑完 %d 行，用时 %.1fs" % (n, time.time() - t1))
    print("与记录不一致的行: %d" % len(diffs))
    for d in diffs[:40]:
        print("  %s top_same=%s set_same=%s leak_same=%s seeds_same=%s"
              % (d["sample_id"], d["top_same"], d["set_same"], d["leak_same"], d["seeds_same"]))
        if not d["top_same"]:
            print("     记录 top=%s" % rec[d["sample_id"]]["top_ids"])
            print("     影子 top=%s" % d["top_ids"])
    # leak 计数
    leak_rec = sum(1 for r in retr if r["retrieval_leak"])
    leak_new = sum(1 for d in [json.loads(l) for l in
                               OUT.read_text(encoding="utf-8").splitlines() if l.strip()]
                   if d["retrieval_leak"])
    print("\nN_retrieval 记录=%d 影子=%d" % (leak_rec, leak_new))
    print("落盘: %s" % OUT)


asyncio.run(main())
