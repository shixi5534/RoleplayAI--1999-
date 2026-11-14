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

模块结构（本轮重构）：
- 本文件＝**契约 + 注册表**：数据类、错误类型、配置解析、能力清单辅助、回退链。
- `engines/audio8.py` / `engines/edge.py`＝两个引擎实现（逻辑零改动地搬过去）。
- 本文件仍做兼容 re-export（PEP 562 惰性导出），既有
  `from roleplay.core.voice.engine import Audio8Engine` 继续可用。
"""
from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from typing import Any, Protocol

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

    关于 `http_status_hint`（**本次补口**）：
    `retryable` 只能表达"能不能重试"，表达不了"该回哪个码"。语音域因此长期只有
    503（可重试）/ 400（参数错）两档，而"队列已满"其实是 429（限流/拥塞）——
    503 会被前端和用户读成"后端坏了"，触发重连/告警，而不是退避重试。
    所以把提示位挂在异常类上，由 `http_status_for()` 统一读取：
    子类只需声明 `http_status_hint = 429`，API 层不必 `isinstance` 判类。
    默认 None = "没有特殊意见，按 retryable 走"（保持既有行为零回归）。
    """

    #: 建议的 HTTP 状态码；None 表示按 `retryable` 推导（503 / 400）。
    http_status_hint: int | None = None

    #: 机器可读的失败类别（前端据此选提示文案，而不是猜 status 数字）。
    #: 子类声明自己的值；None = 由 `retryable` 推导成 engine_error / invalid_request。
    error_kind: str | None = None

    def __init__(self, message: str, *, retryable: bool = True) -> None:
        super().__init__(message)
        self.retryable = retryable


def http_status_for(exc: VoiceEngineError) -> int:
    """把语音域异常映射成 HTTP 状态码 —— **唯一实现**。

    优先级刻意是 `hint` > `retryable`：
    `retryable` 回答的是"换个时间再试有没有意义"，`hint` 回答的是"这次失败属于
    哪一类"。"队列已满"两者都算重试有意义，但语义上是**拥塞（429）而不是故障（503）**，
    前端据此退避（Retry-After）而不是弹"服务异常"。

    为什么不做成"在 API 层 isinstance(QueueFullError)"：那样每加一种带特殊码的
    异常都要改映射表，且 api/voice.py 与 api/voice_center.py 两份都要改
    （两处硬编码 503 正是本次要修的 bug 的成因）。挂在类属性上，异常自己声明
    自己的码，调用方零改动即可支持新类型（`QueueFullError.http_status_hint = 429`
    就是这么加的）。

    为什么 hint 允许覆盖 `retryable=False`：目前没有这种异常，但规则要一致——
    只要异常明确声明了码就以它为准，避免"声明了却被 retryable 悄悄盖掉"。
    """
    hint = getattr(exc, "http_status_hint", None)
    if isinstance(hint, int) and 400 <= hint <= 599:
        return hint
    return 503 if getattr(exc, "retryable", True) else 400


def error_reason_for(exc: VoiceEngineError) -> str:
    """机器可读的失败类别 —— 让前端不必靠 status 数字猜业务语义。

    为什么与状态码分开：429 与 503 在"要不要退避"这件事上没法靠前端区分
    （两者都该重试），但提示文案完全不同（"排队中，请稍候" vs "服务异常"）。
    多这一格，前端就不必维护着一张"数字 → 文案"的表，也就不会在
    状态码细化时集体失配。
    """
    kind = getattr(exc, "error_kind", None)
    if isinstance(kind, str) and kind:
        return kind
    return "engine_error" if getattr(exc, "retryable", True) else "invalid_request"


@dataclass(frozen=True)
class SynthRequest:
    """一次合成请求的全部生效参数（引擎无关）。

    所有字段都已是"最终值"：调用方（router + service）完成优先级合并后传进来，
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


def media_type_for(fmt: str) -> str:
    return {
        "wav": "audio/wav",
        "mp3": "audio/mpeg",
        "opus": "audio/ogg",
        "flac": "audio/flac",
        "aac": "audio/aac",
        "pcm": "application/octet-stream",
    }.get((fmt or "").lower(), "application/octet-stream")


# 兼容旧名（改造前本模块内部的私有名，外部可能有人用）
_media_type_for = media_type_for


# ───────────────────────── 引擎注册表 ─────────────────────────


class EngineRegistry:
    """持有引擎实例（客户端复用），并把"这次该用哪个引擎"交给 router。

    为什么这里不再自己解析配置：
    改造前「用哪个引擎」有两份实现——`VoiceService._engine_chain`（从已知主引擎推
    回退）与 `EngineRegistry.resolve_chain`（从配置重推一遍）。同一决策两处实现
    迟早不一致。现在**唯一出口是 `router.build_chain`**，本类只负责实例管理。

    实例必须复用（`api/deps.py` 已把 VoiceService 缓存在 app.state）：
    Audio8 的 asyncio 信号量与 HTTP 客户端都在实例上，每请求重建会让"单卡串行"
    失效（并发直接打爆 6GB 显存）。
    """

    def __init__(self, settings: Settings) -> None:
        # 惰性 import：engines/* 依赖本模块的契约，模块级互相 import 会成环。
        from .engines.audio8 import Audio8Engine
        from .engines.edge import EdgeEngine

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
        """按**配置**推出的尝试顺序（不含本次请求/档案/方案的语义）。

        真正的路由决策在 `router.resolve()`；这个方法只服务"不知道主引擎是谁"
        的调用方（如启动自检）。语义与改造前保持一致：
        - edge   → 只用 Edge
        - audio8 → 只用 Audio8（显式单引擎调试模式：回退会把"克隆没生效"
                   掩盖成"听起来还行"）
        - auto   → Audio8 优先，Edge 回退受 voice_fallback_edge 控制
        """
        from .router import build_chain

        engine = self.configured_engine()
        if engine == ENGINE_EDGE:
            return [ENGINE_EDGE]
        if engine == ENGINE_AUDIO8:
            return [ENGINE_AUDIO8]
        return list(
            build_chain(
                ENGINE_AUDIO8,
                fallback_edge=bool(getattr(self.settings, "voice_fallback_edge", True)),
            )
        )


# ───────────────────────── 兼容 re-export ─────────────────────────


def __getattr__(name: str):
    """惰性导出拆分后的引擎实现（PEP 562）。

    这样既消除了 engine ↔ engines 的循环 import，又不用给所有调用方改 import 路径。
    """
    if name == "Audio8Engine":
        from .engines.audio8 import Audio8Engine

        return Audio8Engine
    if name == "EdgeEngine":
        from .engines.edge import EdgeEngine

        return EdgeEngine
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
