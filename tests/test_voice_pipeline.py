"""语音流水线测试：切句 / 可关 / 原声优先 / 三段打点 / barge-in。

为什么要测这些（而不是只测 service）：
切句是**首音频（TTFA）优化**，它的正确性不在"能不能出声"，而在
"切开之后还是不是同一段话、句末标点有没有被吃掉、关掉后是否逐字节等价"。
这些性质一旦破坏，现象是"念得怪"而不是"报错"，人工试用很难归因。
"""
from __future__ import annotations

import asyncio

import pytest

from roleplay.core.voice.engine import SynthResult
from roleplay.core.voice.pipeline import (
    SpeechPipeline,
    iter_sentences,
    split_sentences,
)
from roleplay.core.voice.queue import SynthesisQueue


async def _stream(pieces: list[str]):
    for piece in pieces:
        yield piece


class FakeSynth:
    """记录被合成的句子与调用序列（用来验证切句与队列协作）。"""

    def __init__(self, delay: float = 0.0) -> None:
        self.texts: list[str] = []
        self.delay = delay

    async def __call__(self, sentence: str) -> SynthResult:
        self.texts.append(sentence)
        if self.delay:
            await asyncio.sleep(self.delay)
        return SynthResult(
            audio=f"<{sentence}>".encode(),
            media_type="audio/wav",
            engine="audio8",
            voice_id="v",
            elapsed_ms=1,
        )


# ── 切句 ──


def test_split_keeps_terminal_punctuation() -> None:
    """句末标点必须留在句子里：TTS 靠它定语调，剥掉后每句都念成陈述收尾。"""
    assert split_sentences("你好。今天天气不错！走吗？") == [
        "你好。",
        "今天天气不错！",
        "走吗？",
    ]


def test_split_english_and_ellipsis() -> None:
    assert split_sentences("Wait. Are you sure? Yeah... fine.") == [
        "Wait.",
        "Are you sure?",
        "Yeah...",
        "fine.",
    ]


def test_split_empty_is_empty() -> None:
    assert split_sentences("") == []
    assert split_sentences("   \n ") == []


def test_no_trailing_garbage_sentence() -> None:
    """末尾没有标点的残句也要成为一句，不能丢。"""
    assert split_sentences("First. Second unfinished") == ["First.", "Second unfinished"]


def test_long_text_without_punctuation_still_split() -> None:
    """800 字没有句号时不能退化成"整段一次 POST"（否则切句白做）。"""
    blob = "word " * 200
    parts = split_sentences(blob)
    assert len(parts) > 1
    assert all(len(p) <= 160 for p in parts)


@pytest.mark.asyncio
async def test_iter_sentences_disabled_yields_whole_text() -> None:
    """切句必须可关：关掉后与"整段一次合成"等价（只有 1 句）。"""
    out = [s async for s in iter_sentences(_stream(["Hello. ", "World."]), enabled=False)]
    assert out == ["Hello. World."]


@pytest.mark.asyncio
async def test_iter_sentences_streams_only_complete_sentences() -> None:
    """增量流里只送已完成的句子：提前送会把一句话念成两截。"""
    out = [
        s
        async for s in iter_sentences(
            _stream(["The rain ", "has stopped. Look ", "— the city ", "holds its breath."]),
            enabled=True,
        )
    ]
    assert out == ["The rain has stopped.", "Look — the city holds its breath."]


# ── speak ──


@pytest.mark.asyncio
async def test_speak_yields_one_chunk_per_sentence() -> None:
    q = SynthesisQueue(slots=1, max_depth=8)
    synth = FakeSynth()
    pipe = SpeechPipeline(
        queue=q, synth_fn=synth, segment_by_sentence=True, engine_fingerprint=lambda: "audio8"
    )
    chunks = [
        c async for c in pipe.speak(_stream(["A.", " B.", " C."]), epoch=0)
    ]
    assert [c.text for c in chunks] == ["A.", "B.", "C."]
    assert [c.index for c in chunks] == [0, 1, 2]
    assert all(c.total == 3 for c in chunks)
    assert all(c.source == "tts" for c in chunks)
    assert synth.texts == ["A.", "B.", "C."]


@pytest.mark.asyncio
async def test_speak_without_segmentation_sends_whole_text() -> None:
    q = SynthesisQueue(slots=1, max_depth=8)
    synth = FakeSynth()
    pipe = SpeechPipeline(
        queue=q, synth_fn=synth, segment_by_sentence=False, engine_fingerprint=lambda: "audio8"
    )
    chunks = [c async for c in pipe.speak(_stream(["A. B. C."]), epoch=0)]
    assert len(chunks) == 1
    assert chunks[0].text == "A. B. C."


@pytest.mark.asyncio
async def test_pipeline_records_three_stage_timings() -> None:
    """三段打点必须都有值：queue_wait / synth / first_audio。

    没有基线数字，"优化"就是猜。这三项是唯一能证明切句是否正收益的度量。
    """
    q = SynthesisQueue(slots=1, max_depth=8)
    synth = FakeSynth(delay=0.02)
    pipe = SpeechPipeline(
        queue=q, synth_fn=synth, segment_by_sentence=True, engine_fingerprint=lambda: "audio8"
    )
    chunks = [c async for c in pipe.speak(_stream(["One. Two."]), epoch=0)]
    assert len(chunks) == 2
    stats = pipe.last_stats
    assert stats.chunks == 2
    assert stats.first_audio_ms > 0
    assert stats.total_ms >= stats.first_audio_ms
    assert stats.synth_ms > 0
    assert stats.queue_wait_ms >= 0
    # 首块音频的 first_audio_ms 不该大于第二块（越等越久说明打点算错了）
    assert chunks[0].first_audio_ms <= chunks[1].first_audio_ms


@pytest.mark.asyncio
async def test_pipeline_stops_on_barge_in() -> None:
    """用户点停止后不再投递后续句子（省下的是显存，不是带宽）。"""
    q = SynthesisQueue(slots=1, max_depth=8)
    state = {"epoch": 0}

    async def synth(sentence: str) -> SynthResult:
        # 第一句合成期间用户点了停止
        state["epoch"] = 1
        return SynthResult(
            audio=b"a", media_type="audio/wav", engine="audio8", voice_id="v", elapsed_ms=1
        )

    pipe = SpeechPipeline(
        queue=q, synth_fn=synth, segment_by_sentence=True, engine_fingerprint=lambda: "audio8"
    )
    chunks = [
        c
        async for c in pipe.speak(
            _stream(["One. Two. Three."]),
            epoch=0,
            is_stale=lambda e: e != state["epoch"],
        )
    ]
    assert len(chunks) == 1
    assert pipe.last_stats.cancelled is True


@pytest.mark.asyncio
async def test_prefer_clip_bypasses_gpu() -> None:
    """原声命中应当零 GPU：引擎一次都不该被调用。

    这是方案 B（clip_first）的全部价值 —— 已知台词毫秒级出音，不占显存。
    """
    q = SynthesisQueue(slots=1, max_depth=8)
    synth = FakeSynth()

    def clip(sentence: str) -> SynthResult | None:
        if sentence == "Known line.":
            return SynthResult(
                audio=b"clip",
                media_type="audio/mpeg",
                engine="clip",
                voice_id="clip:1",
                elapsed_ms=0,
            )
        return None

    pipe = SpeechPipeline(
        queue=q,
        synth_fn=synth,
        clip_fn=clip,
        segment_by_sentence=True,
        engine_fingerprint=lambda: "audio8",
    )
    chunks = [
        c
        async for c in pipe.speak(
            _stream(["Known line. New line."]), epoch=0, prefer_clip=True
        )
    ]
    assert [c.source for c in chunks] == ["clip", "tts"]
    assert synth.texts == ["New line."]
    assert pipe.last_stats.clip_hits == 1


@pytest.mark.asyncio
async def test_prefer_clip_ignored_when_no_library_hit() -> None:
    """没有切片时不能"静音跳过"：必须落回合成，否则用户以为功能坏了。"""
    q = SynthesisQueue(slots=1, max_depth=8)
    synth = FakeSynth()
    pipe = SpeechPipeline(
        queue=q,
        synth_fn=synth,
        clip_fn=lambda _s: None,
        segment_by_sentence=True,
        engine_fingerprint=lambda: "audio8",
    )
    chunks = [c async for c in pipe.speak(_stream(["Unknown."]), epoch=0, prefer_clip=True)]
    assert len(chunks) == 1 and chunks[0].source == "tts"


# ── SpeechPipeline 与 VoiceService 的接缝 ──


@pytest.mark.asyncio
async def test_service_speak_barge_in_uses_epoch_at_start(tmp_path) -> None:
    """回归：`VoiceService.speak` 必须在开始时固定 epoch。

    曾经写成在真正调引擎时才读 `self._interrupt_epoch`——用户排队期间点了停止，
    令牌前进后 `_is_stale(epoch)` 反而判成"没被叫停"，barge-in 直接失效，
    用户会听到本该停下的句子继续念完。这里用真实 VoiceService 走一遍。
    """
    import dataclasses

    from roleplay.config import Settings
    from roleplay.core.voice.engine import SynthResult
    from roleplay.core.voice.service import VoiceService

    settings = Settings(
        tts_backend_enabled=True,
        voice_data_dir=str(tmp_path / "voice"),
        voice_engine="audio8",
        voice_language="en",
        voice_plan="audio8_clone",
        voice_audio8_base_url="http://127.0.0.1:9",
        voice_audio8_timeout=1.0,
        voice_audio8_queue_timeout=1.0,
    )
    svc = VoiceService(settings)
    calls: list[str] = []

    async def fake_synth(req):
        calls.append(req.text)
        # 第一句合成期间用户点了停止
        svc.request_stop()
        return SynthResult(
            audio=b"a", media_type="audio/wav", engine="audio8", voice_id="v", elapsed_ms=1
        )

    # 绕开真实 HTTP：直接替换引擎对象的 synthesize
    svc.registry.audio8.synthesize = fake_synth  # type: ignore[method-assign]
    svc.registry.audio8.available = lambda: True  # type: ignore[method-assign]
    # 打开切句，才能有"第一句之后还有句子"的场景
    svc.voice = dataclasses.replace(svc.voice, segment_by_sentence=True)

    chunks = [c async for c in svc.speak(_stream(["One. Two. Three."]))]
    assert len(chunks) == 1, f"停止后不该继续投递，实际产出 {len(chunks)} 块"
    assert calls == ["One."]
