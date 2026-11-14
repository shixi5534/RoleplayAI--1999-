# -*- coding: utf-8 -*-
"""确认 7863（主网关，DSH 自己用）与 7864（干净测试实例）都活着，
并区分二者的人设透传状态（7863 处于提示词降级窗口时会丢弃 system）。"""
from __future__ import annotations

import sys

import httpx

BODY = {
    "model": "cn:deepseek-v4.1-flash",
    "messages": [
        {"role": "system", "content": "你是名叫格蕾丝的猫，只回「喵」。"},
        {"role": "user", "content": "你叫什么？"},
    ],
    "max_tokens": 1000,
}
HEAD = {"Authorization": "Bearer wb2api-local-key"}


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    for port in (7863, 7864):
        try:
            r = httpx.post(
                f"http://127.0.0.1:{port}/v1/chat/completions",
                json=BODY,
                headers=HEAD,
                timeout=60.0,
            )
            d = r.json()
            usage = d.get("usage") or {}
            answer = (d["choices"][0]["message"].get("content") or "")[:40]
            pt = usage.get("prompt_tokens")
            ok = "喵" in answer
            print(f"[{port}] prompt_tokens={pt} system生效={ok} 答={answer!r}")
        except Exception as exc:  # noqa: BLE001
            print(f"[{port}] 不可用：{type(exc).__name__}: {exc}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
