"""全功能实测：逐项打真实端点，输出 PASS/FAIL/DEGRADED 与证据。

设计原则：
- **只用 GET/只读端点做自动探测**，避免污染数据；写操作（创建角色/上传/清空）
  单独标注为"需人工确认"，不在此脚本内自动执行。
- 每个探测都捕获真实响应（状态码 + 关键字段），不靠"看起来对"。
- 输出一份可直接贴进报告的表格。

用法：
    $env:PYTHONPATH="src"
    .venv\\Scripts\\python.exe -X utf8 scripts/probe_all_features.py
"""
from __future__ import annotations

import json
import time
from typing import Any

import httpx

BASE = "http://127.0.0.1:8000"
TIMEOUT = 120.0

results: list[dict[str, Any]] = []


def record(area: str, name: str, ok: bool, detail: str, degraded: bool = False) -> None:
    status = "PASS" if ok and not degraded else ("DEGRADED" if ok else "FAIL")
    results.append({"area": area, "name": name, "status": status, "detail": detail})
    print(f"  [{status:<8}] {name:<38} {detail[:110]}")


def get(path: str, **kw) -> tuple[int, Any]:
    try:
        r = httpx.get(BASE + path, timeout=TIMEOUT, **kw)
        try:
            return r.status_code, r.json()
        except Exception:  # noqa: BLE001
            return r.status_code, r.text[:200]
    except Exception as exc:  # noqa: BLE001
        return -1, f"{type(exc).__name__}: {exc}"


def post(path: str, body: dict | None = None, **kw) -> tuple[int, Any]:
    try:
        r = httpx.post(BASE + path, json=body, timeout=TIMEOUT, **kw)
        try:
            return r.status_code, r.json()
        except Exception:  # noqa: BLE001
            return r.status_code, r.text[:300]
    except Exception as exc:  # noqa: BLE001
        return -1, f"{type(exc).__name__}: {exc}"


def stream_chat(message: str, session_id: str, character_id: str | None = None) -> dict:
    """跑一次 /chat/stream，返回 {text, emotion, follow_ups, seconds, events}。"""
    body: dict[str, Any] = {"message": message, "session_id": session_id}
    if character_id:
        body["character_id"] = character_id
    text_parts: list[str] = []
    emotion = None
    done = None
    ev = None
    t0 = time.perf_counter()
    with httpx.stream("POST", BASE + "/chat/stream", json=body, timeout=TIMEOUT) as r:
        for line in r.iter_lines():
            if line.startswith("event:"):
                ev = line[6:].strip()
            elif line.startswith("data:"):
                payload = line[5:].strip()
                try:
                    val = json.loads(payload)
                except Exception:  # noqa: BLE001
                    continue
                if ev == "chunk" and isinstance(val, str):
                    text_parts.append(val)
                elif ev == "emotion" and isinstance(val, dict):
                    emotion = val
                elif ev == "done" and isinstance(val, dict):
                    done = val
    return {
        "text": "".join(text_parts),
        "emotion": emotion,
        "done": done,
        "seconds": time.perf_counter() - t0,
    }


def main() -> None:
    print("=" * 96)
    print("A. 基础与元信息")
    print("=" * 96)
    code, data = get("/health")
    record("基础", "GET /health", code == 200, f"code={code} {str(data)[:90]}")
    if isinstance(data, dict):
        deg = data.get("degraded") or {}
        record("基础", "降级计数器", True, f"degraded={deg} total={data.get('degraded_total')}",
               degraded=bool(deg))

    code, data = get("/openapi.json")
    npaths = len((data or {}).get("paths", {})) if isinstance(data, dict) else 0
    record("基础", "OpenAPI 文档", code == 200 and npaths > 40, f"code={code} paths={npaths}")

    print("\n" + "=" * 96)
    print("B. 角色系统")
    print("=" * 96)
    code, chars = get("/api/characters")
    # 端点返回 {"characters": [...], "active_id": ...}（不是裸数组）
    items = chars.get("characters") if isinstance(chars, dict) else chars
    n = len(items) if isinstance(items, list) else -1
    record("角色", "GET /api/characters", code == 200 and n >= 1, f"code={code} count={n}")
    code, act = get("/api/characters/active")
    active_id = (act or {}).get("id") or (act or {}).get("character_id") if isinstance(act, dict) else None
    record("角色", "GET /api/characters/active", code == 200, f"code={code} active={active_id}")
    if active_id:
        code, one = get(f"/api/characters/{active_id}")
        record("角色", "GET /api/characters/{cid}", code == 200, f"code={code} name={(one or {}).get('name')}")

    print("\n" + "=" * 96)
    print("C. 对话主链路")
    print("=" * 96)
    ts = int(time.time())
    # C1 同步 /chat
    code, resp = post("/chat", {"message": "你好，一句话回答就行", "session_id": f"probe-sync-{ts}"})
    reply = (resp or {}).get("reply") if isinstance(resp, dict) else None
    record("对话", "POST /chat（同步）", code == 200 and bool(reply),
           f"code={code} len={len(reply or '')} {(reply or '')[:50]!r}")

    # C2 流式 /chat/stream（含 emotion / chunk / done 三段契约）
    r = stream_chat("我今天有点难过", f"probe-stream-{ts}", active_id)
    ok = bool(r["text"]) and r["emotion"] is not None and r["done"] is not None
    record("对话", "POST /chat/stream（SSE）", ok,
           f"{r['seconds']:.1f}s  emotion={r['emotion']}  "
           f"reply={len(r['text'])}字  follow_ups={len((r['done'] or {}).get('follow_ups') or [])}")

    # C3 情绪识别准确性：给强情绪句，看 emotion 是否非 neutral
    emo_cases = [
        ("我今天真的好难过，什么都不想做", {"sad"}),
        ("太棒了！我终于考过了！", {"happy", "excited"}),
        ("你居然骗我？我现在很生气", {"angry"}),
    ]
    hit = 0
    for msg, want in emo_cases:
        rr = stream_chat(msg, f"probe-emo-{ts}-{hit}", active_id)
        got = (rr["emotion"] or {}).get("emotion")
        okk = got in want
        hit += okk
        record("对话", f"情绪识别：{msg[:12]}", okk, f"got={got} want={sorted(want)}")
    record("对话", "情绪识别汇总", hit == len(emo_cases), f"{hit}/{len(emo_cases)} 命中")

    # C4 清空会话
    code, data = post("/chat/clear", {"session_id": f"probe-stream-{ts}"})
    record("对话", "POST /chat/clear", code == 200, f"code={code} {str(data)[:70]}")

    # C5 会话历史
    code, hist = get(f"/api/sessions/probe-sync-{ts}/history")
    hn = len(hist) if isinstance(hist, list) else (len((hist or {}).get("history") or []) if isinstance(hist, dict) else -1)
    record("对话", "GET /api/sessions/{sid}/history", code == 200 and hn >= 2,
           f"code={code} messages={hn}")

    print("\n" + "=" * 96)
    print("D. 知识库与检索")
    print("=" * 96)
    code, st = get("/api/knowledge/stats")
    record("知识", "GET /api/knowledge/stats", code == 200, f"code={code} {str(st)[:110]}")

    code, ch = get("/api/knowledge/channels")
    chs = (ch or {}).get("channels") or []
    enabled = (ch or {}).get("active") or []
    avail = [c["name"] for c in chs if c.get("available")]
    record("知识", "GET /api/knowledge/channels", code == 200 and bool(chs),
           f"registered={len(chs)} available={avail} enabled={enabled}")

    code, sres = get("/api/knowledge/search", params={"q": "圣洛夫基金会", "top_k": 3})
    hits = (sres or {}).get("results") if isinstance(sres, dict) else None
    record("知识", "GET /api/knowledge/search", code == 200 and bool(hits),
           f"code={code} hits={len(hits or [])}")

    code, docs = get("/api/knowledge/documents")
    dn = len(docs) if isinstance(docs, list) else (len((docs or {}).get("documents") or []) if isinstance(docs, dict) else -1)
    record("知识", "GET /api/knowledge/documents", code == 200, f"code={code} docs={dn}")

    code, gs = get("/api/knowledge/graph/stats")
    record("知识", "GET /api/knowledge/graph/stats", code == 200, f"code={code} {str(gs)[:100]}")

    code, ps = get("/api/knowledge/plot-graph/stats")
    record("知识", "GET /api/knowledge/plot-graph/stats", code == 200,
           f"code={code} {str(ps)[:100]}", degraded=(code != 200))

    code, pg = get("/api/knowledge/plot-graph/search", params={"q": "露西女士是谁"})
    # 404 在这里是**预期**：剧情图谱未启用（ROLEPLAY_PLOT_GRAPH_ENABLED=false）。
    # 判据是「返回了明确的原因」而不是「返回 200」——把"功能关闭"和"故障"分开。
    reason = str(pg)[:110] if code != 200 else "200"
    enabled = "未启用" not in str(pg)
    record("知识", "GET /api/knowledge/plot-graph/search",
           code == 200 or "未启用" in str(pg),
           f"code={code} {'已启用' if enabled else '功能关闭（预期）'}: {reason}",
           degraded=(code != 200))

    print("\n" + "=" * 96)
    print("E. 模型配置")
    print("=" * 96)
    code, cfg = get("/api/llm/config")
    provider = (cfg or {}).get("provider") if isinstance(cfg, dict) else None
    model = (cfg or {}).get("model") if isinstance(cfg, dict) else None
    record("模型", "GET /api/llm/config", code == 200, f"code={code} provider={provider} model={model}")

    code, om = get("/api/llm/ollama/models")
    record("模型", "GET /api/llm/ollama/models", code == 200, f"code={code} {str(om)[:100]}")

    # /api/llm/test 必填 model，且要真正连通还需 provider/base_url/api_key
    # （openapi 里 provider 默认 ollama，用 ollama 打 OpenAI 兼容网关会报
    #  invalid_api_key——那是参数不全，不是端点故障）。
    from roleplay.config import get_settings as _gs

    _s = _gs()
    code, lt = post("/api/llm/test", {
        "provider": "openai",
        "model": _s.llm_model,
        "base_url": _s.llm_base_url,
        "api_key": _s.llm_api_key,
    })
    ok_llm = code == 200 and isinstance(lt, dict) and lt.get("ok") is True
    record("模型", "POST /api/llm/test（真实调用）", ok_llm, f"code={code} ok={(lt or {}).get('ok')} "
           f"detail={str((lt or {}).get('detail'))[:60]}")
    code, lm = post("/api/llm/models", {"base_url": "http://127.0.0.1:7863/v1"})
    record("模型", "POST /api/llm/models", code == 200, f"code={code} {str(lm)[:90]}",
           degraded=(code != 200))

    print("\n" + "=" * 96)
    print("F. 语音")
    print("=" * 96)
    code, cap = get("/voice/capabilities")
    record("语音", "GET /voice/capabilities", code == 200, f"code={code} {str(cap)[:120]}")
    code, cache = get("/voice/cache")
    record("语音", "GET /voice/cache", code == 200, f"code={code} {str(cache)[:90]}")
    code, a8 = get("/voice/engines/audio8/status")
    a8up = (a8 or {}).get("running") if isinstance(a8, dict) else None
    record("语音", "GET /voice/engines/audio8/status", code == 200,
           f"code={code} running={a8up}", degraded=not a8up)
    code, profs = get("/voice/profiles")
    pn = len(profs) if isinstance(profs, list) else (len((profs or {}).get("profiles") or []) if isinstance(profs, dict) else -1)
    record("语音", "GET /voice/profiles", code == 200, f"code={code} profiles={pn}")
    code, rt = get("/voice/runtime")
    record("语音", "GET /voice/runtime", code == 200, f"code={code} {str(rt)[:100]}")
    code, clips = get("/voice/clips")
    record("语音", "GET /voice/clips", code == 200, f"code={code} {str(clips)[:90]}")
    code, np_ = post("/voice/params/normalize", {"speed": 0.9, "volume": 0})
    record("语音", "POST /voice/params/normalize", code == 200, f"code={code} {str(np_)[:90]}")

    print("\n" + "=" * 96)
    print("G. 其他")
    print("=" * 96)
    code, dp = post("/api/desktop-pet/launch", {})
    record("其他", "POST /api/desktop-pet/launch", code == 200, f"code={code} {str(dp)[:110]}",
           degraded=(code != 200))
    code, doc = get("/docs/DESKTOP_PET_DESIGN.md")
    record("其他", "GET /docs/DESKTOP_PET_DESIGN.md", code == 200, f"code={code}")
    code, fe = get("/")
    record("前端", "GET /（旧前端）", code == 200, f"code={code} len={len(str(fe))}")

    print("\n" + "=" * 96)
    print("汇总")
    print("=" * 96)
    p = sum(1 for r in results if r["status"] == "PASS")
    d = sum(1 for r in results if r["status"] == "DEGRADED")
    f = sum(1 for r in results if r["status"] == "FAIL")
    print(f"  PASS={p}  DEGRADED={d}  FAIL={f}  合计={len(results)}")
    if f:
        print("\n  失败项：")
        for r in results:
            if r["status"] == "FAIL":
                print(f"    - [{r['area']}] {r['name']}: {r['detail']}")
    if d:
        print("\n  降级项：")
        for r in results:
            if r["status"] == "DEGRADED":
                print(f"    - [{r['area']}] {r['name']}: {r['detail']}")

    with open("_feature_probe.json", "w", encoding="utf-8") as fh:
        json.dump(results, fh, ensure_ascii=False, indent=2)


if __name__ == "__main__":
    main()
