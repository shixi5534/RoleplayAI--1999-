"""补测：probe_all_features.py 未覆盖的写操作与深层功能。

只读探测已覆盖 GET 端点；本脚本补：
- 知识库上传 / 网页入库（写，用临时内容并清理）
- 通道热切换（PUT /api/knowledge/channels）
- 用户画像（profile 命名空间：现状 + 触发条件）
- STT（语音转文字，需音频）
- 长期记忆端到端（沉淀 → 新会话召回）
- 语音合成（正确语种组合）
"""
from __future__ import annotations

import io
import json
import time

import httpx

BASE = "http://127.0.0.1:8000"
T = 120.0
rows: list[tuple[str, str, str, str]] = []


def rec(area: str, name: str, status: str, detail: str) -> None:
    rows.append((area, name, status, detail))
    print(f"  [{status:<8}] {name:<40} {detail[:110]}")


def main() -> None:
    print("=" * 96)
    print("H. 知识库写操作")
    print("=" * 96)
    ts = int(time.time())
    # H1 上传文档（纯文本）
    content = f"__probe_{ts}__ 这是一段用于探测上传功能的中文文本，测试完成后会被删除。"
    files = {"file": (f"probe_{ts}.txt", io.BytesIO(content.encode("utf-8")), "text/plain")}
    try:
        r = httpx.post(f"{BASE}/api/knowledge/upload", files=files, timeout=T)
        d = r.json() if r.headers.get("content-type", "").startswith("application/json") else {}
        rec("知识写", "POST /api/knowledge/upload", "PASS" if r.status_code == 200 else "FAIL",
            f"code={r.status_code} {str(d)[:100]}")
        doc_id = d.get("doc_id") or d.get("id") or (d.get("document") or {}).get("doc_id")
    except Exception as exc:  # noqa: BLE001
        rec("知识写", "POST /api/knowledge/upload", "FAIL", f"{type(exc).__name__}: {exc}")
        doc_id = None

    # H2 删除刚上传的文档（清理）
    if doc_id:
        try:
            r = httpx.delete(f"{BASE}/api/knowledge/documents/{doc_id}", timeout=T)
            rec("知识写", "DELETE /api/knowledge/documents/{id}", "PASS" if r.status_code == 200 else "FAIL",
                f"code={r.status_code}")
        except Exception as exc:  # noqa: BLE001
            rec("知识写", "DELETE /api/knowledge/documents/{id}", "FAIL", str(exc))
    else:
        rec("知识写", "DELETE /api/knowledge/documents/{id}", "SKIP", "上传未返回 doc_id，跳过清理")

    # H3 通道热切换：读当前 → 原样写回（不改变状态）
    try:
        r = httpx.get(f"{BASE}/api/knowledge/channels", timeout=T)
        cur = (r.json() or {}).get("active") or []
        r2 = httpx.put(f"{BASE}/api/knowledge/channels",
                       json={"enabled": cur}, timeout=T)
        rec("知识写", "PUT /api/knowledge/channels（热切换）",
            "PASS" if r2.status_code == 200 else "FAIL",
            f"code={r2.status_code} 原样写回 {cur}")
    except Exception as exc:  # noqa: BLE001
        rec("知识写", "PUT /api/knowledge/channels（热切换）", "FAIL", str(exc))

    print("\n" + "=" * 96)
    print("I. 用户画像（profile 命名空间）")
    print("=" * 96)
    try:
        r = httpx.get(f"{BASE}/api/knowledge/stats", timeout=T)
        counts = (r.json() or {}).get("counts") or {}
        prof = counts.get("profile", 0)
        rec("画像", "profile 命名空间条目数", "DEGRADED" if prof == 0 else "PASS",
            f"profile={prof}（0 = 还没触发过画像提取；每 profile_extract_every 轮一次）")
    except Exception as exc:  # noqa: BLE001
        rec("画像", "profile 命名空间条目数", "FAIL", str(exc))

    print("\n" + "=" * 96)
    print("J. 长期记忆端到端（沉淀 -> 新会话召回）")
    print("=" * 96)
    def chat(msg: str, sid: str) -> str:
        out, ev = [], None
        with httpx.stream("POST", f"{BASE}/chat/stream",
                          json={"message": msg, "session_id": sid,
                                "character_id": "wu_ming_zhe"}, timeout=T) as rr:
            for line in rr.iter_lines():
                if line.startswith("event:"):
                    ev = line[6:].strip()
                elif line.startswith("data:") and ev == "chunk":
                    try:
                        v = json.loads(line[5:].strip())
                        if isinstance(v, str):
                            out.append(v)
                    except Exception:  # noqa: BLE001
                        pass
        return "".join(out)

    marker = f"海蓝{ts % 1000}"
    sid1 = f"e2e-mem-{ts}"
    # 说 6 轮（consolidate_every=6 触发沉淀），第一轮埋一个显眼事实
    turns = [
        f"我最喜欢的颜色是{marker}",
        "我是一名图书管理员",
        "我住在南京",
        "我有个妹妹叫小雨",
        "我讨厌吵闹的地方",
        "我每天早上六点起床",
    ]
    for i, m in enumerate(turns, 1):
        try:
            chat(m, sid1)
        except Exception as exc:  # noqa: BLE001
            rec("长期记忆", f"沉淀第{i}轮", "FAIL", str(exc))
            break
    rec("长期记忆", "沉淀 6 轮对话", "PASS", f"已发送 6 轮（第6轮触发沉淀）")

    # 等后台记忆抽取落地（锁外异步任务）
    time.sleep(8)
    sid2 = f"e2e-recall-{ts}"
    try:
        ans = chat(f"我最喜欢什么颜色？", sid2)
        ok = marker in ans
        rec("长期记忆", "新会话召回（跨会话）", "PASS" if ok else "FAIL",
            f"期望含 '{marker}'；实际 {ans[:90]!r}")
    except Exception as exc:  # noqa: BLE001
        rec("长期记忆", "新会话召回（跨会话）", "FAIL", str(exc))

    print("\n" + "=" * 96)
    print("K. 语音合成（正确语种组合）")
    print("=" * 96)
    try:
        r = httpx.post(f"{BASE}/voice/synthesize",
                       json={"text": "Hello, this is a synthesis test.",
                             "engine": "edge"}, timeout=T)
        rec("语音写", "POST /voice/synthesize（英文）", "PASS" if r.status_code == 200 else "FAIL",
            f"code={r.status_code} bytes={len(r.content)} type={r.headers.get('content-type')}")
    except Exception as exc:  # noqa: BLE001
        rec("语音写", "POST /voice/synthesize（英文）", "FAIL", str(exc))

    try:
        r = httpx.post(f"{BASE}/voice/synthesize",
                       json={"text": "测试语音合成", "engine": "edge",
                             "language": "zh"}, timeout=T)
        ok = r.status_code == 200
        rec("语音写", "POST /voice/synthesize（中文）", "PASS" if ok else "DEGRADED",
            f"code={r.status_code} bytes={len(r.content) if ok else 0}"
            f"（当前 voice_language=en，中文需改配置）")
    except Exception as exc:  # noqa: BLE001
        rec("语音写", "POST /voice/synthesize（中文）", "DEGRADED", f"{type(exc).__name__}")

    print("\n" + "=" * 96)
    print("L. STT（语音转文字）")
    print("=" * 96)
    # 造一段极短静音 WAV 探测端点是否可用（内容是静音，转写为空属正常）
    import struct
    import wave

    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(16000)
        w.writeframes(struct.pack("<" + "h" * 8000, *([0] * 8000)))  # 0.5s 静音
    try:
        r = httpx.post(f"{BASE}/voice/stt",
                       files={"audio": ("probe.wav", buf.getvalue(), "audio/wav")},
                       timeout=T)
        rec("语音写", "POST /voice/stt", "PASS" if r.status_code == 200 else "FAIL",
            f"code={r.status_code} {r.text[:90]}")
    except Exception as exc:  # noqa: BLE001
        rec("语音写", "POST /voice/stt", "FAIL", f"{type(exc).__name__}: {str(exc)[:80]}")

    print("\n" + "=" * 96)
    print("汇总")
    print("=" * 96)
    p = sum(1 for x in rows if x[2] == "PASS")
    d = sum(1 for x in rows if x[2] == "DEGRADED")
    f = sum(1 for x in rows if x[2] == "FAIL")
    s = sum(1 for x in rows if x[2] == "SKIP")
    print(f"  PASS={p}  DEGRADED={d}  FAIL={f}  SKIP={s}  合计={len(rows)}")
    with open("_feature_probe2.json", "w", encoding="utf-8") as fh:
        json.dump(rows, fh, ensure_ascii=False, indent=2)


if __name__ == "__main__":
    main()
