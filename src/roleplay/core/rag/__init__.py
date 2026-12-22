"""向量检索端口与适配器。"""
from .base import RetrievedChunk, VectorStore
from .factory import build_vector_store
from .memory import InMemoryVectorStore

__all__ = [
    "InMemoryVectorStore",
    "RetrievedChunk",
    "VectorStore",
    "build_vector_store",
]
