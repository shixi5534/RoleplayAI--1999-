"""从批 3 报告生成 markdown 指标表（各臂 × 各查询），供报告与计划文件引用。

用法：
    python _prompt_review/_summarize_report.py <report.json>
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

ARMS = ("none", "vector", "plot+graph", "cmprag", "cmprag+graph")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("report", type=Path)
    args = ap.parse_args()

    data = json.loads(args.report.read_text(encoding="utf-8"))
    meta = data.get("meta") or {}
    print(f"模型 `{meta.get('model')}` @ `{meta.get('base_url')}`\n")

    print("| 查询 | " + " | ".join(ARMS) + " |")
    print("|" + "---|" * (len(ARMS) + 1))
    for row in data["queries"]:
        cells = []
        for arm in ARMS:
            m = row["arms"][arm]["metrics"]
            cells.append(f"{m['blocks']}块/{m['grade2']}+{m['grade1']}")
        print(f"| {row['query']} | " + " | ".join(cells) + " |")

    print("\n| 臂 | 平均块数 | 平均在场(grade2) | 平均提及(grade1) | 平均注入字 | 平均占比 | 平均延迟 |")
    print("|---|---|---|---|---|---|---|")
    for arm in ARMS:
        recs = [row["arms"][arm] for row in data["queries"]]
        n = len(recs)
        blocks = sum(r["metrics"]["blocks"] for r in recs) / n
        g2 = sum(r["metrics"]["grade2"] for r in recs) / n
        g1 = sum(r["metrics"]["grade1"] for r in recs) / n
        chars = sum(r["metrics"]["chars"] for r in recs) / n
        share = sum(r["metrics"]["ctx_share"] for r in recs) / n
        lat = sum(r["latency_s"] for r in recs) / n
        print(
            f"| {arm} | {blocks:.1f} | {g2:.1f} | {g1:.1f} | "
            f"{chars:.0f} | {share:.1%} | {lat:.1f}s |"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
