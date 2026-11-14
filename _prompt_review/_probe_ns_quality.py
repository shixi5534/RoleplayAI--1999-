# -*- coding: utf-8 -*-
"""清点 lore_wu_ming_zhe（461 块）与 events:wu_ming_zhe（4 块）的真实内容质量，
判断 knowledge_scope 到底该留哪些命名空间。"""
from __future__ import annotations

import json
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

KN = ROOT / "data" / "knowledge"


def load(p: Path):
    raw = json.loads(p.read_text(encoding="utf-8"))
    if isinstance(raw, dict):
        for k in ("items", "docs", "chunks"):
            if k in raw:
                return raw[k]
        return list(raw.values())
    return raw


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")

    lore = load(KN / "lore_wu_ming_zhe.json")
    print(f"lore_wu_ming_zhe: {len(lore)} 块")
    kinds = Counter()
    for it in lore:
        t = (it.get("text") or it.get("content") or "") if isinstance(it, dict) else str(it)
        if "bilibili.com" in t or "UP主" in t or "来源：B站" in t:
            kinds["B站视频转写"] += 1
        elif t.startswith("【对话场景示例") or "**参考反应**" in t:
            kinds["人工写的场景示例"] += 1
        elif t.startswith("【") or t.startswith("#"):
            kinds["带标题的人工条目"] += 1
        else:
            kinds["其它"] += 1
    for k, v in kinds.most_common():
        print(f"   {k}: {v}")

    print("\n--- 抽 3 条「带标题的人工条目」")
    n = 0
    for it in lore:
        t = (it.get("text") or it.get("content") or "") if isinstance(it, dict) else str(it)
        if "bilibili.com" not in t and t.startswith("【") and "参考反应" not in t:
            print(f"  · {t[:130]}")
            n += 1
            if n >= 3:
                break

    ev = load(KN / "events%3Awu_ming_zhe.json")
    print(f"\nevents:wu_ming_zhe: {len(ev)} 条")
    for i, it in enumerate(ev, 1):
        if isinstance(it, dict):
            md = it.get("metadata") or {}
            print(f"  {i}. len={len(it.get('text','') or '')} meta_keys={list(md)[:6]}")
            print(f"     {str(it.get('text') or it.get('content'))[:120]}")
        else:
            print(f"  {i}. {str(it)[:120]}")

    web = load(KN / "web.json")
    print(f"\nweb: {len(web)} 条（这些是知识库里已入库的网页，本轮未联网也会被检索到）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
