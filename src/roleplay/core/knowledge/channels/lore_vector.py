"""通道：lore 向量检索（`orchestrator._retrieve` 那条）。

被包装的原实现：`core/knowledge/vector_store.KnowledgeBase.asearch/search`。
本文件只做「取配置 → 调原方法 → 包装结果」，**不含任何检索算法**。

一处容易被忽略的保真点：命名空间不是常量。
    `resolve_knowledge_namespaces(card, cid)` 按角色卡的 `knowledge_scope` 决定范围
    （角色专属资料 `lore_<cid>` + 长期记忆 + 联网 + 情节片段）；不按卡走而写死
    默认列表，会让所有角色检索到同一批资料——这是"看起来能跑但串味"的典型缺陷。
    因此本适配器必须拿到 `ctx.character_card`（见 core/types.py 的字段注释）。

第二处保真点：长期记忆（events 命名空间）必须走衰减检索。
    原 `_retrieve` 里 `event_ns in ns and memory_tier is not None` 时把 events
    拆出来单独走 `LongTermMemory.retrieve`（相似度×时间衰减×重要性）。直接把它
    混在普通 `asearch` 里不会崩，但记忆排序会退化成纯相似度——"上周说的"会和
    "刚说的"同权，长期记忆的价值当场归零。所以这里原样保留该分支。
"""
from __future__ import annotations

import asyncio

from ...persona_prompt import resolve_knowledge_namespaces
from ..ports import RetrievalContext
from .base import ChannelAdapter, ChannelOutcome, pick


class LoreVectorChannel(ChannelAdapter):
    """向量检索通道：知识库全库语义召回（含混合重排）。"""

    name = "lore_vector"
    label = "知识库向量检索"
    kind = "vector"

    def __init__(self, store=None, *, memory_tier=None, retrieval=None, **kw) -> None:
        super().__init__(retrieval=retrieval, **kw)
        self._store = store
        self._memory_tier = memory_tier

    def enabled(self) -> bool:
        return self._store is not None

    def note(self) -> str:
        return "知识库未装配（检查 ROLEPLAY_KNOWLEDGE_DIR / 嵌入器配置）"

    async def _retrieve(self, ctx: RetrievalContext) -> ChannelOutcome:
        store = self._store
        ns = resolve_knowledge_namespaces(ctx.character_card, ctx.character_id)
        # 检索参数全部来自 RetrievalSettings（不再散在编排器的 53 个构造参数里）
        top_k = int(pick(self.retrieval, "top_k", ctx.max_chunks) or ctx.max_chunks)
        hybrid = bool(pick(self.retrieval, "rag_hybrid", True))
        alpha = float(pick(self.retrieval, "rag_hybrid_alpha", 0.45))
        mult = int(pick(self.retrieval, "rag_hybrid_candidates", 30))

        event_ns = f"events:{ctx.character_id}" if ctx.character_id else "events"
        if event_ns in ns and self._memory_tier is not None:
            other_ns = [n for n in ns if n != event_ns]
            chunks: list = []
            if other_ns:
                chunks += await self._search(
                    store, ctx.query, top_k, other_ns, hybrid, alpha, mult
                )
            mem = await self._memory_tier.retrieve(
                ctx.query, top_k=top_k, character_id=ctx.character_id
            )
            return ChannelOutcome(
                chunks=list(chunks) + list(mem),
                candidates=len(chunks) + len(mem),
                extra={"namespaces": ns, "memory_tier": True},
            )

        chunks = await self._search(store, ctx.query, top_k, ns, hybrid, alpha, mult)
        return ChannelOutcome(
            chunks=list(chunks),
            candidates=len(chunks),
            extra={"namespaces": ns, "hybrid": hybrid},
        )

    @staticmethod
    async def _search(store, query: str, top_k: int, namespaces, hybrid, alpha, mult):
        """有 `asearch` 就 await（真异步嵌入），否则丢线程池跑同步 `search`。

        这不是"两种实现"，而是**同一契约的两种调用方式**：KnowledgeBase 提供
        异步版（请求路径不阻塞事件循环），测试用的 InMemoryVectorStore 只有同步版。
        原编排器 `_retrieve` 用 `hasattr(store, "asearch")` 分流，此处原样保留。
        """
        if hasattr(store, "asearch"):
            return await store.asearch(
                query,
                top_k=top_k,
                namespaces=namespaces,
                hybrid=hybrid,
                hybrid_alpha=alpha,
                candidate_mult=mult,
            )
        return await asyncio.to_thread(
            store.search,
            query,
            top_k=top_k,
            namespaces=namespaces,
            hybrid=hybrid,
            hybrid_alpha=alpha,
            candidate_mult=mult,
        )
