"""批 3 前置：确认 LLM 端点可用（不回显任何密钥）。"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from roleplay.config import get_settings  # noqa: E402

s = get_settings()
prof = s.llm_profile()
print("provider =", s.llm_provider)
print("model    =", s.llm_model)
print("base_url =", s.llm_base_url)
print("has_key  =", bool(s.llm_api_key))

import httpx  # noqa: E402

try:
    r = httpx.post(
        s.llm_base_url.rstrip("/") + "/chat/completions",
        headers={"Authorization": f"Bearer {s.llm_api_key}"},
        json={
            "model": s.llm_model,
            "messages": [{"role": "user", "content": "回复两个字：收到"}],
            "max_tokens": 16,
            "temperature": 0,
        },
        timeout=30.0,
    )
    print("status =", r.status_code)
    if r.status_code == 200:
        data = r.json()
        print("reply  =", data["choices"][0]["message"]["content"][:40])
    else:
        print("body   =", r.text[:300])
except Exception as exc:  # noqa: BLE001
    print("ERROR:", type(exc).__name__, str(exc)[:200])
