"""通道默认种子（首次启动勾选）的语义测试。

背景：这是重构中实测踩到的真实矛盾——`ROLEPLAY_PLOT_GRAPH_ENABLED=false` 时
plot_graph 未装配（available=False），但默认种子仍把它列进 enabled，
面板于是显示「已勾选但不可用」，用户既不知道改 .env 还是跑构建脚本。

本测试守住三条语义：
  1. 种子只勾**当前可用**的通道（勾选=意图，可用=事实，首次启动没有意图就按事实）
  2. web **永不自动勾选**（每轮真实网络请求 + 写库，属隐私与性能边界）
  3. 用户已有选择（channels.json 存在）时，种子**绝不覆盖**
"""
from __future__ import annotations

import json

import pytest

from roleplay.core.knowledge.registry import ChannelRegistry


class _FakeChannel:
    """最小通道替身：只提供 describe 所需的 name/label/kind/enabled/note。"""

    def __init__(self, name: str, *, usable: bool) -> None:
        self.name = name
        self.label = name
        self.kind = "vector"
        self._usable = usable

    def enabled(self) -> bool:
        return self._usable

    def note(self) -> str:
        return "" if self._usable else f"{self.name} 未构建"

    def describe(self, *, enabled: bool):
        from roleplay.core.knowledge.ports import ChannelDescriptor

        available = self.enabled()
        return ChannelDescriptor(
            name=self.name,
            label=self.label,
            kind=self.kind,
            enabled=enabled,
            available=available,
            note="" if available else self.note(),
        )


def _registry(tmp_path, *, existing: list[str] | None = None) -> ChannelRegistry:
    """构造一个带 4 条通道的注册表；existing 非 None 时预写 channels.json。"""
    cfg = tmp_path / "channels.json"
    if existing is not None:
        cfg.write_text(
            json.dumps({"version": 1, "enabled": existing}), encoding="utf-8"
        )
    return ChannelRegistry(config_path=cfg)


def _register(reg: ChannelRegistry, spec: dict[str, bool]) -> None:
    for name, usable in spec.items():
        reg.register(_FakeChannel(name, usable=usable))


def test_seed_only_includes_available(tmp_path):
    """不可用的通道不该被预勾（否则面板显示自相矛盾状态）。"""
    from roleplay.core.knowledge.factory import _seed_enabled

    reg = _registry(tmp_path)
    _register(reg, {"lore_vector": True, "plot_graph": False, "lore_graph": True})

    seeded = _seed_enabled(reg)

    assert "lore_vector" in seeded
    assert "lore_graph" in seeded
    assert "plot_graph" not in seeded, "不可用通道被预勾会让面板显示矛盾状态"


def test_web_never_autoseeded_even_when_available(tmp_path):
    """web 可用也不自动勾：每轮真实网络请求 + 写库，必须用户显式打开。"""
    from roleplay.core.knowledge.factory import _seed_enabled

    reg = _registry(tmp_path)
    _register(reg, {"lore_vector": True, "web": True})

    seeded = _seed_enabled(reg)

    assert "web" not in seeded
    assert "lore_vector" in seeded


def test_lore_vector_always_kept_to_avoid_empty_panel(tmp_path):
    """即便 lore_vector 因故不可用也保留：空面板比「勾了但不可用」更难理解。"""
    from roleplay.core.knowledge.factory import _seed_enabled

    reg = _registry(tmp_path)
    _register(reg, {"lore_vector": False, "lore_graph": False})

    assert _seed_enabled(reg) == ["lore_vector"]


def test_seed_does_not_override_existing_user_choice(tmp_path):
    """用户已保存过选择时，种子绝不覆盖（防「我明明全关了，重启又开了」）。"""
    from roleplay.core.knowledge.factory import _seed_enabled

    # 用户明确只留 compendium
    reg = _registry(tmp_path, existing=["compendium"])
    _register(reg, {"lore_vector": True, "compendium": True})

    assert reg.get_enabled() == ["compendium"]

    reg.apply_default_if_unset(_seed_enabled(reg))

    assert reg.get_enabled() == ["compendium"], "用户的显式选择不能被种子覆盖"


def test_empty_user_choice_is_respected(tmp_path):
    """用户显式全关（空数组）必须尊重——空集 ≠ 未配置。"""
    from roleplay.core.knowledge.factory import _seed_enabled

    reg = _registry(tmp_path, existing=[])
    _register(reg, {"lore_vector": True})

    assert reg.get_enabled() == []

    reg.apply_default_if_unset(_seed_enabled(reg))

    assert reg.get_enabled() == []


def test_apply_default_seeds_when_no_file(tmp_path):
    """无 channels.json（首次启动）时才种入。"""
    reg = _registry(tmp_path)
    _register(reg, {"lore_vector": True, "lore_graph": True})

    reg.apply_default_if_unset(["lore_vector"])

    assert reg.get_enabled() == ["lore_vector"]


def test_seed_order_follows_registration_order(tmp_path):
    """种子顺序 = 注册顺序，不受传入列表顺序影响（前端渲染稳定性）。"""
    from roleplay.core.knowledge.factory import _seed_enabled

    reg = _registry(tmp_path)
    # 故意按「错」顺序注册，验证输出跟注册顺序而不是 spec 的字典序
    _register(reg, {"lore_graph": True, "lore_vector": True})

    seeded = _seed_enabled(reg)

    assert seeded == ["lore_graph", "lore_vector"]
