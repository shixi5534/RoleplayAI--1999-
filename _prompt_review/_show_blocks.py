"""批 3 事实核查：把各臂实际注入的块正文打出来，人工核对回答是否有据。

用法：
    python _prompt_review/_show_blocks.py "77号公路" "飞蛾"
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

CASE = Path("_prompt_review/_arm_compare_deepseek.json")


def main() -> int:
    want = sys.argv[1:] or ["77号公路", "飞蛾"]
    data = json.loads(CASE.read_text(encoding="utf-8"))
    for q in data["queries"]:
        if not any(w in q["query"] for w in want):
            continue
        print("#" * 80)
        print("Q:", q["query"])
        for arm in ("cmprag",):
            a = q["arms"].get(arm) or {}
            blocks = a.get("blocks_detail") or a.get("chunks") or []
            print(f"--- arm={arm} blocks={a.get('blocks')}")
            for i, b in enumerate(blocks):
                text = b.get("text") if isinstance(b, dict) else str(b)
                meta = b.get("metadata") if isinstance(b, dict) else {}
                print(f"  [{i}] chapter={meta.get('chapter_title')} grade={meta.get('grade')} "
                      f"speakers={meta.get('speakers')}")
                print("      " + (text or "").replace("\n", " ")[:700])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
