"""通道：剧情图谱检索（`orchestrator._plot_retrieve` 那条）。

被包装的原实现：`core/knowledge/plot_graph.PlotGraphRegistry.get()` +
`PlotGraphRetriever.retrieve()`（2270 行，**本轮不动它的内部**）。

为什么只包不搬：
    `PlotGraphRetriever` 是 1425 行的类、`retrieve()` 是 389 行的函数（涉及总图 §8），
    是全项目最大的山头。把它搬进 channels/ 等于在搬运过程中重写一遍排序逻辑，
    而它的正确性依赖 300 题评测数据——搬错的代价不是崩溃，是**检索质量静默下降**
    （严格通过率从 53.7% 掉到 46%，只有跑评测才看得见）。所以适配器只做参数翻译。

`PlotGraphRegistry.get()` 返回 None 的三种情况都当"不可用"而非"故障"：
    剧情语料没构建 / 图谱文件缺失 / 该角色没跑过 build_plot_graph.py。
    这三种都是**用户可修复的配置问题**，不是代码 bug，所以 note 里给的是下一步动作
    （跑构建脚本），而不是"检索失败"。
"""
from __future__ import annotations

import asyncio

from ..ports import RetrievalContext
from .base import ChannelAdapter, ChannelOutcome, pick


class PlotGraphChannel(ChannelAdapter):
    """剧情记忆通道：实体内链 + PPR 传播 + 提及块 + 词法兜底（RRF 融合）。"""

    name = "plot_graph"
    label = "剧情记忆图谱"
    kind = "graph"

    def __init__(self, registry=None, *, retrieval=None, **kw) -> None:
        super().__init__(retrieval=retrieval, **kw)
        self._registry = registry

    def enabled(self) -> bool:
        # .env 的 plot_graph_enabled 在装配期就决定了 registry 是否为 None
        # （见 factory.build_services），所以判空等价于判开关。
        return self._registry is not None

    def note(self) -> str:
        return "剧情图谱未启用或未构建（ROLEPLAY_PLOT_GRAPH_ENABLED + build_plot_graph.py）"

    async def _retrieve(self, ctx: RetrievalContext) -> ChannelOutcome:
        retriever = await asyncio.to_thread(self._registry.get, ctx.character_id)
        if retriever is None:
            # 跑了但没数据：不是故障，是本轮"无货"（trace 的 skip_reason 会记 no_candidate）
            return ChannelOutcome(chunks=[], candidates=0, extra={"reason": "not_built"})

        top_chunks = int(pick(self.retrieval, "plot_max_chunks", 6))
        lexical_fallback = int(pick(self.retrieval, "plot_lexical_fallback", 2))
        # 纯 CPU（实体链接 + PPR + 词法），丢线程池不阻塞事件循环——
        # 与原 `_plot_retrieve` 一致；直接 await 会在长查询上卡住整个事件循环。
        #
        # ⚠️ 这里**必须**用 to_thread：`retrieve()` 是同步函数，内部会走
        # `OllamaEmbedder.embed_query()`（同步路径，持久 httpx.Client 连接池）。
        # 线程池线程里**没有**运行中的事件循环，所以那条路径不能依赖任何 loop 绑定的
        # 资源——这正是 embedder 为什么为同步路径单独持有同步池、而不是复用 AsyncClient
        # 的原因（历史写法每次新建客户端，每轮对话白付约 300 ms TCP+TLS 握手，
        # 实测 p50 685 → 386 ms 的修复即由此而来，见 embedder._get_sync_client）。
        # 若将来改成 `await retriever.aretrieve(...)` 之类，必须同步确认嵌入路径
        # 也切到异步实现，否则会退回到"每次新建连接"或跨 loop 复用报错。
        chunks = await asyncio.to_thread(
            retriever.retrieve,
            ctx.query,
            top_chunks=top_chunks,
            lexical_fallback=lexical_fallback,
        )
        return ChannelOutcome(
            chunks=list(chunks),
            candidates=len(chunks),
            extra={
                "top_chunks": top_chunks,
                "lexical_fallback": lexical_fallback,
            },
        )
