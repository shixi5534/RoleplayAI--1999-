"""声音中心合成服务：参数合并 + 缓存 + 单槽队列 + 回退链（唯一决策点）。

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

本轮重构后的职责划分（本文件只剩"装配 + 合并"）：
    router.py    这次用哪个引擎（声明式规则表，唯一出口）
    queue.py     单卡串行调度（背压 / 合并 / 排队打点 / barge-in）
    pipeline.py  切句 / 原声优先 / 三段打点
    cache.py     磁盘缓存（按内容寻址 + LRU）
    settings.py  域配置快照
    engines/     引擎实现（逻辑零改动搬出）
这里保留对外 API 不变：`api/voice_center.py` 的 27 条路由依赖这些方法签名。
"""
from __future__ import annotations

import logging
import re
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, AsyncIterator

from ...config import Settings, get_settings
from . import router as voice_router
from .cache import SynthesisCache, reference_digest_from, voice_label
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
from .queue import SynthesisCancelled, SynthesisQueue
from .router import CONFIGURED_ENGINES, VOICE_PLANS, RouteInput, VoicePlan
from .settings import MAX_TEXT_CHARS, VoiceSettings

logger = logging.getLogger(__name__)

# 兼容旧名：`service._MAX_TEXT_CHARS` 曾是模块级常量，外部可能引用过。
_MAX_TEXT_CHARS = MAX_TEXT_CHARS

__all__ = [
    "VOICE_PLANS",
    "_MAX_TEXT_CHARS",
    "EffectiveParams",
    "VoicePlan",
    "VoiceService",
    "resolve_plan",
]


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
    cleaned = (name or "").strip()
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", cleaned):
        raise ValueError(f"非法角色目录名：{name!r}")
    return cleaned


def resolve_plan(settings: Settings) -> VoicePlan:
    """读配置里的方案；非法值回退到推荐方案（不让配置写错把功能整体打挂）。

    保留此函数名：改造前它是 service 的公开辅助函数。实现已搬到 router。
    """
    return voice_router.resolve_plan_value(
        str(getattr(settings, "voice_plan", voice_router.DEFAULT_PLAN_ID) or "")
    )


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
    # 以下为重构新增（都有默认值，不影响既有构造/读取方）：
    # 本次实际尝试顺序（主引擎 + 可选 Edge 逃生舱）
    chain: tuple[str, ...] = ()
    # 是否允许合成：方案 E「仅游戏原声 / 静音」为 False
    allow_synthesis: bool = True
    # 命中的路由规则名（诊断/日志用）
    route_rule: str = ""
    # 命中规则的**理由**与来源（面板要能显示"为什么这次用了这个引擎"）。
    # 只有规则名不够：`plan-default` 这种名字对用户没有意义，
    # 而 `note` 里存着"当初为什么这么定优先级"这一手信息（router.ROUTE_RULES）。
    route_note: str = ""
    route_source: str = ""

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
        self.voice = VoiceSettings.from_settings(self.settings)
        self.registry = EngineRegistry(self.settings)
        self.profiles = VoiceProfileStore(settings=self.settings)
        # 单卡串行调度的唯一入口（改造前散在 Semaphore / wait_for / epoch 三处）
        self.queue = SynthesisQueue(
            slots=self.voice.audio8.max_concurrency,
            max_depth=self.voice.limits.queue_max_depth,
        )
        self.cache = SynthesisCache(
            cache_dir=self.profiles.cache_dir,
            max_bytes=self.voice.limits.cache_max_bytes,
            model_identity={
                "model": self.voice.audio8.model,
                "response_format": self.voice.audio8.response_format,
                "param_map": str(getattr(self.settings, "voice_audio8_param_map", "") or ""),
            },
            reference_digest=lambda params: reference_digest_from(self.profiles, params),
            voice_label_fn=self._voice_label_for,
        )
        # 取消令牌：面板点"停止"时自增。排队中的请求在真正调用引擎前比对令牌，
        # 不一致就直接放弃——单卡串行排队可能长达数十秒，若不能中途放弃，
        # 用户连点几次会排出十几条没人听的合成任务，白占显存。
        self._interrupt_epoch = 0
        # 上一次流式 speak() 的三段打点快照（面板字段；None = 进程起来还没合成过）。
        # 存 dict 而不是 SpeakStats：service 不该为了"给面板看一眼"而 import
        # pipeline 的具体类型（pipeline 是延迟 import 的，这里也一样）。
        self._last_speak_stats: dict[str, Any] | None = None
        self._runtime_path = self.profiles.root / "runtime.json"
        self._runtime = self._load_runtime()
        # 推理服务进程托管（可选；未配置命令时只有状态查询可用）
        from .audio8_process import Audio8Process

        self.audio8_process = Audio8Process(self.settings, self.profiles.root)

    # ── 语音域配置快照 ──
    @property
    def voice_settings(self) -> VoiceSettings:
        """域配置快照（不可变）。改运行期调音不会改这里，见 runtime_settings()。"""
        return self.voice

    def _voice_label_for(self, params: "EffectiveParams") -> str:
        return voice_label(
            params,
            self.voice.audio8.model,
            lambda lang: self.voice.edge.default_voice_for(lang),
        )

    # ── 运行时设置（面板可改，不必编辑 .env 重启） ──
    # 为什么不直接改 .env：Settings 是 frozen 的进程级配置，改它需要重启整个服务
    # （连带 RAG 索引重建）。而这些是"调音"参数，用户会反复切换着听效果，
    # 必须即时生效并跨重启保留，所以落在 data/voice/runtime.json。
    # 优先级：runtime.json > .env。清空 runtime 里的某个键即回落到 .env。
    #
    # **`engine` 已从合法键移出**：走 Audio8 是部署决策（装了 601M 权重、起了推理
    # 进程、显存够不够），不是调音决策。允许面板悄悄切引擎 = 允许显存在用户不知情
    # 时发生转移，这类事必须改 .env 并重启。旧客户端仍可 PUT 这个键，但会被忽略并在
    # 响应里明确告知（不静默吞掉，见 update_runtime）。
    _RUNTIME_KEYS = ("plan", "language", "fallback_edge")
    _DEPLOY_ONLY_KEYS = ("engine",)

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
            # 面板据此把引擎下拉设为"只读/需重启"，而不是给一个改了不生效的假控件
            "engine_source": "env",
            "engine_editable": False,
        }

    def update_runtime(self, patch: dict) -> dict:
        """写入运行时覆盖。传空字符串/None 表示清除该键（回落 .env）。

        `engine` 属于部署决策，只接受但**不落盘**：值非法时明确报错，
        值合法但与当前 `.env` 不一致时在响应里注明"需改 ROLEPLAY_VOICE_ENGINE 并重启"。
        为什么不静默忽略：静默忽略会让面板显示"已切换"而实际没切，
        用户下次遇到音色不对时完全无从下手。
        """
        import json

        notes: list[str] = []
        for key in self._DEPLOY_ONLY_KEYS:
            if key not in patch:
                continue
            value = patch[key]
            if value is None or (isinstance(value, str) and not value.strip()):
                continue
            text = str(value).strip().lower()
            if text not in CONFIGURED_ENGINES:
                raise ValueError(f"不支持的引擎：{text}")
            if text != self.effective_engine():
                notes.append(
                    f"引擎是部署决策，不能在运行时切换：请求 {text}，"
                    f"实际仍为 {self.effective_engine()}。"
                    "要换引擎请改 ROLEPLAY_VOICE_ENGINE 并重启服务"
                )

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
        # 校验：非法方案/语言直接拒绝，避免把不可用的值写进文件后每次都要靠回退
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
        result = self.runtime_settings()
        if notes:
            result["notes"] = notes
        return result

    def effective_engine(self) -> str:
        """全局引擎（部署决策，只来自 .env）。"""
        raw = str(getattr(self.settings, "voice_engine", ENGINE_EDGE) or ENGINE_EDGE)
        raw = raw.strip().lower()
        return raw if raw in CONFIGURED_ENGINES else ENGINE_EDGE

    def effective_plan(self) -> VoicePlan:
        key = str(
            self._runtime.get("plan")
            or getattr(self.settings, "voice_plan", voice_router.DEFAULT_PLAN_ID)
            or ""
        )
        plan = VOICE_PLANS.get(key.strip())
        if plan is None:
            logger.warning("声音中心：未知方案 %r，回退 %s", key, voice_router.DEFAULT_PLAN_ID)
            return VOICE_PLANS[voice_router.DEFAULT_PLAN_ID]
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

    def _is_stale(self, epoch: int) -> bool:
        return self._interrupt_epoch != epoch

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

    # ── 路由（唯一出口） ──
    def route(self, *, engine: str = "", character_id: str = "") -> "voice_router.RouteDecision":
        """解析"这次用哪个引擎"。规则表见 `router.ROUTE_RULES`。

        刻意不接受 `overrides["engine"]`：`overrides` 是**参数**通道（音色/语速），
        引擎只能由 `engine=` 这个显式参数或档案/方案决定。混在一起会让
        "面板传了个 engine 覆盖参数"意外改变显存占用。
        """
        _, profile = self._profile_for(character_id)
        return voice_router.resolve(
            RouteInput(
                plan=self.effective_plan(),
                configured_engine=self.effective_engine(),
                fallback_edge=self.effective_fallback(),
                # 只判配置是否成形，不发网络请求（面板会高频调这个路径）
                audio8_configured=self.registry.audio8.available(),
                explicit_engine=engine or "",
                profile_engine=str((profile or {}).get("engine") or ""),
            )
        )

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

        preview=True：试听场景，允许在没有角色绑定时也用全局方案出声
        （面板要能试听"还没绑定的方案"）。

        引擎决策已全部交给 `router`：这里只做"参数层面的合并"（语言 / 音色 /
        数值 / 参考音频）。改造前这些逻辑与引擎分支交织在一个 158 行函数里，
        加一个方案就要重算整棵树。
        """
        s = self.settings
        plan = self.effective_plan()
        sources: dict[str, str] = {}
        binding, profile = self._profile_for(character_id)
        req = {k: v for k, v in (overrides or {}).items() if v is not None}

        # 引擎：规则表（唯一出口，见 router.ROUTE_RULES）
        decision = self.route(engine=engine, character_id=character_id)
        eng = decision.engine
        sources["engine"] = decision.source

        lang = self._resolve_language(requested=language, profile=profile, sources=sources)
        voice_id = self._resolve_voice_id(
            req=req, profile=profile, engine=eng, language=lang, sources=sources
        )
        merged = self._merge_numeric_params(
            req=req, profile=profile, binding=binding, sources=sources
        )
        reference_id, reference_path, reference_text = self._resolve_reference(
            req=req, plan=plan, profile=profile, sources=sources
        )

        # 高级参数只保留引擎确实支持的键。pitch/volume 是 Edge 专属，
        # Audio8 传了也不会生效，故不进 extra——不给"动了没反应"的假控件。
        allowed = set(audio8_supported_params(s)) if eng == ENGINE_AUDIO8 else set()
        extra = {k: v for k, v in merged.items() if k in allowed}
        speed = float(merged.get("speed", 1.0) or 1.0)
        pitch_hz = float(merged.get("pitch_hz", 0.0) or 0.0)
        # 注意：不能写 `or 1.0`——volume=0.0 是"静音"这个合法取值，
        # `0.0 or 1.0` 会把它悄悄改成满音量。只对 None 兜底。
        raw_volume = merged.get("volume", 1.0)
        volume = 1.0 if raw_volume is None else float(raw_volume)

        return EffectiveParams(
            engine=eng,
            language=lang,
            voice_id=voice_id,
            # 值域钳制与 profiles.normalize_params 保持一致：
            # 无论参数从哪条路径进来（本次请求/档案/绑定），落库前都收进同一范围。
            speed=max(0.5, min(2.0, speed)),
            pitch_hz=max(-50.0, min(50.0, pitch_hz)),
            volume=max(0.0, min(1.0, volume)),
            reference_id=reference_id,
            reference_path=reference_path,
            reference_text=reference_text,
            extra=extra,
            profile_id=str((binding or {}).get("profile_id") or ""),
            sources=sources,
            chain=decision.chain,
            allow_synthesis=decision.allow_synthesis,
            route_rule=decision.rule,
            route_note=decision.note,
            route_source=decision.source,
        )

    def _resolve_language(
        self, *, requested: str, profile: dict | None, sources: dict[str, str]
    ) -> str:
        """语言三层来源都收窄到允许集合。

        为什么必须收窄而不是"记下请求值、下面按它选音色"：面板传 "zh" 而允许
        集合只有 en 时，Edge 会挑中文音色去念英文文本，听起来像"角色突然换了
        个人"，而参数面上完全看不出问题。
        """
        allowed_langs = allowed_languages(self.settings)
        lang = (requested or "").strip().lower()
        if lang in allowed_langs:
            sources["language"] = "本次请求"
            return lang
        if profile and str(profile.get("language") or "") in allowed_langs:
            sources["language"] = "角色档案"
            return str(profile["language"])
        lang = self.effective_language()
        sources["language"] = "全局默认"
        if (requested or "").strip():
            sources["language"] = f"本次请求 {requested!r} 未启用，已改用 {lang}"
        return lang

    def _resolve_voice_id(
        self,
        *,
        req: dict[str, Any],
        profile: dict | None,
        engine: str,
        language: str,
        sources: dict[str, str],
    ) -> str:
        """音色名。

        判断用 **最终生效引擎** 而不是 plan.engine：方案是 audio8 但本次显式要
        Edge 时，按 plan 判会留下空 voice_id，Edge 便退回自己的默认音色（中文
        女声）去念英文，听起来像换了个人。
        """
        if req.get("voice_id"):
            sources["voice_id"] = "本次请求"
            return str(req["voice_id"])
        if profile and profile.get("voice_id"):
            sources["voice_id"] = "角色档案"
            return str(profile["voice_id"])
        if engine == ENGINE_EDGE:
            sources["voice_id"] = "全局默认"
            return self.voice.edge.default_voice_for(language)
        sources["voice_id"] = "引擎默认"
        return ""

    def _merge_numeric_params(
        self,
        *,
        req: dict[str, Any],
        profile: dict | None,
        binding: dict | None,
        sources: dict[str, str],
    ) -> dict[str, Any]:
        """数值参数：角色档案 → 绑定覆盖 → 本次覆盖（后者胜）。

        三层的来源名会被写进 `sources`，面板靠它显示"这个语速是谁定的"——
        少了这条，用户改了绑定没生效时只能靠猜。
        """
        merged: dict[str, Any] = {}
        if profile and profile.get("params"):
            merged.update(profile["params"])
            sources["params"] = "角色档案"
        if binding and binding.get("overrides"):
            merged.update(binding["overrides"])
            sources["params"] = "角色绑定覆盖"
        mine = normalize_params(req)
        if mine:
            merged.update(mine)
            sources["params"] = "本次请求"
        return merged

    def _resolve_reference(
        self,
        *,
        req: dict[str, Any],
        plan: VoicePlan,
        profile: dict | None,
        sources: dict[str, str],
    ) -> tuple[str, str, str]:
        """解析参考音频（零样本克隆素材）。

        参考音频丢了 → **明确降级并记录**，而不是悄悄用通用音色顶替后让用户以为
        克隆还在生效。这是本模块最重要的一条"不静默"约定。
        """
        if not plan.allow_clone:
            # 方案的语义就是"不用克隆"（如纯预设音色 / Edge 轻量）
            return "", "", ""
        reference_id = str(
            req.get("reference_id")
            or (profile.get("reference_id") if profile else "")
            or ""
        ).strip()
        if reference_id:
            sources["reference"] = "本次请求" if req.get("reference_id") else "角色档案"
        reference_path = ""
        reference_text = ""
        if not reference_id:
            return reference_id, reference_path, reference_text

        p = self.profiles.reference_audio_path(reference_id)
        if p is None:
            logger.warning(
                "声音中心：参考音频 %s 缺失，本次按无参考合成（音色会变）", reference_id
            )
            sources["reference"] = "参考音频缺失（已降级）"
            return "", "", ""
        reference_path = str(p)
        meta = self.profiles.get_reference_meta(reference_id)
        if meta:
            reference_text = str(
                req.get("reference_text")
                or (profile.get("reference_text") if profile else "")
                or ""
            ).strip()
        return reference_id, reference_path, reference_text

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

        调度：真正的执行发生在 `queue.SynthesisQueue` 里（单槽、背压、合并）。
        本方法只负责"算参数 → 查缓存 → 交给队列 → 写缓存"。
        """
        clean = " ".join((text or "").split())
        if not clean:
            raise VoiceEngineError("文本为空", retryable=False)
        limit = self.voice.limits.max_text_chars
        if len(clean) > limit:
            raise VoiceEngineError(
                f"文本过长（{len(clean)} 字，上限 {limit}）", retryable=False
            )

        params = self.resolve_params(
            character_id=character_id,
            overrides=overrides,
            engine=engine,
            language=language,
        )
        # 方案 E「仅游戏原声 / 静音」的语义就是不合成新语音（见 router 的
        # plan-clip-only 规则：本次请求显式指定引擎时仍然放行）。
        if not params.allow_synthesis:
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
        cache_key = self.cache.key(req, params)
        if use_cache:
            cached = self.cache.get(cache_key, params)
            if cached is not None:
                logger.debug("声音中心缓存命中：%s…", clean[:24])
                # 缓存命中也记一次打点：面板要显示的三段耗时不能因为"这句以前念过"
                # 就一片空白。这里 synth_ms=0 是**真实值**（确实没跑推理），
                # 配合 notes 里的"缓存命中"才不会被误读成"推理快到 0ms"。
                self._record_single_stats(
                    queue_wait_ms=0, synth_ms=0, notes=["缓存命中（未推理）"]
                )
                return cached

        epoch = self._interrupt_epoch
        job = self.queue.make_job(clean, engine=params.engine, params=params)
        started = time.monotonic()
        try:
            result = await self.queue.submit(
                job,
                epoch=epoch,
                is_stale=self._is_stale,
                work=lambda: self._run_chain(req, params.chain, epoch),
            )
        except VoiceEngineError as exc:
            # 失败也要留一次打点：429（队列满）/ 叫停时，面板上的队列数字恰恰是
            # 用户最需要看的。不留痕会让面板显示上一次**成功**的耗时，
            # 用户会以为这次也成功了却没声音。
            kind = getattr(exc, "error_kind", "")
            self._record_single_stats(
                queue_wait_ms=0,
                synth_ms=0,
                notes=[str(exc)],
                refused=(kind == "queue_full"),
                cancelled=(kind == "cancelled"),
            )
            raise
        total_ms = int((time.monotonic() - started) * 1000)
        synth_ms = int(getattr(result, "elapsed_ms", 0) or 0)
        self._record_single_stats(
            queue_wait_ms=max(0, total_ms - synth_ms),
            synth_ms=synth_ms,
            total_ms=total_ms,
            cached=bool((getattr(result, "params", {}) or {}).get("cached")),
        )
        if use_cache:
            self.cache.put(cache_key, result)
        return result

    def _record_single_stats(
        self,
        *,
        queue_wait_ms: int,
        synth_ms: int,
        total_ms: int | None = None,
        notes: list[str] | None = None,
        cached: bool = False,
        refused: bool = False,
        cancelled: bool = False,
    ) -> None:
        """把一次**单段**合成（`/voice/tts` `/voice/synthesize` 走的路径）记成打点。

        为什么单段路径也要记：浏览器自动朗读用的是 `/voice/tts` → `synthesize()`，
        它**不经过** `SpeechPipeline`，因此原先不会写 `last_stats`。结果是面板的
        「三段耗时」区块对最主流的用法永远显示"还没合成过"——等于这块面板白做。
        这条把两条合成路径统一到同一个观测口径上。

        三段的语义在单段路径下仍然成立：排队等槽位 / 引擎推理 / 首音频（这里等于
        总耗时，因为服务端是一次 POST 返回整段字节，没有真正的流式）。
        """
        total = total_ms if total_ms is not None else queue_wait_ms + synth_ms
        self._last_speak_stats = {
            "chunks": 1,
            "clip_hits": 0,
            "queue_wait_ms": int(queue_wait_ms),
            "synth_ms": int(synth_ms),
            "first_audio_ms": int(total),
            "total_ms": int(total),
            "cancelled": bool(cancelled),
            "refused": bool(refused),
            "notes": list(notes or (["缓存命中（未推理）"] if cached else [])),
        }

    async def _run_chain(
        self, req: SynthRequest, chain: tuple[str, ...], epoch: int
    ) -> SynthResult:
        """按回退链依次尝试引擎（在队列槽位内执行）。"""
        last_error: Exception | None = None
        for idx, name in enumerate(chain):
            eng = self.registry.get(name)
            if eng is None or not eng.available():
                last_error = VoiceEngineError(f"引擎 {name} 不可用", retryable=True)
                continue
            # 排队期间用户点了"停止" → 直接放弃，不浪费一次显存推理
            if self._is_stale(epoch):
                raise SynthesisCancelled("已被用户停止")
            try:
                result = await eng.synthesize(req)
            except VoiceEngineError as exc:
                last_error = exc
                logger.warning(
                    "声音中心：引擎 %s 失败（%s），%s",
                    name,
                    exc,
                    "尝试回退" if idx + 1 < len(chain) else "无可用回退",
                )
                if not exc.retryable:
                    raise
                # 这次失败很可能就是用户点"停止"引起的（推理被我方叫停）。
                # 此时绝不能落到回退链——用户等的是"停下来"，
                # 不是换个人接着说话。
                if self._is_stale(epoch):
                    raise SynthesisCancelled("已被用户停止") from exc
                continue
            except Exception as exc:  # noqa: BLE001
                last_error = exc
                logger.warning("声音中心：引擎 %s 未预期异常：%s", name, exc)
                continue
            if idx > 0:
                return SynthResult(
                    audio=result.audio,
                    media_type=result.media_type,
                    engine=result.engine,
                    voice_id=result.voice_id,
                    params=result.params,
                    elapsed_ms=result.elapsed_ms,
                    fallback=True,
                    fallback_reason=f"{chain[0]} 失败后回退（{last_error}）",
                )
            return result

        # 全部引擎失败：除了抛出（前端会弹 toast），还要上报给 /health。
        #
        # 为什么必须上报（2026-12-09 实测）：Audio8 服务没启动时，
        # `/voice/tts` 恒返回 503「全部引擎均失败」，但 `/health` 一直是
        # `degraded_total=0`——语音挂掉这件事**在运维面上完全不可见**。
        # 这就是 degrade 模块存在的意义（见 core/degrade.py 的模块 docstring：
        # 「故障发生了，但没有可观测的迹象」），语音路径之前是漏网的一处。
        from ..degrade import degrade

        degrade(
            logger,
            "voice.synthesize",
            last_error,
            detail="全部 TTS 引擎失败（检查 ROLEPLAY_VOICE_ENGINE 与推理服务是否已启动）",
            always_log=True,
        )

        raise VoiceEngineError(
            f"全部引擎均失败：{last_error}" if last_error else "没有可用 TTS 引擎",
            retryable=True,
        )

    # ── 流式编排（切句 / 原声优先 / 打点）──
    async def speak(
        self,
        text_iter: AsyncIterator[str],
        *,
        character_id: str = "",
        overrides: dict[str, Any] | None = None,
        engine: str = "",
        language: str = "",
    ) -> AsyncIterator[Any]:
        """把增量文本流变成音频块流（切句 + 单槽排队 + 打点）。

        用途：`prefer_clip` 方案与"边生成边出声"。句级切分是 **TTFA 优化**
        （总时长略增换首音频大幅提前），默认关闭，见 VoiceSettings.segment_by_sentence。
        """
        from .pipeline import SpeechPipeline

        params = self.resolve_params(
            character_id=character_id,
            overrides=overrides,
            engine=engine,
            language=language,
        )
        if not params.allow_synthesis:
            raise VoiceEngineError(
                "当前方案为「仅游戏原声 / 静音」，不合成新语音", retryable=False
            )
        prefer_clip = self.effective_plan().prefer_clip
        # epoch 必须在 speak() **开始**时固定：若在真正调用引擎时才读
        # `self._interrupt_epoch`，用户在排队期间点了停止会让令牌已经前进，
        # `_is_stale(epoch)` 反而判成"没被叫停"——barge-in 直接失效，
        # 用户会听到本该停下的句子接着念完。
        epoch = self._interrupt_epoch

        def synth_one(sentence: str) -> Any:
            req = SynthRequest(
                text=sentence,
                voice_id=params.voice_id,
                speed=params.speed,
                pitch=params.pitch_hz,
                volume=params.volume,
                language=params.language,
                reference_path=params.reference_path,
                reference_text=params.reference_text,
                extra=params.extra,
            )
            cache_key = self.cache.key(req, params)
            cached = self.cache.get(cache_key, params)
            if cached is not None:
                return _ready(cached)

            async def _do() -> SynthResult:
                result = await self._run_chain(req, params.chain, epoch)
                self.cache.put(cache_key, result)
                return result

            return _do()

        pipeline = SpeechPipeline(
            queue=self.queue,
            synth_fn=synth_one,
            clip_fn=self._clip_lookup() if prefer_clip else None,
            segment_by_sentence=self.voice.segment_by_sentence,
            engine_fingerprint=lambda: params.engine,
        )
        try:
            async for chunk in pipeline.speak(
                text_iter,
                epoch=epoch,
                is_stale=self._is_stale,
                prefer_clip=prefer_clip,
            ):
                yield chunk
        finally:
            # 无论正常跑完、被叫停、还是调用方放弃生成器（SSE 断开 / 提前 break），
            # 都把打点抄到实例上供 capabilities.last_stats 读取。
            # 必须放在 finally 里：pipeline 自己已经在 finally 落盘了真实统计，
            # 若这里只在正常路径抄，中断后面板会一直显示**上上次**的数字。
            self._last_speak_stats = pipeline.last_stats.as_dict()

    def _clip_lookup(self):
        """原声库零 GPU 查询回调（`prefer_clip` 方案用）。

        命中判据刻意保守：只用**整句完全相等**去匹配切片字幕。原因：
        语音切片是游戏里已经录好的人声，把一句新台词"近似匹配"到一句意思不同
        的原声上，比不出声更糟（用户会听到一句答非所问的话）。
        真正需要模糊匹配时应由 emotion/slot 判定层决定，不在这一层猜。
        """
        from .clip_store import ClipStore

        root = _voice_assets_root()
        if root is None:
            return None
        indexes: dict[str, dict[str, Any]] = {}

        def lookup(sentence: str) -> SynthResult | None:
            target = (sentence or "").strip()
            if not target:
                return None
            lang = self.effective_language()
            for manifest in sorted(root.glob("*/manifest.json")):
                key = str(manifest)
                if key not in indexes:
                    try:
                        store = ClipStore(manifest)
                    except (OSError, ValueError) as exc:
                        logger.debug("原声库加载失败（%s）：%s", manifest, exc)
                        indexes[key] = {}
                        continue
                    by_text: dict[str, Any] = {}
                    for entry in store.clips.values():
                        if entry.lang != lang:
                            continue
                        text = str((entry.subtitle or {}).get(lang) or "").strip()
                        if text and text not in by_text:
                            by_text[text] = entry
                    indexes[key] = {"store": store, "by_text": by_text}
                pack = indexes[key]
                store = pack.get("store")
                entry = (pack.get("by_text") or {}).get(target)
                if store is None or entry is None:
                    continue
                try:
                    audio = store.read_bytes(entry)
                except OSError as exc:
                    logger.debug("原声切片读取失败：%s", exc)
                    continue
                return SynthResult(
                    audio=audio,
                    media_type="audio/mpeg",
                    engine="clip",
                    voice_id=f"clip:{entry.id}",
                    params={"cached": False, "source": "clip"},
                    elapsed_ms=0,
                )
            return None

        return lookup

    # ── 队列视图 ──
    def queue_snapshot(self) -> dict[str, Any]:
        """面板/诊断页的队列视图：depth / inflight / 排队耗时 / 拒绝数。"""
        return self.queue.snapshot().as_dict()

    def route_preview(self, *, character_id: str = "", engine: str = "") -> dict[str, Any]:
        """"现在这一句会用哪个引擎、为什么" —— 面板要显示的那句话。

        为什么单独给一个入口而不是让前端读 `routes` 规则表自己推：
        规则表是 7 条按优先级排列的谓词，"当前命中哪一条"需要结合**实时状态**
        （配置引擎 / 方案 / Audio8 是否成形 / 角色档案）。前端复刻这套推导
        必然与后端漂移，而漂移的表现是"面板说用 Audio8、实际用了 Edge"——
        比不显示更糟。
        """
        decision = self.route(engine=engine, character_id=character_id)
        return {
            "engine": decision.engine,
            "chain": list(decision.chain),
            "allow_synthesis": decision.allow_synthesis,
            "rule": decision.rule,
            "note": decision.note,
            "source": decision.source,
        }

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
                "max_text_chars": self.voice.limits.max_text_chars,
                "ref_max_bytes": self.voice.limits.ref_max_bytes,
                "ref_min_sec": self.voice.limits.ref_min_sec,
                "ref_max_sec": self.voice.limits.ref_max_sec,
                "queue_max_depth": self.voice.limits.queue_max_depth,
            },
            "tts_backend_enabled": bool(getattr(s, "tts_backend_enabled", False)),
            # 路由规则表自描述：面板/诊断可显示"为什么这次用了这个引擎"
            "routes": voice_router.describe(),
            # **当前**会命中哪一条规则（结合实时配置/方案/Audio8 成形状态推导）。
            # 与 routes 的区别：routes 是"全部规则与优先级"（静态表），
            # route 是"此刻这一句会走哪条、理由是什么"。面板两个都要：
            # 前者解释机制，后者解释现象。
            "route": self.route_preview(),
            "queue": self.queue_snapshot(),
            "segment_by_sentence": self.voice.segment_by_sentence,
            # 上一次 speak() 的三段打点（队列/推理/首音频）。
            # 为什么挂在 capabilities 而不是单独端点：面板本来就轮询 capabilities，
            # 再加一个端点意味着两个请求的时序可以错开，读到的排队数与三段耗时
            # 来自不同瞬间——用户看到的数字会自相矛盾。
            "last_stats": self.last_stats(),
        }

    def last_stats(self) -> dict[str, Any]:
        """上一次流式 speak() 的三段打点（没有跑过就返回空统计 + has_run=False）。

        面板用它兑现"显示三段耗时，让用户知道为什么慢"。
        刻意带 `has_run`：全 0 与"还没合成过"在数字上无法区分，
        而它们的含义完全不同（一个是"快到 0ms"，一个是"还没跑过"）。
        """
        stats = self._last_speak_stats
        out = dict(stats) if stats else {}
        out.setdefault("chunks", 0)
        out.setdefault("clip_hits", 0)
        out.setdefault("queue_wait_ms", 0)
        out.setdefault("synth_ms", 0)
        out.setdefault("first_audio_ms", 0)
        out.setdefault("total_ms", 0)
        out.setdefault("cancelled", False)
        out.setdefault("refused", False)
        out.setdefault("notes", [])
        out["has_run"] = bool(stats)
        return out

    async def audio8_status(self) -> dict[str, Any]:
        """诊断页用：服务在线探测 + 队列/并发/进程信息。"""
        eng = self.registry.audio8
        probe = await eng.probe()
        return {
            "probe": probe,
            "base_url": eng.base_url,
            "endpoint": eng.endpoint() if eng.base_url else "",
            "model": self.voice.audio8.model,
            # 单卡串行约束未变：提高这个值不是加速而是 OOM
            "max_concurrency": self.voice.audio8.max_concurrency,
            # 服务端一次 POST 返回整段字节，没有流式能力（不要假设 synthesize_stream）
            "streaming": False,
            "supported_params": list(self.voice.audio8.supported_params),
            "process": self.audio8_process.status(),
            "process_note": self.audio8_process.rusage_note(),
            "cache": self.cache_stats(),
            "runtime": self.runtime_settings(),
            "interrupt_epoch": self._interrupt_epoch,
            "queue": self.queue_snapshot(),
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
            lang
            for lang in _ALL_LANGUAGES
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

    # ── 磁盘缓存（实现在 cache.py，这里保留原方法签名）──
    def _cache_key(self, req: SynthRequest, params: EffectiveParams) -> str:
        return self.cache.key(req, params)

    def _cache_get(self, key: str, params: EffectiveParams) -> SynthResult | None:
        return self.cache.get(key, params)

    def _cache_put(self, key: str, result: SynthResult) -> None:
        self.cache.put(key, result)

    def _cache_path(self, key: str, media_type: str) -> Path:  # 兼容旧调用点
        return self.cache.path_for(key, media_type)

    def _evict_if_needed(self) -> None:  # 兼容旧调用点
        self.cache.evict_if_needed()

    def _load_cache_index(self) -> None:  # 兼容旧调用点
        self.cache.load_index()

    def cache_stats(self) -> dict[str, Any]:
        return self.cache.stats()

    def clear_cache(self) -> int:
        """清空磁盘缓存，返回删除条数。"""
        return self.cache.clear()


async def _ready(result: SynthResult):
    """把一个已就绪的结果包成可 await 的对象（让 pipeline 的回调形状统一）。"""
    return result
