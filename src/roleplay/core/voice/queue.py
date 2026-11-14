"""单槽合成队列：把「6GB 显存只能串行」从隐含约束升格为有名字的资源。

为什么需要它：
改造前"单卡串行"这件事由三个互不知情的机制协同完成——
    1. `Audio8Engine._sem`（asyncio.Semaphore(1)）
    2. `Audio8Engine.synthesize` 里 `wait_for(..., queue_timeout=180s)`
    3. `VoiceService._interrupt_epoch`（取消令牌）
后果是：没有队列长度、没有背压信号、没有"当前在合成什么"、排队耗时归属不明。
用户连点 5 次只能靠令牌**事后**放弃，而不是在入口就拒绝或合并。

这个类把那三件套收成一个对象，并补上三件事：
- **背压**：槽位占满且排队已达上限时立刻 raise `QueueFullError`（HTTP 层映射 429），
  不再让请求静默等 180 秒——用户会以为界面卡死。
- **合并**：相同文本+参数的请求在飞行中共享同一个结果。连点同一句不该
  占两次显存（一次推理 5~15 秒，重复点等于把首音频再推后同样的时长）。
- **可观测量**：`snapshot()` 给出 depth / inflight / 平均排队 / 拒绝数，
  排队耗时从此有了负责人。

关于 epoch（barge-in）：
排队中的请求在**进入引擎前**比对令牌，不一致就立刻放弃。单卡串行时排队可能长达
数十秒，若不能中途放弃，用户连点几次会排出十几条没人听的合成任务，白占显存。
令牌用自增整数而不是布尔：布尔会被"A 点停止 → B 开始新请求 → A 的旧任务看到
False 又继续跑"这种交错误判，整数能精确区分"我入队时是第几代"。

职责边界（重要）：**引擎不认识队列**。引擎只管"给我文本我给字节"，队列管
"谁现在能用显存、谁该被拒绝、谁和谁可以合并"。这条边界保证把 Audio8 换成任何
其它一次性合成服务时，本类零改动。
"""
from __future__ import annotations

import asyncio
import hashlib
import logging
import time
from dataclasses import dataclass, field
from typing import Awaitable, Callable

from .engine import VoiceEngineError

logger = logging.getLogger(__name__)


class QueueFullError(VoiceEngineError):
    """队列已满（背压信号）。

    继承 `VoiceEngineError(retryable=True)`：既有 `api/voice*.py` 用
    `except VoiceEngineError` → 503 可重试映射，"队列已满"语义上确实是
    "等一下再来"，落 503 可重试不会误导前端。

    为什么还带 `http_status_hint = 429`：语义上 429 更精确（限流/拥塞），
    而 503 容易被读成"后端坏了"（会触发重连/告警，而不是退避）。
    API 层通过 `engine.http_status_for()` 读这个提示位映射成 429，
    **不需要改异常类型，也不需要调用方 isinstance 判类**
    ——这正是把提示位挂在异常上而不是要求调用方判类的原因。
    """

    http_status_hint = 429
    # 前端据此显示"排队中，请稍候"而不是"服务异常"
    error_kind = "queue_full"

    def __init__(self, message: str) -> None:
        super().__init__(message, retryable=True)


class SynthesisCancelled(VoiceEngineError):
    """排队中被用户叫停。**不可重试**：用户等的是"停下来"，不是"换个人接着说话"。

    继承 `VoiceEngineError` 是为了零回归：改造前这种情况抛的就是
    `VoiceEngineError(..., retryable=False)`，而 `api/voice*.py` 用
    `except VoiceEngineError` 映射成 400。换成一个独立的异常类型会让调用方
    意外收到 500——"用户点停止却弹出服务器错误"是最没必要的一种回归。
    """

    # 400（按 retryable=False 推导）。类别单独标出来：用户主动停止不是"参数错误"，
    # 前端不该弹"请求非法"，而应静默（用户自己点的）。
    error_kind = "cancelled"

    def __init__(self, message: str = "已被用户停止") -> None:
        super().__init__(message, retryable=False)


@dataclass(frozen=True)
class SynthJob:
    """一次待合成的任务。

    `fingerprint` 是"相同工作"的判据：引擎 + 文本 + 全部生效参数。
    相同指纹在飞行中可直接合并；不同指纹绝不合并（否则会拿 A 的音色念 B 的文本）。
    """

    job_id: str
    text: str
    fingerprint: str
    enqueued_at: float = field(default_factory=time.monotonic)


@dataclass(frozen=True)
class QueueSnapshot:
    """面板/诊断页要看得见的东西。全部是标量，可直接 JSON 化。"""

    slots: int
    max_depth: int
    depth: int  # 正在等槽位的任务数（不含在飞行中的）
    inflight: int  # 正在占用显存的任务数（单卡串行时 0 或 1）
    merged: int  # 累计被合并掉的重复请求数
    admitted: int  # 累计真正拿到槽位的任务数
    completed: int  # 累计成功完成数
    refused_full: int  # 因背压被拒（429）数
    cancelled: int  # 因 epoch 过期被放弃数
    avg_queue_wait_ms: int  # 平均排队耗时（只统计真正等到槽位的）
    last_queue_wait_ms: int
    current_text_preview: str  # 正在合成什么；空闲时为空串

    def as_dict(self) -> dict:
        return {
            "slots": self.slots,
            "max_depth": self.max_depth,
            "depth": self.depth,
            "inflight": self.inflight,
            "merged": self.merged,
            "admitted": self.admitted,
            "completed": self.completed,
            "refused_full": self.refused_full,
            "cancelled": self.cancelled,
            "avg_queue_wait_ms": self.avg_queue_wait_ms,
            "last_queue_wait_ms": self.last_queue_wait_ms,
            "current_text_preview": self.current_text_preview,
        }


class SynthesisQueue:
    """单 GPU 合成调度器。"""

    def __init__(self, *, slots: int = 1, max_depth: int = 8) -> None:
        if slots < 1:
            raise ValueError("slots 至少为 1：0 个槽位等于禁止一切合成")
        if max_depth < 0:
            raise ValueError("max_depth 不能为负（0 表示不排队）")
        self._slots = slots
        self._max_depth = max_depth
        self._sem = asyncio.Semaphore(slots)
        # 事件循环单线程，且这些计数只在没有 await 的临界区里改，
        # 不存在读-改-写交错，故用普通整数而不是锁。
        self._queued = 0
        self._inflight = 0
        # 指纹 → (future, 等待者数)。用于合并重复请求。
        self._inflight_by_fp: dict[str, asyncio.Future] = {}
        self._waiters_by_fp: dict[str, int] = {}
        self._admitted = 0
        self._completed = 0
        self._merged = 0
        self._refused_full = 0
        self._cancelled = 0
        self._wait_total_ms = 0
        self._wait_count = 0
        self._last_wait_ms = 0
        self._current_preview = ""

    # ── 可观测量 ──
    @property
    def slots(self) -> int:
        return self._slots

    @property
    def max_depth(self) -> int:
        return self._max_depth

    def snapshot(self) -> QueueSnapshot:
        avg = int(self._wait_total_ms / self._wait_count) if self._wait_count else 0
        return QueueSnapshot(
            slots=self._slots,
            max_depth=self._max_depth,
            depth=self._queued,
            inflight=self._inflight,
            merged=self._merged,
            admitted=self._admitted,
            completed=self._completed,
            refused_full=self._refused_full,
            cancelled=self._cancelled,
            avg_queue_wait_ms=avg,
            last_queue_wait_ms=self._last_wait_ms,
            current_text_preview=self._current_preview,
        )

    def _full(self) -> bool:
        """只有"槽位已占满且排队已达上限"才算满。

        空槽位时不该把请求算进排队深度，否则 max_depth=0（不排队）会把
        本来能立刻执行的第一次请求也拒掉。
        """
        return self._inflight >= self._slots and self._queued >= self._max_depth

    def make_job(self, text: str, *, engine: str, params) -> SynthJob:
        """构造任务并按「引擎 + 文本 + 生效参数」算合并指纹。

        指纹只用**进程内可比**的字段（不含模型身份/参考音频摘要那些磁盘缓存
        关心的东西）：合并是"这次请求是否同一份工作"，不是"能否复用旧音频"。

        `params` 同时接受对象（EffectiveParams）与 dict：只支持其中一种会让
        另一种**静默退化成全默认值**，从而把"语速不同"的两条请求误合并——
        表现为"改了语速没生效"，而这类 bug 完全没有报错。
        """
        def pick(name: str, default):
            if isinstance(params, dict):
                value = params.get(name, default)
            else:
                value = getattr(params, name, default)
            return default if value is None else value

        payload = {
            "voice_id": pick("voice_id", ""),
            "speed": pick("speed", 1.0),
            "pitch_hz": pick("pitch_hz", 0.0),
            "volume": pick("volume", 1.0),
            "language": pick("language", "en"),
            "reference": pick("reference_id", "") or "",
            "extra": sorted(
                (str(k), str(v)) for k, v in (pick("extra", {}) or {}).items()
            ),
        }
        return SynthJob(
            job_id=f"j{int(time.monotonic() * 1_000_000) % 10_000_000_000}",
            text=" ".join((text or "").split()),
            fingerprint=fingerprint(text=text, params=payload, engine=engine),
        )

    # ── 主入口 ──
    async def submit(
        self,
        job: SynthJob,
        *,
        epoch: int,
        is_stale: Callable[[int], bool],
        work: Callable[[], Awaitable],
    ) -> object:
        """入队 → 等槽位 → 执行 work()。

        三道闸的先后顺序是刻意的：
        1. **合并**先于背压：连点同一句不是"队列压力"，是同一个需求；
           先判满会把本来能合并掉的请求拒掉，反而逼用户重试。
        2. **背压**先于等待：满了立刻 429，绝不让用户对着转圈等 180 秒。
        3. **epoch** 在拿到槽位后再判一次：排队期间用户点了停止，立刻放弃。
        """

        def stale() -> bool:
            return is_stale(epoch)

        # 闸 1：合并。同一指纹已有在飞行中的任务 → 等它，不再排队。
        existing = self._inflight_by_fp.get(job.fingerprint)
        if existing is not None:
            logger.debug("声音队列：合并到在飞行中的任务（%s…）", job.text[:24])
            self._merged += 1
            self._waiters_by_fp[job.fingerprint] = (
                self._waiters_by_fp.get(job.fingerprint, 1) + 1
            )
            try:
                # shield：某个等待者被取消时不该把在飞行中的任务一起取消
                # （它的结果别人还要用）。
                return await asyncio.shield(existing)
            finally:
                # ⚠️ 不要写成 `max(1, ...)` 写回：owner 的 finally 已经 pop 掉这个键，
                # 而合并者的 finally 往往在**之后**才执行——无条件写回会把键重新插进去，
                # 于是每个曾被合并的指纹在进程生命周期内永久留下一条 `{fp: 1}`。
                # 表现是长跑进程里这个 dict 只增不减（文本越长越多的正常使用场景下
                # 就是内存泄漏）。只在键仍然存在时递减，否则什么都不做。
                if job.fingerprint in self._waiters_by_fp:
                    left = self._waiters_by_fp[job.fingerprint] - 1
                    if left > 0:
                        self._waiters_by_fp[job.fingerprint] = left
                    else:
                        self._waiters_by_fp.pop(job.fingerprint, None)

        # 闸 2：背压。
        if self._full():
            self._refused_full += 1
            raise QueueFullError(
                f"合成队列已满（排队 {self._queued} 条，上限 {self._max_depth}）；"
                "单卡串行推理需要时间，请稍后再试"
            )

        # 排队前用户已点停止 → 不该占一个排队位
        if stale():
            self._cancelled += 1
            raise SynthesisCancelled("已被用户停止")

        self._queued += 1
        future: asyncio.Future = asyncio.get_running_loop().create_future()
        self._inflight_by_fp[job.fingerprint] = future
        self._waiters_by_fp[job.fingerprint] = 1
        try:
            await self._sem.acquire()
        except asyncio.CancelledError:
            self._queued -= 1
            self._inflight_by_fp.pop(job.fingerprint, None)
            self._waiters_by_fp.pop(job.fingerprint, None)
            raise
        self._queued -= 1
        self._admitted += 1
        wait_ms = int((time.monotonic() - job.enqueued_at) * 1000)
        self._last_wait_ms = wait_ms
        self._wait_total_ms += wait_ms
        self._wait_count += 1
        self._inflight += 1
        self._current_preview = job.text[:40]
        try:
            # 闸 3：拿到槽位后再判一次 epoch。这条是 barge-in 的关键：
            # 用户在排队期间点了停止，此处立刻退出，把槽位让给下一个。
            if stale():
                self._cancelled += 1
                raise SynthesisCancelled("已被用户停止")
            result = await work()
            self._completed += 1
            if not future.done():
                future.set_result(result)
            return result
        except BaseException as exc:  # noqa: BLE001 - 异常也要转给合并的等待者
            if not future.done():
                future.set_exception(exc)
                # 无人 await 的 future 上挂异常会触发 "exception was never retrieved"
                # 警告；这里主动消费掉，真正的错误已通过 raise 传给调用方。
                future.exception()
            raise
        finally:
            self._inflight -= 1
            self._current_preview = ""
            self._inflight_by_fp.pop(job.fingerprint, None)
            self._waiters_by_fp.pop(job.fingerprint, None)
            self._sem.release()


def fingerprint(*, text: str, params: dict, engine: str) -> str:
    """合并判据：同引擎 + 同文本 + 同生效参数 = 同一份工作。

    为什么不复用磁盘缓存键：缓存键含模型身份与参考音频摘要（用于溯源与
    "换模型必定换缓存"），而这里只需"进程内这次请求是否等价"。两者混用会让
    "改了模型但进程没重启"这种场景把两个不同的任务误合并。
    """
    blob = repr(
        {
            "engine": str(engine),
            "text": " ".join((text or "").split()),
            "params": sorted((str(k), str(v)) for k, v in (params or {}).items()),
        }
    )
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()
