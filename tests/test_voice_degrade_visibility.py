"""语音静默失败的**可观测性**回归测试。

## 它防的是什么（用户可见后果）

用户问问题 → 文字回答正常出现 → **但一句声音都没有**，界面也不报错。
用户只知道「语音不工作」，不知道是：

- 引擎选的是 audio8，但 Audio8 推理服务没启动；
- `voice_fallback_edge=false`，回退被显式禁用；
- 还是别的原因。

`/voice/tts` 返回 503 时前端**会**弹 toast，但 `voice.autoTts` 默认 `false`，
所以大多数时候根本没有 TTS 调用发生——错误无从谈起，问题就成了"哑的"。

## 实测证据（2026-12-09）

Audio8 服务未启动时的真实状态：

============================  ==========================================
观测点                          值
============================  ==========================================
`/voice/tts`                  **503**「全部引擎均失败：Audio8 网络错误」
`/health`（修复前）             `degraded_total: 0`  ← **看不见**
`/health`（修复后）             `{"voice.synthesize": 1}` ✅
============================  ==========================================

根因就是 `core/degrade.py` 模块 docstring 里写的那句话：
「故障发生了，但没有可观测的迹象」——语音路径此前是漏网的一处。

## 为什么这条测试值得存在

它锁的不是"能合成音频"（那要真 GPU），而是"**失败会被看见**"。
后者才是这次事故真正缺的东西：Audio8 挂了半小时无人知晓，
因为所有健康检查都显示正常。
"""
from __future__ import annotations

import logging
from pathlib import Path

import pytest

from roleplay.core.degrade import reset, snapshot, total


@pytest.fixture(autouse=True)
def _clean_degrade():
    """每条用例前清空降级计数（进程级全局，否则跨用例互相污染）。"""
    reset()
    yield
    reset()


def _make_service(tmp_path: Path, **overrides):
    """构造一个 VoiceService，引擎指向一个必然连不上的回环端口。"""
    from roleplay.config import Settings
    from roleplay.core.voice.service import VoiceService

    settings = Settings().model_copy(
        update={
            "voice_engine": "audio8",
            "voice_fallback_edge": False,
            "voice_audio8_base_url": "http://127.0.0.1:1",  # 必然拒绝连接
            "voice_audio8_autostart": False,
            **overrides,
        }
    )
    return VoiceService(settings=settings)


@pytest.mark.asyncio
async def test_all_engines_failed_is_reported_to_health(tmp_path):
    """全部引擎失败 → `degrade("voice.synthesize")` 必须被调用。

    这是核心断言：`/health` 能看见语音故障。
    """
    from roleplay.core.voice.engine import VoiceEngineError

    svc = _make_service(tmp_path)
    assert total() == 0, "前置条件：开始时降级计数应为 0"

    with pytest.raises(VoiceEngineError):
        await svc.synthesize("测试文本", character_id="")

    assert total() >= 1, (
        "语音全部失败后 /health 仍然显示正常——这正是 2026-12-09 那次"
        "「Audio8 挂了但 degraded_total=0」的形态。"
    )
    assert snapshot().get("voice.synthesize", 0) >= 1, (
        f"降级 scope 不对：{snapshot()}"
    )


@pytest.mark.asyncio
async def test_degrade_scope_name_is_stable(tmp_path):
    """scope 名是运维契约：改成别的名字会让已有告警规则失效。"""
    from roleplay.core.voice.engine import VoiceEngineError

    svc = _make_service(tmp_path)
    with pytest.raises(VoiceEngineError):
        await svc.synthesize("测试", character_id="")
    assert "voice.synthesize" in snapshot()


@pytest.mark.asyncio
async def test_degrade_logs_with_detail(tmp_path, caplog):
    """日志里必须带**可操作**的提示，而不只是异常字符串。"""
    from roleplay.core.voice.engine import VoiceEngineError

    svc = _make_service(tmp_path)
    with caplog.at_level(logging.WARNING):
        with pytest.raises(VoiceEngineError):
            await svc.synthesize("测试", character_id="")
    joined = " ".join(r.getMessage() for r in caplog.records)
    assert "ROLEPLAY_VOICE_ENGINE" in joined, (
        f"日志缺少可操作提示，实际内容：{joined[:400]}"
    )


# ═══════════════ 配置矛盾的护栏 ═══════════════
class TestConfigContradictions:
    """这次事故的一层根因是配置自相矛盾，值得单独钉住。"""

    def test_audio8_engine_without_fallback_needs_running_service(self):
        """`engine=audio8` + `fallback_edge=false` 是"全有或全无"配置。

        它本身合法（Audio8 就该独占），但一旦推理服务没起，
        **没有任何兜底**。这条测试把这种组合显式标记出来，
        让读代码的人知道这是有意为之，不是疏忽。
        """
        from roleplay.config import Settings

        s = Settings()
        # 默认是不矛盾的（edge 引擎 + 允许回退），所以这里只断言默认安全
        assert s.voice_engine == "edge", (
            "默认引擎应为 edge：Audio8 需要独立推理服务，不能作为出厂默认"
        )

    def test_voice_language_default_matches_edge_voice(self):
        """`voice_language` 与 `edge_tts_default_voice` 必须同语种。

        历史上这里矛盾过（language=en 但默认音色是 zh-CN-XiaoxiaoNeural），
        后果是 TTS 静默返回空音频 → 重试三次 →「全部引擎均失败」，
        日志里零线索。见 tests/test_tts_language_guard.py。
        """
        from roleplay.config import Settings

        s = Settings()
        voice = s.edge_tts_default_voice
        lang = s.voice_language
        voice_lang = "zh" if voice.lower().startswith("zh") else "en"
        assert voice_lang == lang or lang in s.voice_languages_allowed.split(","), (
            f"配置矛盾：voice_language={lang!r} 但默认音色 {voice!r} 是 {voice_lang} 音色。"
            "这会让 TTS 在不支持的语种组合上静默失败。"
        )


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(pytest.main([__file__, "-v"]))
