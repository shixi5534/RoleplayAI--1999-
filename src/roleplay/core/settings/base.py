"""配置域视图基类 —— 让「谁读什么」从 218 个扁平字段里显形。

为什么要有这一层（设计取舍，先看这段再改）：
    `roleplay.config.Settings` 有 218 个字段，实测其中 162 个**只有 1 个模块读**，
    其中 79 个集中在 `core/knowledge/factory.py`（含 74 处 getattr）、
    31 个集中在 `api/deps.py`。也就是说它是「名义全局、实质按域私有」。

    正确的修法**不是**把 Settings 拆成 7 个独立 pydantic 模型：
      · `roleplay.config` fan-in = 25 个模块；
      · 另有 72 个脚本 `import roleplay.config`；
      · 一次拆模型 = 25 个模块 + 72 个脚本同时改，而收益只是「看起来干净」。
    所以这里是**加法**，不是搬迁：

        Settings（唯一 env 加载面，一个字不改）
            ├─ .llm / .retrieval / .memory / .voice / .conversation / .channel / .app
            │      → 各域只看见自己的字段（本包）
            └─ 原有 settings.some_field 访问路径原样保留（永久兼容）

    两者永远等价（视图是纯切片：无副本、无缓存、无二次校验），
    因此模块可以**一个文件一个文件**迁到 `settings.voice.xxx`，
    迁到一半停下也不会出现两套真相。

为什么不缓存视图（刻意不用 cached_property）：
    Settings 本身 frozen + lru_cache，已经是进程级常量；每次访问只做几十次属性拷贝，
    成本可忽略。而往 pydantic 实例的 `__dict__` 里塞缓存值会污染 `model_dump` 的
    可预期性——为省几次属性读取去动序列化行为不划算。
"""
from __future__ import annotations

from dataclasses import dataclass, field, fields
from typing import TYPE_CHECKING, Any, ClassVar

if TYPE_CHECKING:  # 只为类型标注；运行期不 import，避免 core ↔ config 的导入顺序问题
    from roleplay.config import Settings

__all__ = ["SettingsView", "setting_field"]


def setting_field(
    default: Any = None,
    *,
    ge: float | None = None,
    le: float | None = None,
    gt: float | None = None,
    lt: float | None = None,
    deprecated: str | None = None,
) -> Any:
    """声明一个视图字段，并把**源字段的约束与弃用状态**记在 metadata 里。

    为什么把 ge/le/gt/lt 冗余一份：视图不是校验面（Settings 已经校验过），
    但把这四个值搬过来，tests/test_settings_namespaces.py 就能逐字段断言
    「视图声明的约束 == Settings.model_fields 声明的约束」，
    搬运时的抄错（如 le=20000 抄成 le=2000）会当场变成红灯，而不是上线后才发现。

    deprecated 同理：15 个零读者字段必须**显式留痕**，否则下一个人只看到
    "这个字段没人用"就会删掉它——而其中 8 个正被 scripts/ 读取
    （涉及面总图 §2.3 把这 15 个笼统列为"死配置"，实测其中 8 个仍有脚本读者）。
    """
    meta: dict[str, Any] = {"is_settings_view_field": True}
    for name, value in (("ge", ge), ("le", le), ("gt", gt), ("lt", lt)):
        if value is not None:
            meta[name] = value
    if deprecated:
        meta["deprecated"] = deprecated
    return field(default=default, metadata=meta)


@dataclass(frozen=True)
class SettingsView:
    """所有域视图的基类。只做两件事：切片（from_settings）与自省（字段名/弃用）。

    子类只需声明字段；映射逻辑一律继承，避免 7 份重复实现各自漂移。
    """

    #: 视图所属域键（= Settings 上对应属性的名字）。子类必须覆盖。
    domain: ClassVar[str] = ""

    @classmethod
    def from_settings(cls, settings: Settings) -> SettingsView:
        """从 Settings 切出本域视图（纯读，零副作用）。

        刻意写成直接 `getattr(settings, name)`，**不带默认值**：
        `getattr(settings, "拼错的名字", 默认值)` 正是本包要消灭的模式——
        它会让拼写错误在运行期变成"这个开关怎么不生效"，而且没有栈。
        这里字段名拼错会立刻 AttributeError 并指出是哪个视图的哪个字段。
        """
        values: dict[str, Any] = {}
        missing: list[str] = []
        for f in fields(cls):
            try:
                values[f.name] = getattr(settings, f.name)
            except AttributeError:
                missing.append(f.name)
        if missing:
            raise AttributeError(
                f"{cls.__name__} 声明了 Settings 上不存在的字段：{missing}。"
                "要么源字段被删/改名而视图没跟上，要么视图写了不属于该域的名字。"
            )
        return cls(**values)

    @classmethod
    def field_names(cls) -> tuple[str, ...]:
        """本域覆盖的字段名（按声明顺序，便于文档与面板稳定输出）。"""
        return tuple(f.name for f in fields(cls))

    @classmethod
    def deprecated_fields(cls) -> dict[str, str]:
        """本域的零读者字段 → 原因。供面板/文档标注，不做自动删除。"""
        return {
            f.name: f.metadata["deprecated"]
            for f in fields(cls)
            if f.metadata.get("deprecated")
        }
