"""通道：联网检索（`orchestrator._gather_context._retrieve_task` 前半段那条）。

被包装的原实现：`core/knowledge/ingest.ingest_web()` + 随后的知识库检索。

这条通道与其余四条**形状不同**，必须说明清楚，否则很容易被误改：
    联网不是"直接返回网页"，而是「检索 → 切块 → 嵌入 → 写入 `web` 命名空间」，
    再由向量检索把 `web` 命名空间的内容召回。原编排器就是这么做的：
    先 `await ingest_web(...)` 入库，紧接着 `_retrieve()` 的命名空间列表里含 `web`。
    所以本通道 = 「ingest_web + 只查 web 命名空间」的收拢版。

为什么要在本通道里自己查一次 web 命名空间，而不是"入库后交给 lore_vector"：
    那样会让 `web` 通道的产出**依赖 lore_vector 是否启用**——用户关掉向量通道时
    联网资料就再也不会出现在上下文里，而界面上"联网"是勾着的（假生效）。
    自己查一次保证：勾了 web 就有 web 内容，与别的通道的开关互不影响。
    代价是同一批 `web` 块在两条通道都启用时可能出现两次——这是可接受的重复：
    提示词侧 `build_rag_context` 按块文本去重，且重复的代价远小于"勾了不生效"。

`use_web` 从哪来：
    原实现由请求体的 `req.use_web`（前端"本轮联网"开关）控制。本适配器的
    `enabled()` 只反映**全局能力**（enable_web + 有 web_search 实例），
    单轮开关由调用方通过 `ctx.enabled_channels` 是否包含 `web` 控制——
    这正是 `RetrievalContext.enabled_channels` 存在的意义。
"""
from __future__ import annotations

import asyncio

from ..ingest import ingest_web
from ..ports import RetrievalContext
from .base import ChannelAdapter, ChannelOutcome, pick

#: 联网资料的命名空间（ingest_web 的默认值，检索侧必须一致）
WEB_NAMESPACE = "web"


class WebChannel(ChannelAdapter):
    """联网通道：实时检索 → 切块入库 → 召回 `web` 命名空间。"""

    name = "web"
    label = "联网检索"
    kind = "web"

    def __init__(self, store=None, web_search=None, *, retrieval=None, **kw) -> None:
        super().__init__(retrieval=retrieval, **kw)
        self._store = store
        self._web_search = web_search

    def enabled(self) -> bool:
        # 三者缺一不可：开关关 / 没有检索端口 / 没有知识库可写，都跑不起来
        if not bool(pick(self.retrieval, "enable_web", False)):
            return False
        return self._store is not None and self._web_search is not None

    def note(self) -> str:
        return "联网检索未启用（ROLEPLAY_ENABLE_WEB 或检索端口/知识库未装配）"

    async def _retrieve(self, ctx: RetrievalContext) -> ChannelOutcome:
        max_results = int(pick(self.retrieval, "web_max_results", 5))
        fetch_content = bool(pick(self.retrieval, "web_fetch_content", True))
        chunk_size = int(pick(self.retrieval, "chunk_size", 600))
        top_k = int(pick(self.retrieval, "top_k", ctx.max_chunks) or ctx.max_chunks)

        # 入库失败不算通道故障：本轮就没有新的联网资料，但对话必须继续。
        # 这与原实现的 try-except（"联网检索入库失败（不影响本轮回复）"）一致。
        sources: list = []
        stored = 0
        ingest_error = ""
        try:
            result = await ingest_web(
                self._store,
                self._web_search,
                ctx.query,
                max_results=max_results,
                fetch_content=fetch_content,
                chunk_size=chunk_size,
            )
            sources = list((result or {}).get("sources") or [])
            stored = int((result or {}).get("stored") or 0)
        except Exception as exc:  # noqa: BLE001
            ingest_error = f"{type(exc).__name__}: {exc}"

        chunks: list = []
        if stored:
            hybrid = bool(pick(self.retrieval, "rag_hybrid", True))
            alpha = float(pick(self.retrieval, "rag_hybrid_alpha", 0.45))
            mult = int(pick(self.retrieval, "rag_hybrid_candidates", 30))
            chunks = await self._search(ctx.query, top_k, hybrid, alpha, mult)

        return ChannelOutcome(
            chunks=list(chunks),
            candidates=stored,
            extra={
                "stored": stored,
                "sources": [s.get("url") for s in sources if isinstance(s, dict)],
                # ingest 失败与"没搜到结果"必须可区分，否则看板无法编码空态
                "ingest_error": ingest_error,
            },
        )

    async def _search(self, query: str, top_k: int, hybrid: bool, alpha: float, mult: int):
        store = self._store
        if hasattr(store, "asearch"):
            return await store.asearch(
                query,
                top_k=top_k,
                namespaces=[WEB_NAMESPACE],
                hybrid=hybrid,
                hybrid_alpha=alpha,
                candidate_mult=mult,
            )
        return await asyncio.to_thread(
            store.search,
            query,
            top_k=top_k,
            namespaces=[WEB_NAMESPACE],
            hybrid=hybrid,
            hybrid_alpha=alpha,
            candidate_mult=mult,
        )
