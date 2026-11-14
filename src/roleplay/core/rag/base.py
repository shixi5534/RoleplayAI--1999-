"""向量库抽象端口。

业务层只依赖此接口；具体实现（内存 / Chroma / 其他）可热插拔。

⚠️ 迁移说明（2026-11-14 解耦第一刀）：
`RetrievedChunk` 与 `VectorStore` 的**形状定义**已上提到 `roleplay.core.types`，
因为它们被 12 个模块依赖，不属于 RAG 基础设施的私有物。
本模块保留为**兼容 re-export + ABC 门面**，既有 `from ..rag.base import RetrievedChunk`
全部继续生效，无需改动任何调用方。

新代码请直接 `from roleplay.core.types import RetrievedChunk`；
`VectorStore` 的 ABC 继承关系保留在此，因为既有实类继承它，改继承会破坏 isinstance 检查。
"""
from abc import ABC, abstractmethod
from typing import Iterable

from ..types import RetrievedChunk, VectorStorePort

__all__ = ["RetrievedChunk", "VectorStore"]


class VectorStore(ABC):
    """保持原 ABC 语义（既有实现 `class X(VectorStore)` 依赖它做 isinstance 判定）。

    结构上与 `core.types.VectorStorePort` 一致；Port 供新代码做结构化类型标注，
    本 ABC 供旧代码继承。二者可共存，迁移完成后本 ABC 可降级为 `VectorStorePort` 的别名。
    """

    @abstractmethod
    def add(self, texts: list[str], metadatas: list[dict] | None = None) -> None:
        """写入文档（实现负责切分/嵌入）。"""

    @abstractmethod
    def search(
        self,
        query: str,
        top_k: int = 3,
        namespaces: Iterable[str] | None = None,
        hybrid: bool = False,
        hybrid_alpha: float = 0.45,
        candidate_mult: int = 30,
    ) -> list[RetrievedChunk]:
        """返回与 query 最相关的 top_k 个片段（按相似度降序）。

        hybrid / hybrid_alpha / candidate_mult 为混合重排参数，
        由具体实现决定是否采纳（持久化 KnowledgeBase 采用稠密+BM25 混合重排）。
        默认值须与 Settings.rag_hybrid_alpha / rag_hybrid_candidates 保持一致。
        """
