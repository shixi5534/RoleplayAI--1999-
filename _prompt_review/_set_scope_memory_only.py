# -*- coding: utf-8 -*-
"""把角色卡的 knowledge_scope 收敛到「长期记忆 + 对话情节」，
不再让 lore_wu_ming_zhe（92 块 B站视频转写）与 web（70 条历史网页垃圾）进入上下文。
图 RAG（cmprag）与 lore 关系图谱（graph）走各自独立通道，不受 knowledge_scope 影响。
"""
from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CARD = ROOT / "data" / "characters" / "wu_ming_zhe.json"
BACKUP = ROOT / "_prompt_review" / "wu_ming_zhe.json.before-scope-20261023"
NEW_SCOPE = ["events", "episodic"]


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    raw = json.loads(CARD.read_text(encoding="utf-8"))
    old = raw.get("knowledge_scope")
    if old == NEW_SCOPE:
        print(f"已是目标值 {NEW_SCOPE}，无改动")
        return 0

    shutil.copy2(CARD, BACKUP)
    print(f"备份 → {BACKUP.name} ({BACKUP.stat().st_size} 字节)")

    raw["knowledge_scope"] = NEW_SCOPE
    CARD.write_text(json.dumps(raw, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"knowledge_scope: {old} → {NEW_SCOPE}")
    print(f"卡片大小 {CARD.stat().st_size} 字节")

    # 复核：读回来确认键序与内容
    back = json.loads(CARD.read_text(encoding="utf-8"))
    assert back["knowledge_scope"] == NEW_SCOPE
    keys = list(back.keys())
    print(f"键数 {len(keys)}；knowledge_scope 位于第 {keys.index('knowledge_scope') + 1} 位")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
