# -*- coding: utf-8 -*-
"""``api/voice.py`` 的危险路径测试（STT/TTS 入口，此前零直接测试）。

为什么单独写这一份
------------------
``tests/test_voice.py`` 覆盖的是**语音域内部**（引擎、参数换算、文本切分），
里面虽有 5 个 API 用例，但都停在"开关关闭 → 400"和"成功路径"。真正会
把服务打坏、把内存吃穿、把错误码报错的几条路径没人守：

1. **超大上传**（内存 DoS）：端点分块读到 25MB 就中止并回 413。
   这是纯内存防线——整文件读进 ``BytesIO`` 会把数 GB 上传变成 OOM，
   而 OOM 在容器里表现为"进程被 kill"，日志里什么都留不下。
2. **空/极小文件**：<32 字节直接 400，不浪费一次模型推理。
   阈值为什么是 32：0 字节和各种"空容器"音频头正好在这个量级以下。
3. **错误码映射**：``VoiceEngineError`` 自带 ``http_status_hint``，
   队列满要 429（拥塞）而不是 503（故障）。前端据此决定"退避重试"
   还是"弹服务异常"，映射错了用户会看到错误的提示。
4. **不可回退的异常**：非 ``VoiceEngineError`` 的意外异常必须收敛成
   500 + 通用文案，**不得把内部异常字符串回给客户端**（信息泄露）。

测试手法
--------
全部走 ``TestClient`` + ``app.dependency_overrides``，不触真实模型/网络：

- ``get_settings`` 被 ``lru_cache`` 缓存，override 前必须 ``cache_clear()``，
  否则解析依赖时命中旧实例、override 静默失效（test_voice.py 已踩过）。
- ``VoiceService`` 通过 ``get_voice_service_dep`` 注入；直接 override 这个
  依赖比 patch 内部引擎更稳——synthesize 是异步方法，用 ``AsyncMock`` 即可
  精确控制"成功 / 抛什么异常"，不必让真实的队列与缓存参与。
"""
from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi.testclient import TestClient

from roleplay.api.deps import get_voice_service_dep
from roleplay.config import Settings, get_settings
from roleplay.core.voice.engine import VoiceEngineError
from roleplay.main import app

# 端点声明的单文件上限（与实现保持一致；写在这里是为了让断言直白）
MAX_AUDIO_BYTES = 25 * 1024 * 1024


# ─────────────────────────── 辅助 ───────────────────────────


def _settings(**over) -> Settings:
    """构造一份不依赖 .env 的配置；默认把两个开关都打开。

    限流同理要关掉：本文件会在同一 TestClient 内连发多次请求，
    撞上限流会得到 429，跟被测的错误路径混在一起分不清是谁拒绝的。
    """
    base = dict(
        stt_backend_enabled=True,
        tts_backend_enabled=True,
        rate_limit_per_minute=0,
    )
    base.update(over)
    return Settings(**base)


@pytest.fixture()
def client():
    """挂好 override 的客户端；退出时清干净，避免污染其它测试。

    ``app`` 是模块级单例，override 必须成对清理——泄漏到别的测试文件
    会造成"单独跑绿、整套跑红"的幽灵失败。
    """
    created: list[Settings] = []

    def _make(settings_obj: Settings, svc=None):
        created.append(settings_obj)
        get_settings.cache_clear()
        app.dependency_overrides[get_settings] = lambda: settings_obj
        if svc is not None:
            app.dependency_overrides[get_voice_service_dep] = lambda: svc
        return TestClient(app)

    yield _make

    app.dependency_overrides.pop(get_settings, None)
    app.dependency_overrides.pop(get_voice_service_dep, None)
    get_settings.cache_clear()


def _fake_service(audio: bytes = b"A" * 2048, *, media_type="audio/mpeg",
                  engine="edge", fallback=False, voice_id="zh-CN-XiaoxiaoNeural"):
    """一个只实现 ``synthesize`` 的 VoiceService 替身。

    真实 VoiceService 要建队列、扫缓存目录、探测引擎可用性；这里只关心
    「端点怎么处理返回值和异常」，所以用 AsyncMock 精确控制这两件事。
    """
    result = MagicMock()
    result.audio = audio
    result.media_type = media_type
    result.engine = engine
    result.fallback = fallback
    result.voice_id = voice_id

    svc = MagicMock()
    svc.registry.audio8.available.return_value = False
    svc.synthesize = AsyncMock(return_value=result)
    return svc


# ══════════════════════ 一、STT：资源上限 ══════════════════════


def test_stt_rejects_oversized_upload_with_413(client):
    """超 25MB 必须 413，且**不能**把整包读进内存再判断。

    这条守的是内存 DoS：攻击者不需要伪造合法音频，只要一直流字节就能
    把进程撑爆。分块累加 + 超限即返回，是唯一能在流式上传中兜住的做法。
    """
    settings = _settings(stt_backend_enabled=True)
    with client(settings) as c:
        # 多给 1MB，确保越过阈值，而不是恰好等于
        payload = b"A" * (MAX_AUDIO_BYTES + 1024 * 1024)
        r = c.post("/voice/stt", files={"audio": ("big.wav", payload, "audio/wav")})
    assert r.status_code == 413
    assert "25MB" in r.json()["detail"]


def test_stt_rejects_empty_upload(client):
    """0 字节 → 400，且不得触发模型推理（否则每次空请求都要跑一遍 whisper）。"""
    settings = _settings(stt_backend_enabled=True)
    with client(settings) as c:
        r = c.post("/voice/stt", files={"audio": ("empty.wav", b"", "audio/wav")})
    assert r.status_code == 400
    assert "为空" in r.json()["detail"]


def test_stt_rejects_sub_threshold_upload(client):
    """<32 字节 → 400（阈值下界；避免为"空容器"跑推理）。"""
    settings = _settings(stt_backend_enabled=True)
    with client(settings) as c:
        r = c.post("/voice/stt", files={"audio": ("tiny.wav", b"A" * 31, "audio/wav")})
    assert r.status_code == 400


def test_stt_disabled_backend_returns_400_before_reading_body(client):
    """未启用 STT → 400，且是前置检查（不该走到读取上传那一步）。"""
    settings = _settings(stt_backend_enabled=False)
    with client(settings) as c:
        r = c.post("/voice/stt", files={"audio": ("a.wav", b"A" * 1024, "audio/wav")})
    assert r.status_code == 400
    assert "STT 后端未启用" in r.json()["detail"]


def test_stt_transcribe_failure_is_generic_500(client, monkeypatch):
    """识别失败 → 500，且**不得**把内部异常文本回给客户端。

    底层异常可能含文件路径、模型路径甚至厂商返回体；统一文案是信息泄露防线。
    """
    settings = _settings(stt_backend_enabled=True)

    async def _boom(*_a, **_k):
        raise RuntimeError("内部细节：/secret/model/path.bin 加载失败")

    monkeypatch.setattr("roleplay.api.voice.transcribe_audio", _boom)

    with client(settings) as c:
        r = c.post("/voice/stt", files={"audio": ("a.wav", b"A" * 1024, "audio/wav")})
    assert r.status_code == 500
    body = r.json()["detail"]
    assert "secret" not in body and "model.bin" not in body
    assert body == "语音识别失败，请查看服务日志"


def test_stt_unexpected_exception_is_generic_500(client, monkeypatch):
    """非 RuntimeError 的意外异常同样收敛为 500 通用文案。"""
    settings = _settings(stt_backend_enabled=True)

    async def _boom(*_a, **_k):
        raise ValueError("unexpected /etc/passwd")

    monkeypatch.setattr("roleplay.api.voice.transcribe_audio", _boom)

    with client(settings) as c:
        r = c.post("/voice/stt", files={"audio": ("a.wav", b"A" * 1024, "audio/wav")})
    assert r.status_code == 500
    assert "passwd" not in r.json()["detail"]


# ══════════════════════ 二、TTS：参数与状态码 ══════════════════════


def test_tts_disabled_backend_returns_400(client):
    """TTS 关闭且 Audio8 不可用 → 400（不是 500：这是配置问题，不是故障）。"""
    settings = _settings(tts_backend_enabled=False)
    svc = _fake_service()
    with client(settings, svc) as c:
        r = c.post("/voice/tts", data={"text": "你好"})
    assert r.status_code == 400
    assert "TTS 后端未启用" in r.json()["detail"]


def test_tts_rejects_overlong_text_via_form_constraint(client):
    """文本超 5000 字符 → 422（Form(max_length=5000) 声明式校验）。

    超长文本会被切成数千段逐段调用 edge-tts，等于用一次请求打出一次扇出风暴。
    """
    settings = _settings(tts_backend_enabled=True)
    svc = _fake_service()
    with client(settings, svc) as c:
        r = c.post("/voice/tts", data={"text": "字" * 5001})
    assert r.status_code == 422
    # 校验拦在解析层：合成根本不该被调用
    svc.synthesize.assert_not_awaited()


def test_tts_volume_clamped_and_pitch_mapped(client):
    """旧参数口径换算：volume 0~100 → 0~1（且夹紧），pitch → pitch_hz。

    越界值必须被夹住而不是透传：Audio8 收到 volume=5.0 会直接 500，
    表现为"某些角色一合成就报错"，很难追到是前端传大了。
    """
    settings = _settings(tts_backend_enabled=True)
    svc = _fake_service()
    with client(settings, svc) as c:
        r = c.post("/voice/tts", data={
            "text": "你好", "volume": "250", "pitch": "-30", "speed": "1.5",
        })
    assert r.status_code == 200
    overrides = svc.synthesize.await_args.kwargs["overrides"]
    assert overrides["volume"] == 1.0      # 250/100=2.5 → 夹到 1.0
    assert overrides["pitch_hz"] == -30.0
    assert overrides["speed"] == 1.5


def test_tts_absent_params_do_not_override_binding(client):
    """没传的参数**不得**写进 overrides。

    这是"角色声音绑定"能生效的前提：一旦把未提供的项也塞成默认值，
    绑定上的语速/音量会被永久压掉，表现为"给角色设了音色但没效果"。
    """
    settings = _settings(tts_backend_enabled=True)
    svc = _fake_service()
    with client(settings, svc) as c:
        r = c.post("/voice/tts", data={"text": "你好"})
    assert r.status_code == 200
    assert svc.synthesize.await_args.kwargs["overrides"] == {}


def test_tts_queue_full_maps_to_429(client):
    """队列满 → 429（拥塞），不是 503（故障）。

    ``http_status_hint`` 是异常自己声明的码；这里验证端点确实读了它，
    而不是一律按 retryable 报 503。前端靠这个数字决定退避还是报错。
    """
    settings = _settings(tts_backend_enabled=True)
    svc = _fake_service()

    exc = VoiceEngineError("语音队列已满，请稍后再试", retryable=True)
    exc.http_status_hint = 429
    exc.error_kind = "queue_full"
    svc.synthesize = AsyncMock(side_effect=exc)

    with client(settings, svc) as c:
        r = c.post("/voice/tts", data={"text": "你好"})
    assert r.status_code == 429
    body = r.json()
    assert body["retryable"] is True
    assert body["reason"] == "queue_full"


def test_tts_non_retryable_error_maps_to_400(client):
    """参数类错误（retryable=False）→ 400：换引擎只会换个音色继续错。"""
    settings = _settings(tts_backend_enabled=True)
    svc = _fake_service()
    svc.synthesize = AsyncMock(
        side_effect=VoiceEngineError("非法音色", retryable=False)
    )
    with client(settings, svc) as c:
        r = c.post("/voice/tts", data={"text": "你好"})
    assert r.status_code == 400
    assert r.json()["retryable"] is False


def test_tts_retryable_engine_error_maps_to_503(client):
    """可重试的引擎故障（无 hint）→ 503。"""
    settings = _settings(tts_backend_enabled=True)
    svc = _fake_service()
    svc.synthesize = AsyncMock(
        side_effect=VoiceEngineError("上游超时", retryable=True)
    )
    with client(settings, svc) as c:
        r = c.post("/voice/tts", data={"text": "你好"})
    assert r.status_code == 503


def test_tts_unexpected_exception_is_generic_500(client):
    """意外异常 → 500 通用文案，不泄露内部信息。"""
    settings = _settings(tts_backend_enabled=True)
    svc = _fake_service()
    svc.synthesize = AsyncMock(side_effect=RuntimeError("内部细节 /etc/shadow"))
    with client(settings, svc) as c:
        r = c.post("/voice/tts", data={"text": "你好"})
    assert r.status_code == 500
    assert "shadow" not in r.json()["detail"]


# ══════════════════════ 三、成功路径的响应头契约 ══════════════════════


def test_tts_success_headers_expose_engine_fallback_and_voice(client):
    """成功响应必须带三个溯源头——前端据此区分"克隆音色"与"默认音色"。"""
    settings = _settings(tts_backend_enabled=True)
    svc = _fake_service(audio=b"B" * 2048, engine="audio8", fallback=True,
                        voice_id="clone-007")
    with client(settings, svc) as c:
        r = c.post("/voice/tts", data={"text": "你好"})
    assert r.status_code == 200
    assert r.content == b"B" * 2048
    assert r.headers["content-type"].startswith("audio/")
    assert r.headers["X-Voice-Engine"] == "audio8"
    assert r.headers["X-Voice-Fallback"] == "1"
    assert r.headers["X-Voice-Voice"] == "clone-007"


def test_tts_character_id_is_trimmed_and_passed(client):
    """character_id 两侧空白要被裁掉再传（前端常带空格，不裁会查不到绑定）。"""
    settings = _settings(tts_backend_enabled=True)
    svc = _fake_service()
    with client(settings, svc) as c:
        r = c.post("/voice/tts", data={"text": "你好", "character_id": "  wu_ming_zhe  "})
    assert r.status_code == 200
    assert svc.synthesize.await_args.kwargs["character_id"] == "wu_ming_zhe"
