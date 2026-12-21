# -*- coding: utf-8 -*-
"""增量抽取：只抽「没有任何模型缓存」的块。
阶段 1: cn:hy4flash-free（免费）；额度耗尽或连续失败 -> 阶段 2: cn:deepseek-v4.1-flash。
成功一块立刻落盘（ExtractionCache.put_raw），随时可停可续。
"""
import sys, os, json, time, asyncio, pathlib

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
import httpx
from compendium_rag import pipeline as P
from compendium_rag.config import get_settings
from compendium_rag.extract import (ExtractionCache, cache_key, PROMPT_VERSION,
                                    SYSTEM_PROMPT, build_user_prompt)
from compendium_rag.llm import parse_json_loose

MODELS = ["cn:hy4flash-free", "cn:deepseek-v4.1-flash"]
CACHED = ["cn:kimi-k2.6", "cn:glm-5.3-flash", "cn:hy4flash-free", "cn:deepseek-v4.1-flash"]
PER_MODEL = {
    "cn:hy4flash-free": {"max_tokens": 32768, "timeout": 900, "concurrency": 8},
    "cn:deepseek-v4.1-flash": {"max_tokens": 16384, "timeout": 300, "concurrency": 8, "effort": "low"},
}
STATE = ROOT / "tmp_upstream" / "extract_state.json"
LOGF = ROOT / "logs" / "compendium_extract_new_20261221.log"


def log(msg):
    line = f"{time.strftime('%H:%M:%S')} {msg}"
    print(line, flush=True)
    with open(LOGF, "a", encoding="utf-8") as f:
        f.write(line + "\n")


def load_missing(s, cache):
    chunks = P.load_chunks(s)
    missing = []
    for c in chunks:
        if any(cache.get_raw(cache_key(c, m, PROMPT_VERSION)) is not None for m in CACHED):
            continue
        missing.append(c)
    return missing


class QuotaOut(Exception):
    pass


async def call(client, s, model, chunk, cfg):
    body = {
        "model": model,
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": build_user_prompt(chunk)},
        ],
        "temperature": 0.1,
        "max_tokens": cfg["max_tokens"],
    }
    if cfg.get("effort"):
        body["reasoning_effort"] = cfg["effort"]
    t0 = time.time()
    r = await client.post(
        s.llm_base_url.rstrip("/") + "/chat/completions", json=body,
        headers={"Authorization": f"Bearer {s.llm_api_key}", "Content-Type": "application/json"},
        timeout=cfg["timeout"])
    dt = time.time() - t0
    txt = r.text
    if r.status_code != 200:
        low = txt.lower()
        if r.status_code == 429 or "14018" in txt or "额度已用尽" in txt or "quota" in low:
            raise QuotaOut(f"HTTP {r.status_code} {txt[:200]}")
        raise RuntimeError(f"HTTP {r.status_code} {txt[:200]}")
    d = r.json()
    u = d.get("usage") or {}
    quota = u.get("quota") or {}
    pct = quota.get("percent")
    if isinstance(pct, (int, float)) and pct >= 100:
        raise QuotaOut(f"quota percent={pct}")
    ch = (d.get("choices") or [{}])[0]
    msg = ch.get("message") or {}
    content = msg.get("content") or ""
    finish = ch.get("finish_reason") or ""
    if not content.strip():
        raise RuntimeError(f"empty content finish={finish} reasoning={len(msg.get('reasoning_content') or '')}")
    raw = parse_json_loose(content)
    if raw is None:
        raise RuntimeError(f"JSON 解析失败 finish={finish} len={len(content)}")
    return raw, dt, u


async def phase(s, cache, model, chunks, state):
    cfg = PER_MODEL[model]
    sem = asyncio.Semaphore(cfg["concurrency"])
    lock = asyncio.Lock()
    stop = {"flag": False, "reason": ""}
    done = {"ok": 0, "fail": 0}
    total = len(chunks)

    async with httpx.AsyncClient() as client:
        async def one(chunk):
            if stop["flag"]:
                return
            async with sem:
                if stop["flag"]:
                    return
                key = cache_key(chunk, model, PROMPT_VERSION)
                last = ""
                for attempt in range(1, 4):
                    try:
                        raw, dt, u = await call(client, s, model, chunk, cfg)
                        cache.put_raw(key, raw)
                        async with lock:
                            done["ok"] += 1
                            n = done["ok"]
                            if n % 10 == 0:
                                st = {"ok": done["ok"], "fail": done["fail"], "total": total,
                                      "model": model, "ts": time.strftime("%H:%M:%S")}
                                STATE.write_text(json.dumps(st, ensure_ascii=False), encoding="utf-8")
                                log(f"[{model}] ok={done['ok']} fail={done['fail']} / {total}  (last {dt:.1f}s, credit={u.get('credit')})")
                        return
                    except QuotaOut as e:
                        stop["flag"] = True
                        stop["reason"] = str(e)
                        return
                    except Exception as e:  # noqa
                        last = f"{type(e).__name__}: {e}"
                        await asyncio.sleep(2.0 * attempt)
                async with lock:
                    done["fail"] += 1
                    log(f"[{model}] FAIL {chunk.chunk_id}: {last[:160]}")

        tasks = [asyncio.create_task(one(c)) for c in chunks]
        await asyncio.gather(*tasks)
    return done, stop["reason"]


async def main():
    s = get_settings()
    cache = ExtractionCache(s.cache_dir)
    missing = load_missing(s, cache)
    log(f"===== start: 缺块 {len(missing)} (总 {len(P.load_chunks(s))}) =====")
    for model in MODELS:
        if not missing:
            break
        missing = load_missing(s, cache)
        if not missing:
            break
        log(f"--- phase {model}: {len(missing)} 块 ---")
        done, reason = await phase(s, cache, model, missing, STATE)
        log(f"--- phase {model} 结束 ok={done['ok']} fail={done['fail']} reason={reason!r} ---")
        if done["ok"] == 0 and reason == "":
            log("本阶段零成功，切下一模型")
    left = load_missing(s, cache)
    log(f"===== done: 仍缺 {len(left)} =====")
    return 0 if not left else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
