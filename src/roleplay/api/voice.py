"""语音 API 路由。

提供两个端点：
- POST /voice/stt   上传音频 → 返回识别文本
- POST /voice/tts    提交文本 → 返回音频流

前置依赖：
- STT: ROLEPLAY_STT_BACKEND_ENABLED=true + faster-whisper 安装
- TTS: ROLEPLAY_TTS_BACKEND_ENABLED=true + edge-tts 安装（或已配置 Audio8 推理服务）

声音中心新增能力（档案/绑定/克隆/原声库/诊断）在 `api/voice_center.py`；
本模块保持既有端点签名与行为，只把内部实现接到 `VoiceService` 上。
"""
import logging
from typing import Annotated

from fastapi import APIRouter, Depends, File, Form, UploadFile
from fastapi.responses import JSONResponse, Response

from ..config import Settings, get_settings
from ..core.voice import transcribe_audio
from ..core.voice.engine import VoiceEngineError, error_reason_for, http_status_for
from ..core.voice.service import VoiceService
from .deps import get_voice_service_dep
from .ratelimit import rate_limit

logger = logging.getLogger(__name__)

# TTS/STT 为重资源接口（调用外部服务/本地模型推理），挂限流防被无限刷
router = APIRouter(prefix="/voice", tags=["voice"], dependencies=[Depends(rate_limit)])


@router.post("/stt")
async def stt_endpoint(
    audio: Annotated[UploadFile, File(description="音频文件（wav/mp3/ogg）")],
    settings: Settings = Depends(get_settings),
) -> dict:
    """语音转文字。

    Args:
        audio: 上传的音频文件
        settings: 注入的配置

    Returns:
        {"text": "识别出的文本"}

    Raises:
        400: STT 后端未启用
        500: 识别失败
    """
    # 前置检查与 TTS 端对齐：未启用 STT 后端时返回 400，而非靠底层 RuntimeError 走 500
    if not settings.stt_backend_enabled:
        return JSONResponse(status_code=400, content={"detail": "STT 后端未启用（请设置 ROLEPLAY_STT_BACKEND_ENABLED=true）"})
    try:
        # 分块读取并限制大小（防内存 DoS：整文件读入内存会被数 GB 上传撑爆）
        # 上限 25MB（约 15 分钟 CD 音质 / 数小时压缩语音，远超对话场景需求）
        MAX_AUDIO_BYTES = 25 * 1024 * 1024
        chunks: list[bytes] = []
        total = 0
        # 用 read() 分块读取（兼容各版本 Starlette UploadFile；stream() 在部分版本不存在）
        while True:
            chunk = await audio.read(1024 * 1024)  # 1MB/块
            if not chunk:
                break
            total += len(chunk)
            if total > MAX_AUDIO_BYTES:
                logger.warning("STT 拒绝超大音频上传 (>25MB, 实际 %d bytes)", total)
                return JSONResponse(status_code=413, content={"detail": "音频文件过大（上限 25MB）"})
            chunks.append(chunk)
        audio_bytes = b"".join(chunks)
        if not audio_bytes or len(audio_bytes) < 32:
            # 空/极小文件：避免白白跑一次模型推理
            logger.warning("STT 拒绝空音频上传 (%d bytes)", len(audio_bytes))
            return JSONResponse(status_code=400, content={"detail": "音频为空或无法识别"})
        from io import BytesIO

        audio_stream = BytesIO(audio_bytes)
        text = await transcribe_audio(audio_stream, settings)
        return {"text": text}
    except RuntimeError as e:
        logger.error("STT 失败: %s", e)
        return JSONResponse(status_code=500, content={"detail": "语音识别失败，请查看服务日志"})
    except Exception as e:
        logger.error("STT 未预期异常: %s", e)
        return JSONResponse(status_code=500, content={"detail": "语音识别失败，请查看服务日志"})


@router.post("/tts")
async def tts_endpoint(
    text: Annotated[str, Form(description="要合成的文本", max_length=5000)],
    voice_id: Annotated[str | None, Form(description="角色专属声音ID")] = None,
    speed: Annotated[float | None, Form(description="语速 0.5-2.0")] = None,
    pitch: Annotated[float | None, Form(description="音调 -50~50")] = None,
    volume: Annotated[float | None, Form(description="音量 0-100")] = None,
    character_id: Annotated[str | None, Form(description="角色 id（可选，用于读取其声音绑定）")] = None,
    settings: Settings = Depends(get_settings),
    svc: VoiceService = Depends(get_voice_service_dep),
) -> Response:
    """文字转语音（兼容接口）。

    Args:
        text: 要合成的文本（上限 5000 字符，防超大文本切出数千段逐段调 edge-tts）
        voice_id: 角色 voice_id（可选，默认用配置）
        speed: 语速（可选）
        pitch: 音调（可选）
        volume: 音量（可选）
        character_id: 角色 id（可选；给了就能用上该角色的声音档案/克隆）
        settings: 注入的配置

    Returns:
        音频流（默认 MP3；Audio8 可能返回 WAV）

    Raises:
        400: TTS 后端未启用 / 参数非法
        503: 合成失败（可重试类）

    设计说明（为什么不直接重写实现）：
    该端点是既有前端与第三方脚本的唯一入口，签名必须保持向后兼容。
    内部改为走 `VoiceService`，从而自动获得"角色绑定 → 声音方案 → 全局默认"
    的优先级合并、Audio8/Edge 引擎选择、磁盘缓存与回退链；
    仅当所有引擎都不可用时才按原逻辑报错，行为与改造前一致。
    """
    # 后端可用性检查必须在返回音频之前做，
    # 否则错误会延迟到响应流迭代时才抛出，无法转为 JSON 错误。
    if not settings.tts_backend_enabled and not svc.registry.audio8.available():
        logger.warning("TTS 请求被拒绝：后端未启用")
        return JSONResponse(
            status_code=400,
            content={"detail": "TTS 后端未启用，请设置 ROLEPLAY_TTS_BACKEND_ENABLED=true"},
        )
    # 旧参数口径换算：volume 是 0~100，pitch 是 Hz 偏移（与 Edge 一致），
    # 新规范里 volume 是 0~1。这里只转换"用户真的传了"的项，
    # 没传的交给优先级合并去决定（否则会把角色绑定上的值永久压掉）。
    overrides: dict = {}
    if voice_id:
        overrides["voice_id"] = voice_id
    if speed is not None:
        overrides["speed"] = speed
    if pitch is not None:
        overrides["pitch_hz"] = pitch
    if volume is not None:
        overrides["volume"] = max(0.0, min(1.0, float(volume) / 100.0))
    try:
        result = await svc.synthesize(
            text,
            character_id=(character_id or "").strip(),
            overrides=overrides,
        )
    except VoiceEngineError as exc:
        # 状态码由异常自己声明（http_status_hint）：队列满 → 429，而不是
        # 一律 503。原先这里与 voice_center 各写了一份 `400 if not retryable else 503`，
        # 两份重复实现正是"提示位加了却没人读"的成因——现在统一走 http_status_for。
        logger.error("TTS 失败: %s", exc)
        return JSONResponse(
            status_code=http_status_for(exc),
            content={
                "detail": str(exc),
                "retryable": bool(exc.retryable),
                "reason": error_reason_for(exc),
            },
        )
    except Exception as exc:  # noqa: BLE001
        logger.error("TTS 未预期异常: %s", exc)
        return JSONResponse(status_code=500, content={"detail": "语音合成失败，请查看服务日志"})
    headers = {
        "X-Voice-Engine": result.engine,
        "X-Voice-Fallback": "1" if result.fallback else "0",
        # 自动朗读走这个端点，前端要能看出这句用的是克隆音色还是默认音色
        "X-Voice-Voice": result.voice_id or "",
    }
    return Response(
        content=result.audio, media_type=result.media_type, headers=headers
    )
