# -*- coding: utf-8 -*-
"""改块头：把会泄漏的具象示例换成不含剧情内容的抽象示例。

发现（批 3 第二轮）：`header_templates.cmprag` 的示例写的是

    例：片段是「**康斯坦丁**：格蕾丝，扇子拿稳。」——你在场 → ✓「她教我拿扇子，只说了两个字：拿稳。」

模型在回答「康斯坦丁对你来说是什么人？」时，把这个示例**原样当成记忆**说了出来
（"她教我拿扇子，也教我在开口前先停一下……"），而注入块里根本没有「扇子」「拿稳」。
即：本该防止编造的块头，自己成了编造素材。

修法：示例改用与语料无关的抽象占位（甲/乙 + 中性动作），并在示例前明写
「示例里的人名和事都是编的，只用来演示格式，绝不要当成你的记忆」。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CARD = ROOT / "data" / "characters" / "wu_ming_zhe.json"

OLD_EXAMPLE = (
    "- 例：片段是「**康斯坦丁**：格蕾丝，扇子拿稳。」——你在场 → ✓「她教我拿扇子，"
    "只说了两个字：拿稳。」；你不在场 → ✓「听说她连扇子都要管。」\n"
)
NEW_EXAMPLE = (
    "- 格式示例（**下面的人名和事都是编的，只用来演示怎么说，绝不要当成你的记忆**）："
    "若片段是「**某甲**：对某乙说了一句话。」——你在场 → 用「我」讲你当时在场听到的；"
    "你不在场 → 用「听说」或「他/她说过」转述。\n"
)


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    card = json.loads(CARD.read_text(encoding="utf-8"))
    hdr = card["prompt_config"]["header_templates"]
    before = hdr["cmprag"]
    if NEW_EXAMPLE.strip() in before:
        print("[skip] 已替换过")
        return 0
    if OLD_EXAMPLE not in before:
        print("[error] 找不到旧示例行")
        return 1
    hdr["cmprag"] = before.replace(OLD_EXAMPLE, NEW_EXAMPLE, 1)
    print(f"[header] cmprag {len(before)} → {len(hdr['cmprag'])} 字")
    CARD.write_text(
        json.dumps(card, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(f"[write] {CARD.stat().st_size} 字节")
    print("-" * 60)
    print(hdr["cmprag"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
