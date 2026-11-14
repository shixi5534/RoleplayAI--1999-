"""语音域配置快照：把扁平 `Settings` 里散落的 30 个 voice_* 字段收成一份不可变对象。

为什么要这一层：
1. **归属**：这些字段名义上是全局配置，实际只有语音域读。语音域每加一个功能就往
   `Settings` 里塞几个字段，读配置的地方就散在整个域里，谁都说不清"配了什么"。
2. **可测**：`VoiceSettings` 是纯值对象，可以手工构造出任意组合做单测，
   不必造一整套 FastAPI Settings。
3. **不可变**：frozen。调音参数走运行期快照（runtime.json），绝不回写配置对象——
   一旦配置对象可变，同一次请求里两个模块可能读到不同的值，这是最难复现的 bug。

刻意**不动** `config.py`：`get_settings()` 的返回类型与 `ROLEPLAY_` 环境变量名是
外部契约（72 个脚本 import `roleplay.config`，25 个模块拿 settings）。这里只是
**从扁平 Settings 读**，再投影成域内视图，不改变任何现有读取路径。

关于 `engine` 字段：
它是**部署决策**（装了 601M 权重、起了推理进程、显存够不够），不是调音决策。
所以它只从 `.env` 读，不接受 `data/voice/runtime.json` 覆盖（见 service.update_runtime）。
面板里悄悄"切引擎"会让显存占用在用户不知情时发生转移，这类事必须重启才生效。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from ...config import Settings
from .engine import ENGINE_EDGE, audio8_param_map, audio8_supported_params
from .profiles import allowed_languages
from .router import DEFAULT_PLAN_ID, VoicePlan, resolve_plan_value

# 单条合成文本上限，与 /voice/tts 表单的 5000 一致。
# 超长**拒绝**而不是静默截断：截断会让用户以为整段念完了，实际后半句消失。
MAX_TEXT_CHARS = 5000

# 排队深度上限的默认值（`Settings.voice_queue_max_depth` 的默认值与之一致）。
# 单卡串行一次推理约 5~15s，8 条 ≈ 1~2 分钟积压；再深的排队没有用户会等。
DEFAULT_QUEUE_MAX_DEPTH = 8

# 句子级切分默认关：它是 TTFA 优化（总时长略增），须由基线证明正收益才打开。
DEFAULT_SEGMENT_BY_SENTENCE = False

_MISSING = object()


def _read(settings: Any, name: str, default: Any) -> Any:
    """读一个**已在 `Settings` 落地**的字段：字段缺失就抛错，绝不静默退回默认值。

    `getattr(settings, name, default)` 是本项目反复点名的最坏模式：它把
    "配置项被改名/删掉"变成"这个开关怎么不生效"，而且没有栈可查。
    本函数只在 `settings is None`（手工构造视图：测试 / 脚本）时用 `default`，
    其余情况**不带 default** 地读 —— 字段名对不上会当场 AttributeError。

    为什么不用 `or` 兜底：`0` / `False` / 空串都是合法配置值。
    `int(x or 8)` 会把用户显式设的 `0`（= 不排队）悄悄改成 8，
    于是这个开关又「看起来可配、实际不可配」——正是本次要修的病。
    """
    if settings is None:
        return default
    return getattr(settings, name)


@dataclass(frozen=True)
class Audio8Settings:
    """Audio8 推理服务（OpenAI 兼容 HTTP）的连接与限额。

    全部字段都来自 `.env`：这些值写错会导致"看起来成功但其实是通用音色"或
    "连到别人的服务"，属于部署期决定，不该在面板里被改。
    """

    base_url: str = ""
    api_key: str = ""
    model: str = "Audio8-TTS-Realistic-0.6b"
    response_format: str = "wav"
    ref_mode: str = "path"
    param_map: tuple[tuple[str, str], ...] = ()
    supported_params: tuple[str, ...] = ("speed",)
    timeout: float = 120.0
    queue_timeout: float = 180.0
    # 6GB 显存（实测 6141MiB）跑不动并发：提高这个值不是加速而是 OOM。
    max_concurrency: int = 1
    health_path: str = "/health"
    autostart: bool = False
    command: str = ""
    workdir: str = ""

    @property
    def configured(self) -> bool:
        """配置是否成形。只看静态条件，**不发网络请求**（capabilities 会被高频轮询）。"""
        return bool(self.base_url) and self.base_url.startswith("http")

    @property
    def endpoint(self) -> str:
        return f"{self.base_url.rstrip('/')}/v1/audio/speech"

    def param_map_dict(self) -> dict[str, str]:
        """元组 → dict（保留元组是为了让整个对象可序列化/可比较）。"""
        return dict(self.param_map)


@dataclass(frozen=True)
class EdgeSettings:
    """Edge-TTS 兜底路径的配置。

    Edge 在生产配置（engine=audio8 + fallback_edge=false）下是**死代码路径**，
    但必须保留：显存被占 / 推理服务没起时，它是唯一的逃生舱。
    """

    backend_enabled: bool = False
    default_voice_zh: str = "zh-CN-XiaoxiaoNeural"
    default_voice_en: str = "en-US-AriaNeural"

    def default_voice_for(self, language: str) -> str:
        return self.default_voice_zh if language == "zh" else self.default_voice_en


@dataclass(frozen=True)
class VoiceLimits:
    """各类硬上限。集中在一处，避免"上限藏在某个 if 里"。"""

    max_text_chars: int = MAX_TEXT_CHARS
    ref_max_bytes: int = 25 * 1024 * 1024
    ref_min_sec: float = 3.0
    ref_max_sec: float = 60.0
    cache_max_bytes: int = 512 * 1024 * 1024
    # 单槽队列深度上限：超过就立刻拒绝（429），而不是让请求等 180 秒超时。
    # 0 是合法值（"不排队"：第二次连点立刻被拒，第一次仍能执行）。
    queue_max_depth: int = DEFAULT_QUEUE_MAX_DEPTH


@dataclass(frozen=True)
class VoiceSettings:
    """语音域配置快照（不可变）。"""

    # 走哪个引擎：edge / audio8 / auto。**只从 .env 读**，见模块 docstring。
    engine: str = ENGINE_EDGE
    plan_id: str = DEFAULT_PLAN_ID
    language: str = "en"
    languages_allowed: tuple[str, ...] = ("en",)
    fallback_edge: bool = False
    audio8: Audio8Settings = field(default_factory=Audio8Settings)
    edge: EdgeSettings = field(default_factory=EdgeSettings)
    limits: VoiceLimits = field(default_factory=VoiceLimits)
    # 句子级切分：默认关。它是"首音频提前"的优化（总时长略增），
    # 必须由基线数字证明是正收益才打开，所以默认不生效。
    segment_by_sentence: bool = DEFAULT_SEGMENT_BY_SENTENCE

    @property
    def plan(self) -> VoicePlan:
        return resolve_plan_value(self.plan_id)

    @property
    def audio8_configured(self) -> bool:
        return self.audio8.configured

    @classmethod
    def from_settings(cls, settings: Settings | None = None) -> VoiceSettings:
        """从扁平 `Settings` 投影出域内视图。

        绝大多数字段仍用 `getattr(..., default)` 读：`Settings` 的字段集合由别人维护，
        这里漏一个默认值就会在"配置项被改名/删除"时静默崩掉整个语音域。

        **例外（本轮补口）**：`voice_queue_max_depth` / `voice_segment_by_sentence`
        这两个字段原本**不在** `Settings` 里，`getattr(..., 8)` 因而恒返回默认值——
        表现为"改了 .env 完全无效"。现在字段已落地，改走 `_read()`：
        在真实 `Settings` 上**不带默认值**地读，字段一旦被改名/删除会立刻
        `AttributeError`，而不是又一次静默退回 8 / False。
        这正是本包 docstring 与 test_settings_namespaces 反复强调的那个坑。
        """
        s = settings
        raw_engine = str(getattr(s, "voice_engine", ENGINE_EDGE) or ENGINE_EDGE)
        raw_engine = raw_engine.strip().lower()
        # 非法值回退 edge：与改造前 effective_engine() 一致（宁可少个功能，
        # 也不要因为一个配置笔误把语音整体打挂）。
        if raw_engine not in (ENGINE_EDGE, "audio8", "auto"):
            raw_engine = ENGINE_EDGE

        return cls(
            engine=raw_engine,
            plan_id=str(getattr(s, "voice_plan", DEFAULT_PLAN_ID) or DEFAULT_PLAN_ID).strip(),
            language=str(getattr(s, "voice_language", "en") or "en").strip().lower(),
            languages_allowed=allowed_languages(s),
            fallback_edge=bool(getattr(s, "voice_fallback_edge", False)),
            audio8=Audio8Settings(
                base_url=str(getattr(s, "voice_audio8_base_url", "") or ""),
                api_key=str(getattr(s, "voice_audio8_api_key", "") or ""),
                model=str(
                    getattr(s, "voice_audio8_model", "Audio8-TTS-Realistic-0.6b")
                    or "Audio8-TTS-Realistic-0.6b"
                ),
                response_format=str(getattr(s, "voice_audio8_response_format", "wav") or "wav"),
                ref_mode=str(getattr(s, "voice_audio8_ref_mode", "path") or "path"),
                param_map=tuple(sorted(audio8_param_map(s).items())),
                supported_params=tuple(audio8_supported_params(s)),
                timeout=float(getattr(s, "voice_audio8_timeout", 120.0) or 120.0),
                queue_timeout=float(getattr(s, "voice_audio8_queue_timeout", 180.0) or 180.0),
                max_concurrency=max(1, int(getattr(s, "voice_audio8_max_concurrency", 1) or 1)),
                health_path=str(getattr(s, "voice_audio8_health_path", "/health") or "/health"),
                autostart=bool(getattr(s, "voice_audio8_autostart", False)),
                command=str(getattr(s, "voice_audio8_command", "") or ""),
                workdir=str(getattr(s, "voice_audio8_workdir", "") or ""),
            ),
            edge=EdgeSettings(
                backend_enabled=bool(getattr(s, "tts_backend_enabled", False)),
                default_voice_zh=str(
                    getattr(s, "edge_tts_default_voice", "zh-CN-XiaoxiaoNeural")
                    or "zh-CN-XiaoxiaoNeural"
                ),
                default_voice_en=str(
                    getattr(s, "qq_voice_tts_voice_en", "en-US-AriaNeural")
                    or "en-US-AriaNeural"
                ),
            ),
            limits=VoiceLimits(
                # 文本上限沿用常量：`Settings` 里没有对应字段（改造前的上限写在
                # service 的模块常量里），这里不凭空读一个不存在的配置项——
                # 那会让 getattr 永远返回默认值，看起来可配、实际不可配。
                max_text_chars=MAX_TEXT_CHARS,
                ref_max_bytes=int(
                    getattr(s, "voice_ref_max_bytes", 25 * 1024 * 1024) or 25 * 1024 * 1024
                ),
                ref_min_sec=float(getattr(s, "voice_ref_min_sec", 3.0) or 3.0),
                ref_max_sec=float(getattr(s, "voice_ref_max_sec", 60.0) or 60.0),
                cache_max_bytes=int(
                    getattr(s, "voice_cache_max_bytes", 512 * 1024 * 1024)
                    or 512 * 1024 * 1024
                ),
                # 队列深度上限：字段已在 Settings 落地，故**不带默认值**读（见 from_settings
                # docstring）。0 是合法值（"不排队"），所以绝对不能写 `or 8`
                # ——那会把用户显式设的 0 悄悄改成 8，等于这个开关又"动不了"。
                queue_max_depth=max(0, int(_read(s, "voice_queue_max_depth", DEFAULT_QUEUE_MAX_DEPTH))),
            ),
            # 同上：字段已落地，不带默认值读；0/False 是合法取值，不能用 `or` 兜底。
            segment_by_sentence=bool(
                _read(s, "voice_segment_by_sentence", DEFAULT_SEGMENT_BY_SENTENCE)
            ),
        )

    def describe(self) -> dict[str, Any]:
        """可序列化视图（诊断页显示"当前实际生效的语音配置"）。

        刻意不含 api_key：诊断页会被贴进 issue。
        """
        return {
            "engine": self.engine,
            "plan": self.plan_id,
            "language": self.language,
            "languages_allowed": list(self.languages_allowed),
            "fallback_edge": self.fallback_edge,
            "segment_by_sentence": self.segment_by_sentence,
            "audio8": {
                "base_url": self.audio8.base_url,
                "model": self.audio8.model,
                "response_format": self.audio8.response_format,
                "ref_mode": self.audio8.ref_mode,
                "max_concurrency": self.audio8.max_concurrency,
                "timeout": self.audio8.timeout,
                "queue_timeout": self.audio8.queue_timeout,
                "configured": self.audio8.configured,
            },
            "limits": {
                "max_text_chars": self.limits.max_text_chars,
                "ref_max_bytes": self.limits.ref_max_bytes,
                "cache_max_bytes": self.limits.cache_max_bytes,
                "queue_max_depth": self.limits.queue_max_depth,
            },
        }
