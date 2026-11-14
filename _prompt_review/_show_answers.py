"""打印批 3 对照报告里指定查询的各臂回答，便于人工判读「有没有止血」。

用法：
    python _prompt_review/_show_answers.py <report.json> [--case 0] [--all]
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("report", type=Path)
    ap.add_argument("--case", type=int, default=-1, help="只看第 N 条查询（0 起）")
    ap.add_argument("--all", action="store_true", help="打印全部查询全文")
    args = ap.parse_args()

    data = json.loads(args.report.read_text(encoding="utf-8"))
    print(f"模型: {data.get('meta', {}).get('model')} @ {data.get('meta', {}).get('base_url')}")
    cases = data.get("queries") or data.get("cases") or []
    if args.case >= 0:
        cases = cases[args.case : args.case + 1]
    for i, row in enumerate(cases):
        print("=" * 78)
        print(f"[{i}] {row['query']}")
        for arm, rec in row["arms"].items():
            m = rec["metrics"]
            print(
                f"\n── {arm}  blocks={m['blocks']} g2={m['grade2']} g1={m['grade1']} "
                f"ctx={m['chars']}/{m['prompt_chars']} ({m['ctx_share']:.1%}) "
                f"[{rec['latency_s']:.1f}s]"
            )
            ans = rec["answer"] or ""
            if not args.all and len(ans) > 900:
                ans = ans[:900] + " …"
            print(ans)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
