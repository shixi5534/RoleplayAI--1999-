"""单槽合成队列测试：背压 / 合并 / 排队打点 / barge-in。

验收要求的两条硬指标在这里：
1. 并发 5 次请求：depth 与 refused 计数正确，且**不出现 180 秒静默等待**
   （背压是入口立刻拒绝，不是等超时）；
2. 同一句连点 3 次：引擎只被调用 **1 次**（合并生效）。

为什么这些必须单测而不是压测：这两条都是"不测就等于没有"的性质——
一个 180 秒的静默等待在人工试用中表现为"偶尔卡一下"，会被归因到 GPU 慢。
"""
from __future__ import annotations

import asyncio

import pytest

from roleplay.core.voice.queue import (
    QueueFullError,
    SynthesisCancelled,
    SynthesisQueue,
    fingerprint,
)


class Recorder:
    """假的引擎调用计数器 + 可控延迟。"""

    def __init__(self, delay: float = 0.05, fail: Exception | None = None) -> None:
        self.calls: list[str] = []
        self.delay = delay
        self.fail = fail

    async def work(self, text: str):
        self.calls.append(text)
        await asyncio.sleep(self.delay)
        if self.fail is not None:
            raise self.fail
        return f"audio:{text}"


def never_stale(_epoch: int) -> bool:
    return False


def job(queue: SynthesisQueue, text: str):
    return queue.make_job(text, engine="audio8", params={"speed": 1.0})


@pytest.mark.asyncio
async def test_five_concurrent_requests_are_serialized() -> None:
    """并发 5 次：depth 正确增长，且 slots=1 时无并发推理（并发即 OOM）。

    用 depth/inflight 断言而不是时长：时长在 CI 上不可靠，
    "排了几条、同时在飞的有几个"才是显存安全的直接度量。
    """
    q = SynthesisQueue(slots=1, max_depth=8)
    rec = Recorder(delay=0.02)
    depths: list[int] = []

    async def one(text: str):
        fut = asyncio.ensure_future(
            q.submit(
                job(q, text),
                epoch=0,
                is_stale=never_stale,
                work=lambda: rec.work(text),
            )
        )
        await asyncio.sleep(0)  # 让所有任务都进到排队/在飞状态
        snap = q.snapshot()
        depths.append(snap.depth)
        # 单卡串行：在飞的永远不超过槽位数
        assert snap.inflight <= snap.slots
        return await fut

    results = await asyncio.gather(*(one(f"s{i}") for i in range(5)))
    assert results == [f"audio:s{i}" for i in range(5)]
    # 5 个并发进来后确实排过队（depth 曾 > 0），而不是"串行到没人排队"
    assert max(depths) > 0, f"depth 从未增长，队列没有真正生效：{depths}"
    assert len(rec.calls) == 5
    snap = q.snapshot()
    assert snap.inflight == 0  # 全部归还了槽位
    assert snap.depth == 0
    assert snap.admitted == 5
    assert snap.completed == 5
    assert snap.refused_full == 0  # max_depth=8，5 条不该被拒


@pytest.mark.asyncio
async def test_backpressure_refuses_immediately_not_after_timeout() -> None:
    """队列满 → 立刻 QueueFullError（不是等 180 秒）。

    这条防的是改造前的病：`wait_for(sem.acquire(), timeout=180)`。
    如果这里回归成"等待"，用例会因为 asyncio.gather 一直挂着而超时——
    所以断言里同时检查耗时上限。
    """
    q = SynthesisQueue(slots=1, max_depth=2)
    rec = Recorder(delay=0.2)
    refused = 0
    loop_start = asyncio.get_running_loop().time()

    async def attacker(i: int) -> None:
        nonlocal refused
        try:
            await q.submit(
                job(q, f"t{i}"),
                epoch=0,
                is_stale=never_stale,
                work=lambda t=f"t{i}": rec.work(t),
            )
        except QueueFullError:
            refused += 1

    # 1 个占槽位 + 2 个排队 = 3 个能进；剩下 5 个应立刻被拒
    await asyncio.gather(*(attacker(i) for i in range(8)))
    elapsed = asyncio.get_running_loop().time() - loop_start

    snap = q.snapshot()
    assert refused == snap.refused_full
    assert refused == 5, f"期望拒绝 5 个，实际 {refused}"
    # 8 个任务 × 0.2s 若串行 = 1.6s；5 个被立刻拒 → 只需 3 × 0.2 = 0.6s
    assert elapsed < 1.0, f"背压没有生效（耗时 {elapsed:.2f}s，接近串行排队）"


@pytest.mark.asyncio
async def test_same_text_clicked_three_times_calls_engine_once() -> None:
    """同一句连点 3 次：引擎只被调用 1 次（合并生效）。

    这是"连点同一句不该占两次显存"的直接验证。若不合并，一次 5~15s 的推理
    会被排 3 遍，首音频被推后同样的时长还白烧显存。
    """
    q = SynthesisQueue(slots=1, max_depth=8)
    rec = Recorder(delay=0.05)

    async def click(_i: int):
        return await q.submit(
            job(q, "hello there"),
            epoch=0,
            is_stale=never_stale,
            work=lambda: rec.work("hello there"),
        )

    results = await asyncio.gather(*(click(i) for i in range(3)))
    assert results == ["audio:hello there"] * 3
    assert len(rec.calls) == 1, f"引擎被调用 {len(rec.calls)} 次，合并没有生效"
    snap = q.snapshot()
    assert snap.merged == 2
    assert snap.completed == 1


@pytest.mark.asyncio
async def test_different_params_are_not_merged() -> None:
    """参数不同绝不合并：否则会拿 A 的音色念 B 的请求。"""
    q = SynthesisQueue(slots=1, max_depth=8)
    rec = Recorder(delay=0.01)

    j1 = q.make_job("same text", engine="audio8", params={"speed": 1.0})
    j2 = q.make_job("same text", engine="audio8", params={"speed": 1.5})
    assert j1.fingerprint != j2.fingerprint

    await asyncio.gather(
        q.submit(j1, epoch=0, is_stale=never_stale, work=lambda: rec.work("a")),
        q.submit(j2, epoch=0, is_stale=never_stale, work=lambda: rec.work("b")),
    )
    assert len(rec.calls) == 2


@pytest.mark.asyncio
async def test_epoch_cancel_while_queued_gives_up_slot() -> None:
    """排队期间用户点停止 → 立刻放弃，把槽位让出去。

    用户等的是"停下来"，不是"换个人接着说话"。这条也保证连点几次不会排出
    十几条没人听的合成任务。
    """
    q = SynthesisQueue(slots=1, max_depth=8)
    rec = Recorder(delay=0.15)
    epoch = [0]

    def stale(e: int) -> bool:
        return e != epoch[0]

    first = asyncio.ensure_future(
        q.submit(job(q, "first"), epoch=0, is_stale=stale, work=lambda: rec.work("first"))
    )
    await asyncio.sleep(0.01)  # 让 first 占住槽位
    second = asyncio.ensure_future(
        q.submit(job(q, "second"), epoch=0, is_stale=stale, work=lambda: rec.work("second"))
    )
    await asyncio.sleep(0.01)
    epoch[0] = 1  # 用户点停止

    await first
    with pytest.raises(SynthesisCancelled):
        await second
    # 排队中的那条从未真正进入引擎
    assert "second" not in rec.calls
    assert q.snapshot().cancelled == 1


@pytest.mark.asyncio
async def test_epoch_checked_before_entering_engine() -> None:
    """已经在排队但还没拿到槽位时被叫停 → 不执行 work。"""
    q = SynthesisQueue(slots=1, max_depth=8)
    ran: list[str] = []

    async def work():
        ran.append("x")
        return "ok"

    with pytest.raises(SynthesisCancelled):
        await q.submit(job(q, "x"), epoch=5, is_stale=lambda e: True, work=work)
    assert ran == []


@pytest.mark.asyncio
async def test_snapshot_reports_queue_wait() -> None:
    """排队耗时要成为可观测量（改造前这段延迟归属不明）。"""
    q = SynthesisQueue(slots=1, max_depth=8)
    rec = Recorder(delay=0.1)

    t1 = asyncio.ensure_future(
        q.submit(job(q, "a"), epoch=0, is_stale=never_stale, work=lambda: rec.work("a"))
    )
    await asyncio.sleep(0)
    t2 = asyncio.ensure_future(
        q.submit(job(q, "b"), epoch=0, is_stale=never_stale, work=lambda: rec.work("b"))
    )
    await asyncio.gather(t1, t2)

    snap = q.snapshot()
    assert snap.admitted == 2
    assert snap.completed == 2
    # 第二条确实排过队（第一条 0.1s 推理期间它在等）
    assert snap.last_queue_wait_ms >= 0
    assert snap.avg_queue_wait_ms > 0


@pytest.mark.asyncio
async def test_failure_propagates_to_merged_waiters() -> None:
    """合并的等待者要拿到同一个失败，而不是各自再打一次引擎。"""
    q = SynthesisQueue(slots=1, max_depth=8)
    rec = Recorder(delay=0.02, fail=RuntimeError("boom"))

    async def click():
        try:
            await q.submit(
                job(q, "same"), epoch=0, is_stale=never_stale, work=lambda: rec.work("same")
            )
        except RuntimeError:
            return "err"

    outcomes = await asyncio.gather(click(), click(), click())
    assert outcomes == ["err", "err", "err"]
    assert len(rec.calls) == 1


def test_max_depth_zero_means_no_queue_but_allows_one() -> None:
    """max_depth=0 表示"不排队"：第一次请求仍要能执行。

    这条防的是边界写错方向：把"空槽位"也算成排队，会让单次使用整个哑掉。
    """
    q = SynthesisQueue(slots=1, max_depth=0)
    assert q.max_depth == 0
    # 空闲时不算满
    assert q._full() is False


def test_fingerprint_ignores_whitespace_noise() -> None:
    """文本空白差异不该导致合并失败（LLM 输出的换行/多空格是常态）。"""
    a = fingerprint(text="hello   there", params={"speed": 1.0}, engine="audio8")
    b = fingerprint(text="hello there\n", params={"speed": 1.0}, engine="audio8")
    assert a == b


def test_invalid_slots_rejected() -> None:
    with pytest.raises(ValueError):
        SynthesisQueue(slots=0)
    with pytest.raises(ValueError):
        SynthesisQueue(slots=1, max_depth=-1)
