"""Audio8 引擎：本地 GPU 推理服务的 HTTP 客户端（生产主线）。

服务端契约：OpenAI 兼容 `POST {base_url}/v1/audio/speech`，返回**整段**音频字节。
这一点很重要：`synthesize_stream` 是错的假设——服务端自报 `streaming: False`，
一次 POST 返回全文。句子级切分因此放在端口**之上**的 `pipeline.py`，不在端口内。

为什么用可配置字段映射：OpenAI 官方协议里没有"参考音频"字段，各家本地实现
（SGLang Omni / vLLM / 自建 FastAPI）命名不一致。写死一个名字会在换服务端时
静默失效——音色克隆变成"看起来成功但其实是通用音色"，这是最难排查的一类 bug。

单卡串行的责任归属（本轮重构的关键）：
- **本类只保留 `_sem` 作为最后一道物理护栏**（防"绕过 SpeechPipeline 直接调引擎"
  的调用方把显存打爆）；
- 排队长度、背压、合并、排队耗时全部上移到 `queue.SynthesisQueue`。
  两处同时"管队列"就是 V4 病灶的成因，所以这里的 `queue_timeout` 只作为
  兜底熔断，不再是主要的等待策略。
"""
from __future__ import annotations

import asyncio
import time
from pathlib import Path
from typing import Any

import httpx

from ....config import Settings
from ..engine import (
    ENGINE_AUDIO8,
    PARAM_LABELS,
    SynthRequest,
    SynthResult,
    VoiceEngineError,
    audio8_param_map,
    audio8_supported_params,
    media_type_for,
)


class Audio8Engine:
    """Audio8-TTS-Realistic-0.6b 推理服务客户端。"""

    name = ENGINE_AUDIO8

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self._client: httpx.AsyncClient | None = None
        # 6GB 显存只能单并发：信号量在实例级，保证同一进程内所有调用方共享配额。
        # 这是物理护栏，不是调度策略——调度见 queue.SynthesisQueue。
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

        mapping = {**default_param_map(), **audio8_param_map(self.settings)}
        mode = getattr(self.settings, "voice_audio8_ref_mode", "path")
        if req.reference_path:
            if mode == "base64":
                data_url = read_audio_as_data_url(req.reference_path)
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
        # 物理护栏：等不到配额说明调用方绕过了 SynthesisQueue（正常路径下
        # 队列已经保证串行，这里的等待应该是 0）。超时视为可重试故障。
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
                media_type=media_type or media_type_for(
                    getattr(self.settings, "voice_audio8_response_format", "wav")
                ),
                engine=self.name,
                voice_id=label,
                params={
                    "speed": req.speed,
                    "language": req.language,
                    "reference": bool(req.reference_path),
                    "extra": {
                        k: v
                        for k, v in (req.extra or {}).items()
                        if k in set(audio8_supported_params(self.settings))
                    },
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


# 内置默认字段映射：覆盖社区常见本地 TTS 服务的参考音频字段命名。
# 只在配置没给 voice_audio8_param_map 时作为起点；配置一旦给出，键相同即覆盖。
def default_param_map() -> dict[str, str]:
    return {"ref_audio": "ref_audio", "ref_text": "ref_text"}


def read_audio_as_data_url(path: str) -> str:
    """把参考音频读成 data URL。读不到返回空串（由调用方决定是报错还是跳过）。"""
    import base64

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
