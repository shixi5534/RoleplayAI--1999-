"""通道：lore 知识图谱检索（`orchestrator._graph_retrieve` 那条）。

被包装的原实现：`core/knowledge/graph_search.GraphSearchRegistry.get()` +
`GraphSearcher.retrieve()`。

与剧情图谱的区别（两者都叫"图谱"，但数据源与语义完全不同，不能合并）：
    · plot_graph  —— 剧情作品的时间线事实（谁在哪一章做了什么），独立文件、独立嵌入器；
    · lore_graph  —— 角色设定里的**静态关系**（A 是 B 的老师），读 `graph_<cid>.json`。
    两者的候选块在提示词里分块渲染、各有独立预算（plot 2400 / graph 1200 字符），
    合并成一路会互相挤占——这正是四路分开的历史原因。
"""
from __future__ import annotations

import asyncio

from ..ports import RetrievalContext
from .base import ChannelAdapter, ChannelOutcome, pick


class LoreGraphChannel(ChannelAdapter):
    """关系脉络通道：实体链接 + PPR + 证据块回查。"""

    name = "lore_graph"
    label = "角色关系图谱"
    kind = "graph"

    def __init__(self, registry=None, *, retrieval=None, **kw) -> None:
        super().__init__(retrieval=retrieval, **kw)
        self._registry = registry

    def enabled(self) -> bool:
        # 与 plot 同理：graph_enabled 在装配期决定了 registry 是否为 None
        return self._registry is not None

    def note(self) -> str:
        return "关系图谱未启用或未构建（ROLEPLAY_GRAPH_ENABLED + build_graph.py）"

    async def _retrieve(self, ctx: RetrievalContext) -> ChannelOutcome:
        searcher = await asyncio.to_thread(self._registry.get, ctx.character_id)
        if searcher is None:
            return ChannelOutcome(chunks=[], candidates=0, extra={"reason": "not_built"})
        # top_chunks 等参数在装配期已由 factory.build_graph_registry 从 settings 注入
        # （GraphSearchRegistry 构造时固定）；本通道只负责调用与包装。
        chunks = await asyncio.to_thread(searcher.retrieve, ctx.query)
        return ChannelOutcome(chunks=list(chunks), candidates=len(chunks))
