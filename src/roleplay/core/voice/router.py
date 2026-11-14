"""引擎路由：把「这次用哪个引擎 / 要不要合成」从 158 行嵌套 if/else 变成一张规则表。

为什么改：
- 改造前 `service.resolve_params` 用一个 158 行的函数同时回答「引擎 / 语言 / 音色 /
  数值参数 / 参考音频」五件事，每条规则都靠缩进位置表达优先级。加第 6 个方案或换
  引擎时需要重新验算整棵树，而树里绝大多数分支在当前生产配置
  （engine=audio8 + fallback_edge=false）下是不可能状态。
- 更重要的是「为什么」：原代码把每条规则的理由写在注释里，注释不在数据里，就无法
  被测试、无法被面板展示、重构时最先被删掉。这里把理由搬进 `RouteRule.note`——
  **这是本项目最贵的资产**，规则可以改，「为什么」不能丢。

设计约束：
- 每条规则的 `when` 是**纯函数**（只看 `RouteInput`），因此可以参数化打表测试；
- 规则**顺序即优先级**，第一个命中者胜，不再有隐含的缩进语义；
- 本模块不 import `service`：方案（VoicePlan）是路由的输入之一，放在这里才不会有环。
  `service` 反向 re-export `VOICE_PLANS` / `VoicePlan`，保持旧的 import 路径可用。
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

from .engine import ENGINE_AUDIO8, ENGINE_EDGE

# 合法引擎标识（"auto" 只是配置口径，不是引擎实例）
CONFIGURED_ENGINES = (ENGINE_EDGE, ENGINE_AUDIO8, "auto")
REAL_ENGINES = (ENGINE_EDGE, ENGINE_AUDIO8)

# 方案 E 的 id：它的语义是「不合成」，因此路由层要能明确表达"拒绝合成"，
# 而不是给一个引擎名让上层去猜。
PLAN_CLIP_ONLY = "clip_only"


# ---------------------------------------------------------------- 方案预设

@dataclass(frozen=True)
class VoicePlan:
    """一套「声音方案」：决定引擎顺序和原声/合成的偏好。"""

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
        id=PLAN_CLIP_ONLY,
        label="E · 仅游戏原声 / 静音",
        # engine 填 edge 只是为了让能力查询有东西可显示；本方案**不允许合成**，
        # 若照这个字段去调 Edge，用户选了「静音」却听到人声，方案名与行为相反。
        engine=ENGINE_EDGE,
        prefer_clip=True,
        allow_clone=False,
        description="只播游戏里已有的语音切片，不合成新语音。没有匹配切片时保持静音。",
    ),
}

DEFAULT_PLAN_ID = "audio8_clone"


def resolve_plan_value(raw: str) -> VoicePlan:
    """把方案 id 解析成方案；非法值回退默认方案（配置写错不该把功能整体打挂）。"""
    plan = VOICE_PLANS.get((raw or "").strip())
    if plan is None:
        return VOICE_PLANS[DEFAULT_PLAN_ID]
    return plan


# ---------------------------------------------------------------- 路由输入 / 输出

@dataclass(frozen=True)
class RouteInput:
    """一次路由决策的全部输入（纯数据，无副作用，可随时构造做单测）。

    每一项都对应改造前散落在 `resolve_params` 里的一个判断来源：
    本次请求显式指定 / 角色档案声明 / 方案预设 / 全局配置总闸 / Audio8 是否配置。
    """

    plan: VoicePlan
    configured_engine: str = ENGINE_EDGE
    fallback_edge: bool = False
    # Audio8 是否"配置成形"（只判 base_url 等静态条件，不发网络请求）
    audio8_configured: bool = False
    # 本次请求显式指定的引擎（面板试听 / 诊断页 / 脚本点名）
    explicit_engine: str = ""
    # 角色档案里声明的引擎（"这个角色就用这套声音"）
    profile_engine: str = ""


def _norm(value: str) -> str:
    return (value or "").strip().lower()


def _explicit(inp: RouteInput) -> bool:
    return _norm(inp.explicit_engine) in REAL_ENGINES


def _candidate(inp: RouteInput) -> str:
    """优先级：本次请求 > 角色档案 > 方案预设。

    档案高于方案是刻意的：档案是"这个角色就用这套声音"的明确声明，
    若让全局方案反过来覆盖它，切换方案会把所有角色音色一起冲掉。
    """
    if _explicit(inp):
        return _norm(inp.explicit_engine)
    profile = _norm(inp.profile_engine)
    if profile in REAL_ENGINES:
        return profile
    return inp.plan.engine


@dataclass(frozen=True)
class RouteDecision:
    """路由结果 + 命中的规则（`note` 就是面板/日志里该显示的理由）。"""

    engine: str
    chain: tuple[str, ...]
    allow_synthesis: bool
    rule: str
    note: str
    source: str

    def fallback_enabled(self) -> bool:
        return len(self.chain) > 1


@dataclass(frozen=True)
class RouteRule:
    """一条规则：条件（纯函数）+ 结论 + 理由。

    `engine` 可以是常量，也可以是从输入里取值的函数（"用本次请求指定的那个"）。
    """

    name: str
    when: Callable[[RouteInput], bool]
    engine: str | Callable[[RouteInput], str]
    note: str
    source: str | Callable[[RouteInput], str] = ""
    allow_synthesis: bool = True

    def pick_engine(self, inp: RouteInput) -> str:
        return self.engine(inp) if callable(self.engine) else self.engine

    def pick_source(self, inp: RouteInput) -> str:
        return self.source(inp) if callable(self.source) else self.source


# ---------------------------------------------------------------- 规则表
# 顺序 = 优先级，第一个命中的规则生效。改动这张表时请一并更新 tests/test_voice_router.py
# 的期望表：那张表是"配置组合 → 期望路由"的可执行契约。

ROUTE_RULES: tuple[RouteRule, ...] = (
    RouteRule(
        name="plan-clip-only",
        when=lambda i: i.plan.id == PLAN_CLIP_ONLY and not _explicit(i),
        engine=ENGINE_EDGE,
        allow_synthesis=False,
        source=lambda i: f"方案预设({i.plan.id})",
        note=(
            "方案 E「仅游戏原声 / 静音」的语义就是不合成新语音。它 engine 字段填 edge "
            "只是为了能力查询有东西可显示；照它去调 Edge 就会「选了静音却有人说话」。"
            "本次请求显式指定引擎（面板试听/诊断）时放行——那是用户明确要听音色。"
        ),
    ),
    RouteRule(
        name="explicit-request",
        when=_explicit,
        engine=lambda i: _norm(i.explicit_engine),
        source="本次请求",
        note=(
            "本次请求显式指定的引擎优先级最高：试听/诊断/脚本点名时，用户要的就是这一套，"
            "任何方案与总闸都不该覆盖它。"
        ),
    ),
    RouteRule(
        name="plan-forces-nogpu",
        when=lambda i: i.plan.engine == ENGINE_EDGE and _candidate(i) == ENGINE_AUDIO8,
        engine=ENGINE_EDGE,
        source=lambda i: f"方案预设({i.plan.id}) 强制免 GPU",
        note=(
            "方案 D（edge_light）/ E 的语义就是「别用 Audio8」。此时哪怕角色档案写了 audio8 "
            "也压回 Edge——用户选这个方案的理由通常是显存被占，把它当建议而继续抢显存，"
            "方案就形同虚设。"
        ),
    ),
    RouteRule(
        name="global-edge-gate",
        when=lambda i: i.configured_engine == ENGINE_EDGE and _candidate(i) == ENGINE_AUDIO8,
        engine=ENGINE_EDGE,
        source="全局配置(voice_engine=edge) 未启用 Audio8",
        note=(
            "零回归总闸：ROLEPLAY_VOICE_ENGINE 未切到 audio8 时，任何方案都不许把请求打到 "
            "GPU 服务。默认配置下行为必须与接入 Audio8 之前一致，否则用户只是升级了版本，"
            "语音就在没人要求的情况下开始抢显存、变音色。"
        ),
    ),
    RouteRule(
        name="auto-audio8-unconfigured",
        when=lambda i: (
            i.configured_engine == "auto"
            and _candidate(i) == ENGINE_AUDIO8
            and not i.audio8_configured
        ),
        engine=ENGINE_EDGE,
        source="引擎=auto 且 Audio8 未配置，使用 Edge",
        note=(
            "auto 的含义是「有 Audio8 就用，没有就退回 Edge」。只判配置是否成形，"
            "不发网络请求（capabilities 会被面板高频轮询）。真实在线状态由 probe() 负责。"
        ),
    ),
    RouteRule(
        name="profile-engine",
        when=lambda i: _norm(i.profile_engine) in REAL_ENGINES,
        engine=lambda i: _norm(i.profile_engine),
        source="角色档案",
        note="角色档案明确声明了引擎，高于方案预设（见 _candidate 的顺序说明）。",
    ),
    RouteRule(
        name="plan-default",
        when=lambda i: True,
        engine=lambda i: i.plan.engine,
        source=lambda i: f"方案预设({i.plan.id})",
        note="没有更高优先级的来源时，按方案预设的引擎走。这是最常见的路径。",
    ),
)


def build_chain(primary: str, *, fallback_edge: bool) -> tuple[str, ...]:
    """回退链：唯一实现。

    改造前有两份实现（`VoiceService._engine_chain` 与 `EngineRegistry.resolve_chain`），
    一份从"已知主引擎"推、一份从配置重推，语义迟早不一致。这里只保留一份：
    主引擎 + （可选）Edge 逃生舱。

    为什么保底只到 Edge：Audio8 是显存独占方，回退到它自己毫无意义；Edge 是
    「显存被占 / 服务没起」时唯一的逃生舱，但用户明确关掉回退时也绝不偷偷用它——
    回退会换成完全不同的音色，会把「克隆没生效」掩盖成「听起来还行」。
    """
    if primary == ENGINE_AUDIO8 and fallback_edge:
        return (ENGINE_AUDIO8, ENGINE_EDGE)
    return (primary,)


def resolve(inp: RouteInput) -> RouteDecision:
    """按规则表解析一次路由。永不返回 None：最后一条规则是兜底。"""
    for rule in ROUTE_RULES:
        if rule.when(inp):
            engine = rule.pick_engine(inp)
            return RouteDecision(
                engine=engine,
                chain=build_chain(engine, fallback_edge=inp.fallback_edge),
                allow_synthesis=rule.allow_synthesis,
                rule=rule.name,
                note=rule.note,
                source=rule.pick_source(inp),
            )
    # 不可达：最后一条规则恒真。保留 raise 是为了让"规则表被改坏"当场炸掉，
    # 而不是静默返回一个没有理由的引擎。
    raise AssertionError("路由规则表缺少兜底规则")


def describe() -> list[dict[str, str]]:
    """规则表的自描述（诊断页 / 文档用）：让人不读代码也能看到优先级与理由。"""
    return [
        {
            "order": str(idx + 1),
            "rule": rule.name,
            "engine": rule.engine if isinstance(rule.engine, str) else "(取输入)",
            "allow_synthesis": str(rule.allow_synthesis),
            "note": rule.note,
        }
        for idx, rule in enumerate(ROUTE_RULES)
    ]
