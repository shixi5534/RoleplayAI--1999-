"""引擎路由规则表测试：**打表**覆盖 5 方案 × 3 引擎配置的期望路由。

为什么用打表而不是逐个断言：
规则表的全部价值在于"加一个方案 = 加一行规则"。如果测试只覆盖当前生产配置
（audio8 + fallback_edge=false），那么其余 14 种组合的实际行为就没人知道了，
重构一次就漂一次。这张表是可执行的契约：改规则必须改这里，改这里必须先想清楚。

（表里 5×3 = 15 组 × 关键变体；标 * 的行是多出来的边界变体。）
"""
from __future__ import annotations

import pytest

from roleplay.core.voice.router import (
    ROUTE_RULES,
    VOICE_PLANS,
    RouteInput,
    build_chain,
    resolve,
    resolve_plan_value,
)

PLANS = ("audio8_clone", "clip_first", "audio8_preset", "edge_light", "clip_only")
CONFIGURED = ("audio8", "edge", "auto")


def _inp(plan: str, configured: str, **kw) -> RouteInput:
    return RouteInput(
        plan=VOICE_PLANS[plan],
        configured_engine=configured,
        audio8_configured=kw.get("audio8_configured", True),
        fallback_edge=kw.get("fallback_edge", False),
        explicit_engine=kw.get("explicit_engine", ""),
        profile_engine=kw.get("profile_engine", ""),
    )


# (plan, configured, extra, 期望引擎, 期望是否允许合成, 期望命中的规则)
EXPECTED: tuple[tuple[str, str, dict, str, bool, str], ...] = (
    # ── configured=audio8：生产配置，5 个方案 ──
    ("audio8_clone", "audio8", {}, "audio8", True, "plan-default"),
    ("clip_first", "audio8", {}, "audio8", True, "plan-default"),
    ("audio8_preset", "audio8", {}, "audio8", True, "plan-default"),
    ("edge_light", "audio8", {}, "edge", True, "plan-default"),
    ("clip_only", "audio8", {}, "edge", False, "plan-clip-only"),
    # ── configured=edge：零回归总闸，任何方案都不许打 GPU ──
    ("audio8_clone", "edge", {}, "edge", True, "global-edge-gate"),
    ("clip_first", "edge", {}, "edge", True, "global-edge-gate"),
    ("audio8_preset", "edge", {}, "edge", True, "global-edge-gate"),
    ("edge_light", "edge", {}, "edge", True, "plan-default"),
    ("clip_only", "edge", {}, "edge", False, "plan-clip-only"),
    # ── configured=auto ──
    ("audio8_clone", "auto", {}, "audio8", True, "plan-default"),
    ("clip_first", "auto", {}, "audio8", True, "plan-default"),
    ("audio8_preset", "auto", {}, "audio8", True, "plan-default"),
    ("edge_light", "auto", {}, "edge", True, "plan-default"),
    ("clip_only", "auto", {}, "edge", False, "plan-clip-only"),
    # auto + Audio8 未配置 → 退回 Edge（只判配置成形，不发网络请求）
    ("audio8_clone", "auto", {"audio8_configured": False}, "edge", True,
     "auto-audio8-unconfigured"),
    # ── 边界变体 ──
    # 显式请求优先于一切（包括 clip_only 的静音语义：面板试听要能出声）
    ("clip_only", "audio8", {"explicit_engine": "audio8"}, "audio8", True,
     "explicit-request"),
    ("clip_only", "audio8", {"explicit_engine": "edge"}, "edge", True,
     "explicit-request"),
    # 显式请求连总闸都能越过（诊断页要在 voice_engine=edge 时也能测 Audio8）
    ("audio8_clone", "edge", {"explicit_engine": "audio8"}, "audio8", True,
     "explicit-request"),
    # 方案 D/E 压制档案里的 audio8（用户选免 GPU 方案通常因为显存被占）
    ("edge_light", "audio8", {"profile_engine": "audio8"}, "edge", True,
     "plan-forces-nogpu"),
    ("clip_only", "audio8", {"profile_engine": "audio8"}, "edge", False,
     "plan-clip-only"),
    # 档案声明高于方案预设（切换方案不该冲掉角色绑定）
    ("audio8_clone", "audio8", {"profile_engine": "edge"}, "edge", True,
     "profile-engine"),
    # auto 下档案要 edge 就 edge（没被 auto 分支截走）
    ("audio8_clone", "auto", {"profile_engine": "edge"}, "edge", True,
     "profile-engine"),
)


@pytest.mark.parametrize(
    "plan,configured,extra,expect_engine,expect_synth,expect_rule",
    EXPECTED,
    ids=[f"{p}-{c}-{i}" for p, c, i, *_ in EXPECTED],
)
def test_route_table(
    plan, configured, extra, expect_engine, expect_synth, expect_rule
) -> None:
    decision = resolve(_inp(plan, configured, **extra))
    assert decision.engine == expect_engine
    assert decision.allow_synthesis is expect_synth
    assert decision.rule == expect_rule
    # 每条规则都必须有"为什么"：note 为空说明理由还留在某处注释里没搬进数据
    assert decision.note.strip()


def test_full_matrix_is_covered() -> None:
    """5 方案 × 3 引擎配置的组合必须全部出现在打表里。

    这条防的是"表悄悄少了行"：少一行不会有任何红字，只会让某组配置的行为
    无人守护——这正是改造前 158 行 if/else 的状态。
    """
    covered = {(p, c) for p, c, *_ in EXPECTED}
    for plan in PLANS:
        for configured in CONFIGURED:
            assert (plan, configured) in covered, f"缺少组合 {plan} × {configured}"


def test_production_config_routes_to_audio8_without_fallback() -> None:
    """生产配置（engine=audio8 / plan=audio8_clone / fallback_edge=false）。

    Edge 在这套配置下是死代码，回退链必须只有 Audio8 一项——
    悄悄带上 Edge 就等于给"克隆没生效"准备了一个掩盖方案。
    """
    decision = resolve(_inp("audio8_clone", "audio8", fallback_edge=False))
    assert decision.chain == ("audio8",)
    assert decision.fallback_enabled() is False


def test_fallback_chain_only_audio8_to_edge() -> None:
    """回退链唯一实现：Audio8 可回退到 Edge，Edge 不回退到任何东西。"""
    assert build_chain("audio8", fallback_edge=True) == ("audio8", "edge")
    assert build_chain("audio8", fallback_edge=False) == ("audio8",)
    assert build_chain("edge", fallback_edge=True) == ("edge",)


def test_escape_hatch_kept_when_fallback_enabled() -> None:
    """Edge 必须保留为逃生舱：显存被占 / 服务没起时这是唯一出路。"""
    decision = resolve(_inp("audio8_clone", "audio8", fallback_edge=True))
    assert decision.chain == ("audio8", "edge")


def test_rules_have_stable_priority_order() -> None:
    """顺序即优先级。改动顺序必须是有意的，不能顺手拖一下。"""
    assert [r.name for r in ROUTE_RULES] == [
        "plan-clip-only",
        "explicit-request",
        "plan-forces-nogpu",
        "global-edge-gate",
        "auto-audio8-unconfigured",
        "profile-engine",
        "plan-default",
    ]


def test_last_rule_is_total() -> None:
    """最后一条规则必须恒真：否则 resolve 会抛 AssertionError（当场炸而非静默）。"""
    last = ROUTE_RULES[-1]
    # 用最"空"的输入验证兜底：没有显式引擎、没有档案、Audio8 未配置
    probe = RouteInput(plan=VOICE_PLANS["audio8_clone"], configured_engine="edge")
    assert last.when(probe) is True


def test_unknown_plan_falls_back_to_default() -> None:
    """配置写错不该把语音整体打挂。"""
    assert resolve_plan_value("not_a_plan").id == "audio8_clone"
    assert resolve_plan_value("").id == "audio8_clone"


def test_describe_exposes_notes_for_panel() -> None:
    """面板/诊断要能显示"为什么这次用了这个引擎"，因此理由必须可导出。"""
    rows = describe_rows()
    assert len(rows) == len(ROUTE_RULES)
    assert all(row["note"] for row in rows)


def describe_rows():
    from roleplay.core.voice.router import describe

    return describe()


# ── 参数合并（与路由同属"这次算出什么"） ──


def _svc(tmp_path, **overrides):
    from roleplay.config import Settings
    from roleplay.core.voice.service import VoiceService

    base = dict(
        tts_backend_enabled=True,
        voice_data_dir=str(tmp_path / "voice"),
        voice_engine="audio8",
        voice_language="en",
        voice_plan="audio8_clone",
        voice_audio8_base_url="http://127.0.0.1:9",
    )
    base.update(overrides)
    return VoiceService(Settings(**base))


def test_volume_zero_is_silence_not_full_volume(tmp_path) -> None:
    """回归：volume=0.0 是合法取值（静音），不能被 `or 1.0` 悄悄改成满音量。

    这类"默认值兜底写错方向"的 bug 完全静默：用户把音量拉到 0，结果和拉到
    100 一样响，只会怀疑滑块坏了。
    """
    params = _svc(tmp_path).resolve_params(overrides={"volume": 0.0})
    assert params.volume == 0.0


def test_speed_and_pitch_still_clamped(tmp_path) -> None:
    """值域钳制不能因为拆函数而丢（越界值会直接进引擎参数）。"""
    params = _svc(tmp_path).resolve_params(
        overrides={"speed": 99, "pitch_hz": -999, "volume": 5}
    )
    assert params.speed == 2.0
    assert params.pitch_hz == -50.0
    assert params.volume == 1.0


def test_sources_record_which_layer_won(tmp_path) -> None:
    """面板要显示"这个值哪来的"：三层优先级必须如实记录来源。"""
    svc = _svc(tmp_path)
    prof = svc.profiles.save_profile(
        {"name": "甲", "engine": "audio8", "params": {"speed": 1.1}}
    )
    svc.profiles.save_binding("bob", profile_id=prof["id"], overrides={"speed": 1.5})
    params = svc.resolve_params(character_id="bob", overrides={"speed": 1.9})
    assert params.speed == 1.9
    assert params.sources["params"] == "本次请求"
    # 去掉本次覆盖后，绑定覆盖应当赢回来
    assert svc.resolve_params(character_id="bob").sources["params"] == "角色绑定覆盖"
