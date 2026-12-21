"""Compendium GraphRAG —— 基于《重返未来：1999》官方剧情档案的独立图谱 RAG。

**独立性声明**：本包不 import 任何 ``roleplay.*``，不读写既有
``data/knowledge`` / ``data/lore``，配置走 ``CMPRAG_`` 前缀，
数据落 ``data/compendium_rag/``，测试落 ``tests/compendium_rag/``。
原有的 ``plot_*`` / ``graph_*`` 体系完全不受影响。
"""
from .chunker import Chunk, chunk_corpus, chunks_stats
from .compose import ANSWER_SYSTEM_PROMPT, answer, compose, render_prompt, render_role_card
from .config import Settings, get_settings
from .corpus import Chapter, Turn, corpus_stats, load_corpus
from .embedder import OllamaEmbedder, cosine
from .extract import Extraction, extract_chunk
from .graph_store import Edge, Entity, GraphStore, fingerprint_of
from .llm import CloudLLM, LLMError
from .retriever import (
                      ChunkIndex,
                      EntityVectorIndex,
                      Evidence,
                      GraphRetriever,
                      RetrievalResult,
                      Seed,
                      personalized_pagerank,
)

__all__ = [
                      "ANSWER_SYSTEM_PROMPT",
                      "Chapter",
                      "Chunk",
                      "ChunkIndex",
                      "CloudLLM",
                      "Edge",
                      "Entity",
                      "EntityVectorIndex",
                      "Evidence",
                      "Extraction",
                      "GraphRetriever",
                      "GraphStore",
                      "LLMError",
                      "OllamaEmbedder",
                      "RetrievalResult",
                      "Seed",
                      "Settings",
                      "Turn",
                      "answer",
                      "chunk_corpus",
                      "chunks_stats",
                      "compose",
                      "corpus_stats",
                      "cosine",
                      "extract_chunk",
                      "fingerprint_of",
                      "get_settings",
                      "load_corpus",
                      "personalized_pagerank",
                      "render_prompt",
                      "render_role_card",
]

__version__ = "0.1.0"
