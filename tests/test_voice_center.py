"""声音中心（Audio8 TTS 接入）测试。

覆盖四层，不依赖真实 GPU / 真实 Audio8 服务 / 真实 Edge 网络：

1. `normalize_params` —— 参数白名单与值域（脏参数不得穿透到合成请求）
2. `VoiceProfileStore` —— 档案/参考音频/角色绑定持久化与**授权硬门槛**
3. `VoiceService` —— 参数优先级、运行时覆盖、缓存键身份、失败链与停止令牌
4. HTTP API —— 能力查询、绑定、克隆上传、试听、诊断、缓存

关于约定的两点说明（与本仓库既有测试对齐）：
- 用 `app.dependency_overrides[get_settings]` 前必须 `get_settings.cache_clear()`，
  否则 lru_cache 命中原配置，override 静默失效（test_voice.py 已踩过）。
- 参考音频上传走 `ROLEPLAY_VOICE_DATA_DIR` 临时目录（见 conftest），
  真实声纹不会被写进仓库。
"""
from __future__ import annotations

import io
import struct
import wave
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from roleplay.config import Settings, get_settings
from roleplay.core.voice.engine import (
    ENGINE_AUDIO8,
    ENGINE_EDGE,
    Audio8Engine,
    SynthRequest,
    SynthResult,
    VoiceEngineError,
    audio8_param_map,
    audio8_supported_params,
)
from roleplay.core.voice.profiles import VoiceProfileStore, normalize_params
from roleplay.core.voice.service import VOICE_PLANS, VoiceService
from roleplay.main import app


# ─────────────────────────── 辅助 ───────────────────────────


def make_wav(seconds: float = 5.0, sample_rate: int = 16000) -> bytes:
    """造一段真 WAV：RIFF 头能被 audio_probe 解析出时长，从而通过时长校验。"""
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sample_rate)
        frames = struct.pack(
            "<h", 0
        ) * int(seconds * sample_rate)  # 静音即可，探测只看头
        w.writeframes(frames)
    return buf.getvalue()


def settings_for(tmp_path, **overrides) -> Settings:
    """基础配置：Audio8 指向一个不存在但格式合法的地址（不实际发请求）。"""
    base = dict(
        tts_backend_enabled=True,
        voice_data_dir=str(tmp_path / "voice"),
        voice_engine="audio8",
        voice_language="en",
        voice_plan="audio8_clone",
        voice_audio8_base_url="http://127.0.0.1:9",
        voice_audio8_timeout=5.0,
        voice_audio8_queue_timeout=5.0,
        voice_ref_min_sec=1.0,
        voice_ref_max_sec=60.0,
    )
    base.update(overrides)
    return Settings(**base)


class _SettingsScope:
    """把 Settings 注入 FastAPI 依赖，并在退出时还原（含 cache_clear）。"""

    def __init__(self, settings: Settings):
        self.settings = settings

    def __enter__(self):
        get_settings.cache_clear()
        app.dependency_overrides[get_settings] = lambda: self.settings
        # 每个用例都从干净的 VoiceService 起步：信号量与缓存索引都在实例上，
        # 复用上一个用例的实例会让"配置是否生效"变得不可预测。
        if hasattr(app.state, "voice_service"):
            delattr(app.state, "voice_service")
        return self

    def __exit__(self, *exc):
        app.dependency_overrides.pop(get_settings, None)
        if hasattr(app.state, "voice_service"):
            delattr(app.state, "voice_service")
        get_settings.cache_clear()
        return False


# ─────────────────────────── 1. 参数规范化 ───────────────────────────


class TestNormalizeParams:
    def test_unknown_keys_dropped(self):
        assert normalize_params({"speed": 1.1, "bogus": 5, "evil": "x"}) == {"speed": 1.1}

    def test_range_clamped(self):
        out = normalize_params({"speed": 99, "pitch_hz": -999, "volume": 5})
        assert out["speed"] == 2.0
        assert out["pitch_hz"] == -50.0
        assert out["volume"] == 1.0

    def test_bool_rejected(self):
        """bool 是 int 的子类，若不显式排除 True 会被当成 1.0 悄悄生效。"""
        assert normalize_params({"speed": True}) == {}

    def test_none_dropped(self):
        assert normalize_params({"speed": None, "volume": 0.5}) == {"volume": 0.5}

    def test_string_seed_coerced(self):
        assert normalize_params({"seed": "42"}) == {"seed": 42}


# ─────────────────────────── 2. 持久化 ───────────────────────────


class TestProfileStore:
    def test_profile_roundtrip(self, tmp_path):
        store = VoiceProfileStore(root=tmp_path / "voice")
        rec = store.save_profile({"name": "甲", "engine": "audio8", "language": "en"})
        assert rec["id"]
        assert store.get_profile(rec["id"])["name"] == "甲"
        assert [p["id"] for p in store.list_profiles()] == [rec["id"]]

    def test_profile_rejects_bad_engine(self, tmp_path):
        store = VoiceProfileStore(root=tmp_path / "voice")
        with pytest.raises(ValueError, match="不支持的引擎"):
            store.save_profile({"name": "x", "engine": "whisper"})

    def test_profile_rejects_missing_reference(self, tmp_path):
        """引用不存在的参考音频要当场拒绝：否则表现为「克隆没效果」，极难排查。"""
        store = VoiceProfileStore(root=tmp_path / "voice")
        with pytest.raises(ValueError, match="参考音频不存在"):
            store.save_profile(
                {"name": "x", "engine": "audio8", "reference_id": "r_deadbeef"}
            )

    def test_path_traversal_id_rejected(self, tmp_path):
        store = VoiceProfileStore(root=tmp_path / "voice")
        with pytest.raises(ValueError):
            store.save_profile({"id": "../../etc/passwd", "name": "x"})

    def test_reference_requires_consent(self, tmp_path):
        """授权是服务端硬门槛，不是 UI 提示。"""
        store = VoiceProfileStore(root=tmp_path / "voice")
        with pytest.raises(ValueError, match="授权"):
            store.save_reference(
                name="x",
                data=make_wav(5),
                original_filename="a.wav",
                duration_sec=5.0,
                consent_confirmed=False,
            )

    def test_reference_rejects_bad_suffix(self, tmp_path):
        store = VoiceProfileStore(root=tmp_path / "voice")
        with pytest.raises(ValueError, match="格式"):
            store.save_reference(
                name="x",
                data=b"x" * 5000,
                original_filename="a.exe",
                duration_sec=5.0,
                consent_confirmed=True,
            )

    def test_reference_saves_digest(self, tmp_path):
        store = VoiceProfileStore(root=tmp_path / "voice")
        data = make_wav(5)
        meta = store.save_reference(
            name="x",
            data=data,
            original_filename="a.wav",
            duration_sec=5.0,
            consent_confirmed=True,
        )
        assert meta["sha256"]
        # file_exists 是 list_references 时按实际磁盘状态算的，不在保存结果里
        assert store.reference_audio_path(meta["id"]) is not None
        listed = store.list_references()
        assert listed[0]["id"] == meta["id"]
        assert listed[0]["file_exists"] is True

    def test_delete_profile_clears_binding(self, tmp_path):
        store = VoiceProfileStore(root=tmp_path / "voice")
        prof = store.save_profile({"name": "甲", "engine": "edge"})
        store.save_binding("alice", profile_id=prof["id"])
        assert store.get_binding("alice")["profile_id"] == prof["id"]
        store.delete_profile(prof["id"])
        assert store.get_binding("alice") is None

    def test_binding_rejects_missing_profile(self, tmp_path):
        store = VoiceProfileStore(root=tmp_path / "voice")
        with pytest.raises(ValueError, match="档案不存在"):
            store.save_binding("alice", profile_id="p_deadbeef")


# ─────────────────────────── 3. 服务层 ───────────────────────────


class TestVoiceService:
    def test_default_plan_is_clone(self, tmp_path):
        svc = VoiceService(settings_for(tmp_path))
        assert svc.effective_plan().id == "audio8_clone"
        assert svc.effective_plan().allow_clone is True

    def test_edge_plan_blocks_audio8_without_explicit_request(self, tmp_path):
        """方案=edge_light 时即便档案写了 audio8，也不该偷偷抢显存。"""
        svc = VoiceService(settings_for(tmp_path, voice_plan="edge_light"))
        params = svc.resolve_params(character_id="", overrides={"engine": "audio8"})
        # overrides 里有 engine 但 resolve_params 只认显式 engine 参数
        assert params.engine == ENGINE_EDGE

    def test_explicit_engine_override_wins(self, tmp_path):
        svc = VoiceService(settings_for(tmp_path, voice_plan="edge_light"))
        params = svc.resolve_params(engine="audio8")
        assert params.engine == ENGINE_AUDIO8

    async def test_clip_only_plan_refuses_to_synthesize(self, tmp_path):
        """方案 E 叫「仅游戏原声 / 静音」，就不能悄悄用 Edge 合成说话。

        该方案的 engine 字段是 edge（能力查询要有东西可显示），若照它去调 Edge，
        用户选了静音反而听到人声——方案名与行为相反，属误导。
        """
        from roleplay.core.voice.engine import VoiceEngineError

        svc = VoiceService(settings_for(tmp_path, voice_plan="clip_only"))
        with pytest.raises(VoiceEngineError) as ei:
            await svc.synthesize("hello")
        assert ei.value.retryable is False
        assert "仅游戏原声" in str(ei.value)

    async def test_clip_only_plan_allows_explicit_engine_request(self, tmp_path):
        """但面板试听/诊断显式点名引擎时仍要能出声，否则没法调音色。

        这条只关心"有没有被 clip_only 拦下"，不关心引擎最终成不成功——
        所以成功（本机装了 edge-tts）和失败（没装 / 网络不通）都必须通过。
        早先写成 `pytest.raises(VoiceEngineError)` 是错的：它把"测试机恰好
        没有 edge-tts"当成了断言前提，edge-tts 一装上就红。
        """
        from roleplay.core.voice.engine import VoiceEngineError

        svc = VoiceService(settings_for(tmp_path, voice_plan="clip_only"))
        try:
            await svc.synthesize("hello", engine="edge")
        except VoiceEngineError as exc:
            # 走到引擎层才失败是可以的，唯一不允许的是命中 clip_only 的拦截文案。
            assert "仅游戏原声" not in str(exc)

    def test_global_edge_engine_blocks_implicit_audio8(self, tmp_path):
        """voice_engine=edge 是零回归闸门：没有显式 engine 就不许走 Audio8。"""
        svc = VoiceService(settings_for(tmp_path, voice_engine="edge"))
        params = svc.resolve_params(character_id="")
        assert params.engine == ENGINE_EDGE

    def test_binding_overrides_profile_params(self, tmp_path):
        svc = VoiceService(settings_for(tmp_path))
        prof = svc.profiles.save_profile(
            {"name": "甲", "engine": "audio8", "language": "en", "params": {"speed": 1.1}}
        )
        svc.profiles.save_binding("bob", profile_id=prof["id"], overrides={"speed": 1.5})
        params = svc.resolve_params(character_id="bob")
        assert params.speed == 1.5
        assert params.profile_id == prof["id"]

    def test_request_overrides_beat_binding(self, tmp_path):
        svc = VoiceService(settings_for(tmp_path))
        prof = svc.profiles.save_profile(
            {"name": "甲", "engine": "audio8", "params": {"speed": 1.1}}
        )
        svc.profiles.save_binding("bob", profile_id=prof["id"], overrides={"speed": 1.5})
        params = svc.resolve_params(character_id="bob", overrides={"speed": 1.9})
        assert params.speed == 1.9

    def test_missing_reference_degrades_not_crashes(self, tmp_path):
        """参考音频文件被删掉后：明确降级并标注，而不是继续假装在克隆。"""
        svc = VoiceService(settings_for(tmp_path))
        ref = svc.profiles.save_reference(
            name="素材",
            data=make_wav(5),
            original_filename="a.wav",
            duration_sec=5.0,
            consent_confirmed=True,
        )
        prof = svc.profiles.save_profile(
            {"name": "甲", "engine": "audio8", "reference_id": ref["id"]}
        )
        svc.profiles.save_binding("bob", profile_id=prof["id"])

        # 只删音频文件，保留 meta —— 模拟"文件被手工清理"
        svc.profiles.reference_audio_path(ref["id"]).unlink()

        params = svc.resolve_params(character_id="bob")
        assert params.reference_id == ""
        assert params.reference_path == ""
        assert "参考音频缺失" in params.sources.get("reference", "")

    def test_runtime_override_persists_and_clears(self, tmp_path):
        s = settings_for(tmp_path)
        svc = VoiceService(s)
        svc.update_runtime({"plan": "edge_light"})
        assert svc.effective_plan().id == "edge_light"
        # 新建实例（模拟重启）后仍然生效
        assert VoiceService(s).effective_plan().id == "edge_light"
        svc.update_runtime({"plan": ""})  # 空串 = 清除，回落 .env
        assert svc.effective_plan().id == "audio8_clone"

    def test_runtime_rejects_unknown_plan(self, tmp_path):
        svc = VoiceService(settings_for(tmp_path))
        with pytest.raises(ValueError, match="不支持的方案"):
            svc.update_runtime({"plan": "not_a_plan"})

    def test_runtime_rejects_unknown_engine(self, tmp_path):
        svc = VoiceService(settings_for(tmp_path))
        with pytest.raises(ValueError, match="不支持的引擎"):
            svc.update_runtime({"engine": "gpt"})

    @pytest.mark.asyncio
    async def test_engine_unavailable_raises_retryable(self, tmp_path):
        """Audio8 未配置地址 + 关掉回退：应报可重试的错误，而不是返回空音频。"""
        svc = VoiceService(
            settings_for(
                tmp_path, voice_audio8_base_url="", voice_fallback_edge=False
            )
        )
        with pytest.raises(VoiceEngineError) as ei:
            await svc.synthesize("hello", engine="audio8")
        assert ei.value.retryable is True

    @pytest.mark.asyncio
    async def test_stop_token_drops_fallback_after_interrupt(self, tmp_path):
        """点停止后，回退链不该继续往下试（否则用户等着听"停止"，却等来 Edge 换个人说话）。"""
        svc = VoiceService(settings_for(tmp_path))
        engine = svc.registry.audio8

        async def fake_synth(req):
            # 模拟"已经在推理的这一条"：跑完才发现用户点了停止
            svc.request_stop()
            raise VoiceEngineError("Audio8 连接失败", retryable=True)

        engine.synthesize = fake_synth  # type: ignore[method-assign]
        with pytest.raises(VoiceEngineError, match="已被用户停止"):
            await svc.synthesize("hello", engine="audio8", use_cache=False)

    def test_cache_key_separates_models_and_references(self, tmp_path):
        """换模型 / 换参考音频必须换缓存键，否则「升级后还是老声音」。"""
        s1 = settings_for(tmp_path)
        s2 = settings_for(tmp_path, voice_audio8_model="Audio8-TTS-Other")
        svc1, svc2 = VoiceService(s1), VoiceService(s2)
        req = SynthRequest(text="hi", language="en")
        p1 = svc1.resolve_params(engine="audio8")
        p2 = svc2.resolve_params(engine="audio8")
        assert svc1._cache_key(req, p1) != svc2._cache_key(req, p2)

    def test_cache_put_and_get(self, tmp_path):
        svc = VoiceService(settings_for(tmp_path))
        params = svc.resolve_params(engine="edge")
        req = SynthRequest(text="hello world", language="en")
        key = svc._cache_key(req, params)
        assert svc._cache_get(key, params) is None
        svc._cache_put(
            key,
            SynthResult(
                audio=b"audio-bytes",
                media_type="audio/mpeg",
                engine="edge",
                voice_id=params.voice_id,
            ),
        )
        hit = svc._cache_get(key, params)
        assert hit is not None and hit.audio == b"audio-bytes"
        # 命中缓存也要能说清"这是谁的声音"：曾经硬写 engine="cache"/voice_id=""，
        # 面板对重复播放的句子就显示不出用了哪个音色，看着像绑定失效。
        assert hit.engine == params.engine
        assert hit.voice_id
        assert hit.voice_id == params.voice_id
        assert hit.params.get("cached") is True
        stats = svc.cache_stats()
        assert stats["entries"] == 1
        assert stats["limit_bytes"] > 0
        assert svc.clear_cache() == 1
        assert svc.cache_stats()["entries"] == 0

    def test_capabilities_shape(self, tmp_path):
        caps = VoiceService(settings_for(tmp_path)).capabilities()
        assert caps["configured_engine"] == "audio8"
        engines = {e["engine"] for e in caps["engines"]}
        assert engines == {"edge", "audio8"}
        assert caps["plan"]["id"] == "audio8_clone"
        assert len(caps["plans"]) == len(VOICE_PLANS)
        # 面板靠这些字段决定隐藏哪个滑块，缺了会渲染出假控件
        a8 = next(e for e in caps["engines"] if e["engine"] == "audio8")
        assert a8["native_params"]["pitch"]["supported"] is False
        assert a8["native_params"]["volume"]["supported"] is False

    def test_audio8_capabilities_declares_cloning(self, tmp_path):
        cap = Audio8Engine(settings_for(tmp_path)).capabilities()
        assert cap["cloning"] is True
        assert cap["requires_gpu"] is True
        assert cap["reference"]["min_sec"] == 1.0

    def test_clip_libraries_found(self, tmp_path):
        svc = VoiceService(settings_for(tmp_path))
        libs = svc.list_clip_characters()
        # 仓库里带了 wu_ming_zhe 的原声库；面板靠这个列表渲染下拉
        if libs:
            first = libs[0]
            assert first["clip_count"] > 0
            assert "slots" in first and "langs" in first

    def test_clip_detail_rejects_path_traversal(self, tmp_path):
        svc = VoiceService(settings_for(tmp_path))
        with pytest.raises(ValueError):
            svc.clip_detail("../../etc")


# ─────────────────────────── 4. HTTP API ───────────────────────────


class TestVoiceCenterAPI:
    def test_capabilities_endpoint(self, tmp_path):
        with _SettingsScope(settings_for(tmp_path)):
            with TestClient(app) as client:
                resp = client.get("/voice/capabilities")
                assert resp.status_code == 200
                body = resp.json()
                assert "engines" in body and "plans" in body
                assert body["limits"]["max_text_chars"] > 0

    def test_runtime_put_and_get(self, tmp_path):
        with _SettingsScope(settings_for(tmp_path)):
            with TestClient(app) as client:
                assert client.get("/voice/runtime").json()["source"] == "env"
                ok = client.put("/voice/runtime", json={"plan": "edge_light"})
                assert ok.status_code == 200
                assert ok.json()["plan"] == "edge_light"
                assert client.get("/voice/runtime").json()["source"] == "runtime"

    def test_runtime_rejects_bad_plan(self, tmp_path):
        with _SettingsScope(settings_for(tmp_path)):
            with TestClient(app) as client:
                resp = client.put("/voice/runtime", json={"plan": "nope"})
                assert resp.status_code == 400

    def test_profile_crud(self, tmp_path):
        with _SettingsScope(settings_for(tmp_path)):
            with TestClient(app) as client:
                created = client.post(
                    "/voice/profiles",
                    json={"name": "甲", "engine": "audio8", "language": "en"},
                )
                assert created.status_code == 200
                pid = created.json()["id"]
                assert client.get(f"/voice/profiles/{pid}").json()["name"] == "甲"
                upd = client.put(f"/voice/profiles/{pid}", json={"name": "乙"})
                assert upd.json()["name"] == "乙"
                assert client.delete(f"/voice/profiles/{pid}").json()["deleted"] is True
                assert client.get(f"/voice/profiles/{pid}").status_code == 404

    def test_binding_roundtrip_and_card_mirror(self, tmp_path):
        with _SettingsScope(settings_for(tmp_path)):
            with TestClient(app) as client:
                pid = client.post(
                    "/voice/profiles",
                    json={"name": "甲", "engine": "edge", "language": "zh"},
                ).json()["id"]
                put = client.put(
                    "/voice/characters/wu_ming_zhe/binding",
                    json={
                        "profile_id": pid,
                        "overrides": {"speed": 1.2},
                        "clip_lang": "en",
                        "use_clip_first": True,
                    },
                )
                assert put.status_code == 200
                got = client.get("/voice/characters/wu_ming_zhe/binding").json()
                assert got["binding"]["profile_id"] == pid
                assert got["profile"]["name"] == "甲"
                # 角色卡上的镜像是可重建的；权威是 bindings/*.json
                card = client.get("/api/characters/wu_ming_zhe").json()["card"]
                assert card["voice_profile_id"] == pid
                assert client.delete(
                    "/voice/characters/wu_ming_zhe/binding"
                ).json()["deleted"] is True

    def test_binding_missing_profile_400(self, tmp_path):
        with _SettingsScope(settings_for(tmp_path)):
            with TestClient(app) as client:
                resp = client.put(
                    "/voice/characters/wu_ming_zhe/binding",
                    json={"profile_id": "p_deadbeef"},
                )
                assert resp.status_code == 400

    def test_reference_upload_requires_consent(self, tmp_path):
        """未确认授权的上传必须被服务端拒绝（不能只靠前端勾选框）。"""
        with _SettingsScope(settings_for(tmp_path)):
            with TestClient(app) as client:
                resp = client.post(
                    "/voice/references",
                    files={"audio": ("a.wav", make_wav(5), "audio/wav")},
                    data={
                        "name": "x",
                        "language": "en",
                        "consent_confirmed": "false",
                    },
                )
                assert resp.status_code == 400
                # 统一错误信封是 {"error": {"code","message","details"}}
                assert "授权" in resp.json()["error"]["message"]

    def test_reference_upload_and_playback(self, tmp_path):
        with _SettingsScope(settings_for(tmp_path)):
            with TestClient(app) as client:
                data = make_wav(5)
                up = client.post(
                    "/voice/references",
                    files={"audio": ("a.wav", data, "audio/wav")},
                    data={
                        "name": "素材",
                        "language": "en",
                        "consent_confirmed": "true",
                    },
                )
                assert up.status_code == 200
                body = up.json()
                assert body["probe"]["duration_sec"] == pytest.approx(5.0, abs=0.1)
                rid = body["id"]

                audio = client.get(f"/voice/references/{rid}/audio")
                assert audio.status_code == 200
                assert audio.headers["content-type"] == "audio/wav"
                assert audio.content == data

                assert client.delete(f"/voice/references/{rid}").json()["deleted"] is True
                assert client.get(f"/voice/references/{rid}/audio").status_code == 404

    def test_reference_upload_too_small_400(self, tmp_path):
        with _SettingsScope(settings_for(tmp_path)):
            with TestClient(app) as client:
                resp = client.post(
                    "/voice/references",
                    files={"audio": ("a.wav", b"x" * 100, "audio/wav")},
                    data={"name": "x", "language": "en", "consent_confirmed": "true"},
                )
                assert resp.status_code == 400

    def test_preview_returns_503_when_engine_down(self, tmp_path):
        """引擎不可用必须是 503（可重试），不是 500，也不是空 200。"""
        with _SettingsScope(
            settings_for(
                tmp_path, voice_audio8_base_url="", voice_fallback_edge=False
            )
        ):
            with TestClient(app) as client:
                resp = client.post(
                    "/voice/preview",
                    json={"text": "hello", "engine": "audio8"},
                )
                assert resp.status_code == 503
                assert resp.json()["retryable"] is True

    def test_preview_returns_429_when_queue_full(self, tmp_path):
        """⚠️ 队列满必须是 **429**，不是 503。

        改动前的 bug：`QueueFullError` 挂了 `http_status_hint = 429`，但 API 层
        两处（synthesize / preview）都硬编码 `503 if retryable else 400`，
        于是提示位根本没人读 —— 队列满被回成"后端坏了"，前端会去重连/告警，
        用户看到"服务异常"而不是"排队中，请稍候"。这条把那条链路钉死。

        构造方式：把队列深度设为 0（= 不排队），再直接把唯一槽位标成"占用中"，
        下一个请求必然撞背压。不用真合成是为了让用例稳定、不耗显存、不依赖网络。
        """
        with _SettingsScope(settings_for(tmp_path, voice_queue_max_depth=0)):
            with TestClient(app) as client:
                # 先打一次 capabilities 触发依赖解析，确保 app.state.voice_service 已装配
                client.get("/voice/capabilities")
                svc = client.app.state.voice_service
                q = svc.queue
                assert q.max_depth == 0, "voice_queue_max_depth=0 必须真的传到队列"

                # 占住唯一槽位：inflight=1 且 depth>=0 时 _full() 为真
                q._inflight = q.slots
                try:
                    resp = client.post(
                        "/voice/preview", json={"text": "hello", "engine": "audio8"}
                    )
                finally:
                    q._inflight = 0
                assert resp.status_code == 429, (
                    f"队列满应回 429，实际 {resp.status_code}；"
                    "说明 http_status_hint 没被 API 层读取"
                )
                body = resp.json()
                assert body["retryable"] is True
                # 类别单独给出：前端据它选"排队中，请稍候"而不是"服务异常"
                assert body["reason"] == "queue_full"
                # 429 必须带 Retry-After，否则客户端只能盲目立刻重试
                assert resp.headers.get("retry-after") == "5"

    def test_error_mapping_ignores_hint_for_plain_errors(self, tmp_path):
        """反向：普通引擎错误不受 hint 逻辑影响，仍是 503 / 400 二分。

        防的是"为修 429 顺手把所有错误都改成 429"这类过度修正。
        """
        from roleplay.core.voice.engine import (
            VoiceEngineError,
            error_reason_for,
            http_status_for,
        )

        assert http_status_for(VoiceEngineError("boom")) == 503
        assert error_reason_for(VoiceEngineError("boom")) == "engine_error"
        fatal = VoiceEngineError("bad param", retryable=False)
        assert http_status_for(fatal) == 400
        assert error_reason_for(fatal) == "invalid_request"

    def test_capabilities_exposes_queue_and_routes(self, tmp_path):
        """面板要渲染「排队中 N 条 / 当前引擎 / 命中规则」，字段就必须真在这儿。

        为什么用 capabilities 同时带 queue + route 而不是让面板自己推：
        两个独立请求的时序可以错开，"排队数"与"当前引擎"会来自不同瞬间，
        用户看到的数字自相矛盾。同一份快照里给出才是一致的一组。
        """
        svc = VoiceService(settings_for(tmp_path))
        caps = svc.capabilities()

        # queue：面板的「排队中 N 条」直接读这些键
        q = caps["queue"]
        for key in (
            "depth",
            "inflight",
            "max_depth",
            "avg_queue_wait_ms",
            "last_queue_wait_ms",
            "refused_full",
            "slots",
        ):
            assert key in q, f"capabilities.queue 缺 {key}——面板读不到排队数字"

        # routes：静态规则表（解释机制）
        assert isinstance(caps["routes"], list) and caps["routes"]
        assert all({"rule", "note"} <= set(r) for r in caps["routes"])

        # route：当前命中的那一条（解释现象），必须带理由
        route = caps["route"]
        assert route["engine"] in ("edge", "audio8")
        assert route["rule"], "route.rule 空 → 面板无法显示命中哪条规则"
        assert route["note"], "route.note 空 → 面板无法解释「为什么用这个引擎」"

        # last_stats：三段耗时；没跑过时必须是 has_run=False 而不是全 0
        stats = caps["last_stats"]
        assert stats["has_run"] is False
        for key in ("queue_wait_ms", "synth_ms", "first_audio_ms"):
            assert key in stats

    def test_last_stats_recorded_after_speak(self, tmp_path):
        """跑过一次 speak 之后，三段耗时必须真的出现在 capabilities 里。

        这是「面板能显示三段耗时」的后端兑现点：字段存在但永远是空统计，
        等于面板永远显示"还没合成过"。
        """
        import asyncio

        from roleplay.core.voice.engine import SynthResult

        svc = VoiceService(settings_for(tmp_path))
        svc.registry.audio8.available = lambda: True  # type: ignore[method-assign]

        async def fake_synth(req):
            return SynthResult(
                audio=b"RIFF", media_type="audio/wav", engine="audio8",
                voice_id="v", elapsed_ms=42,
            )

        svc.registry.audio8.synthesize = fake_synth  # type: ignore[method-assign]

        async def run():
            async def stream():
                yield "Hello there."

            return [c async for c in svc.speak(stream())]

        chunks = asyncio.run(run())
        assert chunks, "speak() 没产出任何音频块"

        stats = svc.capabilities()["last_stats"]
        assert stats["has_run"] is True
        assert stats["chunks"] == 1
        assert stats["synth_ms"] > 0
        assert stats["first_audio_ms"] > 0

    def test_segment_by_sentence_reaches_capabilities(self, tmp_path):
        """切句开关要能在面板上看到（否则用户无法判断"为什么首音频更早"）。"""
        svc = VoiceService(settings_for(tmp_path, voice_segment_by_sentence=True))
        assert svc.capabilities()["segment_by_sentence"] is True

    def test_single_synthesize_path_also_records_timings(self, tmp_path):
        """⚠️ `/voice/tts` 走的 `synthesize()` 必须也写三段耗时。

        为什么这条是关键：浏览器自动朗读与既有前端都用 `/voice/tts`，它**不经过**
        `SpeechPipeline`。如果只让 pipeline 写 last_stats，面板的「三段耗时」
        对最主流的用法永远显示"还没合成过"——这块面板等于白做。
        """
        import asyncio

        from roleplay.core.voice.engine import SynthResult

        svc = VoiceService(settings_for(tmp_path))
        svc.registry.audio8.available = lambda: True  # type: ignore[method-assign]

        async def fake_synth(req):
            return SynthResult(
                audio=b"RIFF", media_type="audio/wav", engine="audio8",
                voice_id="v", elapsed_ms=37,
            )

        svc.registry.audio8.synthesize = fake_synth  # type: ignore[method-assign]

        asyncio.run(svc.synthesize("Hello there.", use_cache=False))
        stats = svc.capabilities()["last_stats"]
        assert stats["has_run"] is True
        assert stats["chunks"] == 1
        # synth_ms 必须反映引擎自报耗时，否则"推理"那段永远是 0
        assert stats["synth_ms"] == 37
        assert stats["first_audio_ms"] >= 0

    def test_cache_hit_records_but_marks_why(self, tmp_path):
        """缓存命中也留打点，但必须写清"未推理"。

        否则 synth_ms=0 会被读成"推理快到 0ms"——那是个看起来合理、
        实际完全错误的数字。缓存路径与推理路径在面板上必须能区分。
        """
        import asyncio

        from roleplay.core.voice.engine import SynthResult

        svc = VoiceService(settings_for(tmp_path))
        svc.registry.audio8.available = lambda: True  # type: ignore[method-assign]
        calls = {"n": 0}

        async def fake_synth(req):
            calls["n"] += 1
            return SynthResult(
                audio=b"RIFF", media_type="audio/wav", engine="audio8",
                voice_id="v", elapsed_ms=11,
            )

        svc.registry.audio8.synthesize = fake_synth  # type: ignore[method-assign]

        asyncio.run(svc.synthesize("Same line.", use_cache=True))
        asyncio.run(svc.synthesize("Same line.", use_cache=True))
        assert calls["n"] == 1, "第二次应命中缓存，不该再打引擎"

        stats = svc.capabilities()["last_stats"]
        assert stats["synth_ms"] == 0          # 确实没推理
        assert any("缓存" in n for n in stats["notes"]), (
            "缓存命中必须在 notes 里留痕，否则 0ms 会被误读成「推理极快」"
        )

    def test_failed_synthesize_still_records(self, tmp_path):
        """失败路径也要留打点：429 时队列数字正是用户最需要看的。

        若不留痕，面板会继续显示上一次**成功**的耗时，用户会以为这次也成了。
        """
        import asyncio

        from roleplay.core.voice.engine import VoiceEngineError

        svc = VoiceService(settings_for(tmp_path))
        svc.registry.audio8.available = lambda: True  # type: ignore[method-assign]

        async def boom(req):
            raise VoiceEngineError("引擎炸了")

        svc.registry.audio8.synthesize = boom  # type: ignore[method-assign]
        # 回退也关掉，确保异常真的冒上来
        svc._runtime = {"fallback_edge": False}

        with pytest.raises(VoiceEngineError):
            asyncio.run(svc.synthesize("Will fail.", use_cache=False))

        stats = svc.capabilities()["last_stats"]
        assert stats["has_run"] is True, "失败也必须留下打点痕迹"
        assert stats["notes"], "失败原因要写在 notes 里，不能只有一个空统计"

    def test_routes_endpoint_visible_via_http(self, tmp_path):
        """验收口径：起服务后 GET /voice/capabilities 能看到 routes 与 queue。"""
        with _SettingsScope(settings_for(tmp_path)):
            with TestClient(app) as client:
                body = client.get("/voice/capabilities").json()
                assert "routes" in body and "queue" in body
                assert "route" in body and "last_stats" in body
                assert body["queue"]["max_depth"] >= 0

    def test_synthesize_text_too_long_400(self, tmp_path):
        with _SettingsScope(settings_for(tmp_path)):
            with TestClient(app) as client:
                resp = client.post(
                    "/voice/synthesize", json={"text": "x" * 6000}
                )
                # Pydantic 先拦（max_length=5000）
                assert resp.status_code == 422

    def test_stop_endpoint(self, tmp_path):
        with _SettingsScope(settings_for(tmp_path)):
            with TestClient(app) as client:
                body = client.post("/voice/stop").json()
                assert body["ok"] is True
                assert body["epoch"] >= 1

    def test_clips_endpoints(self, tmp_path):
        with _SettingsScope(settings_for(tmp_path)):
            with TestClient(app) as client:
                libs = client.get("/voice/clips").json()["libraries"]
                assert isinstance(libs, list)
                if not libs:
                    pytest.skip("仓库未包含原声库")
                name = libs[0]["character"]
                detail = client.get(f"/voice/clips/{name}?lang=en").json()
                assert detail["character"] == name
                assert detail["returned"] <= detail["total"]
                if detail["clips"]:
                    clip = detail["clips"][0]
                    assert clip["lang"] == "en"
                    assert clip["url"].startswith("/assets/voice/")

    def test_clips_traversal_404(self, tmp_path):
        with _SettingsScope(settings_for(tmp_path)):
            with TestClient(app) as client:
                resp = client.get("/voice/clips/..%2F..%2Fetc")
                assert resp.status_code in (404, 400)

    def test_clips_unknown_language_is_400_not_404(self, tmp_path):
        """请求一个原声库里没有的语言是参数错（400），不是"这个角色没素材"（404）。

        两个混成一个码，前端就没法给出正确的下一步提示
        （"换个语言"还是"去别的角色看看"）。
        """
        with _SettingsScope(settings_for(tmp_path)):
            with TestClient(app) as client:
                libs = client.get("/voice/clips").json()["libraries"]
                if not libs:
                    pytest.skip("仓库未包含原声库")
                name = libs[0]["character"]
                resp = client.get(f"/voice/clips/{name}?lang=fr")
                assert resp.status_code == 400
                assert "没有" in resp.json()["error"]["message"]

    def test_audio8_status_reports_unconfigured(self, tmp_path):
        with _SettingsScope(settings_for(tmp_path, voice_audio8_base_url="")):
            with TestClient(app) as client:
                body = client.get("/voice/engines/audio8/status").json()
                assert body["probe"]["online"] is False
                assert body["process"]["configured"] is False
                assert "cache" in body and "runtime" in body

    def test_audio8_start_refuses_without_command(self, tmp_path):
        with _SettingsScope(settings_for(tmp_path)):
            with TestClient(app) as client:
                resp = client.post("/voice/engines/audio8/start")
                assert resp.status_code == 400
                assert "命令" in resp.json()["detail"]

    def test_cache_endpoints(self, tmp_path):
        with _SettingsScope(settings_for(tmp_path)):
            with TestClient(app) as client:
                assert client.get("/voice/cache").json()["entries"] == 0
                assert client.delete("/voice/cache").json()["deleted"] == 0

    def test_params_normalize_endpoint(self, tmp_path):
        with _SettingsScope(settings_for(tmp_path)):
            with TestClient(app) as client:
                resp = client.post(
                    "/voice/params/normalize",
                    json={"speed": 9, "volume": -1, "junk": 3},
                )
                assert resp.json()["params"] == {"speed": 2.0, "volume": 0.0}


# ─────────────────────────── 5. 引擎配置解析 ───────────────────────────


class TestAudio8EngineConfig:
    def test_param_map_default_empty(self, tmp_path):
        assert audio8_param_map(settings_for(tmp_path)) == {}

    def test_param_map_parsed(self, tmp_path):
        s = settings_for(
            tmp_path, voice_audio8_param_map='{"ref_audio": "reference_url"}'
        )
        assert audio8_param_map(s) == {"ref_audio": "reference_url"}

    def test_param_map_bad_json_falls_back(self, tmp_path):
        """配置写错不该让服务起不来：回退默认并记 warning。"""
        assert audio8_param_map(settings_for(tmp_path, voice_audio8_param_map="{bad")) == {}

    def test_supported_params_default(self, tmp_path):
        assert audio8_supported_params(settings_for(tmp_path)) == ["speed"]

    def test_supported_params_custom(self, tmp_path):
        s = settings_for(
            tmp_path, voice_audio8_supported_params='["speed","temperature","seed"]'
        )
        assert "temperature" in audio8_supported_params(s)

    def test_payload_omits_reference_when_absent(self, tmp_path):
        eng = Audio8Engine(settings_for(tmp_path))
        req = SynthRequest(text="hi", language="en", reference_path="")
        payload = eng.build_payload(req)
        assert payload["model"]
        assert payload["input"] == "hi"
        assert "ref_audio" not in payload

    def test_payload_default_speed_omitted(self, tmp_path):
        """speed=1.0 不传，避免某些服务端把它当成"显式覆盖默认值"。"""
        eng = Audio8Engine(settings_for(tmp_path))
        payload = eng.build_payload(SynthRequest(text="hi", speed=1.0))
        assert "speed" not in payload

    def test_payload_custom_speed_included(self, tmp_path):
        eng = Audio8Engine(settings_for(tmp_path))
        payload = eng.build_payload(SynthRequest(text="hi", speed=1.25))
        assert payload["speed"] == 1.25

    def test_available_false_without_base_url(self, tmp_path):
        eng = Audio8Engine(settings_for(tmp_path, voice_audio8_base_url=""))
        assert eng.available() is False

    def test_available_true_with_base_url(self, tmp_path):
        eng = Audio8Engine(settings_for(tmp_path))
        assert eng.available() is True
        assert eng.endpoint().endswith("/v1/audio/speech")

    def test_missing_reference_file_is_fatal_not_silent(self, tmp_path):
        """参考音频读不到时宁可报错，也不能静默退回通用音色（最难排查的一类 bug）。"""
        eng = Audio8Engine(settings_for(tmp_path))
        req = SynthRequest(
            text="hi", reference_path=str(tmp_path / "nope.wav"), language="en"
        )
        with pytest.raises(VoiceEngineError) as ei:
            eng.build_payload(req)
        assert ei.value.retryable is False


# ─────────────────────── 5. 推理服务进程托管 ───────────────────────


class TestAudio8Process:
    """托管进程的全部拒绝路径都要是"结构化返回"，不能抛异常。

    面板的启动按钮靠 `ok`/`detail` 显示原因；如果这里抛异常，用户只会看到
    "HTTP 500"，不知道是没配命令还是地址不是回环。
    """

    def _proc(self, tmp_path, **overrides):
        from roleplay.core.voice.audio8_process import Audio8Process

        return Audio8Process(settings_for(tmp_path, **overrides), tmp_path)

    def test_not_configured_refuses_without_spawning(self, tmp_path):
        p = self._proc(tmp_path)
        assert p.configured is False
        result = p.start()
        assert result["ok"] is False
        assert "ROLEPLAY_VOICE_AUDIO8_COMMAND" in result["detail"]
        assert result["running"] is False
        assert result["pid"] is None

    def test_non_loopback_refuses(self, tmp_path):
        """跨机部署时托管会被拒：请求体里带本机路径，且推理服务通常无鉴权。"""
        p = self._proc(
            tmp_path,
            voice_audio8_command="python -c pass",
            voice_audio8_base_url="http://192.168.1.20:9880",
        )
        result = p.start()
        assert result["ok"] is False
        assert "回环" in result["detail"]
        assert result["running"] is False

    def test_missing_base_url_refuses(self, tmp_path):
        p = self._proc(
            tmp_path, voice_audio8_command="python -c pass", voice_audio8_base_url=""
        )
        result = p.start()
        assert result["ok"] is False
        assert "BASE_URL" in result["detail"]

    def test_loopback_guard_accepts_localhost_forms(self, tmp_path):
        for base in (
            "http://127.0.0.1:9880",
            "http://localhost:9880",
            "http://[::1]:9880",
        ):
            p = self._proc(tmp_path, voice_audio8_base_url=base)
            ok, detail = p._loopback_guard()
            assert ok is True, f"{base} 应被接受：{detail}"

    def test_loopback_guard_rejects_lookalike_host(self, tmp_path):
        """`127.0.0.1.evil.com` 以 127.0.0.1 开头但是外部域名——必须按整串比。"""
        for base in (
            "http://127.0.0.1.evil.com:9880",
            "http://localhost.attacker.net:9880",
            # 0.0.0.0 表示监听所有网卡，正是本守卫要防的情形
            "http://0.0.0.0:9880",
        ):
            p = self._proc(tmp_path, voice_audio8_base_url=base)
            ok, _ = p._loopback_guard()
            assert ok is False, f"{base} 不是回环，必须拒绝"

    def test_status_reports_unmanaged_by_default(self, tmp_path):
        p = self._proc(tmp_path)
        st = p.status()
        assert st["managed"] is False
        assert st["running"] is False
        assert st["log_path"] == ""  # 没配命令就不给一个永远不存在的日志路径

    @pytest.mark.asyncio
    async def test_stop_without_process_is_noop(self, tmp_path):
        p = self._proc(tmp_path)
        result = await p.stop()
        assert result["ok"] is True
        assert "未托管" in result["detail"]

    def test_autostart_default_off(self, tmp_path):
        """默认必须关：它占几个 GB 显存、加载几十秒，不该在不用语音时被拉起。"""
        assert Settings().voice_audio8_autostart is False


# ─────────────────── 语言收窄（ROLEPLAY_VOICE_LANGUAGES_ALLOWED） ───────────────────
class TestLanguageNarrowing:
    """只启用一种语音语言时，全链路都必须一致地只给这一种。

    为什么值得单独成组：收窄一旦只做了一半，就会变成"面板能选中文但保存报错"
    或"聊天用英文念、QQ 还播中文原声"这类半生效状态——
    比直接不支持更难理解，也更难排查。
    """

    def test_default_allows_only_english(self):
        from roleplay.core.voice.profiles import allowed_languages

        assert allowed_languages(Settings()) == ("en",)

    def test_allowed_languages_parses_order_and_ignores_unknown(self):
        from roleplay.core.voice.profiles import allowed_languages

        s = Settings(voice_languages_allowed="zh,en")
        assert allowed_languages(s) == ("zh", "en")  # 顺序即优先级
        s2 = Settings(voice_languages_allowed=" fr , en , xx ")
        assert allowed_languages(s2) == ("en",)  # 未知语言丢弃

    def test_allowed_languages_never_empty(self):
        """写错了也不能一个语言都不剩——否则整个语音系统哑掉。"""
        from roleplay.core.voice.profiles import allowed_languages

        assert allowed_languages(Settings(voice_languages_allowed="")) == ("en",)
        assert allowed_languages(Settings(voice_languages_allowed=",,,")) == ("en",)

    def test_narrow_language_falls_back_to_first_allowed(self):
        from roleplay.core.voice.profiles import narrow_language

        s = Settings()  # 只有 en
        assert narrow_language("zh", s) == "en"
        assert narrow_language("en", s) == "en"
        assert narrow_language("", s) == "en"
        assert narrow_language("zh", Settings(voice_languages_allowed="zh,en")) == "zh"

    def test_resolve_params_narrows_request_language(self, tmp_path):
        """面板/接口传 zh 而只启用 en 时，实际生效的语言必须是 en。

        如果这里放行 zh，Edge 分支会挑中文音色去念英文文本，
        听起来像"角色突然换了个人"，而且从参数上看不出问题。
        """
        svc = VoiceService(settings_for(tmp_path))  # 默认只允许 en
        params = svc.resolve_params(language="zh")
        assert params.language == "en"
        assert "未启用" in params.sources.get("language", "")

    def test_resolve_params_accepts_language_when_allowed(self, tmp_path):
        svc = VoiceService(settings_for(tmp_path, voice_languages_allowed="zh,en"))
        assert svc.resolve_params(language="zh").language == "zh"

    def test_capabilities_exposes_languages(self, tmp_path):
        """面板靠这个字段渲染语言下拉；缺了它前端只能写死 en/zh。"""
        svc = VoiceService(settings_for(tmp_path, voice_languages_allowed="en"))
        caps = svc.capabilities()
        assert caps["languages"] == ["en"]
        assert caps["language"] == "en"

    def test_runtime_put_rejects_disabled_language(self, tmp_path):
        """直接 PUT 未启用的语言要明确拒绝，而不是存下来再被静默改掉。"""
        svc = VoiceService(settings_for(tmp_path))
        with pytest.raises(ValueError) as err:
            svc.update_runtime({"language": "zh"})
        assert "不支持的语言" in str(err.value)

    def test_profile_language_narrowed_not_rejected(self, tmp_path):
        """旧档案/旧前端仍带 zh 时：归到允许语言，不要让改名/改参数整单失败。"""
        store = VoiceProfileStore(root=tmp_path / "voice", settings=settings_for(tmp_path))
        prof = store.save_profile({"name": "旧档案", "engine": "audio8", "language": "zh"})
        assert prof["language"] == "en"

    def test_reference_language_narrowed(self, tmp_path):
        """参考音频语言跟着允许集合走，避免和档案语言对不上。"""
        store = VoiceProfileStore(root=tmp_path / "voice", settings=settings_for(tmp_path))
        meta = store.save_reference(
            name="素材",
            data=make_wav(5.0),
            original_filename="a.wav",
            duration_sec=5.0,
            consent_confirmed=True,
            language="zh",
        )
        assert meta["language"] == "en"

    def test_clip_list_ignores_synth_language_whitelist(self, tmp_path):
        """合成语言只留英文时，原声库仍要列出中英两种配音。

        回归测试：早先把 `allowed_languages`（合成白名单）也用来过滤原声库，
        结果桌面宠物与 QQ 的中/EN 切换被一起关掉，用户点了没反应。
        合成只出英文 ≠ 不许听中文原声。
        """
        svc = VoiceService(settings_for(tmp_path))  # 合成只允许 en
        libs = svc.list_clip_characters()
        if not libs:
            pytest.skip("仓库里没有原声库")
        first = libs[0]
        detail = svc.clip_detail(first["character"])
        # 原声库按磁盘实际情况列全，不受合成语言收窄影响
        assert {c["lang"] for c in detail["clips"]} == set(first["langs"])
        assert detail["total"] == first["clip_count"]
        assert "zh" in first["langs"] and "en" in first["langs"]
        # 合成白名单仍是英文；原声语言另走一个字段
        assert svc.capabilities()["languages"] == ["en"]
        assert "zh" in svc.clip_languages()

    def test_clip_detail_rejects_language_absent_from_library(self, tmp_path):
        """真没有的语言要明确拒绝，不能返回空列表让人以为库坏了。"""
        svc = VoiceService(settings_for(tmp_path))
        libs = svc.list_clip_characters()
        if not libs:
            pytest.skip("仓库里没有原声库")
        with pytest.raises(ValueError) as err:
            svc.clip_detail(libs[0]["character"], lang="fr")
        assert "没有" in str(err.value)

    def test_qq_voice_lang_follows_clip_library_not_synth_whitelist(self):
        """QQ 配音语言跟**原声库**走，不能被合成白名单关掉中文。

        回归：两者共用一个开关时，`qq_voice_lang="zh"` 被静默改成 en，
        用户设好的中配原声突然变英文。
        """
        import types

        from roleplay.core.voice.clip_store import ClipStore
        from roleplay.core.voice.voice_reply import VoiceReplyService

        store = ClipStore(Path("frontend/assets/voice/wu_ming_zhe/manifest.json"))
        svc = VoiceReplyService(
            types.SimpleNamespace(qq_voice_lang="zh", voice_languages_allowed="en"),
            store=store,
        )
        assert svc.get_lang("s1") == "zh"   # 原声库有中文 → 中文照旧可用
        svc.set_lang("s1", "en")
        assert svc.get_lang("s1") == "en"
        svc.set_lang("s1", "zh")
        assert svc.get_lang("s1") == "zh"

    async def test_qq_lang_command_allows_language_present_in_library(self):
        """!lang zh 在原声库确实有中配时必须成功，不能报"未启用"。"""
        from tests.test_qq_onebot import _make_channel

        ch = _make_channel(voice_languages_allowed="en")
        out = await ch._handle_command("!lang zh", "qq:private:1", "1")
        assert out and "已切换" in out
        assert ch._voice.get_lang("qq:private:1") == "zh"

