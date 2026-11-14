"""声音中心合成服务：优先级合并 + 缓存 + 回退链。

这一层是"唯一决策点"。API、QQ 渠道、面板试听都必须走它，否则三端会各算一套
音色——这正是改造前 `voice.js`（前端存 voice_id）与角色卡（后端存 voice_id）
两套状态互相覆盖的根源。

参数优先级（高 → 低），与面板文案一致：
    1. 本次请求显式参数（试听/调试："我就想现在听这个"）
    2. 角色绑定覆盖（角色级微调）
    3. 声音方案预设（全局下拉选的那套方案）
    4. 全局默认（.env 的 voice_language / edge_tts_default_voice 等）
    5. 后端安全默认（常量兜底，保证任何情况下都能出声）

红线（不可为了一时方便破坏）：
- 语音失败**绝不吞掉文字回复**：本模块只抛异常，由调用方降级文字。
- **绝不翻译文本**：传进来什么文字就合成什么文字。`language` 只影响选音色/参考音频。
- 缓存键必须含模型身份与参考音频内容摘要：否则换模型/换参考音频后仍会命中
  旧音频，表现为"改了参数没生效"（这是最难自查的一类 bug）。
"""
from __future__ import annotations

import hashlib
import logging
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ...config import Settings, get_settings
from .engine import (
    ENGINE_AUDIO8,
    ENGINE_EDGE,
    EngineRegistry,
    SynthRequest,
    SynthResult,
    VoiceEngineError,
    audio8_supported_params,
)
from .profiles import (
    _ALL_LANGUAGES,
    VoiceProfileStore,
    allowed_languages,
    narrow_language,
    normalize_params,
)

logger = logging.getLogger(__name__)

# 文本上限：与 /voice/tts 表单一致（5000），超长拒绝而不静默截断——
# 截断会让用户以为整段念完了，实际后半句消失，属于"静默错误"。
_MAX_TEXT_CHARS = 5000


def _voice_assets_root() -> Path | None:
    """原声库根目录 frontend/assets/voice/。

    本文件在 <repo>/src/roleplay/core/voice/ 下，故 parents[4] = <repo>，
    与 clip_store.default_manifest_path / main.py 的锚点约定一致。
    """
    root = Path(__file__).resolve().parents[4] / "frontend" / "assets" / "voice"
    return root if root.is_dir() else None


def _safe_character_dir(name: str) -> str:
    """角色目录名白名单校验：只允许字母数字下划线连字符。

    面板会把用户输入当目录名拼路径，不校验就等于开放路径穿越读取任意文件。
    """
    import re

    cleaned = (name or "").strip()
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", cleaned):
        raise ValueError(f"非法角色目录名：{name!r}")
    return cleaned


def _voice_label(params: "EffectiveParams", settings: Settings) -> str:
    """这条声音"是谁"——面板靠它显示克隆还是默认音色。

    与 Audio8Engine.synthesize() 里的标记保持一致，但这里是纯函数：
    缓存命中时引擎不会被执行，仍要能报出同样的标签。
    """
    if params.voice_id:
        return params.voice_id
    if params.reference_path:
        return "(zero-shot clone)"
    if params.engine == ENGINE_EDGE:
        default_voice = (
            getattr(settings, "edge_tts_default_voice", "")
            if params.language == "zh"
            else getattr(settings, "qq_voice_tts_voice_en", "")
        )
        return default_voice or ""
    return "(default)"


# ---------------------------------------------------------------- 方案预设

@dataclass(frozen=True)
class VoicePlan:
    """一套"声音方案"：决定引擎顺序和原声/合成的偏好。"""

    id: str
    label: str
    engine: str  # edge / audio8
    prefer_clip: bool  # 是否优先播角色原声切片
    allow_clone: bool  # 是否允许零样本克隆
    description: str


VOICE_PLANS: dict[str, VoicePlan] = {
    "audio8_clone": VoicePlan(
        id="audio8_clone",
        label="A · 英文 Audio8 克隆（推荐）",
        engine=ENGINE_AUDIO8,
        prefer_clip=False,
        allow_clone=True,
        description="用角色参考音频做零样本克隆，全部台词由 Audio8 实时合成。适合英文主线。",
    ),
    "clip_first": VoicePlan(
        id="clip_first",
        label="B · 原声优先 + Audio8 补充",
        engine=ENGINE_AUDIO8,
        prefer_clip=True,
        allow_clone=True,
        description="情绪命中的槽位优先播游戏原声切片，没有合适切片时用 Audio8 合成补齐。",
    ),
    "audio8_preset": VoicePlan(
        id="audio8_preset",
        label="C · 纯 Audio8 通用预设",
        engine=ENGINE_AUDIO8,
        prefer_clip=False,
        # 不用参考音频：不需要克隆素材也能出声，音色是模型自带音色
        allow_clone=False,
        description="不依赖参考音频，用 Audio8 内置音色。适合还没有角色人声素材的阶段。",
    ),
    "edge_light": VoicePlan(
        id="edge_light",
        label="D · Edge 轻量（免 GPU）",
        engine=ENGINE_EDGE,
        prefer_clip=False,
        allow_clone=False,
        description="不占显存、不依赖 Audio8 服务，音色固定。显存紧张或服务没起来时用。",
    ),
    "clip_only": VoicePlan(
        id="clip_only",
        label="E · 仅游戏原声 / 静音",
        engine=ENGINE_EDGE,
        prefer_clip=True,
        allow_clone=False,
        description="只播游戏里已有的语音切片，不合成新语音。没有匹配切片时保持静音。",
    ),
}


def resolve_plan(settings: Settings) -> VoicePlan:
    """读配置里的方案；非法值回退到推荐方案（不让配置写错把功能整体打挂）。"""
    key = (getattr(settings, "voice_plan", "audio8_clone") or "audio8_clone").strip()
    plan = VOICE_PLANS.get(key)
    if plan is None:
        logger.warning("声音中心：未知方案 %r，回退 audio8_clone", key)
        return VOICE_PLANS["audio8_clone"]
    return plan


# ---------------------------------------------------------------- 结果类型

@dataclass(frozen=True)
class EffectiveParams:
    """合并后的最终参数 + 每一项的来源（面板要显示"这个值哪来的"）。"""

    engine: str
    language: str
    voice_id: str
    speed: float
    pitch_hz: float
    volume: float
    reference_id: str
    reference_path: str
    reference_text: str
    extra: dict[str, Any]
    profile_id: str
    sources: dict[str, str]

    def cache_fingerprint(self) -> dict[str, Any]:
        """参与缓存键的字段（不含 text，text 由调用方拼进去）。"""
        return {
            "engine": self.engine,
            "language": self.language,
            "voice_id": self.voice_id,
            "speed": self.speed,
            "pitch_hz": self.pitch_hz,
            "volume": self.volume,
            # 参考音频用 id + 路径：id 变化必然换缓存；路径进键是为了
            # base64/path 两种模式的产物也不互相污染
            "reference_id": self.reference_id,
            "extra": sorted((k, str(v)) for k, v in (self.extra or {}).items()),
        }


# ---------------------------------------------------------------- 服务

class VoiceService:
    """声音中心业务入口（单实例，挂在 app.state 上）。"""

    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or get_settings()
        self.registry = EngineRegistry(self.settings)
        self.profiles = VoiceProfileStore(settings=self.settings)
        self._cache_index: dict[str, Path] = {}
        self._cache_bytes = 0
        # 取消令牌：面板点"停止"时自增。排队中的请求在真正调用引擎前比对令牌，
        # 不一致就直接放弃——单卡串行排队可能长达数十秒，若不能中途放弃，
        # 用户连点几次会排出十几条没人听的合成任务，白占显存。
        self._interrupt_epoch = 0
        self._load_cache_index()
        self._runtime_path = self.profiles.root / "runtime.json"
        self._runtime = self._load_runtime()
        # 推理服务进程托管（可选；未配置命令时只有状态查询可用）
        from .audio8_process import Audio8Process

        self.audio8_process = Audio8Process(self.settings, self.profiles.root)

    # ── 运行时设置（面板可改，不必编辑 .env 重启） ──
    # 为什么不直接改 .env：Settings 是 frozen 的进程级配置，改它需要重启整个服务
    # （连带 RAG 索引重建）。而这些是"调音"参数，用户会反复切换着听效果，
    # 必须即时生效并跨重启保留，所以落在 data/voice/runtime.json。
    # 优先级：runtime.json > .env。清空 runtime 里的某个键即回落到 .env。
    _RUNTIME_KEYS = ("engine", "plan", "language", "fallback_edge")

    def _load_runtime(self) -> dict:
        try:
            import json

            raw = json.loads(self._runtime_path.read_text(encoding="utf-8"))
            if not isinstance(raw, dict):
                return {}
        except (OSError, ValueError):
            return {}
        return {k: v for k, v in raw.items() if k in self._RUNTIME_KEYS}

    def runtime_settings(self) -> dict:
        """返回运行时覆盖项 + 各自的有效值（面板要显示"当前实际生效"）。"""
        return {
            "overrides": dict(self._runtime),
            "engine": self.effective_engine(),
            "plan": self.effective_plan().id,
            "language": self.effective_language(),
            "fallback_edge": self.effective_fallback(),
            "source": "runtime" if self._runtime else "env",
        }

    def update_runtime(self, patch: dict) -> dict:
        """写入运行时覆盖。传空字符串/None 表示清除该键（回落 .env）。"""
        import json

        for key in self._RUNTIME_KEYS:
            if key not in patch:
                continue
            value = patch[key]
            if value is None or (isinstance(value, str) and not value.strip()):
                self._runtime.pop(key, None)
            elif key == "fallback_edge":
                self._runtime[key] = bool(value)
            else:
                self._runtime[key] = str(value).strip()
        # 校验：非法方案/引擎直接拒绝，避免把不可用的值写进文件后每次都要靠回退
        engine = self._runtime.get("engine")
        if engine and engine not in (ENGINE_EDGE, ENGINE_AUDIO8, "auto"):
            raise ValueError(f"不支持的引擎：{engine}")
        plan = self._runtime.get("plan")
        if plan and plan not in VOICE_PLANS:
            raise ValueError(f"不支持的方案：{plan}")
        language = self._runtime.get("language")
        # 校验按**允许集合**而非硬编码 en/zh：面板下拉本来只会给出允许的语言，
        # 但接口是公开的，直接 PUT 一个未启用的语言应当明确拒绝，
        # 而不是存下来之后在合成时才被静默改掉（那会让人以为设置生效了）。
        if language and language not in allowed_languages(self.settings):
            raise ValueError(
                f"不支持的语言：{language}（当前启用：{', '.join(allowed_languages(self.settings))}）"
            )
        try:
            tmp = self._runtime_path.with_suffix(".tmp")
            tmp.write_text(
                json.dumps(self._runtime, ensure_ascii=False, indent=2), encoding="utf-8"
            )
            tmp.replace(self._runtime_path)
        except OSError as exc:
            logger.warning("声音中心：运行时设置写入失败：%s", exc)
        return self.runtime_settings()

    def effective_engine(self) -> str:
        raw = str(self._runtime.get("engine") or getattr(self.settings, "voice_engine", "edge"))
        raw = raw.strip().lower()
        return raw if raw in (ENGINE_EDGE, ENGINE_AUDIO8, "auto") else ENGINE_EDGE

    def effective_plan(self) -> VoicePlan:
        key = str(self._runtime.get("plan") or getattr(self.settings, "voice_plan", "audio8_clone"))
        plan = VOICE_PLANS.get(key.strip())
        if plan is None:
            logger.warning("声音中心：未知方案 %r，回退 audio8_clone", key)
            return VOICE_PLANS["audio8_clone"]
        return plan

    def effective_language(self) -> str:
        raw = str(
            self._runtime.get("language") or getattr(self.settings, "voice_language", "en")
        ).strip().lower()
        # 收窄到允许集合（默认只有 en）。配置成 zh 而允许集合里没 zh 时，
        # 这里会静默回落到 en 而不是让下游各引擎自己判断——
        # 否则会出现"面板显示中文、实际念英文"的错配。
        return narrow_language(raw, self.settings)

    def effective_fallback(self) -> bool:
        if "fallback_edge" in self._runtime:
            return bool(self._runtime["fallback_edge"])
        return bool(getattr(self.settings, "voice_fallback_edge", True))

    # ── 取消 ──
    def request_stop(self) -> int:
        """叫停：让所有尚未进入引擎的合成请求放弃执行。返回新的令牌值。"""
        self._interrupt_epoch += 1
        logger.info("声音中心：收到停止请求，令牌 → %d", self._interrupt_epoch)
        return self._interrupt_epoch

    @property
    def interrupt_epoch(self) -> int:
        return self._interrupt_epoch

    # ── 生命周期 ──
    async def aclose(self) -> None:
        await self.registry.aclose()

    # ── 档案 / 绑定 ──
    def get_binding(self, character_id: str) -> dict | None:
        return self.profiles.get_binding(character_id)

    def _profile_for(self, character_id: str) -> tuple[dict | None, dict | None]:
        """返回 (角色绑定, 绑定指向的档案)。"""
        if not character_id:
            return None, None
        binding = self.profiles.get_binding(character_id)
        if not binding or not binding.get("profile_id"):
            return binding, None
        profile = self.profiles.get_profile(str(binding["profile_id"]))
        return binding, profile

    # ── 参数合并 ──
    def resolve_params(
        self,
        *,
        character_id: str = "",
        overrides: dict[str, Any] | None = None,
        engine: str = "",
        language: str = "",
        preview: bool = False,
    ) -> EffectiveParams:
        """按既定优先级算出最终参数。

        preview=True：试听场景，overrides 视为"本次最高优先级"，并且允许在
        没有角色绑定时也用全局方案出声（面板要能试听"还没绑定的方案"）。
        """
        s = self.settings
        plan = resolve_plan(s)
        sources: dict[str, str] = {}
        binding, profile = self._profile_for(character_id)
        req = {k: v for k, v in (overrides or {}).items() if v is not None}

        # --- 引擎 ---
        # 优先级：本次请求 > 角色档案 > 方案预设。
        # 档案高于方案是刻意的：档案是"这个角色就用这套声音"的明确声明，
        # 若让全局方案反过来覆盖它，切换方案会把所有角色音色一起冲掉。
        eng = (engine or "").strip().lower()
        if eng in (ENGINE_EDGE, ENGINE_AUDIO8):
            sources["engine"] = "本次请求"
        elif profile and profile.get("engine"):
            eng = str(profile["engine"])
            sources["engine"] = "角色档案"
        else:
            eng = plan.engine
            sources["engine"] = f"方案预设({plan.id})"
        # 例外：方案本身的语义就是"别用 Audio8"（edge_light 免 GPU / clip_only 只播原声）。
        # 此时哪怕档案写了 audio8 也压回 Edge——用户选这个方案的理由通常是显存被占，
        # 不把它当建议而继续抢显存，方案就形同虚设。
        if plan.engine == ENGINE_EDGE and eng == ENGINE_AUDIO8 and not (engine or "").strip():
            eng = ENGINE_EDGE
            sources["engine"] = f"方案预设({plan.id}) 强制免 GPU"

        # 总闸：voice_engine 未切到 audio8 时，任何方案都不许把请求打到 GPU 服务。
        # 这条是"零回归"的关键——默认配置（voice_engine=edge）下行为必须与
        # 改造前一致，即使默认方案是 audio8_clone；否则用户只是升级了版本，
        # 语音就在没人要求的情况下开始抢显存、变音色。
        configured = self.effective_engine()
        if configured == ENGINE_EDGE and eng == ENGINE_AUDIO8 and not (engine or "").strip():
            eng = ENGINE_EDGE
            sources["engine"] = "全局配置(voice_engine=edge) 未启用 Audio8"
        elif configured == "auto" and eng == ENGINE_AUDIO8 and not (
            self.registry.audio8.available()
        ):
            eng = ENGINE_EDGE
            sources["engine"] = "引擎=auto 且 Audio8 未配置，使用 Edge"

        # --- 语言 ---
        # 三层来源都要收窄：面板传 "zh" 而允许集合只有 en 时，
        # 不能"记下 zh 然后下面按 zh 选音色"，否则 Edge 会挑中文音色去念英文文本。
        allowed_langs = allowed_languages(s)
        lang = (language or "").strip().lower()
        if lang in allowed_langs:
            sources["language"] = "本次请求"
        elif profile and str(profile.get("language") or "") in allowed_langs:
            lang = str(profile["language"])
            sources["language"] = "角色档案"
        else:
            lang = self.effective_language()
            sources["language"] = "全局默认"
            if (language or "").strip() and (language or "").strip().lower() not in allowed_langs:
                sources["language"] = f"本次请求 {language!r} 未启用，已改用 {lang}"

        # --- 音色 ---
        # 判断用 eng（最终生效引擎）而不是 plan.engine：方案是 audio8 但本次显式
        # 要 Edge 时，按 plan 判会留下空 voice_id，Edge 便退回自己的默认音色
        # （中文女声）去念英文，听起来像换了个人，参数面上还看不出问题。
        voice_id = ""
        if req.get("voice_id"):
            voice_id, sources["voice_id"] = str(req["voice_id"]), "本次请求"
        elif profile and profile.get("voice_id"):
            voice_id, sources["voice_id"] = str(profile["voice_id"]), "角色档案"
        elif eng == ENGINE_EDGE and lang == "zh":
            voice_id = str(getattr(s, "edge_tts_default_voice", "") or "")
            sources["voice_id"] = "全局默认"
        elif eng == ENGINE_EDGE and lang == "en":
            voice_id = str(getattr(s, "qq_voice_tts_voice_en", "en-US-AriaNeural") or "")
            sources["voice_id"] = "全局默认"
        else:
            sources["voice_id"] = "引擎默认"

        # --- 数值参数：档案 → 绑定覆盖 → 本次覆盖 ---
        merged: dict[str, Any] = {}
        merged.update(profile.get("params") or {} if profile else {})
        if profile and profile.get("params"):
            sources["params"] = "角色档案"
        merged.update((binding or {}).get("overrides") or {})
        if binding and binding.get("overrides"):
            sources["params"] = "角色绑定覆盖"
        merged.update(normalize_params(req))
        if normalize_params(req):
            sources["params"] = "本次请求"

        # --- 参考音频（克隆）---
        reference_id = ""
        if plan.allow_clone:
            reference_id = str(
                req.get("reference_id")
                or (profile.get("reference_id") if profile else "")
                or ""
            ).strip()
            if reference_id:
                sources["reference"] = (
                    "本次请求" if req.get("reference_id") else "角色档案"
                )
        reference_path = ""
        reference_text = ""
        if reference_id:
            p = self.profiles.reference_audio_path(reference_id)
            if p is not None:
                reference_path = str(p)
            else:
                # 参考音频丢了 → 明确降级并记录，而不是悄悄用通用音色顶替后
                # 让用户以为克隆还在生效。
                logger.warning(
                    "声音中心：参考音频 %s 缺失，本次按无参考合成（音色会变）",
                    reference_id,
                )
                sources["reference"] = "参考音频缺失（已降级）"
                reference_id = ""
            meta = self.profiles.get_reference_meta(reference_id) if reference_id else None
            if meta:
                reference_text = str(
                    req.get("reference_text")
                    or (profile.get("reference_text") if profile else "")
                    or ""
                ).strip()

        # 高级参数只保留引擎确实支持的键
        allowed = set(audio8_supported_params(s)) if eng == ENGINE_AUDIO8 else set()
        extra = {k: v for k, v in merged.items() if k in allowed}
        # pitch/volume 是 Edge 专属；Audio8 传了也不会生效，故不进 extra
        speed = float(merged.get("speed", 1.0) or 1.0)
        pitch_hz = float(merged.get("pitch_hz", 0.0) or 0.0)
        volume = float(merged.get("volume", 1.0))
        if volume is None:
            volume = 1.0

        return EffectiveParams(
            engine=eng,
            language=lang,
            voice_id=voice_id,
            speed=max(0.5, min(2.0, speed)),
            pitch_hz=max(-50.0, min(50.0, pitch_hz)),
            volume=max(0.0, min(1.0, volume)),
            reference_id=reference_id,
            reference_path=reference_path,
            reference_text=reference_text,
            extra=extra,
            profile_id=str((binding or {}).get("profile_id") or ""),
            sources=sources,
        )

    # ── 合成 ──
    async def synthesize(
        self,
        text: str,
        *,
        character_id: str = "",
        overrides: dict[str, Any] | None = None,
        engine: str = "",
        language: str = "",
        use_cache: bool = True,
    ) -> SynthResult:
        """合成一段文本，返回音频 + 溯源信息。

        回退链：主引擎失败（可重试类错误）→ 依配置回退 Edge。
        参数类错误（4xx / 非法 voice）不回退：换引擎只会换个音色继续错。
        """
        clean = " ".join((text or "").split())
        if not clean:
            raise VoiceEngineError("文本为空", retryable=False)
        if len(clean) > _MAX_TEXT_CHARS:
            raise VoiceEngineError(
                f"文本过长（{len(clean)} 字，上限 {_MAX_TEXT_CHARS}）", retryable=False
            )

        params = self.resolve_params(
            character_id=character_id,
            overrides=overrides,
            engine=engine,
            language=language,
        )
        # 方案 E「仅游戏原声 / 静音」的语义就是不合成新语音。它 engine 字段填 edge 只是
        # 为了能力查询有东西可显示，若照它去调 Edge 就会"选了静音却有人说话"。
        # 本次请求显式指定引擎（面板试听/诊断）时仍然放行——那是用户明确要听音色。
        if not (engine or "").strip() and self.effective_plan().id == "clip_only":
            raise VoiceEngineError(
                "当前方案为「仅游戏原声 / 静音」，不合成新语音；"
                "如需合成请在合成参数页改用其他方案",
                retryable=False,
            )
        req = SynthRequest(
            text=clean,
            voice_id=params.voice_id,
            speed=params.speed,
            pitch=params.pitch_hz,
            volume=params.volume,
            language=params.language,
            reference_path=params.reference_path,
            reference_text=params.reference_text,
            extra=params.extra,
        )
        cache_key = self._cache_key(req, params)
        if use_cache:
            cached = self._cache_get(cache_key, params)
            if cached is not None:
                logger.debug("声音中心缓存命中：%s…", clean[:24])
                return cached

        chain = self._engine_chain(params.engine)
        last_error: Exception | None = None
        epoch = self._interrupt_epoch
        for idx, name in enumerate(chain):
            eng = self.registry.get(name)
            if eng is None or not eng.available():
                last_error = VoiceEngineError(f"引擎 {name} 不可用", retryable=True)
                continue
            # 排队期间用户点了"停止" → 直接放弃，不浪费一次显存推理
            if self._interrupt_epoch != epoch:
                raise VoiceEngineError("已被用户停止", retryable=False)
            try:
                result = await eng.synthesize(req)
            except VoiceEngineError as exc:
                last_error = exc
                logger.warning("声音中心：引擎 %s 失败（%s），%s",
                               name, exc, "尝试回退" if idx + 1 < len(chain) else "无可用回退")
                if not exc.retryable:
                    raise
                # 这次失败很可能就是用户点"停止"引起的（推理被我方叫停）。
                # 此时绝不能落到回退链——用户等的是"停下来"，
                # 不是换个人接着说话。
                if self._interrupt_epoch != epoch:
                    raise VoiceEngineError("已被用户停止", retryable=False) from exc
                continue
            except Exception as exc:  # noqa: BLE001
                last_error = exc
                logger.warning("声音中心：引擎 %s 未预期异常：%s", name, exc)
                continue
            if idx > 0:
                result = SynthResult(
                    audio=result.audio,
                    media_type=result.media_type,
                    engine=result.engine,
                    voice_id=result.voice_id,
                    params=result.params,
                    elapsed_ms=result.elapsed_ms,
                    fallback=True,
                    fallback_reason=f"{chain[0]} 失败后回退（{last_error}）",
                )
            if use_cache:
                self._cache_put(cache_key, result)
            return result

        raise VoiceEngineError(
            f"全部引擎均失败：{last_error}" if last_error else "没有可用 TTS 引擎",
            retryable=True,
        )

    def _engine_chain(self, primary: str) -> list[str]:
        """本次实际尝试顺序。

        与 registry.resolve_chain() 的区别：这里已知本次解析出的主引擎，
        回退目标固定为 Edge（且受 voice_fallback_edge 控制）。
        """
        chain = [primary]
        fallback_on = self.effective_fallback()
        if primary == ENGINE_AUDIO8 and fallback_on:
            chain.append(ENGINE_EDGE)
        return chain

    # ── 能力/诊断 ──
    def capabilities(self) -> dict[str, Any]:
        s = self.settings
        plan = self.effective_plan()
        return {
            "engines": self.registry.capabilities(),
            "configured_engine": self.effective_engine(),
            "fallback_edge": self.effective_fallback(),
            "language": self.effective_language(),
            # 面板据此渲染语言下拉：只给允许的语言，不做"能选但选了不生效"的下拉。
            "languages": list(allowed_languages(s)),
            # 原声可切换的语言 = 磁盘上真有素材的那些，与合成语言无关。
            # 面板的原声页与"配音语言"筛选读这个，不要读 languages
            # （否则只启用英文合成时，中配原声的切换会被一起关掉）。
            "clip_languages": self.clip_languages(),
            "runtime": self.runtime_settings(),
            "plan": {
                "id": plan.id,
                "label": plan.label,
                "description": plan.description,
                "engine": plan.engine,
                "prefer_clip": plan.prefer_clip,
                "allow_clone": plan.allow_clone,
            },
            "plans": [
                {
                    "id": p.id,
                    "label": p.label,
                    "description": p.description,
                    "engine": p.engine,
                    "prefer_clip": p.prefer_clip,
                    "allow_clone": p.allow_clone,
                }
                for p in VOICE_PLANS.values()
            ],
            "limits": {
                "max_text_chars": _MAX_TEXT_CHARS,
                "ref_max_bytes": getattr(s, "voice_ref_max_bytes", 0),
                "ref_min_sec": getattr(s, "voice_ref_min_sec", 3.0),
                "ref_max_sec": getattr(s, "voice_ref_max_sec", 60.0),
            },
            "tts_backend_enabled": bool(getattr(s, "tts_backend_enabled", False)),
        }

    async def audio8_status(self) -> dict[str, Any]:
        """诊断页用：服务在线探测 + 队列/并发/进程信息。"""
        eng = self.registry.audio8
        probe = await eng.probe()
        return {
            "probe": probe,
            "base_url": eng.base_url,
            "endpoint": eng.endpoint() if eng.base_url else "",
            "model": getattr(self.settings, "voice_audio8_model", ""),
            "max_concurrency": int(
                getattr(self.settings, "voice_audio8_max_concurrency", 1)
            ),
            "streaming": False,
            "supported_params": list(audio8_supported_params(self.settings)),
            "process": self.audio8_process.status(),
            "process_note": self.audio8_process.rusage_note(),
            "cache": self.cache_stats(),
            "runtime": self.runtime_settings(),
            "interrupt_epoch": self._interrupt_epoch,
        }

    # ── 原声库（游戏角色原配音统一管理）──
    def clip_languages(self) -> list[str]:
        """原声库里实际存在配音的语言（供桌面宠物/QQ 切换与面板筛选）。

        与 `allowed_languages()`（合成语言）刻意分开：合成只出英文，不代表
        用户不能听中文原声。两件事共用一个开关的后果是"点了中/EN 切换没反应"。
        """
        found: set[str] = set()
        for lib in self.list_clip_characters():
            for lang in lib.get("langs") or []:
                found.add(str(lang))
        return [lang for lang in _ALL_LANGUAGES if lang in found]

    def list_clip_characters(self) -> list[dict]:
        """扫描 frontend/assets/voice/*/manifest.json，列出可用原声库。

        只读目录 + 读 manifest 顶层（不加载全部 clip 明细），面板先显示目录，
        点进某个角色再加载细分内容——manifest 有 60KB+，一次全发会拖慢面板。
        """
        root = _voice_assets_root()
        out: list[dict] = []
        if root is None or not root.is_dir():
            return out
        for child in sorted(root.iterdir()):
            manifest = child / "manifest.json"
            if not child.is_dir() or not manifest.is_file():
                continue
            try:
                import json

                raw = json.loads(manifest.read_text(encoding="utf-8"))
            except (OSError, ValueError) as exc:
                logger.warning("原声库 manifest 读取失败（%s）：%s", manifest, exc)
                continue
            clips = raw.get("clips") or []
            # 原声库按"磁盘上有什么"统计，不受合成语言收窄影响：
            # 这些是已经录好的真人切片，跟"TTS 该用哪套音色"是两件事。
            # 早先这里跟着 allowed_languages 过滤，结果把桌面宠物与 QQ 的
            # 中英配音切换一起关掉了——用户要的是合成只出英文，不是删掉中文原声。
            langs = [
                lang
                for lang in _ALL_LANGUAGES
                if any(str(c.get("lang")) == lang for c in clips)
            ]
            slots = raw.get("slots") or {}
            out.append(
                {
                    "character": str(raw.get("character") or child.name),
                    "dir": child.name,
                    "version": raw.get("version"),
                    "source": raw.get("source") or {},
                    "clip_count": len(clips),
                    "langs": langs,
                    "slot_count": len(slots),
                    "slots": sorted(str(s) for s in slots),
                    "manifest": str(manifest),
                }
            )
        return out

    def clip_detail(self, character: str, *, lang: str = "", slot: str = "") -> dict:
        """某个角色原声库的明细（可先按 lang/slot 过滤）。

        直接返回文件的可播放相对 URL（/assets/voice/<dir>/<file>），
        前端用 <audio> 就能试听，不需要额外代理接口。
        """
        from .clip_store import ClipStore

        root = _voice_assets_root()
        if root is None:
            raise ValueError("原声库目录不存在")
        safe = _safe_character_dir(character)
        manifest = root / safe / "manifest.json"
        if not manifest.is_file():
            raise ValueError(f"原声库不存在：{character}")
        store = ClipStore(manifest)
        # 原声库按磁盘实际情况列出，不受合成语言收窄影响（见 list_clip_characters）。
        # 空 lang 表示"全部语言"。
        present_langs = tuple(
            lang for lang in _ALL_LANGUAGES
            if any(c.lang == lang for c in store.clips.values())
        )
        want_lang = (lang or "").strip().lower()
        if want_lang and want_lang not in present_langs:
            raise ValueError(
                f"该原声库没有 {want_lang} 配音"
                f"（现有：{', '.join(present_langs) or '无'}）"
            )
        active_langs = present_langs if not want_lang else (want_lang,)
        want_slot = (slot or "").strip()
        slot_ids: set[str] = set()
        if want_slot:
            slot_ids = set(store.slots.get(want_slot, []))
        items: list[dict] = []
        for cid, entry in store.clips.items():
            if entry.lang not in active_langs:
                continue
            if want_slot and cid not in slot_ids:
                continue
            items.append(
                {
                    "id": entry.id,
                    "lang": entry.lang,
                    "file": entry.file,
                    "url": f"/assets/voice/{safe}/{entry.file}",
                    "dur": round(entry.dur, 2),
                    "subtitle": entry.subtitle,
                    "slots": [s for s, ids in store.slots.items() if cid in ids],
                }
            )
        return {
            "character": store.character,
            "slot": want_slot,
            "lang": want_lang,
            "langs": list(active_langs),
            "total": len([c for c in store.clips.values() if c.lang in active_langs]),
            "returned": len(items),
            "slots": {s: len([cid for cid in ids if store.clips[cid].lang in active_langs])
                      for s, ids in store.slots.items()},
            "clips": items,
        }

    # ── 磁盘缓存 ──
    def _cache_key(self, req: SynthRequest, params: EffectiveParams) -> str:
        """缓存键：模型身份 + 参考音频摘要 + 全部生效参数 + 文本。

        为什么必须含模型身份：换模型（或换 revision）后音色全变，若键里没有
        模型，"升级后还是老声音"会成为极难排查的问题。
        """
        s = self.settings
        model_identity = "|".join(
            [
                str(params.engine),
                str(getattr(s, "voice_audio8_model", "")),
                str(getattr(s, "voice_audio8_response_format", "")),
                # 参数映射会改变服务端行为（同一声音用不同字段可能落到不同分支）
                str(getattr(s, "voice_audio8_param_map", "")),
            ]
        )
        ref_digest = ""
        if req.reference_path:
            meta = self.profiles.get_reference_meta(params.reference_id) if params.reference_id else None
            if meta and meta.get("sha256"):
                ref_digest = str(meta["sha256"])
            else:
                # 没有 meta（手工放置的文件）时退化为路径 + 文件大小，仍能区分不同素材
                try:
                    st = Path(req.reference_path).stat()
                    ref_digest = f"{req.reference_path}:{st.st_size}"
                except OSError:
                    ref_digest = req.reference_path
        blob = repr(
            {
                "model": model_identity,
                "params": params.cache_fingerprint(),
                "ref": ref_digest,
                "text": req.text,
            }
        )
        return hashlib.sha256(blob.encode("utf-8")).hexdigest()

    def _cache_path(self, key: str, media_type: str) -> Path:
        ext = {
            "audio/mpeg": ".mp3",
            "audio/wav": ".wav",
            "audio/ogg": ".ogg",
            "audio/flac": ".flac",
        }.get(media_type, ".bin")
        return self.profiles.cache_dir / f"{key}{ext}"

    def _load_cache_index(self) -> None:
        """启动时扫一遍缓存目录，重建索引与容量统计。

        只索引文件不校验内容：缓存是可丢的（丢了就重新合成），校验成本不值得。
        """
        try:
            files = list(self.profiles.cache_dir.glob("*"))
        except OSError:
            return
        total = 0
        for f in files:
            if not f.is_file() or f.suffix == ".tmp":
                continue
            try:
                size = f.stat().st_size
            except OSError:
                continue
            self._cache_index[f.stem] = f
            total += size
        self._cache_bytes = total

    def _cache_get(self, key: str, params: EffectiveParams) -> SynthResult | None:
        path = self._cache_index.get(key)
        if path is None:
            return None
        try:
            audio = path.read_bytes()
            # 顺手更新 mtime：LRU 淘汰依据（不 touch 会退化成 FIFO，把热数据淘汰掉）
            path.touch()
        except OSError:
            self._cache_index.pop(key, None)
            return None
        if not audio:
            return None
        media_type = {
            ".mp3": "audio/mpeg",
            ".wav": "audio/wav",
            ".ogg": "audio/ogg",
            ".flac": "audio/flac",
        }.get(path.suffix, "application/octet-stream")
        # 溯源信息不能因为走了缓存就丢掉：缓存键里本来就含引擎/档案/参考音频摘要，
        # 所以按当前 params 重建出来的"谁的声音"与当初合成时是同一份。
        # （之前这里硬写 engine="cache"、voice_id=""，面板对重复播放的句子就
        #   显示不出用的是克隆还是默认音色，看起来像"绑定失效了"。）
        return SynthResult(
            audio=audio,
            media_type=media_type,
            engine=params.engine,
            voice_id=_voice_label(params, self.settings),
            params={
                "speed": params.speed,
                "pitch_hz": params.pitch_hz,
                "volume": params.volume,
                "language": params.language,
                "reference": bool(params.reference_path),
                "cached": True,
            },
            elapsed_ms=0,
        )

    def _cache_put(self, key: str, result: SynthResult) -> None:
        path = self._cache_path(key, result.media_type)
        try:
            tmp = path.with_suffix(path.suffix + ".tmp")
            tmp.write_bytes(result.audio)
            tmp.replace(path)
        except OSError as exc:
            logger.debug("声音中心：缓存写入失败（忽略）：%s", exc)
            return
        self._cache_index[key] = path
        self._cache_bytes += len(result.audio)
        self._evict_if_needed()

    def _evict_if_needed(self) -> None:
        limit = int(getattr(self.settings, "voice_cache_max_bytes", 512 * 1024 * 1024))
        if self._cache_bytes <= limit:
            return
        # 按 mtime 从旧到新淘汰（_cache_get 会 touch，所以这是 LRU 而非 FIFO）
        entries: list[tuple[float, str, Path]] = []
        for key, path in self._cache_index.items():
            try:
                entries.append((path.stat().st_mtime, key, path))
            except OSError:
                self._cache_index.pop(key, None)
        entries.sort()
        for _, key, path in entries:
            if self._cache_bytes <= limit:
                break
            try:
                size = path.stat().st_size
                path.unlink()
                self._cache_bytes -= size
            except OSError:
                pass
            self._cache_index.pop(key, None)

    def cache_stats(self) -> dict[str, Any]:
        return {
            "entries": len(self._cache_index),
            "bytes": self._cache_bytes,
            "limit_bytes": int(
                getattr(self.settings, "voice_cache_max_bytes", 512 * 1024 * 1024)
            ),
            "dir": str(self.profiles.cache_dir),
        }

    def clear_cache(self) -> int:
        """清空磁盘缓存，返回删除条数。"""
        removed = 0
        for key, path in list(self._cache_index.items()):
            try:
                if path.is_file():
                    path.unlink()
                    removed += 1
            except OSError:
                pass
            self._cache_index.pop(key, None)
        self._cache_bytes = 0
        return removed
