"""向量库抽象端口（兼容门面）。

⚠️ 迁移说明（2026-11-14 解耦第一/二刀）：
`RetrievedChunk` 与 `VectorStore` 的**真实定义**已上提到 `roleplay.core.types`，
因为它们被 12+ 个模块依赖，不属于 RAG 基础设施私有物。

本模块**保留为纯 re-export 门面**，既有 `from ..rag.base import RetrievedChunk` /
`from .rag.base import VectorStore` 全部继续生效，无需改动任何调用方。

新代码请直接 `from roleplay.core.types import ...`。
本文件列在 scripts/check_layers.py 的 EXEMPT 表中（兼容层天然跨层）。
"""
from ..types import RetrievedChunk, VectorStore

__all__ = ["RetrievedChunk", "VectorStore"]
