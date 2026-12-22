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
import inspect
import logging

from ..compendium_adapter import role_names_from_card
from ..ports import RetrievalContext
from .base import ChannelAdapter, ChannelOutcome

logger = logging.getLogger(__name__)


def _accepts_qvec(fn) -> bool:
    """``fn`` 的签名接不接受 ``qvec=`` 关键字（stub 检索器只收 2 个参数）。"""
    try:
        params = inspect.signature(fn).parameters
    except (TypeError, ValueError):
        return False
    return "qvec" in params or any(
        p.kind is inspect.Parameter.VAR_KEYWORD for p in params.values()
    )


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

    async def _query_vector(self, searcher, query: str):
        """query → qvec；任何条件不满足 → None（只跳过向量路，不动 graph+mention）。

        为什么要这么多道闸（全部是「静默给错分」的防护，不是洁癖）：

        1. ``CMPRAG_ADAPTER_VECTOR_ENABLED`` 默认 False —— 关的时候连一次嵌入 HTTP
           往返都不该发（热态命中 TTL 缓存，冷态实测 ~138ms）；
        2. 嵌入器必须与建索引时**同源同维**：``chunk_index.matrix.shape[1]`` 就是
           建库时候的维度（当前 bge-m3=1024）。维度不符时矩阵乘法会抛，或者更糟：
           某个降级 hashing 嵌入器也恰好 1024 维 → 余弦全是噪声，**检索不报错、
           只是悄悄变差**；
        3. ``degraded`` 的 hashing 嵌入器（Ollama 探测失败时的回退）一律不用；
        4. Ollama 的模型名（``ollama:bge-m3``）与 ``CMPRAG_EMBED_MODEL`` 必须一致。
        """
        s = getattr(searcher, "settings", None)
        if s is None or not bool(getattr(s, "adapter_vector_enabled", False)):
            return None
        emb = getattr(self._registry, "embedder", None)
        if emb is None or bool(getattr(emb, "degraded", False)):
            return None
        idx = getattr(getattr(searcher, "retriever", None), "chunk_index", None)
        matrix = getattr(idx, "matrix", None)
        if matrix is None or getattr(matrix, "ndim", 0) != 2 or matrix.shape[1] == 0:
            return None
        model = str(getattr(s, "embed_model", "") or "")
        name = str(getattr(emb, "name", "") or "")
        if name.startswith("ollama:") and model and name.split(":", 1)[1] != model:
            logger.warning(
                "图 RAG 向量路跳过：嵌入器模型 %s 与索引模型 %s 不一致", name, model
            )
            return None
        try:
            qvec = await emb.aembed_query(query)
        except Exception as exc:  # noqa: BLE001 —— 嵌入失败只丢向量路
            logger.warning("图 RAG 查询嵌入失败，本轮只走 graph+mention：%s", exc)
            return None
        if qvec is None or len(qvec) != int(matrix.shape[1]):
            logger.warning(
                "图 RAG 向量路跳过：查询向量维度 %s != 索引维度 %s",
                None if qvec is None else len(qvec), int(matrix.shape[1]),
            )
            return None
        return list(qvec)

    async def _retrieve(self, ctx: RetrievalContext) -> ChannelOutcome:
        # 注册表内部是**懒加载**（首次 get() 才读 11.5MB 图 + npz），失败返回 None。
        # 所以第一次检索可能比后续慢 1-2s；这也是通道超时给到 10s 的原因之一。
        searcher = await asyncio.to_thread(self._registry.get)
        if searcher is None:
            return ChannelOutcome(chunks=[], candidates=0, extra={"reason": "load_failed"})
        role_names = role_names_from_card(ctx.character_card)
        qvec = None
        if _accepts_qvec(searcher.retrieve):
            qvec = await self._query_vector(searcher, ctx.query)
        if qvec is None:
            chunks = await asyncio.to_thread(searcher.retrieve, ctx.query, role_names)
        else:
            chunks = await asyncio.to_thread(
                searcher.retrieve, ctx.query, role_names, qvec=qvec
            )
        return ChannelOutcome(
            chunks=list(chunks),
            candidates=len(chunks),
            extra={"role_names": len(role_names), "vector": qvec is not None},
        )
