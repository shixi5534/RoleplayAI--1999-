# -*- coding: utf-8 -*-
"""清点 web 命名空间里的 70 条存量文档：它们是谁灌进来的、都是什么。"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

WEB = ROOT / "data" / "knowledge" / "web.json"


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    raw = json.loads(WEB.read_text(encoding="utf-8"))
    print(f"web.json 类型={type(raw).__name__}")
    if isinstance(raw, dict):
        print("顶层键:", list(raw.keys())[:10])
        items = raw.get("items") or raw.get("docs") or raw.get("chunks") or raw
    else:
        items = raw
    if isinstance(items, dict):
        items = list(items.values())
    print(f"条数 = {len(items)}\n")
    for i, it in enumerate(items[:40], 1):
        if not isinstance(it, dict):
            continue
        title = (
            it.get("title")
            or (it.get("metadata") or {}).get("title")
            or (it.get("metadata") or {}).get("source")
            or "?"
        )
        text = (it.get("text") or it.get("content") or "")[:70].replace("\n", " ")
        print(f"{i:>3}. {str(title)[:60]}")
        print(f"     {text}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
