"""通道：图 RAG 剧本原文检索（`orchestrator._compendium_retrieve` 那条）。

被包装的原实现：`core/knowledge/compendium_adapter.CompendiumRegistry.get()` +
`CompendiumSearcher.retrieve(query, role_names)`。

保真点：`role_names` 必须来自角色卡。
    链路是「实体链接 → 门控 → 双种子 PPR → RRF → **在场重排** → 分数重映射」。
    `role_names = role_names_from_card(card)` 是"她"的全部称呼，用于在场重排
    （回答"她在哪一章出场"这类问题）。传空集合不会崩，但会退化成纯 query 锚定
    ——原文确实召回了，只是"她"的在场章节排不到前面，表现为答非所问。
    因此适配器必须从 `ctx.character_card` 取卡，而不是自己猜。
"""
from __future__ import annotations

import asyncio

from ..compendium_adapter import role_names_from_card
from ..ports import RetrievalContext
from .base import ChannelAdapter, ChannelOutcome


class CompendiumChannel(ChannelAdapter):
    """亲历场景通道：成章原文块（含说话人标签）的图 RAG 检索。"""

    name = "compendium"
    label = "剧本原文检索"
    kind = "corpus"

    def __init__(self, registry=None, *, retrieval=None, **kw) -> None:
        super().__init__(retrieval=retrieval, **kw)
        self._registry = registry

    def enabled(self) -> bool:
        # compendium_enabled 在装配期决定 registry 是否为 None
        return self._registry is not None

    def note(self) -> str:
        return "图 RAG 未启用或数据缺失（ROLEPLAY_COMPENDIUM_ENABLED + data/compendium_rag）"

    async def _retrieve(self, ctx: RetrievalContext) -> ChannelOutcome:
        # 注册表内部是**懒加载**（首次 get() 才读 11.5MB 图 + npz），失败返回 None。
        # 所以第一次检索可能比后续慢 1-2s；这也是通道超时给到 10s 的原因之一。
        searcher = await asyncio.to_thread(self._registry.get)
        if searcher is None:
            return ChannelOutcome(chunks=[], candidates=0, extra={"reason": "load_failed"})
        role_names = role_names_from_card(ctx.character_card)
        chunks = await asyncio.to_thread(searcher.retrieve, ctx.query, role_names)
        return ChannelOutcome(
            chunks=list(chunks),
            candidates=len(chunks),
            extra={"role_names": len(role_names)},
        )
