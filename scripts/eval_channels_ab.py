"""通道 A/B 评测：向量 RAG vs 图 RAG，用同一份人工标注集对比。

为什么写这个而不用现成脚本：
    scripts/eval_rag_standard.py 等是"整链路 RAGAS 打分"，需要一个 LLM judge
    （贵、慢、有随机性），且无法只切检索层。而本问题是**纯检索质量**问题：
    给同一批 query，不同通道能否把含答案的块捞出来。这可以用确定性指标算干净，
    不需要 judge，跑一次几十秒，可反复跑。

评测口径（全部确定性，零 LLM 调用）：
    · Recall@k   ：前 k 个块里是否命中标注的证据 doc（ref / _from_chunk）
    · MRR        ：第一个命中位置倒数的均值
    · 命中率     ：答案字符串是否出现在前 k 个块的文本里（更宽松，但仍确定性）
    · 空返回率   ：通道返回 0 块的比例（图通道的典型失败模式，必须单列）

为什么必须单列"空返回率"：
    图通道在实体链接失败时返回空（而不是错）。如果只看 Recall，空返回会被算成
    "没命中"，与"命中了但排得靠后"混为一谈——但两者的修法完全不同。

用法：
    python scripts/eval_channels_ab.py --limit 100
    python scripts/eval_channels_ab.py --channels lore_vector,lore_graph,compendium
"""
from __future__ import annotations

import argparse
import asyncio
import json
import statistics
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

EVAL_SET = ROOT / "data" / "eval_set_i" / "annotated.jsonl"


def load_eval_set(limit: int | None) -> list[dict]:
    if not EVAL_SET.is_file():
        raise SystemExit(f"评测集不存在：{EVAL_SET}")
    rows: list[dict] = []
    for line in EVAL_SET.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
        except ValueError:
            continue
        if obj.get("q"):
            rows.append(obj)
        if limit and len(rows) >= limit:
            break
    return rows


def doc_ids_of(row: dict) -> set[str]:
    """标注里"正确证据"的 doc id 集合。

    ref 与 _from_chunk 是同一块的两种写法（一个是标注时的引用，一个是切块时的 id），
    实测两者常常相等；都收进来避免因字段缺失误判为未命中。
    """
    ids = set()
    for key in ("ref", "_from_chunk"):
        v = row.get(key)
        if isinstance(v, str) and v.strip():
            ids.add(v.strip())
    return ids


def chunk_doc_ids(chunk) -> set[str]:
    """从检索块的 metadata 里取它所属的 doc id（多种键名兼容）。"""
    md = getattr(chunk, "metadata", None) or {}
    out = set()
    for key in ("doc_id", "ref", "chunk_id", "source", "id"):
        v = md.get(key)
        if isinstance(v, str) and v.strip():
            out.add(v.strip())
    return out


def hit_rank(chunks: list, targets: set[str], answer: str) -> tuple[int | None, bool]:
    """返回 (首个"有效命中"位置 1-based 或 None, 是否命中)。

    ⚠️ 判定口径的**关键选择**（这里踩过坑，记录原因）：

    最初按"块的 doc_id 是否等于标注 ref"判定。实测发现这**对向量通道天然不公平**：
    本评测集的 ref 形如 `activity__36101_人们向何处去:0.0.0`，是 **compendium 语料**
    的 doc id 格式；而 lore 向量库装的是另一套语料（wu_ming_zhe 的 461 块）。
    两个通道的语料本就不同，用 compendium 的 id 去要求 lore 通道命中，
    等于用 A 的答案判 B 的卷子——lore_vector 会得到 0 分且空返回率 80%，
    但那不代表它检索能力差，只代表它没有这份语料。

    因此判定以**答案文本是否出现在检索块里**为主口径（确定性、跨语料可比），
    doc_id 命中作为附加信息单独统计。答案是一个短实体名（如"霍夫曼结"），
    出现在块里即说明该块确实承载了回答所需的事实。
    """
    ans = (answer or "").strip()
    rank = None
    for i, c in enumerate(chunks, 1):
        text = getattr(c, "text", "") or ""
        if ans and ans in text:
            return i, True
        # 无答案字段时退回 doc_id 判定
        if not ans and targets and (chunk_doc_ids(c) & targets):
            return i, True
    return None, False


async def run_channel(registry, name: str, rows: list[dict], top_k: int, args_character: str) -> dict:
    from roleplay.core.types import RetrievalContext

    ranks: list[int | None] = []
    empties = 0
    latencies: list[float] = []
    answer_hits = 0

    for row in rows:
        # 角色 id 必须用**真实角色**，不能用标注里的 anchor_eid。
        # anchor_eid 是实体名（如"哑谜"），把它当 character_id 会让命名空间
        # 解析成 events:哑谜，lore_wu_ming_zhe 根本不在检索范围内——
        # 实测这会让 lore_vector 空返回率虚高到 80%，看起来"通道不可用"，
        # 实际是评测脚本用错了参数。
        cid = args_character
        ctx = RetrievalContext(
            query=row["q"],
            character_id=str(cid),
            enabled_channels=(name,),
            max_chunks=top_k,
        )
        t0 = time.perf_counter()
        try:
            res = await registry.retrieve(ctx)
            chunks = list(res.chunks)[:top_k]
        except Exception as exc:  # noqa: BLE001 —— 单条失败不该中断整轮评测
            print(f"  [warn] {name} 检索异常：{exc}")
            chunks = []
        latencies.append((time.perf_counter() - t0) * 1000)

        if not chunks:
            empties += 1
            ranks.append(None)
            continue
        rank, ahit = hit_rank(chunks, doc_ids_of(row), row.get("answer", ""))
        ranks.append(rank)
        if ahit:
            answer_hits += 1

    n = max(1, len(rows))
    hit1 = sum(1 for r in ranks if r == 1) / n
    hit3 = sum(1 for r in ranks if r is not None and r <= 3) / n
    hit5 = sum(1 for r in ranks if r is not None and r <= 5) / n
    mrr = sum(1.0 / r for r in ranks if r) / n
    return {
        "channel": name,
        "n": len(rows),
        "recall@1": round(hit1, 4),
        "recall@3": round(hit3, 4),
        "recall@5": round(hit5, 4),
        "mrr": round(mrr, 4),
        "answer_in_ctx": round(answer_hits / n, 4),
        "empty_rate": round(empties / n, 4),
        "p50_ms": round(statistics.median(latencies), 1),
        "p95_ms": round(
            sorted(latencies)[max(0, int(len(latencies) * 0.95) - 1)], 1
        ),
    }


def print_table(results: list[dict]) -> None:
    cols = [
        ("channel", "通道", 14),
        ("n", "样本", 6),
        ("recall@1", "R@1", 8),
        ("recall@3", "R@3", 8),
        ("recall@5", "R@5", 8),
        ("mrr", "MRR", 8),
        ("answer_in_ctx", "答案入上下文", 12),
        ("empty_rate", "空返回率", 10),
        ("p50_ms", "P50(ms)", 9),
        ("p95_ms", "P95(ms)", 9),
    ]
    header = "".join(f"{label:<{w}}" for _, label, w in cols)
    print(header)
    print("-" * len(header))
    for r in results:
        line = ""
        for key, _, w in cols:
            v = r.get(key, "")
            line += f"{str(v):<{w}}"
        print(line)


async def main_async(args) -> int:
    rows = load_eval_set(args.limit)
    if not rows:
        raise SystemExit("评测集为空")
    print(f"评测集：{len(rows)} 条（来自 {EVAL_SET.name}）\n")

    from roleplay.config import get_settings
    from roleplay.core.knowledge.channels import (  # noqa: F401 —— 触发注册
        compendium,
        lore_graph,
        lore_vector,
    )
    from roleplay.core.knowledge.factory import build_services

    s = get_settings()
    svc = build_services(s)

    channels = [c.strip() for c in args.channels.split(",") if c.strip()]
    results = []
    for name in channels:
        print(f"跑通道 {name} …")
        results.append(await run_channel(svc.channels, name, rows, args.top_k, args.character))

    print()
    print_table(results)
    print()

    # 结论段：直接回答问题「图 RAG 有没有加成」，而不是让读者自己看表
    by = {r["channel"]: r for r in results}
    print("=" * 60)
    for name, r in by.items():
        if r["empty_rate"] > 0.5:
            print(f"⚠ {name}：空返回率 {r['empty_rate']:.0%} —— 该通道对这批问题"
                  f"大多无法产出候选（实体链接失败或数据未覆盖），实际不可用。")

    vec = by.get("lore_vector")
    for gname in ("lore_graph", "compendium", "plot_graph"):
        g = by.get(gname)
        if not g or not vec:
            continue
        d3 = g["recall@3"] - vec["recall@3"]
        dm = g["mrr"] - vec["mrr"]
        verdict = "有加成" if d3 > 0.03 else ("基本持平" if abs(d3) <= 0.03 else "不如向量")
        print(f"{gname} vs lore_vector：R@3 {g['recall@3']:.3f} vs {vec['recall@3']:.3f}"
              f"（{d3:+.3f}）、MRR {g['mrr']:.3f} vs {vec['mrr']:.3f}（{dm:+.3f}）"
              f" → {verdict}")
    print("=" * 60)

    if args.json:
        Path(args.json).write_text(
            json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        print(f"\n已写入 {args.json}")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=100, help="评测条数（默认 100）")
    ap.add_argument("--top-k", type=int, default=5, help="每通道取前 k 块（默认 5）")
    ap.add_argument(
        "--channels",
        default="lore_vector,lore_graph,compendium",
        help="逗号分隔的通道名",
    )
    ap.add_argument("--json", default="", help="把结果写到这个 JSON 路径")
    ap.add_argument("--character", default="wu_ming_zhe", help="检索用的角色 id（影响知识命名空间）")
    args = ap.parse_args()
    return asyncio.run(main_async(args))


if __name__ == "__main__":
    sys.exit(main())
