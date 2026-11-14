"""知识检索通道适配器包。

加一条新通道的完整步骤（**不需要改编排器、不需要改 api、不需要改 config**）：
    1. 在本包新建 `<name>.py`，继承 :class:`~.base.ChannelAdapter`，
       声明 `name / label / kind`，实现 `enabled()`（+ `note()`）与 `_retrieve()`；
    2. 在 `factory.build_channel_registry` 里 `reg.register(YourChannel(...))` 一行；
    3. 若要默认启用，在 `factory.DEFAULT_ENABLED_CHANNELS` 里加名字。
    前端的下拉、启用集合的持久化、trace 汇总、并行调度、降级兜底全部自动生效。

设计边界（违反会立刻破坏本轮的收益）：
    ❌ 不要在本包里实现检索算法。这里是**适配层**，原实现留在
      `vector_store / plot_graph / graph_search / compendium_adapter / web_search`。
      `plot_graph.py` 有 2270 行且检索质量依赖 300 题评测，搬错的表现是"严格通过率
      静默下降"，不是崩溃——只有跑评测才看得见（见涉及面总图 §8 / §11）。
    ❌ 不要在本包里读 `Settings` 的裸字段。用 `self.retrieval`（RetrievalSettings 视图），
      否则加通道就又要往 config.py 塞字段。
    ✅ 单通道异常必须靠 `ChannelAdapter.retrieve()` 的模板收敛，不要在 `_retrieve()`
      里自己 try-except 后返回空——那会让 trace 记成"跑了但没货"，掩盖真实故障。
"""
from __future__ import annotations

from .base import DEFAULT_CHANNEL_TIMEOUT, ChannelAdapter, ChannelOutcome, pick
from .compendium import CompendiumChannel
from .lore_graph import LoreGraphChannel
from .lore_vector import LoreVectorChannel
from .plot_graph import PlotGraphChannel
from .web import WEB_NAMESPACE, WebChannel

#: 全部内置通道类（装配顺序由 factory 决定，这里的顺序只是文档顺序）
BUILTIN_CHANNELS = (
    LoreVectorChannel,
    PlotGraphChannel,
    LoreGraphChannel,
    CompendiumChannel,
    WebChannel,
)

__all__ = [
    "ChannelAdapter",
    "ChannelOutcome",
    "DEFAULT_CHANNEL_TIMEOUT",
    "pick",
    "LoreVectorChannel",
    "PlotGraphChannel",
    "LoreGraphChannel",
    "CompendiumChannel",
    "WebChannel",
    "WEB_NAMESPACE",
    "BUILTIN_CHANNELS",
]
