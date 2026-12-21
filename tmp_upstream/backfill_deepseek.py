# -*- coding: utf-8 -*-
"""补抽：结构化转换后仍「零关系」的块，用 cn:deepseek-v4.1-flash 重抽。
（这 134 块 hy4flash-free 的原始输出实体为空或关系端点全解析不出来 → 无法入图）
成功 → 用 struct_new_cache._convert_one 规范成标准 raw → 写进 deepseek 的 cache_key 名下。
"""
from __future__ import annotations

import asyncio
import json
import sys
import time
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tmp_upstream"))

from compendium_rag import pipeline as P  # noqa: E402
from compendium_rag.config import get_settings  # noqa: E402
from compendium_rag.extract import (  # noqa: E402
    ExtractionCache, PROMPT_VERSION, cache_key, SYSTEM_PROMPT, build_user_prompt,
)
from compendium_rag.llm import parse_json_loose  # noqa: E402
import struct_new_cache as S  # noqa: E402

MODEL = "cn:deepseek-v4.1-flash"
OUT = ROOT / "tmp_upstream" / "backfill_out.log"
REPORT = ROOT / "tmp_upstream" / "struct_report.json"


def log(msg: str) -> None:
    line = f"{time.strftime('%H:%M:%S')} {msg}"
    print(line, flush=True)
    with open(OUT, "a", encoding="utf-8") as f:
        f.write(line + "\n")


async def call(client, s, chunk):
    body = {
        "model": MODEL,
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": build_user_prompt(chunk)},
        ],
        "temperature": 0.1,
        "max_tokens": 16384,
        "reasoning_effort": "low",
    }
    r = await client.post(
        s.llm_base_url.rstrip("/") + "/chat/completions", json=body,
        headers={"Authorization": f"Bearer {s.llm_api_key}"}, timeout=300)
    if r.status_code != 200:
        raise RuntimeError(f"HTTP {r.status_code}: {r.text[:200]}")
    d = r.json()
    ch = (d.get("choices") or [{}])[0]
    content = (ch.get("message") or {}).get("content") or ""
    if not content.strip():
        raise RuntimeError("empty content")
    raw = parse_json_loose(content)
    if raw is None:
        raise RuntimeError("JSON 解析失败")
    return raw


async def main() -> int:
    s = get_settings()
    chunks = {c.chunk_id: c for c in P.load_chunks(s)}
    cache = ExtractionCache(s.cache_dir)
    targets = json.loads((ROOT / "tmp_upstream" / "zero_rel_chunks.json").read_text(encoding="utf-8"))
    log(f"targets: {len(targets)}")

    sem = asyncio.Semaphore(8)
    lock = asyncio.Lock()
    ok = fail = 0

    async with httpx.AsyncClient() as client:
        async def one(cid):
            nonlocal ok, fail
            c = chunks[cid]
            key = cache_key(c, MODEL, PROMPT_VERSION)
            async with sem:
                for attempt in range(1, 4):
                    try:
                        raw = await call(client, s, c)
                        canon, meta = S._convert_one(raw)
                        # 写缓存：规范 raw + 原始留存（已有就不覆盖）
                        p = Path(cache._path(key))
                        p.parent.mkdir(parents=True, exist_ok=True)
                        tmp = p.with_suffix(".tmp")
                        tmp.write_text(json.dumps({
                            "__cache_format__": "raw", "normalizer": "n2",
                            "prompt_version": PROMPT_VERSION, "raw": canon,
                            "raw_before_struct": raw, "struct_v": "s1",
                        }, ensure_ascii=False), encoding="utf-8")
                        tmp.replace(p)
                        async with lock:
                            ok += 1
                            if ok % 10 == 0:
                                log(f"ok={ok} fail={fail} / {len(targets)}")
                            if canon["relations"]:
                                pass
                            else:
                                log(f"WARN 转换后仍 0 关系: {cid} ent={len(canon['entities'])}")
                        return
                    except Exception as e:  # noqa
                        last = f"{type(e).__name__}: {e}"
                        await asyncio.sleep(2 * attempt)
                async with lock:
                    fail += 1
                    log(f"FAIL {cid}: {last[:160]}")

        await asyncio.gather(*(one(c) for c in targets))
    log(f"done ok={ok} fail={fail}")
    return 0 if fail == 0 else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))

