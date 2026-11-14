# -*- coding: utf-8 -*-
"""给角色卡的 header_templates.cmprag 加一条「不许用人设补细节」的禁令。

背景：批 3 端到端判读发现，块头禁令压得住「硬事实编造」（不能把别人台词说成自己说的），
但压不住「语气发挥」——`飞蛾` 答「朝着光走」、`康斯坦丁` 答「扇子/拿稳」，这些词
都不在注入块里，来自人设先验。

只改一个键，其余字节不动：按原卡键序重写，indent=2、ensure_ascii=False。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CARD = ROOT / "data" / "characters" / "wu_ming_zhe.json"

# 插在第 2 条（「只能讲片段里谁说了什么」）之后，紧跟同一条思路的收束
ANCHOR = "- 千万不要把别人的台词当成自己说的"
NEW_BULLET = (
    "- 片段里没提到的事，哪怕你的人设里知道，也要收住：直接说「我记不清了」"
    "「这个我说不准」，不要拿人设里的印象补细节；宁可少讲，也别编；\n"
)


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    raw = CARD.read_text(encoding="utf-8")
    card = json.loads(raw)
    hdr = card["prompt_config"]["header_templates"]
    before = hdr["cmprag"]
    if NEW_BULLET.strip() in before:
        print("[skip] 禁令已存在")
        return 0
    if ANCHOR not in before:
        print(f"[error] 找不到锚点：{ANCHOR}")
        return 1
    hdr["cmprag"] = before.replace(ANCHOR, NEW_BULLET + ANCHOR, 1)
    print(f"[header] cmprag {len(before)} → {len(hdr['cmprag'])} 字")
    CARD.write_text(
        json.dumps(card, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(f"[write] {CARD.stat().st_size} 字节")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
