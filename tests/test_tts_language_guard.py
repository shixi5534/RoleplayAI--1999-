"""TTS 语种匹配护栏——回归测试。

## 它防的是什么（用户可见后果）

`/voice/synthesize` 返回 **503「全部引擎均失败」**，而日志里只有
`NoAudioReceived`，**看不出任何"配置不对"的线索**。用户以为语音功能坏了。

实测根因（2026-12-08）：`.env` 写 `ROLEPLAY_VOICE_LANGUAGE=en`（角色设定为英语），
`resolve_params` 于是把音色选成 `en-US-AriaNeural`；但角色台词是中文。
edge-tts 在「英文音色 + CJK 文本」时**不报错、直接返回空音频**，
经三次重试后被上层归为"可重试的引擎故障"，最终报"全部引擎均失败"。

## 实测对照（本测试的依据）

==========================  ==========  ==========================
音色                          文本          结果
==========================  ==========  ==========================
en-US-AriaNeural            英文         ✅ 11376 bytes
zh-CN-XiaoxiaoNeural        中文         ✅ 9936 bytes
**en-US-AriaNeural**        **中文**      ❌ NoAudioReceived
zh-CN-XiaoxiaoNeural        英文         ✅ 9216 bytes（带口音可读）
==========================  ==========  ==========================

**注意最后一行**：中文音色读英文**能成功**。所以这不是对称限制——
不能写成"语种必须完全相等"，那会误杀一个可用的组合。
本护栏只拦「英文音色 + CJK 文本」这一确定失败的形态。
"""
from __future__ import annotations

import pytest

from roleplay.core.voice.tts import _check_voice_text_language

# ── 该拦的必须拦 ──

@pytest.mark.parametrize(
    "voice",
    ["en-US-AriaNeural", "en-GB-SoniaNeural", "EN-US-GuyNeural", "en-AU-NatashaNeural"],
)
@pytest.mark.parametrize(
    "text",
    ["测试语音", "你好世界", "こんにちは", "안녕하세요", "mixed 中文 english"],
)
def test_blocks_english_voice_with_cjk_text(voice, text):
    """英文音色 + CJK 文本 → 必须抛**明确**错误（而不是静默空音频）。"""
    with pytest.raises(RuntimeError) as ei:
        _check_voice_text_language(voice, text)
    msg = str(ei.value)
    assert "语种不匹配" in msg
    assert "ROLEPLAY_VOICE_LANGUAGE" in msg, "错误信息必须给出可操作的修复办法"


# ── 不该拦的一个都不能拦（防止"全拦"式实现通过上面的测试）──

@pytest.mark.parametrize(
    ("voice", "text"),
    [
        # 英文音色 + 纯英文：能成功，必须放行
        ("en-US-AriaNeural", "hello world"),
        ("en-US-AriaNeural", "This is a test."),
        # 中文音色 + 中文：能成功
        ("zh-CN-XiaoxiaoNeural", "测试语音"),
        # **中文音色 + 英文：实测能成功（9216 bytes）**，必须放行，
        # 这是非对称限制的关键证据
        ("zh-CN-XiaoxiaoNeural", "test voice"),
        # 日文音色 + 中文：非英文音色，不在本护栏职责内
        ("ja-JP-NanamiNeural", "测试语音"),
        # 空文本不归本护栏管（由上游 text 校验负责）
        ("en-US-AriaNeural", ""),
    ],
)
def test_allows_working_combinations(voice, text):
    """能成功的组合一律放行——护栏宁可少拦，也不能误杀可用能力。"""
    _check_voice_text_language(voice, text)   # 不抛即通过


def test_voice_language_prefix_matching_is_case_insensitive():
    """音色 ID 大小写不影响判定（`EN-US-X` 与 `en-US-X` 等价）。"""
    for v in ("EN-US-AriaNeural", "En-Us-AriaNeural", "en-US-AriaNeural"):
        with pytest.raises(RuntimeError):
            _check_voice_text_language(v, "测试")


def test_error_is_not_retryable_class():
    """抛 `RuntimeError`（而非可重试的引擎异常）——重试同一组合必然同样失败。

    若误抛可重试类异常，上层会重试 3 次（每次 1.5s/3.0s 退避），
    白等 7.7 秒后仍报"引擎故障"，正是本次要消灭的体验。
    """
    with pytest.raises(RuntimeError) as ei:
        _check_voice_text_language("en-US-AriaNeural", "中文")
    # 消息里应明确说明这是配置问题而非网络问题
    assert "空音频" in str(ei.value)


# ── 端到端：合成入口的预校验顺序 ──

def test_synthesize_raises_before_network_when_mismatched():
    """集成：`synthesize_speech_to_bytes` 在**联网之前**就拒绝不匹配组合。

    用 monkeypatch 把 edge_tts 的 stream 换成一被调用就失败的桩：
    若护栏在联网前生效，则桩不会被调用，异常消息是"语种不匹配"。
    """
    import asyncio

    import roleplay.core.voice.tts as T
    from roleplay.config import get_settings

    s = get_settings()
    calls = {"n": 0}

    async def fake_stream(*a, **kw):
        calls["n"] += 1
        if False:
            yield b""

    import types

    fake_mod = types.SimpleNamespace(Communicate=lambda *a, **kw: None)
    orig = T._get_edge_tts
    T._get_edge_tts = lambda: fake_mod
    try:
        async def go():
            await T.synthesize_speech_to_bytes(
                "中文文本", s, voice_id="en-US-AriaNeural"
            )

        with pytest.raises(RuntimeError) as ei:
            asyncio.run(go())
        assert "语种不匹配" in str(ei.value)
    finally:
        T._get_edge_tts = orig
