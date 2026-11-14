"""声音中心 API：能力查询 / 声音档案 / 角色绑定 / 合成 / 试听 / 克隆参考音频 /
游戏原声库 / Audio8 引擎诊断。

与 `api/voice.py` 的分工：
- `voice.py`   既有 STT 与 `/voice/tts`（**保持不变**：删掉/改签名会打断前端与第三方）
- 本模块        声音中心新增能力，全部走 `VoiceService`（唯一决策点）

红线（改这里的接口时不要破坏）：
1. 合成失败**必须**返回 JSON 错误 + 明确 detail，而不是空音频或 200；
   前端据此降级为"只显示文字"，绝不能因为语音失败丢掉回复。
2. 不提供"把中文翻译成英文再合成"的入口——语言只影响音色选择。
3. 克隆参考音频必须带 `consent_confirmed=true`，服务端强校验（不只是 UI 提示）。
"""
from __future__ import annotations

import logging
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Body, Depends, File, Form, HTTPException, UploadFile
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, Field

from ..core.knowledge.character_store import CharacterStore
from ..core.voice.audio_probe import probe_audio
from ..core.voice.engine import VoiceEngineError, error_reason_for, http_status_for
from ..core.voice.profiles import narrow_language, normalize_params
from ..core.voice.service import VoiceService
from .deps import get_character_store_dep, get_voice_service_dep
from .ratelimit import rate_limit

logger = logging.getLogger(__name__)

# 注：本 router 与 voice.py 共用 /voice 前缀（FastAPI 允许多个 router 同前缀）。
# 限流只挂在重资源端点上，能力查询/状态查询不挂——面板会高频轮询它们，
# 挂上限流会让面板在正常使用中就开始 429。
router = APIRouter(prefix="/voice", tags=["voice-center"])

_MAX_REF_READ = 25 * 1024 * 1024


def _error_headers(exc: VoiceEngineError) -> dict[str, str]:
    """429 必须带 Retry-After：客户端据此退避，而不是立刻再点一次。

    与 api/ratelimit.py 的做法一致（那里也是 429 + Retry-After）。给的值是
    一个保守的"再来一次大概要等多久"：单卡串行 + 默认排队深度 8 时，
    最坏等待 ≈ 8 × 单次推理（~5s）。这里给 5s 是因为客户端会在退避后重试，
    给太大（40s）等于劝退用户——真正的"还剩多少"由 `/voice/capabilities.queue`
    的 depth / avg_queue_wait_ms 提供，精确但不适合塞进响应头。
    """
    if http_status_for(exc) == 429:
        return {"Retry-After": "5"}
    return {}


# ─────────────────────────── 请求模型 ───────────────────────────


class ProfilePayload(BaseModel):
    """声音档案（一套可复用的音色配置）。"""

    id: str = ""
    name: str = Field(min_length=1, max_length=80)
    engine: Literal["audio8", "edge"] = "audio8"
    language: Literal["en", "zh"] = "en"
    voice_id: str = ""
    reference_id: str = ""
    reference_text: str = ""
    params: dict[str, Any] = Field(default_factory=dict)
    description: str = ""


class BindingPayload(BaseModel):
    profile_id: str = ""
    overrides: dict[str, Any] = Field(default_factory=dict)
    clip_lang: str = ""
    use_clip_first: bool | None = None


class RuntimePayload(BaseModel):
    """运行时覆盖（不传的字段保持不变；传空串 = 清除该项，回落到 .env）。"""

    engine: str | None = None
    plan: str | None = None
    language: str | None = None
    fallback_edge: bool | None = None


class SynthesizePayload(BaseModel):
    text: str = Field(min_length=1, max_length=5000)
    character_id: str = ""
    engine: str = ""
    language: str = ""
    # 本次请求级覆盖，优先级最高（面板"就听这个参数"）
    overrides: dict[str, Any] = Field(default_factory=dict)
    use_cache: bool = True


class PreviewPayload(BaseModel):
    text: str = Field(default="", max_length=400)
    character_id: str = ""
    profile_id: str = ""
    engine: str = ""
    language: str = ""
    overrides: dict[str, Any] = Field(default_factory=dict)


# 试听默认文本：英文为主（Audio8 主线是英文），中文方案可传自己的文本。
_PREVIEW_TEXT_EN = (
    "The rain has stopped. Look — the whole city is holding its breath for you."
)
_PREVIEW_TEXT_ZH = "雨停了。你看，整座城市都在为你屏住呼吸。"


# ─────────────────────────── 能力 / 运行时 ───────────────────────────


@router.get("/capabilities")
def capabilities(
    svc: VoiceService = Depends(get_voice_service_dep),
) -> dict:
    """面板首屏数据：引擎能力、当前方案、可选方案、各种限额。"""
    return svc.capabilities()


@router.get("/runtime")
def get_runtime(svc: VoiceService = Depends(get_voice_service_dep)) -> dict:
    return svc.runtime_settings()


@router.put("/runtime")
def put_runtime(
    payload: RuntimePayload,
    svc: VoiceService = Depends(get_voice_service_dep),
) -> dict:
    """切换方案/引擎/主用语言/Edge 回退。

    只写 data/voice/runtime.json，**不改 .env、不重启**：这些是调音参数，
    用户会来回切着听；每次切换都要求重启服务（连带重建 RAG 索引）不可接受。
    """
    try:
        return svc.update_runtime(payload.model_dump(exclude_unset=True))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


# ─────────────────────────── 声音档案 ───────────────────────────


@router.get("/profiles")
def list_profiles(svc: VoiceService = Depends(get_voice_service_dep)) -> dict:
    return {"profiles": svc.profiles.list_profiles()}


@router.post("/profiles")
def create_profile(
    payload: ProfilePayload,
    svc: VoiceService = Depends(get_voice_service_dep),
) -> dict:
    try:
        return svc.profiles.save_profile(payload.model_dump())
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/profiles/{profile_id}")
def get_profile(
    profile_id: str,
    svc: VoiceService = Depends(get_voice_service_dep),
) -> dict:
    profile = svc.profiles.get_profile(profile_id)
    if profile is None:
        raise HTTPException(status_code=404, detail="声音档案不存在")
    return profile


@router.put("/profiles/{profile_id}")
def update_profile(
    profile_id: str,
    payload: ProfilePayload,
    svc: VoiceService = Depends(get_voice_service_dep),
) -> dict:
    data = payload.model_dump()
    data["id"] = profile_id
    try:
        return svc.profiles.save_profile(data)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.delete("/profiles/{profile_id}")
def delete_profile(
    profile_id: str,
    svc: VoiceService = Depends(get_voice_service_dep),
) -> dict:
    ok = svc.profiles.delete_profile(profile_id)
    if not ok:
        raise HTTPException(status_code=404, detail="声音档案不存在")
    return {"deleted": True, "profile_id": profile_id}


# ─────────────────────────── 角色绑定 ───────────────────────────


def _card_binding_hint(svc: VoiceService, store: CharacterStore, cid: str) -> dict | None:
    """角色卡上的 voice_profile_id 作为**兜底线索**。

    两处存储（voice/bindings/*.json 与角色卡）必须有一处权威，否则会出现
    "面板显示已绑定、合成却没声音"的幻影状态。这里定的规则是：
    - 合成与面板读取一律以 bindings/*.json 为准；
    - 角色卡里的 voice_profile_id 只是便于导出/迁移的镜像。
    若 bindings 缺失而角色卡有值（例如手工改卡、或从别处拷来 data/characters），
    就在这里就地"自愈"出一条绑定，而不是让用户看到"明明绑了却不生效"。
    """
    try:
        card = store.get(cid)
    except Exception:  # noqa: BLE001 - 角色库异常不应影响声音面板
        return None
    pid = str(getattr(card, "voice_profile_id", "") or "").strip() if card else ""
    if not pid or svc.profiles.get_profile(pid) is None:
        return None
    overrides: dict[str, Any] = {}
    if card is not None:
        # 旧字段（tts_speed/tts_pitch/tts_volume）继续生效，映射为新规范参数
        if abs(float(getattr(card, "tts_speed", 1.0)) - 1.0) > 1e-6:
            overrides["speed"] = float(card.tts_speed)
        if abs(float(getattr(card, "tts_pitch", 1.0)) - 1.0) > 1e-6:
            # 旧字段是 0.5~2.0 倍率，pitch_hz 是 -50~50 半音近似：
            # 倍率>1 视为升调。仅做保守近似，不声称精确等价。
            overrides["pitch_hz"] = round((float(card.tts_pitch) - 1.0) * 50.0, 1)
        if abs(float(getattr(card, "tts_volume", 1.0)) - 1.0) > 1e-6:
            overrides["volume"] = float(card.tts_volume)
    try:
        return svc.profiles.save_binding(
            cid,
            profile_id=pid,
            overrides=normalize_params(overrides),
            clip_lang=str(getattr(card, "voice_clip_lang", "") or ""),
            use_clip_first=getattr(card, "voice_prefer_clip", None),
        )
    except ValueError:
        return None


@router.get("/characters/{character_id}/binding")
def get_binding(
    character_id: str,
    svc: VoiceService = Depends(get_voice_service_dep),
    store: CharacterStore = Depends(get_character_store_dep),
) -> dict:
    binding = svc.profiles.get_binding(character_id)
    if binding is None:
        binding = _card_binding_hint(svc, store, character_id)
    profile = None
    if binding and binding.get("profile_id"):
        profile = svc.profiles.get_profile(str(binding["profile_id"]))
        if profile is None and binding:
            # 档案被删但绑定还在：明确告知，而不是假装绑定有效
            return {
                "binding": binding,
                "profile": None,
                "warning": "绑定的声音档案已不存在，请在面板重新选择",
            }
    return {"binding": binding, "profile": profile}


@router.put("/characters/{character_id}/binding")
def put_binding(
    character_id: str,
    payload: BindingPayload,
    svc: VoiceService = Depends(get_voice_service_dep),
    store: CharacterStore = Depends(get_character_store_dep),
) -> dict:
    try:
        binding = svc.profiles.save_binding(
            character_id,
            profile_id=payload.profile_id,
            overrides=payload.overrides,
            clip_lang=payload.clip_lang,
            use_clip_first=payload.use_clip_first,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    # 镜像到角色卡（失败不影响绑定本身：绑定才是权威）
    try:
        store.update(
            character_id,
            {
                "voice_profile_id": payload.profile_id,
                "voice_prefer_clip": payload.use_clip_first,
                "voice_clip_lang": payload.clip_lang,
            },
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning("声音中心：镜像绑定到角色卡失败（%s）：%s", character_id, exc)
    return binding


@router.delete("/characters/{character_id}/binding")
def delete_binding(
    character_id: str,
    svc: VoiceService = Depends(get_voice_service_dep),
    store: CharacterStore = Depends(get_character_store_dep),
) -> dict:
    ok = svc.profiles.clear_binding(character_id)
    try:
        store.update(character_id, {"voice_profile_id": ""})
    except Exception as exc:  # noqa: BLE001
        logger.warning("声音中心：清除角色卡绑定镜像失败（%s）：%s", character_id, exc)
    return {"deleted": ok, "character_id": character_id}


# ─────────────────────────── 合成 / 试听 / 停止 ───────────────────────────


@router.post("/synthesize", dependencies=[Depends(rate_limit)])
async def synthesize(
    payload: SynthesizePayload,
    svc: VoiceService = Depends(get_voice_service_dep),
) -> Response:
    """按当前方案合成一段文字，直接返回音频字节。

    与 `/voice/tts` 的区别：这个接口接受角色 id / 参数覆盖 / 引擎指定，
    走完整的优先级合并与缓存；`/voice/tts` 保留旧签名供既有前端使用。
    """
    try:
        result = await svc.synthesize(
            payload.text,
            character_id=payload.character_id,
            overrides=payload.overrides,
            engine=payload.engine,
            language=payload.language,
            use_cache=payload.use_cache,
        )
    except VoiceEngineError as exc:
        logger.warning("声音中心合成失败：%s", exc)
        return JSONResponse(
            # 状态码由异常自己声明（http_status_hint）：队列满 → 429 退避，
            # 而不是笼统的 503"后端坏了"。见 core/voice/engine.http_status_for。
            status_code=http_status_for(exc),
            content={
                "detail": str(exc),
                "retryable": bool(exc.retryable),
                # 让前端能区分"拥塞退避"与"故障重试"，不必靠 status 猜
                "reason": error_reason_for(exc),
            },
            headers=_error_headers(exc),
        )
    except Exception as exc:  # noqa: BLE001
        logger.error("声音中心合成未预期异常：%s", exc)
        return JSONResponse(status_code=500, content={"detail": "语音合成失败，请查看服务日志"})

    headers = {
        # 溯源信息放响应头：前端面板要显示"这句是谁合成的、有没有回退"
        "X-Voice-Engine": result.engine,
        "X-Voice-Fallback": "1" if result.fallback else "0",
        "X-Voice-Voice": result.voice_id or "",
        "X-Voice-Elapsed-Ms": str(result.elapsed_ms),
    }
    if result.fallback_reason:
        # 头里不能放任意 unicode（中文需编码），用 latin-1 安全转义
        headers["X-Voice-Fallback-Reason"] = result.fallback_reason.encode(
            "utf-8"
        ).hex()
    return Response(content=result.audio, media_type=result.media_type, headers=headers)


@router.post("/preview", dependencies=[Depends(rate_limit)])
async def preview(
    payload: PreviewPayload,
    svc: VoiceService = Depends(get_voice_service_dep),
) -> Response:
    """面板试听：允许指定尚未绑定的档案/引擎/参数，不写任何持久状态。"""
    overrides = dict(payload.overrides or {})
    # 试听时把 profile_id 注入为临时参考：不落盘、不改绑定
    if payload.profile_id:
        profile = svc.profiles.get_profile(payload.profile_id)
        if profile is None:
            raise HTTPException(status_code=404, detail="声音档案不存在")
        if not payload.engine:
            payload.engine = str(profile.get("engine") or "")
        if not payload.language:
            payload.language = str(profile.get("language") or "")
        if profile.get("voice_id"):
            overrides.setdefault("voice_id", profile["voice_id"])
        if profile.get("reference_id"):
            overrides.setdefault("reference_id", profile["reference_id"])
        if profile.get("reference_text"):
            overrides.setdefault("reference_text", profile["reference_text"])
        for key, value in (profile.get("params") or {}).items():
            overrides.setdefault(key, value)

    text = (payload.text or "").strip()
    if not text:
        # 试听一律念一段固定话术。语言取"收窄后的实际语言"而不是请求值：
        # 只启用 en 时若按请求的 zh 挑中文句子，服务端会把语言改回 en，
        # 结果就是"用英文音色念中文"——比不试听更容易让人误判音色。
        preview_lang = narrow_language(payload.language, getattr(svc, "settings", None))
        text = _PREVIEW_TEXT_ZH if preview_lang == "zh" else _PREVIEW_TEXT_EN
    try:
        result = await svc.synthesize(
            text,
            character_id=payload.character_id,
            overrides=overrides,
            engine=payload.engine,
            language=payload.language,
        )
    except VoiceEngineError as exc:
        return JSONResponse(
            status_code=http_status_for(exc),
            content={
                "detail": str(exc),
                "retryable": bool(exc.retryable),
                "reason": error_reason_for(exc),
            },
            headers=_error_headers(exc),
        )
    except Exception as exc:  # noqa: BLE001
        logger.error("声音中心试听失败：%s", exc)
        return JSONResponse(status_code=500, content={"detail": "试听失败，请查看服务日志"})
    return Response(
        content=result.audio,
        media_type=result.media_type,
        headers={
            "X-Voice-Engine": result.engine,
            "X-Voice-Fallback": "1" if result.fallback else "0",
            # 试听同样要报音色：面板靠它显示"这条是克隆还是默认音色"，
            # 少了这个头就只能显示"引擎=音频8"，分不出用的是谁的声音。
            "X-Voice-Voice": result.voice_id or "",
            "X-Voice-Elapsed-Ms": str(result.elapsed_ms),
        },
    )


@router.post("/stop")
def stop(svc: VoiceService = Depends(get_voice_service_dep)) -> dict:
    """叫停排队中的合成。

    单卡串行排队可达数十秒；用户连点几次试听，队列里会堆十几条没人会听的
    合成任务，白占显存。这里只置令牌——正在推理的那条无法中断（HTTP 请求
    已发出），但**尚未开始**的会在进入引擎前自行放弃。
    """
    epoch = svc.request_stop()
    return {"ok": True, "epoch": epoch, "note": "已叫停排队中的合成；正在推理的一条会跑完"}


# ─────────────────────────── 克隆参考音频 ───────────────────────────


@router.get("/references")
def list_references(svc: VoiceService = Depends(get_voice_service_dep)) -> dict:
    return {"references": svc.profiles.list_references()}


@router.post("/references", dependencies=[Depends(rate_limit)])
async def upload_reference(
    audio: Annotated[UploadFile, File(description="参考音频（wav/mp3/m4a/flac/ogg）")],
    name: Annotated[str, Form()] = "",
    language: Annotated[str, Form()] = "en",
    consent_confirmed: Annotated[bool, Form()] = False,
    consent_note: Annotated[str, Form()] = "",
    svc: VoiceService = Depends(get_voice_service_dep),
) -> dict:
    """上传一段参考音频用于零样本克隆。

    授权确认是服务端硬门槛（`consent_confirmed` 必须为 true）：克隆他人声音
    需要本人同意，这条约束不能只活在前端勾选框里。
    """
    chunks: list[bytes] = []
    total = 0
    while True:
        chunk = await audio.read(1024 * 1024)
        if not chunk:
            break
        total += len(chunk)
        if total > _MAX_REF_READ:
            return JSONResponse(
                status_code=413,
                content={"detail": f"参考音频过大（上限 {_MAX_REF_READ // (1024 * 1024)}MB）"},
            )
        chunks.append(chunk)
    data = b"".join(chunks)
    if len(data) < 1024:
        return JSONResponse(status_code=400, content={"detail": "音频为空或过小，无法识别"})

    # 先落临时文件探测时长（WAV 直读头，其余走 ffprobe；探测不到按"未知"放行）
    import tempfile
    from pathlib import Path as _Path

    suffix = _Path(audio.filename or "").suffix.lower() or ".wav"
    probe: dict = {"duration_sec": 0.0}
    tmp_path = ""
    try:
        with tempfile.NamedTemporaryFile(suffix=suffix, delete=False) as tmp:
            tmp.write(data)
            tmp_path = tmp.name
        probe = probe_audio(tmp_path)
    except OSError as exc:
        logger.warning("声音中心：参考音频探测失败：%s", exc)
    finally:
        if tmp_path:
            try:
                _Path(tmp_path).unlink()
            except OSError:
                pass

    try:
        meta = svc.profiles.save_reference(
            name=name or (audio.filename or ""),
            data=data,
            original_filename=audio.filename or f"upload{suffix}",
            duration_sec=float(probe.get("duration_sec") or 0.0),
            consent_confirmed=bool(consent_confirmed),
            consent_note=consent_note,
            language=language,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    meta["probe"] = probe
    if not probe.get("duration_sec"):
        # 时长未知不是错误，但要如实告诉用户"没法自动校验长度"，别让他以为已校验
        meta["probe_note"] = "未能自动读取时长（缺 ffprobe 或格式不支持），长度限制未校验"
    return meta


@router.get("/references/{reference_id}/audio")
def reference_audio(
    reference_id: str,
    svc: VoiceService = Depends(get_voice_service_dep),
) -> Response:
    """回放已保存的参考音频（面板"听听我传的素材是什么样"）。

    必须自己提供这个端点而不是让前端猜 data/voice 下的路径：`data/` 不在
    静态挂载范围内（也不该在——里面还有模型缓存与声纹），文件路径必须经
    服务端校验后才能读出来。
    """
    meta = svc.profiles.get_reference_meta(reference_id)
    if meta is None:
        raise HTTPException(status_code=404, detail="参考音频不存在")
    path = svc.profiles.reference_audio_path(reference_id)
    if path is None:
        raise HTTPException(status_code=404, detail="参考音频文件缺失")
    try:
        data = path.read_bytes()
    except OSError as exc:
        logger.warning("声音中心：读取参考音频失败（%s）：%s", path, exc)
        raise HTTPException(status_code=500, detail="读取参考音频失败") from exc
    return Response(content=data, media_type=_media_type_for_path(path.name))


def _media_type_for_path(filename: str) -> str:
    """按后缀给出参考音频的 media type（浏览器 <audio> 靠它决定能否解码）。"""
    suffix = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
    return {
        "wav": "audio/wav",
        "mp3": "audio/mpeg",
        "m4a": "audio/mp4",
        "flac": "audio/flac",
        "ogg": "audio/ogg",
        "opus": "audio/ogg",
        "webm": "audio/webm",
    }.get(suffix, "application/octet-stream")


@router.delete("/references/{reference_id}")
def delete_reference(
    reference_id: str,
    svc: VoiceService = Depends(get_voice_service_dep),
) -> dict:
    ok = svc.profiles.delete_reference(reference_id)
    if not ok:
        raise HTTPException(status_code=404, detail="参考音频不存在")
    return {"deleted": True, "reference_id": reference_id}


# ─────────────────────────── 游戏原声库 ───────────────────────────


@router.get("/clips")
def list_clip_libraries(svc: VoiceService = Depends(get_voice_service_dep)) -> dict:
    """列出可用的游戏原声库（每个角色一个目录）。"""
    try:
        items = svc.list_clip_characters()
    except Exception as exc:  # noqa: BLE001
        logger.warning("原声库列举失败：%s", exc)
        return {"libraries": [], "detail": f"列举失败：{exc}"}
    return {"libraries": items}


@router.get("/clips/{character}")
def get_clip_library(
    character: str,
    lang: str = "",
    slot: str = "",
    svc: VoiceService = Depends(get_voice_service_dep),
) -> dict:
    """某个角色原声库的明细（可按语言/情绪槽位过滤），含可直接播放的 URL。"""
    # 语言不合法是"参数错"（400），不是"找不到"（404）：两者混成一个码，
    # 前端就没法区分"该角色没素材"和"这个语言没有配音"。
    # 注意校验依据是**原声库里实际有配音的语言**，不是合成语言白名单
    # （合成只出英文不代表不能听中文原声）。
    want_lang = (lang or "").strip().lower()
    if want_lang:
        available = svc.clip_languages()
        if want_lang not in available:
            raise HTTPException(
                status_code=400,
                detail=f"原声库没有 {want_lang} 配音（现有："
                f"{', '.join(available) or '无'}）",
            )
    try:
        return svc.clip_detail(character, lang=lang, slot=slot)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


# ─────────────────────────── Audio8 引擎诊断 ───────────────────────────


@router.get("/engines/audio8/status")
async def audio8_status(svc: VoiceService = Depends(get_voice_service_dep)) -> dict:
    """诊断页：服务是否在线、队列/并发、缓存、进程托管状态。"""
    return await svc.audio8_status()


@router.post("/engines/audio8/start")
def audio8_start(svc: VoiceService = Depends(get_voice_service_dep)) -> dict:
    """启动由本程序托管的 Audio8 推理进程（需配置 ROLEPLAY_VOICE_AUDIO8_COMMAND）。"""
    result = svc.audio8_process.start()
    if not result.get("ok"):
        return JSONResponse(status_code=400, content=result)
    return result


@router.post("/engines/audio8/stop")
async def audio8_stop(svc: VoiceService = Depends(get_voice_service_dep)) -> dict:
    return await svc.audio8_process.stop()


@router.post("/engines/audio8/test", dependencies=[Depends(rate_limit)])
async def audio8_test(
    svc: VoiceService = Depends(get_voice_service_dep),
) -> dict:
    """端到端自检：真正合成一句极短英文，验证服务在线 + 模型可用 + 返回音频。

    只做 health 探测是不够的——服务进程活着但模型加载失败、或 codec 缺失时，
    /health 依然 200，合成才 500。所以这里跑一次真实合成。
    """
    probe = await svc.registry.audio8.probe()
    if not probe.get("online"):
        return {
            "ok": False,
            "stage": "probe",
            "probe": probe,
            "detail": probe.get("detail") or "推理服务不在线",
        }
    try:
        result = await svc.synthesize(
            "Voice check.", engine="audio8", language="en", use_cache=False
        )
    except VoiceEngineError as exc:
        return {"ok": False, "stage": "synthesize", "probe": probe, "detail": str(exc)}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "stage": "synthesize", "probe": probe, "detail": str(exc)}
    return {
        "ok": True,
        "stage": "ok",
        "probe": probe,
        "engine": result.engine,
        "media_type": result.media_type,
        "bytes": len(result.audio),
        "elapsed_ms": result.elapsed_ms,
        "detail": f"合成成功（{len(result.audio)} 字节，{result.elapsed_ms}ms）",
    }


# ─────────────────────────── 缓存维护 ───────────────────────────


@router.get("/cache")
def cache_stats(svc: VoiceService = Depends(get_voice_service_dep)) -> dict:
    return svc.cache_stats()


@router.delete("/cache")
def clear_cache(svc: VoiceService = Depends(get_voice_service_dep)) -> dict:
    removed = svc.clear_cache()
    return {"deleted": removed}


@router.post("/params/normalize")
def normalize_params_endpoint(
    payload: Annotated[dict[str, Any], Body(description="待校验的参数表")],
) -> dict:
    """把面板传来的参数按白名单 + 值域规范化（面板可用它做提交前自检）。"""
    return {"params": normalize_params(payload)}
