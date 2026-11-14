"""语音流水线：切句 → （原声优先）→ 入队 → 出声，并给每一段打点。

为什么要有这一层（而不是把这些塞进服务里）：
`pipeline` 认识 `queue` 和 `router`，`engines/*` **不认识 queue**——它们只管
"给我文本我给字节"。这条边界让"换引擎"和"改调度"互不影响。

关于句子级切分，必须诚实的结论：
Audio8 是**一次性 HTTP POST 返回整段字节**（`resp.content`，且服务端自报
`streaming: False`），不存在真正的流式。所以切句不是"引入流式"，而是：

| | 整段一次 POST | 逐句 N 次 POST（N=3） |
|---|---|---|
| 首音频 | ≈ 全段合成时间 | ≈ 第 1 句合成时间（约 1/3） |
| 总时长 | T | ≈ T + 2×单请求固定开销 |
| 并发 | — | 仍然串行（max_concurrency=1，无并行收益） |

> **切句是首音频（TTFA）优化，不是吞吐优化：用"总时长略增"换"首音频大幅提前"。**
> 对"用户说完话等回应"这个场景，首音频才是感知延迟 —— 这个交易是对的。
> 但它**必须可关**（`VoiceSettings.segment_by_sentence`），且要有基线数字证明是正收益。

打点三段（对齐"延迟是三段预算叠加"的框架）：
    queue_wait_ms  排队等显存（不属于任何一段，最容易被忽略）
    synth_ms       引擎真正推理
    first_audio_ms 从 speak() 被调用到第一块音频产出（用户感知的那一段）
"""
from __future__ import annotations

import logging
import re
import time
from dataclasses import dataclass, field
from typing import AsyncIterator, Awaitable, Callable

from .engine import SynthResult
from .queue import QueueFullError, SynthJob, SynthesisCancelled, SynthesisQueue

logger = logging.getLogger(__name__)

# 句子边界：中英文句末标点 + 省略号，连同其后的空白一起作为分隔符。
# 刻意**不**在逗号处切：逗号切出来的碎片语义不完整，克隆音色会读得很怪，
# 而且碎片越多、固定开销越大（总时长惩罚是 N 倍的）。
# 用"标点 + 可选空白"做分隔符（而不是零宽 lookbehind）：零宽匹配在 re.split
# 与 finditer 里的行为不一致，切句这种基础函数不能留这类歧义。
_SENTENCE_DELIM = re.compile(r"[。！？!?\.…]+\s*")

# 单句长度上限：超过就在最近的空格/逗号处再切，避免"一整段没有句号"时
# 退化回"整段一次 POST"（那样切句就白做了）。
_MAX_SENTENCE_CHARS = 160


@dataclass(frozen=True)
class AudioChunk:
    """一段可播放的音频 + 溯源与打点。

    `text` 保留是为了让前端/QQ 渠道能把"这一句在念什么"对上字幕。
    """

    audio: bytes
    media_type: str
    engine: str
    voice_id: str
    text: str
    index: int
    total: int
    source: str = "tts"  # "tts" | "clip"
    queue_wait_ms: int = 0
    synth_ms: int = 0
    first_audio_ms: int = 0
    fallback: bool = False
    fallback_reason: str = ""

    def replaced(self, **kwargs) -> AudioChunk:
        """派生一份修改过的副本（frozen dataclass 的轻量 replace）。"""
        data = {
            "audio": self.audio,
            "media_type": self.media_type,
            "engine": self.engine,
            "voice_id": self.voice_id,
            "text": self.text,
            "index": self.index,
            "total": self.total,
            "source": self.source,
            "queue_wait_ms": self.queue_wait_ms,
            "synth_ms": self.synth_ms,
            "first_audio_ms": self.first_audio_ms,
            "fallback": self.fallback,
            "fallback_reason": self.fallback_reason,
        }
        data.update(kwargs)
        return AudioChunk(**data)


@dataclass
class SpeakStats:
    """一次 speak() 的累计打点（挂到最后一个 chunk 或单独返回给调用方）。"""

    chunks: int = 0
    clip_hits: int = 0
    queue_wait_ms: int = 0
    synth_ms: int = 0
    first_audio_ms: int = 0
    total_ms: int = 0
    cancelled: bool = False
    refused: bool = False
    notes: list[str] = field(default_factory=list)

    def as_dict(self) -> dict:
        return {
            "chunks": self.chunks,
            "clip_hits": self.clip_hits,
            "queue_wait_ms": self.queue_wait_ms,
            "synth_ms": self.synth_ms,
            "first_audio_ms": self.first_audio_ms,
            "total_ms": self.total_ms,
            "cancelled": self.cancelled,
            "refused": self.refused,
            "notes": list(self.notes),
        }


def _cut_complete(text: str) -> tuple[list[str], str]:
    """从缓冲区里切出「已完整」的句子，返回 (句子列表, 剩余尾巴)。

    标点**保留**在句子里：TTS 靠句末标点定语调，剥掉后每句都会念成陈述收尾。
    """
    out: list[str] = []
    last = 0
    for m in _SENTENCE_DELIM.finditer(text):
        piece = text[last : m.end()].strip()
        if piece:
            out.append(piece)
        last = m.end()
    return out, text[last:]


def _hard_split_long(part: str) -> list[str]:
    """超长片段在逗号/空格处再切；仍超长才按硬上限切开。"""
    chunks: list[str] = []
    buf = ""
    for piece in re.split(r"(?<=[，,；;、])\s*|\s+", part):
        if not piece:
            continue
        if buf and len(buf) + len(piece) > _MAX_SENTENCE_CHARS:
            chunks.append(buf.strip())
            buf = piece
        else:
            buf += piece
    if buf.strip():
        chunks.append(buf.strip())
    out: list[str] = []
    for chunk in chunks:
        while len(chunk) > _MAX_SENTENCE_CHARS:
            out.append(chunk[:_MAX_SENTENCE_CHARS].strip())
            chunk = chunk[_MAX_SENTENCE_CHARS:]
        if chunk.strip():
            out.append(chunk.strip())
    return out


def split_sentences(text: str) -> list[str]:
    """按句末标点切分，并保证不产生空白/超长碎片。

    为什么保留"超长兜底"：一段 800 字没有句号的文本若不做长度兜底，
    切句就退化成"整段一次 POST"，TTFA 收益为 0；但若在逗号处乱切，
    克隆音色会把每段都读成陈述句的收尾调。所以只在**超过硬上限**时才二次切分。
    """
    raw = (text or "").strip()
    if not raw:
        return []
    done, tail = _cut_complete(raw)
    if tail.strip():
        done.append(tail.strip())
    out: list[str] = []
    for part in done:
        if len(part) <= _MAX_SENTENCE_CHARS:
            out.append(part)
        else:
            out.extend(_hard_split_long(part))
    return [p for p in out if p]


async def iter_sentences(
    text_iter: AsyncIterator[str], *, enabled: bool = True
) -> AsyncIterator[str]:
    """把 LLM 的增量文本流切成完整句子。

    `enabled=False` 时不切：攒完整段再一次性 yield。这是"切句必须可关"的落实点——
    关掉后行为与"整段一次合成"逐字节一致。
    """
    if not enabled:
        buf: list[str] = []
        async for piece in text_iter:
            buf.append(piece or "")
        whole = "".join(buf).strip()
        if whole:
            yield whole
        return

    pending = ""
    async for piece in text_iter:
        pending += piece or ""
        # 只切"已完整"的句子：末尾那段可能还有后续，提前送出去会把一句话念成两截
        done, pending = _cut_complete(pending)
        for sentence in done:
            yield sentence
    tail = pending.strip()
    if tail:
        yield tail


class SpeechPipeline:
    """编排：切句 / 原声优先 / 入队 / 打点 / barge-in。

    依赖注入（而不是自己 new）：`synth_fn` 是"用当前生效参数合成一句"的回调，
    由 `VoiceService` 提供——它才认识角色绑定、方案、参考音频那一堆东西。
    pipeline 只关心"文本怎么流、什么时候该停、耗时花在哪"。
    """

    def __init__(
        self,
        *,
        queue: SynthesisQueue,
        synth_fn: Callable[[str], Awaitable[SynthResult]],
        clip_fn: Callable[[str], SynthResult | None] | None = None,
        segment_by_sentence: bool = False,
        engine_fingerprint: Callable[[], str] | None = None,
    ) -> None:
        self._queue = queue
        self._synth_fn = synth_fn
        # prefer_clip 时先查原声库：零 GPU、毫秒级。命中直接返回，不占显存。
        self._clip_fn = clip_fn
        self.segment_by_sentence = segment_by_sentence
        # 合并指纹里的引擎标识（引擎不同则不可合并）
        self._engine_fingerprint = engine_fingerprint or (lambda: "")
        self.last_stats = SpeakStats()

    def _job(self, text: str) -> SynthJob:
        # 指纹只含引擎 + 文本：pipeline 只负责"同一句话不要合成两遍"，
        # 参数级的差异由调用方的 synth_fn 闭包决定（同一 speak() 里参数是固定的）。
        return self._queue.make_job(
            text,
            engine=self._engine_fingerprint(),
            params={"engine": self._engine_fingerprint()},
        )

    async def speak(
        self,
        text_iter: AsyncIterator[str],
        *,
        epoch: int = 0,
        is_stale: Callable[[int], bool] | None = None,
        prefer_clip: bool = False,
    ) -> AsyncIterator[AudioChunk]:
        """LLM 文本流 → 句子 → 队列 → 音频块。

        `is_stale(epoch)` 由调用方提供：pipeline 不拥有取消令牌，
        令牌的语义（面板点停止时自增）属于 VoiceService。

        **关于 abandon（调用方提前放弃生成器）**：
        SSE 断开、前端关页面、`async for` 提前 `break` 时，Python 会往生成器里抛
        `GeneratorExit`。此时队列槽位由 `SynthesisQueue.submit` 自己的 finally 归还
        （已验证 inflight/sem 都归零），但 `self.last_stats` 若只在函数尾部赋值，
        就会**保留上一次调用的数字**——面板上表现为"排队耗时/三段耗时突然跳回上一句的"，
        而且看起来毫无破绽（数字合理、来源真实）。所以用 try/finally 落盘：
        中途放弃时至少 stats 反映"这次只出了几块"，`notes` 里写明是被放弃的。
        """

        def stale() -> bool:
            return bool(is_stale and is_stale(epoch))

        started = time.monotonic()
        stats = SpeakStats()
        # 先物化句子列表：需要 total 才能填 AudioChunk.total（进度显示）。
        # 这不是流式 TTS，句子级流水线本来就要等整句完整才送合成。
        sentences = [
            s async for s in iter_sentences(
                text_iter, enabled=self.segment_by_sentence
            )
        ]
        total = len(sentences)
        try:
            for idx, sentence in enumerate(sentences):
                if stale():
                    stats.cancelled = True
                    stats.notes.append("用户叫停")
                    break
                chunk_started = time.monotonic()
                # 原声优先：命中切片则零 GPU 直接返回
                if prefer_clip and self._clip_fn is not None:
                    clip = self._clip_fn(sentence)
                    if clip is not None:
                        stats.clip_hits += 1
                        stats.chunks += 1
                        elapsed_ms = int((time.monotonic() - chunk_started) * 1000)
                        if stats.first_audio_ms == 0:
                            stats.first_audio_ms = int((time.monotonic() - started) * 1000)
                        yield AudioChunk(
                            audio=clip.audio,
                            media_type=clip.media_type,
                            engine=clip.engine,
                            voice_id=clip.voice_id,
                            text=sentence,
                            index=idx,
                            total=total,
                            source="clip",
                            first_audio_ms=stats.first_audio_ms,
                            # 原声库命中没有排队也没有推理，但记下总耗时便于对账
                            synth_ms=elapsed_ms,
                        )
                        continue

                job = self._job(sentence)
                t0 = time.monotonic()
                try:
                    result = await self._queue.submit(
                        job,
                        epoch=epoch,
                        is_stale=is_stale or (lambda _e: False),
                        work=lambda s=sentence: self._synth_fn(s),
                    )
                except SynthesisCancelled:
                    stats.cancelled = True
                    stats.notes.append("用户叫停（排队中放弃）")
                    break
                except QueueFullError as exc:
                    # 背压：立刻让调用方知道"在排队"，而不是等 180 秒超时
                    stats.refused = True
                    stats.notes.append(str(exc))
                    break
                wait_ms = int((time.monotonic() - t0) * 1000)
                synth_ms = int(getattr(result, "elapsed_ms", 0) or 0)
                # 排队耗时 = 总耗时 - 引擎自报推理耗时（引擎只统计自己那一段）
                queue_wait_ms = max(0, wait_ms - synth_ms)
                stats.queue_wait_ms += queue_wait_ms
                stats.synth_ms += synth_ms
                stats.chunks += 1
                if stats.first_audio_ms == 0:
                    stats.first_audio_ms = int((time.monotonic() - started) * 1000)
                yield AudioChunk(
                    audio=result.audio,
                    media_type=result.media_type,
                    engine=result.engine,
                    voice_id=result.voice_id,
                    text=sentence,
                    index=idx,
                    total=total,
                    source="tts",
                    queue_wait_ms=queue_wait_ms,
                    synth_ms=synth_ms,
                    first_audio_ms=stats.first_audio_ms,
                    fallback=bool(getattr(result, "fallback", False)),
                    fallback_reason=str(getattr(result, "fallback_reason", "") or ""),
                )
        finally:
            # 无论正常结束、break（叫停/背压）、还是调用方放弃生成器（GeneratorExit），
            # 都要落盘一次真实打点。只在函数尾部赋值会让中断路径保留上一轮的陈旧数字。
            stats.total_ms = int((time.monotonic() - started) * 1000)
            if stats.chunks < total and not stats.notes:
                # 出了几块就断了、且没有任何显式原因 → 调用方提前放弃（SSE 断开等）。
                # 留痕而不是静默：否则面板会显示一个偏小的 total_ms，看不出是被中断的。
                stats.notes.append(f"调用方提前结束（{stats.chunks}/{total} 段）")
            self.last_stats = stats
