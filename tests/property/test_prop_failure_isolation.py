"""故障隔离 / 降级可观测性的性质测试。

本文件钉住这个代码库的一条**设计原则**，而不是某个具体功能：

    ① **单个组件失败绝不允许毁掉整轮对话**——检索通道挂了、联网挂了、LLM 挂了，
       用户看到的是"少一块上下文 / 退回关键词层"，不是一个错误页；
    ② **降级必须是可观测的**——「静默失效」在本项目里等同于 bug：
       故障发生了却没有计数、没有日志、没有 /health 指标，就等于**没发生过**，
       运维只能等用户投诉才知道（D11 就是这样：所有语音引擎都失败了，
       `/health` 仍然报 ok）。

覆盖的历史事故（每条性质在对应小节 docstring 里再对齐一次）：

- **联网回退链的串行超时**（`knowledge/web_search.py:FallbackWebSearch` 类
  docstring）：DDG 在国内网络不可达、客户端超时 3.0 s，旧实现严格串行 ⇒
  每轮先白等 3 s 才轮到 Bing（整条链 p50 3.6 s，而 Bing 单独 0.3 s，
  **93% 时间花在被跳过的那一条上**）。改成 `asyncio.gather` 并发后，
  代价从"各段之和"变成"各段最大值"——但**这只有在"按偏好顺序而非完成顺序
  选择结果"时才不改变输出**。本文件用性质钉住这个等价性，也钉住随后的
  「按适配器失败冷却」熔断：熔断只该省掉那 3 秒，**绝不改变返回的字节**。
- **D11**「所有语音引擎都失败了，但 `/health` 仍报 ok」：降级计数缺失 ⇒
  故障不可观测。钉在 `core/degrade.py` 的计数性质上。
- **B04**「情感 LLM 层每轮必失败、仍返回中性（结果看起来正确）、永不停止，
  每轮白烧 1.9 s」：这是"结果看起来对 ⇒ 没人发现"的典型。钉在
  `LLMEmotionDetector` 的自愈熔断上：连续 3 次解析失败即停手，
  **一次成功即清零**（避免一次网关抽风造成永久降级）。

关于 F2（通道注册表的失败隔离）：`tests/property/test_prop_retrieval.py`
第 7 条 `test_channel_failure_never_escapes_and_never_kills_others` **已经是**
等价的性质测试（`st.sets` 生成任意失败通道子集，断言 ①`retrieve` 不抛异常
②失败通道在 trace 里 `ok=False` 且计入 `degraded` ③成功通道的块一条不少
④合并后仍按分数降序）。按"已有等价性质测试即跳过、不重复造"的规程，本文件
**不再**重写 F2，避免两份重复的性质在将来一起漂移。

风格约定（与 `test_prop_retrieval.py` 一致）：中文 docstring 说明"它防的是什么 /
历史事故 / 形式化"，`# ── N) ──` 分节，`deadline=None`，全部用假适配器，
不碰网络。
"""
from __future__ import annotations

import asyncio
import json
import logging
from collections import Counter

import pytest
from hypothesis import HealthCheck, given
from hypothesis import settings as hyp_settings
from hypothesis import strategies as st

from roleplay.core import degrade as degrade_mod
from roleplay.core.degrade import degrade, snapshot, total
from roleplay.core.emotion.detector import (
    FallbackChainDetector,
    KeywordEmotionDetector,
    LLMEmotionDetector,
)
from roleplay.core.knowledge.web_search import FallbackWebSearch, WebResult, WebSearchPort
from roleplay.core.llm.base import LLMPort
from roleplay.models.chat import EmotionInfo

FAST = hyp_settings(
    max_examples=80, deadline=None, suppress_health_check=[HealthCheck.too_slow]
)

#: 延迟都压在毫秒级：性质关心的是**完成顺序**，不是真实时间。
DELAY = st.floats(min_value=0.0, max_value=0.02, allow_nan=False, allow_infinity=False)


@pytest.fixture(autouse=True)
def _isolate_global_degrade_counter():
    """把 `degrade` 的**进程级**计数桶隔离到本文件内（精确复原，不留残值）。

    为什么必须这么做：`degrade._DEGRADED` 是模块级全局，别的测试文件（如
    `tests/test_degrade_outlet.py`）会断言"某 scope **恰好等于** N"。
    若本文件把计数留在全局表里，那些用例会在**整套测试**里随机变红——
    这种跨文件污染正是本文件要防的"故障隔离"原则的反面。
    还原时删掉原本不存在的 key（而不是 `reset()` 清零），
    以免把别处留下的历史值也一并抹掉。
    """
    had = dict(degrade_mod._DEGRADED)
    had_logged = dict(degrade_mod._LOGGED)
    yield
    with degrade_mod._lock:
        degrade_mod._DEGRADED.clear()
        degrade_mod._DEGRADED.update(had)
        degrade_mod._LOGGED.clear()
        degrade_mod._LOGGED.update(had_logged)


# ══════════════ 共用假件 ══════════════
def _results(tag: str, n: int = 2) -> list[WebResult]:
    """一组的可区分结果（url/title/snippet 都带 tag，便于断言"用的是哪一家"）。"""
    return [
        WebResult(url=f"https://{tag}.example/{i}", title=f"{tag}-{i}",
                  snippet=f"sn-{tag}-{i}")
        for i in range(n)
    ]


class _FakeAdapter(WebSearchPort):
    """可编程假搜索适配器：固定结果集 / 抛异常 / 指定耗时 / 记录完成顺序。

    `order` 在 **sleep 之后** 追加 tag，因此它就是"完成顺序"的可观测证据——
    这是本文件的"非空洞性"保证：只有能证明"确实发生过 b 先返回"，
    "结果仍然来自 a"才有意义。
    """

    def __init__(self, tag: str, *, results=None, raises: bool = False,
                 delay: float = 0.0, order: list | None = None) -> None:
        self.tag = tag
        self.results = list(results or [])
        self.raises = raises
        self.delay = delay
        self.order = order
        self.calls = 0

    async def search(self, query: str, max_results: int = 5) -> list[WebResult]:
        self.calls += 1
        if self.delay:
            await asyncio.sleep(self.delay)
        if self.order is not None:
            self.order.append(self.tag)
        if self.raises:
            raise RuntimeError(f"{self.tag} unreachable")
        return list(self.results)


def _preference_expect(adapters) -> list[WebResult]:
    """串行语义的**参照实现**（oracle）：按偏好顺序取第一个"成功且非空"的结果。

    这是 `FallbackWebSearch` docstring 里那张对照表的左半边：

        serial: for a in adapters: r = await a(); if r: return r

    并发实现必须与它**逐字节相同**，否则"并发"就偷偷改变了检索结果。
    """
    for a in adapters:
        if a.raises:
            continue
        if a.results:
            return list(a.results)
    return []


# ── 1) 偏好顺序压过完成顺序：两家都有结果时必须用 ad0，哪怕 ad1 先返回 ──────
@FAST
@given(d0=DELAY, d1=DELAY)
def test_preference_order_beats_completion_order(d0, d1):
    """它防的是什么：把串行 `for adapter: await` 改成 `asyncio.gather` 时，
    实现者顺手写成"谁先返回用谁"⇒ **检索结果随网络抖动变化**。
    用户可见后果：同一个问题问两次，注入的联网证据不同（回复漂移），
    而且这种差异**无法复现**（取决于当时哪家快）。

    历史事故：`FallbackWebSearch` 类 docstring「⚠️ 输出等价性（这是本改动唯一
    需要论证的地方）：并发会打乱完成顺序，若"谁先返回用谁"就会改变检索结果。
    因此这里**不用完成顺序**决定结果，而是等全部返回后，仍按原偏好顺序取第一个
    非空结果——与串行版逐项相同」。

    形式化：`search()` 的返回值必须等于"按适配器构造顺序的第一个非空结果"，
    与两个 `asyncio.sleep` 的大小关系（即完成顺序）**完全无关**。
    即结果仅是 adapters 序列的函数，不是完成时刻的函数。

    为什么是性质而不是样本：只有一个固定延迟组合时，"谁先完成"是常量，
    实现即使按完成顺序挑也照样绿。只有随机化延迟对（含 d1 < d0 的一半情形）
    才能让"完成顺序 ≠ 偏好顺序"这条路径被稳定压到。
    """
    order: list[str] = []
    a = _FakeAdapter("a", results=_results("a"), delay=d0, order=order)
    b = _FakeAdapter("b", results=_results("b"), delay=d1, order=order)
    got = asyncio.run(FallbackWebSearch(a, b).search("q"))

    assert got == _results("a"), f"完成顺序={order} d0={d0} d1={d1}"
    # 两家都被调用过（并发，不是"a 成功就不跑 b"的短路）
    assert (a.calls, b.calls) == (1, 1)


def test_completion_order_can_really_be_reversed():
    """上面那条的非空洞性证明：这个用例里 b **确实**先完成。

    没有这条，"结果来自 a"可能只是因为 a 恰好也更快——即"偏好=完成顺序"的
    退化情形，那样的绿不证明任何事。
    """
    order: list[str] = []
    a = _FakeAdapter("a", results=_results("a"), delay=0.02, order=order)
    b = _FakeAdapter("b", results=_results("b"), delay=0.0, order=order)
    got = asyncio.run(FallbackWebSearch(a, b).search("q"))

    assert order == ["b", "a"], f"本用例的前提失效（完成顺序={order}）"
    assert got == _results("a"), "ad1 先返回却用了 ad1 的结果 ⇒ 输出依赖完成顺序"


# ── 2) 空结果 / 异常 = "该实现失败"，继续下一个；全空 → [] ─────────────────
@FAST
@given(d0=DELAY, d1=DELAY)
def test_empty_first_result_falls_through_to_second(d0, d1):
    """它防的是什么：`[]` 被当成"成功"返回 ⇒ 用户拿到"没有联网证据"，
    而备选实现明明可用（`if results: return` 被写成 `if results is not None`）。
    另一面：全空时抛 KeyError/IndexError ⇒ 整轮 500。

    历史事故：`FallbackWebSearch` docstring「空结果与异常都视为「该实现失败」，
    继续下一个——与旧实现的 ``if results: return`` / ``except: continue``
    语义一致」。

    形式化：ad0 返回空 ⇒ 结果必须等于 ad1 的结果（且与延迟无关）；
    两家都空 ⇒ `[]`（是"空列表"，不是 None、不是异常）。
    """
    order: list[str] = []
    a = _FakeAdapter("a", results=[], delay=d0, order=order)
    b = _FakeAdapter("b", results=_results("b"), delay=d1, order=order)
    assert asyncio.run(FallbackWebSearch(a, b).search("q")) == _results("b")

    empty = FallbackWebSearch(_FakeAdapter("x", results=[]),
                             _FakeAdapter("y", results=[]))
    got = asyncio.run(empty.search("q"))
    assert got == [] and isinstance(got, list)


@FAST
@given(d0=DELAY, d1=DELAY)
def test_exception_does_not_propagate_and_next_adapter_is_used(d0, d1):
    """它防的是什么：一家实现抛异常就把整条回退链掀翻 ⇒ 联网功能整体不可用
    （哪怕备选实现完好）。这就是"单点故障放大成全局故障"。

    历史事故：`FallbackWebSearch` docstring「``return_exceptions=True`` 是必须的：
    某个适配器抛异常不能连坐整条链（旧实现里异常只是 ``continue``）」。
    同族的还有 TavilyAdapter / DuckDuckGoAdapter 内部各自的 `except Exception`。

    形式化：ad0 抛任意异常 ⇒ `search()` 不抛，且返回 ad1 的结果。
    """
    a = _FakeAdapter("a", raises=True, delay=d0)
    b = _FakeAdapter("b", results=_results("b"), delay=d1)
    assert asyncio.run(FallbackWebSearch(a, b).search("q")) == _results("b")


# ── 3) 任意"异常 / 空"组合都不抛，且等于串行 oracle ─────────────────────────
@FAST
@given(
    modes=st.lists(
        st.sampled_from(["raises", "empty", "ok"]), min_size=0, max_size=3
    ),
    delays=st.lists(DELAY, min_size=3, max_size=3),
)
def test_never_raises_and_matches_serial_oracle(modes, delays):
    """它防的是什么：并发化 + 熔断两个改动叠加后，某些**组合**形态（比如
    "ad0 抛异常 + ad1 空 + ad2 有结果"）走了没人写过的分支 ⇒ 抛异常或返回 None。
    这类组合在手写用例里几乎不可能被穷举。

    历史事故：同上（web fallback 并发改造 + 熔断）；
    `registry.py` 的「护栏的护栏」是同一纪律在检索侧的体现——
    "检索失败必须表现为「少一块上下文」，不能是 500"。

    形式化（最强的等价命题）：对**任意** (raises/empty/ok) 向量，
    `search()` ①绝不抛异常，②返回值恒等于 `_preference_expect(adapters)`
    ——即与串行循环完全逐项相同。
    """
    adapters = [
        _FakeAdapter(f"a{i}", results=[] if m == "empty" else _results(f"a{i}"),
                     raises=(m == "raises"), delay=delays[i])
        for i, m in enumerate(modes)
    ]
    got = asyncio.run(FallbackWebSearch(*adapters).search("q"))
    assert got == _preference_expect(adapters), modes
    assert isinstance(got, list)


# ── 4) 失败冷却（熔断）：只省时间，不改变输出（KEY PROPERTY）───────────────
@FAST
@given(threshold=st.sampled_from([2, 3]), extra=st.integers(min_value=1, max_value=4))
def test_circuit_breaker_is_output_equivalent(threshold, extra):
    """它防的是什么：**熔断改变了检索结果**。这是这类优化的经典事故形态：
    为了省掉"必然失败"的 3 秒，实现者把"冷却中的实现"直接从候选里剔掉，
    于是当它其实已经恢复时，偏好顺序被永久篡改——用户再也拿不到 DDG 的
    结果质量（但功能"看起来正常"，没人会发现）。

    历史事故：`FallbackWebSearch` docstring「⚠️ **这不改变检索输出**：冷却只发生在
    该实现「本来就会失败」之后。旧行为 = 花 3 s 等 DDG 失败 → 用 Bing 的结果；
    新行为 = 不花这 3 s → 用 Bing 的结果。**返回的字节完全相同**。
    若 DDG 恢复（冷却期满探测成功），偏好顺序照旧回到 DDG 优先。」
    前半句是 web fallback 的串行超时事故（每轮白付 3 s），
    后半句是这次要钉的等价性。

    形式化（三条）：
      ① 连续 `threshold + extra` 次"ad0 必失败"的调用里，**返回值恒为 ad1 的结果**
         （ad0 就算被调用也只会失败，所以跳过它不改变输出）；
      ② 熔断确实生效：ad0 的调用次数**恰好停在 threshold**（不随调用轮数增长）
         ——这就是"不再白付超时代价"的可观测证据；
      ③ 冷却期满（这里用 `_COOLDOWN_S=0` + 清空 `_until` 快速前移时间）且 ad0
         恢复后，下一次调用**回到 ad0 的结果**——偏好顺序没有被熔断永久篡改。

    为什么是性质而不是样本：只有随机化 threshold 与轮数，且**跨多轮**观察，
    才能区分"每次重试"（旧行为）与"冷却后跳过"（新行为），
    也才能压到"冷却中恰好全灭 → 回落最后一个"的边界。

    时间处理：不 monkeypatch 模块的 `time`——`_until` 是按实例保存的单调时钟
    截止点，直接把 `_COOLDOWN_S` 置 0 并清空 `_until` 就等价于"冷却期满"，
    比骗 `time.monotonic()` 更干净（不污染其它并发测试）。
    """
    a = _FakeAdapter("a", results=_results("a"), raises=True)
    b = _FakeAdapter("b", results=_results("b"))
    ws = FallbackWebSearch(a, b)
    ws._FAIL_THRESHOLD = threshold

    # ① 输出等价：ad0 本就会失败 ⇒ 熔断前后返回的都是 ad1 的结果
    for _ in range(threshold + extra):
        assert asyncio.run(ws.search("q")) == _results("b")

    # ② 止损可见：ad0 只被真正试了 threshold 次，之后一直被跳过
    assert a.calls == threshold, f"a.calls={a.calls} threshold={threshold}"

    # ③ 冷却期满 + ad0 恢复 ⇒ 偏好顺序回到 ad0
    ws._COOLDOWN_S = 0.0
    ws._until.clear()
    a.raises = False
    assert asyncio.run(ws.search("q")) == _results("a")


# ══════════════ F3：降级计数必须可观测（D11）══════════════
@FAST
@given(
    scope=st.sampled_from(
        ["plot_graph.retrieve", "memory.consolidate", "voice.engine_all_failed",
         "web_search.fallback", "emotion.llm_detect"]
    ),
    n=st.integers(min_value=1, max_value=20),
)
def test_degrade_counter_increments_exactly_once_per_call(scope, n):
    """它防的是什么：**降级的计数与"降级发生了"这件事不一致**——少记（漏计某个
    `except` 分支）、多记（重试路径重复计）、或者把计数和日志绑在一起
    （日志被抑制时计数也跟着不涨）。一旦不一致，`/health` 就是**谎报**：
    故障正在发生，而运维看到的是 ok。

    历史事故：**D11**「所有语音引擎都失败了，但 `/health` 仍报 ok」。
    这正是 `degrade.py` 模块 docstring 的开头：「`src/` 下有 100 多处
    `except Exception`……它们全部只打一行 warning——没有计数、没有 `exc_info`、
    没有汇总出口……故障发生了，但没有可观测的迹象」，以及
    ``:438-442`` 注释里记录的「记忆抽取静默失效直到重启」。

    形式化：对同一 scope 连续调用 N 次 `degrade(logger, scope, exc)`，
    `snapshot()[scope]` 必须**恰好增加 N**（不是 ≥N、不是"增加了一些"）；
    总计数 `total()` 同样恰好增加 N；`snapshot()` 读取无副作用（读两次相等）。

    为什么是性质而不是样本：N 跨过 `_LOG_EVERY`（20）的边界时，"只在打印时计数"
    的实现会露馅；只有随机化 N 才稳定压到"第 20 次"这条分支。
    """
    before = snapshot().get(scope, 0)
    total_before = total()
    log = logging.getLogger("tests.property.degrade")

    for i in range(n):
        degrade(log, scope, ValueError(f"boom-{i}"))

    after = snapshot().get(scope, 0)
    assert after - before == n, f"scope={scope} 期望 +{n}，实际 +{after - before}"
    assert total() - total_before == n
    assert snapshot().get(scope, 0) == after  # 读取幂等、无副作用


@FAST
@given(
    batches=st.lists(
        st.tuples(
            st.sampled_from(["a.retrieve", "b.retrieve", "c.llm", "d.voice"]),
            st.integers(min_value=0, max_value=5),
        ),
        min_size=2,
        max_size=6,
    )
)
def test_different_scopes_do_not_interfere_and_keys_are_exact(batches):
    """它防的是什么：不同子系统的降级计数**互相污染**（共用一个桶），
    或 scope 被悄悄归一化（大小写折叠 / 去空白 / 按前缀合并）⇒
    `/health` 上"情感层 300 次降级"里混着检索层的，归因彻底失效。

    历史事故：D11 的同族——`degrade.py` 的设计意图是「每类降级按 ``scope`` 计数
    （`snapshot()` 供 ``/health`` 暴露），scope 用点号分层（如
    ``plot_graph.retrieve``、``memory.consolidate``），便于在 /health 里按子系统
    查看」。按子系统查看的前提就是**桶不串味**。另参见
    `graph_ppr.filter_edges` 记录过的「三处口径漂移」教训：口径一旦不唯一，
    数据就不可归因。

    形式化：
      ① 逐 scope 计数等于该 scope 的调用次数（用 Counter 累加期望值逐项比对）；
      ② 本批调用只新增本批用到的 key（不会凭空造 key，也不会把两个 scope
         合并成一个）；
      ③ key 就是调用方传入的**原样字符串**——同名必同桶（同一字符串累计在同一
         key 上），且 `"a.retrieve"` 与 `"A.RETRIEVE"`/`"a.retrieve "` 是不同桶
         （不做静默归一化，否则"改了大小写就换了个桶"同样是归因陷阱）。

    为什么是性质而不是样本：只有随机化"哪些 scope × 各自调几次"的混合批次，
    才能压到"两个 scope 交替调用"时的一致性。
    """
    expected = Counter()
    for scope, n in batches:
        expected[scope] += n

    before = snapshot()
    log = logging.getLogger("tests.property.degrade")
    for scope, n in batches:
        for _ in range(n):
            degrade(log, scope)

    after = snapshot()

    # ① 逐 scope 精确
    for scope, n in expected.items():
        assert after.get(scope, 0) - before.get(scope, 0) == n, scope
    # ② 只新增本批的 key（不串味、不凭空造）
    assert set(after) - set(before) <= set(expected)
    # ③ 未调用的 scope 不得被动增加（其它测试可能留下历史值，所以比 delta）
    for key in set(after) - set(expected):
        assert after[key] == before.get(key, 0), key


def test_scope_key_is_the_verbatim_string():
    """它防的是什么：scope 被归一化后**两个不同子系统落进同一个桶**
    ⇒ `/health` 显示"某子系统降级 500 次"，而实际是两处各 250 次，
    排障方向直接指错。

    历史事故：D11 同族。`degrade.py` docstring「scope 用点号分层……便于在
    /health 里按子系统查看」——只在 key 是原样字符串时才成立。

    形式化：`degrade()` 里同一个字符串重复调用 ⇒ 只占一个 key；
    `"a.b"` / `"A.B"` / `" a.b"` / `"a.b.c"` 各自是不同 key。
    """
    log = logging.getLogger("tests.property.degrade")
    base = "prop.scope.exact"
    before = snapshot()

    for _ in range(3):
        degrade(log, base)
    after = snapshot()
    assert after[base] - before.get(base, 0) == 3
    # 同名的紧密变体必须是不同的桶
    variants = ["prop.scope.exact".upper(), " prop.scope.exact", "prop.scope.exact.more"]
    for v in variants:
        degrade(log, v)
    final = snapshot()
    for v in variants:
        assert v in final and final[v] - after.get(v, 0) == 1
    assert final["PROP.SCOPE.EXACT"] != final[base]


def test_degrade_never_raises_even_when_logger_is_broken():
    """它防的是什么：**降级出口自身抛异常** ⇒ 把"可恢复的局部故障"升级成
    "整轮对话失败"。这是最讽刺的一类回归：为了可观测性加的代码把主链路搞挂了。
    同时钉住"计数先于日志"：日志后端坏了，计数也绝不能丢——否则故障恰好会
    在日志系统最不健康的时候变得不可见。

    历史事故：`degrade.py` 模块 docstring 末句「刻意保持零依赖、零异步：
    降级路径本身绝不能再抛异常」；`degrade()` 尾部的
    `except Exception: pass`「降级出口自身绝不抛异常——否则会把「可恢复的局部
    故障」升级成主链路故障」。

    形式化：logger 的 `warning` 抛异常时，`degrade()` 返回 None 不抛，
    且计数照常 +1。
    """
    class _BrokenLogger:
        def warning(self, *args, **kwargs):
            raise RuntimeError("日志后端坏了")

    scope = "prop.degrade.broken_logger"
    before = snapshot().get(scope, 0)
    degrade(_BrokenLogger(), scope, ValueError("x"))
    degrade(_BrokenLogger(), scope, None, detail="附带说明", always_log=True)
    assert snapshot().get(scope, 0) - before == 2


# ══════════════ F4：情感 LLM 层的自愈熔断（B04）═════════════
_OK_REPLY = json.dumps({"emotion": "sad", "score": 0.9, "reason": "固定成功样本"})
#: 复刻实机观测到的失败形态：网关无视格式约束，回一段完全不含 JSON 的话术。
_BAD_REPLY = "你好！我是助手，很高兴见到你。难过的时候不想做事，是很正常的。"
_MAX_CONSEC = LLMEmotionDetector._MAX_CONSECUTIVE_PARSE_FAIL


class _FakeLLM(LLMPort):
    """按预设序列返回成功/失败回复的假 LLM；`calls` 是"白烧了几次往返"的度量。"""

    def __init__(self, seq) -> None:
        self._seq = list(seq)
        self.calls = 0

    async def generate(self, *, system: str, user: str, history=None,
                       temperature=None, system_blocks=None,
                       user_prefix=None) -> str:
        i = self.calls
        self.calls += 1
        ok = self._seq[i] if i < len(self._seq) else self._seq[-1]
        return _OK_REPLY if ok else _BAD_REPLY

    @property
    def model_name(self) -> str:
        return "fake-emotion-llm"


def _expected_enabled_states(seq) -> list[bool]:
    """按规格推演的 oracle：连续失败计数；**一次成功清零**；累计到 3 即熔断且不再恢复。

    （熔断后不再发请求 ⇒ 不可能再出现"成功"，所以状态单调：True…False…False。）
    """
    consec = 0
    enabled = True
    states: list[bool] = []
    for ok in seq:
        if enabled:
            if ok:
                consec = 0
            else:
                consec += 1
                if consec >= _MAX_CONSEC:
                    enabled = False
        states.append(enabled)
    return states


@FAST
@given(seq=st.lists(st.booleans(), min_size=1, max_size=12))
def test_breaker_state_is_exactly_the_consecutive_failure_rule(seq):
    """它防的是什么：熔断判据写错一格——用**累计**失败（`_parse_fail`）而不是
    **连续**失败数 ⇒ 只要历史上抖过 3 次，这个进程就永久失去 LLM 情感层
    （质量无声下降，且日志里只有一句"已熔断"）。反过来，若每次失败都重置计数，
    就退化成"永不熔断"= B04 原状（每轮白烧 1.9 s）。

    历史事故：**B04**「情感 LLM 层每轮必失败、仍返回中性（结果看起来正确）、
    永不停止，1.9s/turn 永远浪费」。修法见 `LLMEmotionDetector` 类 docstring：
    「连续 ``_MAX_CONSECUTIVE_PARSE_FAIL`` 次解析失败 → 自动置
    ``self._enabled = False``……**一次成功即清零计数**（网关临时抽风不该永久
    降级）」，以及 `_note_parse_outcome` docstring 的「`ok=True` → 清零连续失败
    计数；`ok=False` → 累加；达到阈值就禁用本层，之后不再发请求」。

    形式化（双向）：
      ① 每次 `detect()` 之后，`det.enabled` 恒等于 oracle 状态（连续失败规则）；
      ② **熔断前**每轮恰发一次 LLM 请求；**熔断后一次都不发**——
         这正是"止损"的可观测定义（`fake.calls` 不再增长）；
      ③ 全程 `detect()` 永不抛异常、永远返回 `EmotionInfo`（不返回 None）。

    为什么是性质而不是样本：只有随机化"成/败"向量，才会同时覆盖
    "2 败 1 成 2 败"（必须**不**熔断：一次成功清零）与"3 连败"（必须熔断）
    这两条方向相反的路径。
    """
    fake = _FakeLLM(seq)
    det = LLMEmotionDetector(llm=fake)
    expected = _expected_enabled_states(seq)

    enabled_before = True
    for i, _ok in enumerate(seq):
        calls_before = fake.calls
        info = asyncio.run(det.detect("我很难过"))
        # ③ 结果永远可用
        assert isinstance(info, EmotionInfo), info
        # ① 熔断状态
        assert det.enabled is expected[i], f"seq={seq} i={i}"
        # ② 熔断前恰一次请求，熔断后零请求
        if enabled_before:
            assert fake.calls == calls_before + 1, f"seq={seq} i={i}"
        else:
            assert fake.calls == calls_before, f"熔断后仍在发请求：seq={seq} i={i}"
        enabled_before = det.enabled

    # 熔断后不再发请求 ⇒ 总请求数 == 第 0 轮 + 「上一轮结束时仍启用」的轮数
    assert fake.calls == 1 + sum(1 for still_on in expected[:-1] if still_on)


@FAST
@given(fail_prefix=st.integers(min_value=_MAX_CONSEC, max_value=8),
       tail=st.integers(min_value=1, max_value=6))
def test_call_count_plateaus_after_trip(fail_prefix, tail):
    """它防的是什么（B04 本体）：**结果看起来正确，所以故障活了很久**。
    熔断的真正收益不是"更准"，而是"不再为一件注定失败的事付钱"。
    如果失败后仍每轮调用，则每轮继续白烧一次 LLM 往返（实测 1.9 s）。

    历史事故：**B04**。`LLMEmotionDetector` 类 docstring「于是每一轮对话都白烧
    一次 LLM 往返（实测约 1.9 秒），且**每次都必失败**——因为模型根本不按格式
    说话，重试也没用」「这是**自愈**而非**永久关闭**」。

    形式化：连续失败超过阈值后，再继续调用 `detect()` 任意多次，
    LLM 调用次数**一个都不增加**（恒等于阈值次），且每次仍返回可用结果。

    为什么是性质而不是样本：只测"3 次失败后 enabled=False"是白盒断言；
    真正要钉的是**外部可观测量**（请求次数），并且要跨任意长的尾部坚持。
    """
    fake = _FakeLLM([False] * (fail_prefix + tail + 1))
    det = LLMEmotionDetector(llm=fake)

    for _ in range(fail_prefix):
        asyncio.run(det.detect("我很难过"))
    assert det.enabled is False
    assert fake.calls == _MAX_CONSEC

    for _ in range(tail):
        info = asyncio.run(det.detect("我很难过"))
        assert isinstance(info, EmotionInfo)
    assert fake.calls == _MAX_CONSEC, f"熔断后仍在烧往返：{fake.calls}"


def test_one_success_anywhere_resets_the_counter():
    """它防的是什么：**一次网关抽风造成永久降级**。若计数用累计值、或成功时
    遗忘清零，则"2 败 1 成 2 败"这种完全健康的历史会被判成熔断——
    用户从此只拿到关键词层的结果，而且没有任何报错（B04 的镜像形态）。

    历史事故：**B04** 修的正是这条：`_note_parse_outcome` docstring
    「`ok=True` → 清零连续失败计数（网关恢复正常时解除熔断）」。

    形式化：序列 败败成败败 之后，本层必须**仍然启用**且期间 5 次请求都发生过；
    内部连续失败计数停在 2（而不是 4 或 5）。
    """
    seq = [False, False, True, False, False]
    fake = _FakeLLM(seq)
    det = LLMEmotionDetector(llm=fake)
    for _ in seq:
        asyncio.run(det.detect("我很难过"))

    assert det.enabled is True, "一次成功没有清零 ⇒ 被误判熔断"
    assert fake.calls == len(seq)
    assert det._consecutive_fail == 2, det._consecutive_fail  # 白盒：确认是"连续"计数


@FAST
@given(n=st.integers(min_value=1, max_value=40),
       reply=st.sampled_from([
           _OK_REPLY,
           f"```json\n{_OK_REPLY}\n```",           # 代码块包裹（实现容忍）
           '{"emotion": "anxious", "score": 0.7}',  # 另一种合法形态
       ]))
def test_always_valid_json_is_never_disabled(n, reply):
    """它防的是什么（**反向约束**）：熔断器误报 ⇒ 一个完全健康的模型被永久
    关闭。这条比"能熔断"更重要：熔断误伤的后果（永久静默降级）和 B04 原状的
    后果（永远白烧）一样严重，而且更隐蔽——日志里只有一句 warning，
    此后每轮都"正常返回"，只是质量悄悄掉了。

    历史事故：**B04** 的修法边界。类 docstring 明确「**为什么不直接删掉 LLM 层**：
    换一个遵循指令的模型（或换 provider）后它是有价值的……所以不能一刀切」，
    以及 `reset_circuit_breaker` 的存在本身就说明"误熔断"是被预期的风险。

    形式化：任意长度（1..40）的**全成功**序列下，`det.enabled` 恒为 True，
    且请求次数恰为 n（一次都没被跳过）。三种合法输出形态（裸 JSON /
    代码块包裹 / 不同情绪标签）都算成功。

    为什么是性质而不是样本：只有让 n 远大于阈值（3），才检验到"计数器不会
    在多次成功后累积到阈值"这类实现错误（例如用累计 `_parse_fail` 判断）。
    """
    class _Fixed(_FakeLLM):
        """恒返回同一种**合法**形态（含代码块包裹 / 不同标签），并记录调用次数。"""

        async def generate(self, **kwargs) -> str:
            self.calls += 1
            return reply

    det = LLMEmotionDetector(llm=_Fixed([True] * n))
    for _ in range(n):
        info = asyncio.run(det.detect("我很难过"))
        assert det.enabled is True, f"第 {det._consecutive_fail} 次后误熔断（n={n}）"
        assert isinstance(info, EmotionInfo)
    # 一次都没被跳过：健康模型必须每轮真的被用上（而不是"启用了但请求被丢弃"）
    assert det._llm.calls == n, f"合法 JSON 却被跳过：calls={det._llm.calls} n={n}"
    assert det._parse_fail == 0


def test_after_trip_the_turn_still_gets_a_usable_emotion():
    """它防的是什么：熔断（或任何一级失败）后**整轮没有情绪**——抛异常、
    返回 None、或返回 `score=0` 让下游拿不到任何信号。降级的正确形态是
    "由责任链的下一级接管"，而不是"这一层挂了就整条链挂了"。

    历史事故：**B04** 的收尾语义。`LLMEmotionDetector` docstring
    「此后本进程内不再发请求，直接返回 neutral 让责任链**下沉到关键词层**」；
    `FallbackChainDetector` docstring「关键词层永不失败（不抛异常），故链必有兜底」
    「全部下沉 → neutral/0/none」。这三句合起来才是"降级可观测且不致命"。

    形式化：连续 3 次失败熔断后——
      ① 单独调用本层：返回 `EmotionInfo`（不抛、不为 None），且确实不再发请求；
      ② 放进责任链 `[llm, keyword]`：整条链仍返回**非中性的关键词结果**
         （"我很难过" → sad），来源为 keyword。
    """
    fake = _FakeLLM([False] * 3)
    det = LLMEmotionDetector(llm=fake)
    for _ in range(_MAX_CONSEC):
        asyncio.run(det.detect("我很难过"))
    assert det.enabled is False

    # ① 本层仍然"安全返回"
    info = asyncio.run(det.detect("我很难过"))
    assert info is not None and isinstance(info, EmotionInfo)
    assert info.emotion == "neutral" and info.score == 0.0
    assert fake.calls == _MAX_CONSEC  # 熔断后一个请求都没发

    # ② 责任链下沉到关键词层：整轮仍然拿到可用情绪
    chain = FallbackChainDetector([det, KeywordEmotionDetector()])
    got = asyncio.run(chain.detect("我很难过"))
    assert got is not None and isinstance(got, EmotionInfo)
    assert got.emotion == "sad", got
    assert got.score > 0 and got.source == "keyword"
    assert fake.calls == _MAX_CONSEC
