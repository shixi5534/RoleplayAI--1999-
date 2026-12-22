"""端到端「一轮对话」分段计时基准（可复现，同口径）。

目的：把一轮 /chat 的时间**按段拆开**，给出可反复重跑的基线数字。
所有优化都必须用本脚本的同一口径复测。

设计要点（为什么这样测才诚实）：
- LLM 换成**固定延迟的假客户端**：真实 LLM 是 1-3s 的网络往返，会把所有
  本地优化淹没在噪声里。本地链路优化只对「LLM 调用之前那一段」有意义，
  所以这里把 LLM 固定成 0 延迟并单独记账。
- 情感检测默认走**关键词层**（`--emotion keyword`）：LLM 情感层是额外一次
  真实网络往返，会污染本地链路测量。要测责任链本身用 `--emotion llm_fake`。
- 分段：prepare（人设+情感+检索+拼提示词）、llm（记账用）、persist（落盘+记忆抽取）。
- 每个查询重复 N 次取 p50/p90；预热 1 次丢弃（避免首轮 IO 冷启动污染）。

用法：
    $env:PYTHONPATH="src"
    .venv\\Scripts\\python.exe -X utf8 scripts/bench_turn.py [--repeat 5] [--instrument] [--json out.json]
"""
from __future__ import annotations

import argparse
import asyncio
import json
import statistics
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

QUERIES = [
    "露西女士是谁",
    "维尔汀和圣洛夫基金会是什么关系",
    "重塑之手的目的是什么",
    "芝诺军备学院在哪里",
    "暴雨是什么",
    "露西和维尔汀有什么关系",
    "海盗船上的歌手是谁",
    "基金会总部在哪",
    "暴雨症候群的成因",
    "小梅斯梅尔的能力",
]


class FakeLLM:
    """零延迟假 LLM：只记录调用，不产生网络往返。"""

    name = "fake"
    model_name = "fake"

    def __init__(self):
        self.calls = 0

    async def generate(self, *, system: str, user: str, history=None, temperature=None,  # noqa: ANN001
                       system_blocks=None, user_prefix=None) -> str:
        self.calls += 1
        return "（基准测试假回复，长度约等于真实回复以让下游处理有代表性的一段文字。）"

    async def generate_stream(self, *, system: str, user: str, history=None, temperature=None,  # noqa: ANN001
                              system_blocks=None, user_prefix=None):
        self.calls += 1
        for piece in ("（基准", "测试假回复", "流式）"):
            yield piece

    async def aclose(self) -> None:
        return None


def _pct(xs: list[float], q: float) -> float:
    if not xs:
        return 0.0
    s = sorted(xs)
    return s[min(len(s) - 1, int(round(q * (len(s) - 1))))]


async def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--repeat", type=int, default=5)
    ap.add_argument("--json", default="")
    ap.add_argument("--emotion", default="keyword",
                    choices=["keyword", "llm_fake", "llm_real"])
    ap.add_argument("--instrument", action="store_true", help="额外打印逐通道分解")
    args = ap.parse_args()

    t_all0 = time.perf_counter()
    from roleplay.config import get_settings
    from roleplay.core.knowledge import build_services
    from roleplay.core.orchestrator import ChatOrchestrator
    from roleplay.models.chat import ChatRequest

    s = get_settings()

    t0 = time.perf_counter()
    services = build_services(s)
    t_build = time.perf_counter() - t0

    fake = FakeLLM()
    orch = ChatOrchestrator(
        llm=fake,
        emotion=_build_emotion(s, fake=fake, mode=args.emotion),
        rag=_build_rag(s),
        knowledge_base=services.knowledge_base,
        character_store=services.character_store,
        web_search=services.web_search,
        memory_tier=services.long_term_memory,
        mapper=None,
        top_k=s.top_k,
        temperature=s.llm_profile().temperature,
        enable_emotion=s.enable_emotion,
        enable_web=False,          # 联网是真实网络请求，单独测，默认关
        enable_longterm=True,
        chunk_size=s.chunk_size,
        consolidate_every=s.longterm_consolidate_every,
        rag_hybrid=s.rag_hybrid,
        rag_hybrid_alpha=s.rag_hybrid_alpha,
        rag_hybrid_candidates=s.rag_hybrid_candidates,
        enable_dynamic_followups=False,
        enable_history_summary=False,
        user_profile=services.user_profile,
        enable_profile=s.profile_enabled,
        profile_extract_every=s.profile_extract_every,
        profile_top_k=s.profile_top_k,
        enable_event_extract=False,
        repetition_guard_enabled=s.repetition_guard_enabled,
        repetition_guard_window=s.repetition_guard_window,
        repetition_guard_max_phrases=s.repetition_guard_max_phrases,
        repetition_guard_max_retries=s.repetition_guard_max_retries,
        refine_enabled=False,
        plot_graph=services.plot_graph,
        plot_graph_enabled=s.plot_graph_enabled,
        plot_max_chunks=s.plot_max_chunks,
        plot_lexical_fallback=s.plot_lexical_fallback,
        plot_context_max_chars=s.plot_context_max_chars,
        graph_registry=services.graph_registry,
        graph_enabled=s.graph_enabled,
        graph_max_chunks=s.graph_max_chunks,
        graph_context_max_chars=s.graph_context_max_chars,
        compendium=services.compendium,
        compendium_enabled=s.compendium_enabled,
        compendium_max_chunks=s.compendium_max_chunks,
        compendium_context_max_chars=s.compendium_context_max_chars,
        channels=services.channels,
    )
    t_setup = time.perf_counter() - t_all0

    warm_req = ChatRequest(message=QUERIES[0], session_id="bench-warm")
    t0 = time.perf_counter()
    await orch.run(warm_req)
    t_warm = time.perf_counter() - t0

    run_ms: list[float] = []
    per_query: dict[str, list[float]] = {}
    for _ in range(args.repeat):
        for q in QUERIES:
            req = ChatRequest(message=q, session_id=f"bench-{q[:6]}")
            t0 = time.perf_counter()
            await orch.run(req)
            dt = (time.perf_counter() - t0) * 1000
            run_ms.append(dt)
            per_query.setdefault(q, []).append(dt)

    prepare_ms: list[float] = []
    for _ in range(args.repeat):
        for q in QUERIES:
            req = ChatRequest(message=q, session_id="bench-prep")
            t0 = time.perf_counter()
            await orch._prepare_full(req)
            prepare_ms.append((time.perf_counter() - t0) * 1000)

    out = {
        "build_services_ms": round(t_build * 1000, 1),
        "setup_total_ms": round(t_setup * 1000, 1),
        "warm_first_turn_ms": round(t_warm * 1000, 1),
        "run_p50_ms": round(statistics.median(run_ms), 1),
        "run_p90_ms": round(_pct(run_ms, 0.9), 1),
        "run_min_ms": round(min(run_ms), 1),
        "prepare_p50_ms": round(statistics.median(prepare_ms), 1),
        "prepare_p90_ms": round(_pct(prepare_ms, 0.9), 1),
        "n": len(run_ms),
        "per_query_p50": {q: round(statistics.median(v), 1) for q, v in per_query.items()},
    }
    print(json.dumps(out, ensure_ascii=False, indent=2))

    if args.instrument:
        print("\n--- 逐通道分解（单独计时）---")
        reg = services.channels
        sub: dict[str, list[float]] = {}
        for _ in range(max(3, args.repeat)):
            for q in QUERIES[:6]:
                for d in reg.list_channels():
                    if not d.available:
                        continue
                    ctx = _mk_ctx(q, d.name, s.top_k)
                    t0 = time.perf_counter()
                    await reg.retrieve(ctx)
                    sub.setdefault(d.name, []).append((time.perf_counter() - t0) * 1000)
        for name, vals in sorted(sub.items(), key=lambda kv: -statistics.median(kv[1])):
            print(f"  {name:<16} p50 {statistics.median(vals):8.1f} ms  p90 {_pct(vals, 0.9):8.1f} ms")

    if args.json:
        Path(args.json).write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    await services.aclose()
    return 0


def _mk_ctx(query: str, name: str, top_k: int):
    from roleplay.core.types import RetrievalContext

    return RetrievalContext(
        query=query, character_id=None, enabled_channels=(name,), max_chunks=top_k
    )


def _build_emotion(s, fake=None, mode: str = "keyword"):
    """构造情感检测器。mode 语义见模块 docstring。"""
    from roleplay.core.emotion.detector import (
        FallbackChainDetector,
        KeywordEmotionDetector,
        LLMEmotionDetector,
        build_emotion_detector,
    )

    kw = KeywordEmotionDetector(enabled=True)
    if mode == "keyword":
        return kw
    if mode == "llm_fake" and fake is not None:
        llm_det = LLMEmotionDetector(
            llm=fake, timeout=8.0, confidence=s.emotion_confidence_threshold
        )
        return FallbackChainDetector(chain=[llm_det, kw])
    return build_emotion_detector(enabled=True, settings=s)


def _build_rag(s):
    from roleplay.core.rag.factory import build_vector_store

    return build_vector_store(s)


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
