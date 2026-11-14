"""TTS 引擎抽象层：统一 Edge-TTS 与 Audio8 的调用契约。

为什么需要这一层：
- 改造前 `/voice/tts` 直接调 `tts.synthesize_speech`（只有 Edge 一条路）。
- 接入 Audio8 后要能在「Edge / Audio8 / 自动」之间切换，并让上层（API、QQ 渠道、
  面板）不必知道自己正在用哪个引擎。
- 关键约束：**不重写 Edge 实现**。`EdgeEngine` 只是既有 `tts.py` 的薄适配器，
  参数计算、重试、切段、缓存全部沿用原代码，保证零回归。

Audio8 为什么是 HTTP 客户端而不是本地推理：
- 官方仓库要求 Python 3.11 与 601M 权重 + 44.1kHz codec；主项目跑在 3.13。
- 6GB 显存（RTX 4050 Laptop 实测 6141MiB）下模型常驻显存，塞进主进程会让
  RAG 的 Chroma/嵌入模型一起抢显存。
- 官方提供 SGLang Omni 适配器，暴露 OpenAI 兼容 `/v1/audio/speech`，走 HTTP
  是最小耦合、可独立重启、崩了不影响主服务的方案。

隐私/安全约束：Audio8 服务只应监听回环地址且自身无鉴权。本模块不做“对外暴露”
能力，也不接受来自请求方任意指定的 base_url（只读配置），避免变成 SSRF 跳板。
"""
from __future__ import annotations

import asyncio
import json
import logging
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

import httpx

from ...config import Settings

logger = logging.getLogger(__name__)

# 引擎标识（与配置 Literal 对齐）
ENGINE_EDGE = "edge"
ENGINE_AUDIO8 = "audio8"


class VoiceEngineError(RuntimeError):
    """引擎层统一的失败类型。

    与既有 `tts.py` 的 `RuntimeError("TTS 合成失败: ...")` 兼容：它是 RuntimeError
    的子类，调用方原有的 `except RuntimeError` 全部继续生效。区分点在于
    `retryable`：网络/超时可回退到下一个引擎，参数错误回退也没用（换个引擎同样
    会拒），此时应直接把错误抛给用户而不是静静换成另一个音色。
    """

    def __init__(self, message: str, *, retryable: bool = True) -> None:
        super().__init__(message)
        self.retryable = retryable


@dataclass(frozen=True)
class SynthRequest:
    """一次合成请求的全部生效参数（引擎无关）。

    所有字段都已是"最终值"：调用方（voice_router）完成优先级合并后传进来，
    引擎不再做任何兜底推断——否则同一份配置在不同引擎下会算出不同音色。
    """

    text: str
    voice_id: str = ""  # Edge: xx-XX-Name；Audio8: 内置音色名（可为空）
    speed: float = 1.0
    pitch: float = 0.0  # Hz 偏移。仅 Edge 原生支持，Audio8 忽略（见 capabilities）
    volume: float = 1.0  # 0.0~1.0
    language: str = "en"
    # 参考音频绝对路径（Audio8 零样本克隆）。空 = 用内置通用音色。
    reference_path: str = ""
    # 参考音频对应的转写文本（可选）。部分服务的 prompt_text 用得上，留空则不发。
    reference_text: str = ""
    # 引擎高级参数（只允许白名单内、且由服务端真实支持的键）
    extra: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class SynthResult:
    """合成产物 + 溯源信息（面板与诊断页要显示"这条声音是谁做的"）。"""

    audio: bytes
    media_type: str
    engine: str
    voice_id: str
    # 实际生效参数快照（不含文本，便于日志与缓存排查）
    params: dict[str, Any] = field(default_factory=dict)
    elapsed_ms: int = 0
    # 是否由回退链产出（true 表示主引擎失败后换了引擎）
    fallback: bool = False
    fallback_reason: str = ""


class VoiceEngine(Protocol):
    """引擎最小契约。只要求"能列出能力"和"能把文本变成音频字节"。"""

    name: str

    def available(self) -> bool: ...

    async def synthesize(self, req: SynthRequest) -> SynthResult: ...

    def capabilities(self) -> dict[str, Any]: ...


# ───────────────────────── 参数白名单 / 配置解析 ─────────────────────────


def _parse_json_str(raw: str, *, expect: type, label: str, default):
    """解析配置里的 JSON 字符串（settings 只存 str，避免 pydantic 嵌套校验复杂度）。

    解析失败**不抛**：配置写错不该让整个服务起不来，回退默认值并记 warning。
    """
    text = (raw or "").strip()
    if not text:
        return default
    try:
        value = json.loads(text)
    except ValueError as exc:
        logger.warning("声音中心：%s 不是合法 JSON（%s），已回退默认值", label, exc)
        return default
    if not isinstance(value, expect):
        logger.warning("声音中心：%s 类型应为 %s，实际 %s，已回退默认值",
                       label, expect.__name__, type(value).__name__)
        return default
    return value


def audio8_param_map(settings: Settings) -> dict[str, str]:
    """规范参数名 → 服务端字段名。空 = 用内置默认映射。"""
    parsed = _parse_json_str(
        getattr(settings, "voice_audio8_param_map", ""),
        expect=dict,
        label="ROLEPLAY_VOICE_AUDIO8_PARAM_MAP",
        default={},
    )
    return {str(k): str(v) for k, v in parsed.items() if str(k).strip() and str(v).strip()}


def audio8_supported_params(settings: Settings) -> list[str]:
    """引擎真实支持的高级参数名。面板只渲染这里列出的项。"""
    parsed = _parse_json_str(
        getattr(settings, "voice_audio8_supported_params", '["speed"]'),
        expect=list,
        label="ROLEPLAY_VOICE_AUDIO8_SUPPORTED_PARAMS",
        default=["speed"],
    )
    out: list[str] = []
    for item in parsed:
        if isinstance(item, str) and item.strip() and item.strip() not in out:
            out.append(item.strip())
    return out


# 内置默认字段映射：覆盖社区常见本地 TTS 服务的参考音频字段命名。
# 只在配置没给 voice_audio8_param_map 时作为起点；配置一旦给出，键相同即覆盖。
_DEFAULT_PARAM_MAP: dict[str, str] = {
    "ref_audio": "ref_audio",
    "ref_text": "ref_text",
}
# 必填/可选参数的中文标签（面板与 capabilities 文案用）
PARAM_LABELS: dict[str, str] = {
    "speed": "语速",
    "temperature": "采样温度",
    "top_p": "核采样 top_p",
    "top_k": "top_k",
    "repetition_penalty": "重复惩罚",
    "seed": "随机种子",
    "max_new_tokens": "最大生成长度",
    "cfg_scale": "引导强度",
    "language": "语言",
    "ref_audio": "参考音频",
    "ref_text": "参考音频转写",
    "response_format": "输出格式",
}


# ───────────────────────── Edge 引擎（薄适配） ─────────────────────────


class EdgeEngine:
    """Edge-TTS 适配器：完全复用既有 `tts.synthesize_speech`。

    不改原实现的任何行为（重试/切段/缓存/参数 clamp 全部保留）；
    这里只把 `SynthRequest` 拆回原有关键字参数。
    """

    name = ENGINE_EDGE

    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    def available(self) -> bool:
        """能否用：后端开关打开 + 包可导入。

        `edge-tts` 是可选依赖，未安装时 `_get_edge_tts()` 会抛 RuntimeError；
        这里只探测、不外抛，让 /voice/capabilities 能如实报告。
        """
        if not getattr(self.settings, "tts_backend_enabled", False):
            return False
        try:
            from .tts import _get_edge_tts

            _get_edge_tts()
            return True
        except Exception:  # noqa: BLE001 - 任何导入失败都算不可用
            return False

    async def synthesize(self, req: SynthRequest) -> SynthResult:
        from .tts import synthesize_speech_to_bytes

        started = time.monotonic()
        # 注意：pitch 在这里语义不同。既有实现 pitch 是 **Hz 偏移**（-50~50），
        # 而 SynthRequest.pitch 沿用同一口径（见 voice_router 的换算），
        # 角色卡上的 tts_pitch(0.5~2.0) 倍数在路由层折算成 Hz。
        audio = await synthesize_speech_to_bytes(
            req.text,
            self.settings,
            voice_id=req.voice_id or None,
            speed=req.speed,
            pitch=req.pitch or None,
            volume=round(max(0.0, min(1.0, req.volume)) * 100),
        )
        if not audio:
            raise VoiceEngineError("Edge TTS 返回空音频")
        return SynthResult(
            audio=audio,
            media_type="audio/mpeg",
            engine=self.name,
            voice_id=req.voice_id or self.settings.edge_tts_default_voice,
            params={
                "speed": req.speed,
                "pitch_hz": req.pitch,
                "volume": req.volume,
            },
            elapsed_ms=int((time.monotonic() - started) * 1000),
        )

    def capabilities(self) -> dict[str, Any]:
        return {
            "engine": self.name,
            "label": "Edge TTS（微软在线，免 GPU）",
            "available": self.available(),
            "requires_gpu": False,
            "cloning": False,
            "native_params": {
                "speed": {"supported": True, "min": 0.5, "max": 2.0},
                # Edge 的 pitch 是 Hz 偏移，不是倍数：如实标注，避免面板做成 0.5~2 滑块
                "pitch": {
                    "supported": True,
                    "unit": "Hz",
                    "min": -50,
                    "max": 50,
                    "note": "音调为 Hz 偏移（非倍率）",
                },
                "volume": {"supported": True, "min": 0.0, "max": 1.0},
            },
            "notes": [
                "音色是服务端固定音色表，不支持零样本克隆",
                "需要联网；离线环境不可用",
            ],
        }


# ───────────────────────── Audio8 引擎（HTTP 客户端） ─────────────────────────


class Audio8Engine:
    """Audio8-TTS-Realistic-0.6b 推理服务客户端。

    服务端契约：OpenAI 兼容 `POST {base_url}/v1/audio/speech`，返回音频字节。
    请求体：{model, input, voice, response_format, speed, <param_map 展开的参考音频字段>}。

    为什么用可配置字段映射：OpenAI 官方协议里没有"参考音频"字段，各家本地实现
    （SGLang Omni / vLLM / 自建 FastAPI）命名不一致。写死一个名字会在换服务端时
    静默失效——音色克隆变成"看起来成功但其实是通用音色"，这是最难排查的一类 bug。
    """

    name = ENGINE_AUDIO8

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self._client: httpx.AsyncClient | None = None
        # 6GB 显存只能单并发：信号量在实例级，保证同一进程内所有调用方共享配额
        self._sem = asyncio.Semaphore(
            max(1, int(getattr(settings, "voice_audio8_max_concurrency", 1)))
        )
        self._last_error = ""

    # ── 地址与健康 ──
    @property
    def base_url(self) -> str:
        return (getattr(self.settings, "voice_audio8_base_url", "") or "").rstrip("/")

    def endpoint(self) -> str:
        return f"{self.base_url}/v1/audio/speech"

    def _headers(self) -> dict[str, str]:
        key = (getattr(self.settings, "voice_audio8_api_key", "") or "").strip()
        return {"Authorization": f"Bearer {key}"} if key else {}

    def available(self) -> bool:
        """只判配置是否成形，**不发网络请求**（capabilities 会被面板高频轮询）。

        真实在线状态由 `probe()` 负责——诊断页点"检测"时才发。
        """
        return bool(self.base_url) and self.base_url.startswith("http")

    async def _get_client(self) -> httpx.AsyncClient:
        if self._client is None or self._client.is_closed:
            self._client = httpx.AsyncClient(
                timeout=httpx.Timeout(
                    float(getattr(self.settings, "voice_audio8_timeout", 120.0))
                )
            )
        return self._client

    async def aclose(self) -> None:
        if self._client is not None and not self._client.is_closed:
            try:
                await self._client.aclose()
            except Exception:  # noqa: BLE001
                pass
        self._client = None

    async def probe(self) -> dict[str, Any]:
        """探测服务在线状态（诊断页用）。永不抛异常，失败也返回结构化结果。"""
        if not self.available():
            return {
                "online": False,
                "endpoint": "",
                "detail": "未配置 Audio8 服务地址（ROLEPLAY_VOICE_AUDIO8_BASE_URL）",
            }
        path = (getattr(self.settings, "voice_audio8_health_path", "/health") or "/health")
        url = f"{self.base_url}{path}"
        started = time.monotonic()
        try:
            client = await self._get_client()
            resp = await client.get(url, headers=self._headers(), timeout=5.0)
            elapsed = int((time.monotonic() - started) * 1000)
            ok = 200 <= resp.status_code < 300
            return {
                "online": ok,
                "endpoint": url,
                "status_code": resp.status_code,
                "elapsed_ms": elapsed,
                "detail": "" if ok else f"健康检查返回 HTTP {resp.status_code}",
            }
        except Exception as exc:  # noqa: BLE001
            elapsed = int((time.monotonic() - started) * 1000)
            self._last_error = str(exc)
            return {
                "online": False,
                "endpoint": url,
                "elapsed_ms": elapsed,
                "detail": f"连接失败：{exc}",
            }

    # ── 请求体构造 ──
    def build_payload(self, req: SynthRequest) -> dict[str, Any]:
        """按 OpenAI 兼容协议 + 参数映射组装请求体。

        参考音频传参有两条路：
        - path 模式：直接把本机绝对路径塞进字段（要求推理服务与主进程同机）
        - base64 模式：读文件转 data URL（跨机部署用；大文件会显著增大请求体）
        """
        payload: dict[str, Any] = {
            "model": getattr(self.settings, "voice_audio8_model", "Audio8-TTS-Realistic-0.6b"),
            "input": req.text,
            "response_format": getattr(self.settings, "voice_audio8_response_format", "wav"),
        }
        if req.voice_id:
            payload["voice"] = req.voice_id
        if req.speed and abs(req.speed - 1.0) > 1e-6:
            payload["speed"] = round(float(req.speed), 3)

        mapping = {**_DEFAULT_PARAM_MAP, **audio8_param_map(self.settings)}
        mode = getattr(self.settings, "voice_audio8_ref_mode", "path")
        if req.reference_path:
            if mode == "base64":
                data_url = _read_audio_as_data_url(req.reference_path)
                if data_url:
                    payload[mapping.get("ref_audio", "ref_audio")] = data_url
                else:
                    # 读不到参考音频就**不静默降级成通用音色**：宁可报错，
                    # 也不要让用户以为克隆生效了却听到另一个人的声音。
                    raise VoiceEngineError(
                        f"参考音频读取失败：{req.reference_path}", retryable=False
                    )
            else:
                # path 模式把路径交给推理服务去读，本进程仍要先确认文件在：
                # 否则表现为"克隆静默失效、音色变成默认"，是极难排查的一类 bug。
                if not Path(req.reference_path).is_file():
                    raise VoiceEngineError(
                        f"参考音频不存在：{req.reference_path}", retryable=False
                    )
                payload[mapping.get("ref_audio", "ref_audio")] = req.reference_path
            if req.reference_text:
                payload[mapping.get("ref_text", "ref_text")] = req.reference_text

        # 高级参数：只放行白名单内的键，避免把面板误传的垃圾字段发给服务端
        allowed = set(audio8_supported_params(self.settings))
        for key, value in (req.extra or {}).items():
            if key in allowed and value is not None:
                payload[key] = value
        return payload

    async def synthesize(self, req: SynthRequest) -> SynthResult:
        if not self.available():
            raise VoiceEngineError(
                "Audio8 服务未配置（ROLEPLAY_VOICE_AUDIO8_BASE_URL 为空）", retryable=True
            )
        payload = self.build_payload(req)
        queue_timeout = float(getattr(self.settings, "voice_audio8_queue_timeout", 180.0))
        started = time.monotonic()
        # 串行闸：等不到配额说明排队过长，直接失败让上层决定是否回退
        try:
            await asyncio.wait_for(self._sem.acquire(), timeout=queue_timeout)
        except asyncio.TimeoutError as exc:
            raise VoiceEngineError(
                f"Audio8 队列等待超时（{queue_timeout:.0f}s，单卡串行推理积压）",
                retryable=True,
            ) from exc
        try:
            client = await self._get_client()
            resp = await client.post(self.endpoint(), json=payload, headers=self._headers())
            if resp.status_code >= 400:
                body = (resp.text or "")[:300]
                # 4xx 多为参数/模型不存在（重试无益），5xx 是可重试的服务端故障
                raise VoiceEngineError(
                    f"Audio8 合成失败 HTTP {resp.status_code}: {body}",
                    retryable=resp.status_code >= 500,
                )
            audio = resp.content
            if not audio:
                raise VoiceEngineError("Audio8 返回空音频")
            media_type = resp.headers.get("content-type", "").split(";")[0].strip()
            if req.voice_id:
                label = req.voice_id
            elif req.reference_path:
                label = "(zero-shot clone)"
            else:
                label = "(default)"
            return SynthResult(
                audio=audio,
                media_type=media_type or _media_type_for(
                    getattr(self.settings, "voice_audio8_response_format", "wav")
                ),
                engine=self.name,
                voice_id=label,
                params={
                    "speed": req.speed,
                    "language": req.language,
                    "reference": bool(req.reference_path),
                    "extra": {k: v for k, v in (req.extra or {}).items()
                              if k in set(audio8_supported_params(self.settings))},
                },
                elapsed_ms=int((time.monotonic() - started) * 1000),
            )
        except httpx.TimeoutException as exc:
            raise VoiceEngineError(f"Audio8 合成超时：{exc}", retryable=True) from exc
        except httpx.HTTPError as exc:
            raise VoiceEngineError(f"Audio8 网络错误：{exc}", retryable=True) from exc
        finally:
            self._sem.release()

    def capabilities(self) -> dict[str, Any]:
        supported = audio8_supported_params(self.settings)
        native: dict[str, Any] = {
            "speed": {"supported": "speed" in supported, "min": 0.5, "max": 2.0},
            # Audio8 没有原生音调参数。这里显式标 false，让面板隐藏音调滑块，
            # 而不是给一个动了也没反应的假控件。
            "pitch": {
                "supported": False,
                "note": "Audio8 无原生音调参数；未做变速变调后处理，故不提供音调调节",
            },
            "volume": {
                "supported": False,
                "note": "音量由播放端控制（前端 volume），不在合成端处理",
            },
        }
        advanced = [
            {"name": name, "label": PARAM_LABELS.get(name, name)}
            for name in supported
            if name not in ("speed", "ref_audio", "ref_text", "language", "response_format")
        ]
        return {
            "engine": self.name,
            "label": "Audio8-TTS-Realistic-0.6b（本地 GPU）",
            "available": self.available(),
            "requires_gpu": True,
            "cloning": True,
            "languages": ["en", "zh"],
            "native_params": native,
            "advanced_params": advanced,
            "reference": {
                "supported": True,
                "mode": getattr(self.settings, "voice_audio8_ref_mode", "path"),
                "max_bytes": getattr(self.settings, "voice_ref_max_bytes", 0),
                "min_sec": getattr(self.settings, "voice_ref_min_sec", 3.0),
                "max_sec": getattr(self.settings, "voice_ref_max_sec", 60.0),
            },
            "concurrency": int(getattr(self.settings, "voice_audio8_max_concurrency", 1)),
            "notes": [
                "零样本克隆：3~60s 干净人声效果最好，带 BGM/混响会明显掉相似度",
                "单卡共享显存：6GB 级显卡仅支持单请求串行，排队属正常",
                "粤语等非训练覆盖方言实测退化严重，需先试听再决定是否启用",
            ],
        }


def _media_type_for(fmt: str) -> str:
    return {
        "wav": "audio/wav",
        "mp3": "audio/mpeg",
        "opus": "audio/ogg",
        "flac": "audio/flac",
        "aac": "audio/aac",
        "pcm": "application/octet-stream",
    }.get((fmt or "").lower(), "application/octet-stream")


def _read_audio_as_data_url(path: str) -> str:
    """把参考音频读成 data URL。读不到返回空串（由调用方决定是报错还是跳过）。"""
    import base64
    from pathlib import Path

    try:
        p = Path(path)
        raw = p.read_bytes()
    except OSError:
        return ""
    if not raw:
        return ""
    suffix = p.suffix.lower().lstrip(".") or "wav"
    mime = {
        "wav": "audio/wav",
        "mp3": "audio/mpeg",
        "m4a": "audio/mp4",
        "flac": "audio/flac",
        "ogg": "audio/ogg",
        "opus": "audio/ogg",
        "webm": "audio/webm",
    }.get(suffix, "application/octet-stream")
    return f"data:{mime};base64," + base64.b64encode(raw).decode("ascii")


# ───────────────────────── 引擎注册表 ─────────────────────────


class EngineRegistry:
    """按配置解析"这次该用哪个引擎"，并持有引擎实例（客户端复用）。

    解析规则（`voice_engine`）：
    - edge   → 只用 Edge（未装 Audio8 时的默认，行为与改造前一致）
    - audio8 → 只用 Audio8（不回退；调试克隆音色时用，避免串味干扰判断）
    - auto   → 优先 Audio8，不可用/失败时回退 Edge（推荐日常使用）
    """

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.edge = EdgeEngine(settings)
        self.audio8 = Audio8Engine(settings)

    def configured_engine(self) -> str:
        return (getattr(self.settings, "voice_engine", "edge") or "edge").strip().lower()

    def get(self, name: str) -> VoiceEngine | None:
        if name == ENGINE_AUDIO8:
            return self.audio8
        if name == ENGINE_EDGE:
            return self.edge
        return None

    def capabilities(self) -> list[dict[str, Any]]:
        return [self.edge.capabilities(), self.audio8.capabilities()]

    async def aclose(self) -> None:
        await self.audio8.aclose()

    def resolve_chain(self) -> list[str]:
        """本次请求的尝试顺序（第一个为期望引擎）。"""
        engine = self.configured_engine()
        if engine == ENGINE_AUDIO8:
            return [ENGINE_AUDIO8]
        if engine == ENGINE_EDGE:
            return [ENGINE_EDGE]
        # auto：Audio8 优先；Edge 回退受 voice_fallback_edge 控制
        chain = [ENGINE_AUDIO8]
        if getattr(self.settings, "voice_fallback_edge", True):
            chain.append(ENGINE_EDGE)
        return chain
