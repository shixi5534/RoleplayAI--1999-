"""跨域共享的类型契约（零依赖：只允许 import 标准库）。

为什么单独成文件：
`core/rag/base.py` 只有 37 行，却被 12 个模块依赖（fan-in 第二，仅次于 config）。
其中 `RetrievedChunk` 是**数据形状**，不是 RAG 基础设施的一部分——
knowledge / voice / persona / 编排器都在用它，导致"域依赖基础设施"的反向边。

把这些形状上提到此处后：
- 依赖方向变成 `所有域 → types`（单向、无环）
- 替换检索实现不必动提示词层
- 可独立测试，无副作用

约束（由 scripts/check_layers.py 强制）：
本模块**只允许** import: __future__ / dataclasses / typing / enum / abc / collections。
任何来自 roleplay.* 的 import 都是违规。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Iterable, Protocol, runtime_checkable

__all__ = [
    "RetrievedChunk",
    "RetrievalTraceEntry",
    "RetrievalResult",
    "VectorStorePort",
    "RetrieverPort",
    "RetrievalContext",
]


@dataclass
class RetrievedChunk:
    """一个检索到的片段。所有检索通道（向量/图/BM25/联网）的统一产物。

    保持与旧 `core.rag.base.RetrievedChunk` **完全同形状**（字段名、顺序、默认值），
    以便平滑迁移：旧位置改为 re-export，调用方无需改动。
    """

    text: str
    score: float
    metadata: dict = field(default_factory=dict)


@dataclass
class RetrievalTraceEntry:
    """单条检索通道的执行记录（可观测性契约）。

    与 `knowledge/retrieval_trace.py` 的既有 schema 对齐，此处只固化最小字段；
    通道私有指标放 `extra`，不污染契约。
    """

    channel: str
    ok: bool
    candidates: int = 0
    kept: int = 0
    elapsed_ms: int = 0
    skip_reason: str = ""
    extra: dict[str, Any] = field(default_factory=dict)


@dataclass
class RetrievalResult:
    """一次多通道检索的完整结果。

    区分 `chunks` 与 `trace` 是刻意的：trace 是给"为什么这条没进来"用的，
    不含业务语义；chunks 才是给提示词用的。
    """

    chunks: list[RetrievedChunk] = field(default_factory=list)
    trace: list[RetrievalTraceEntry] = field(default_factory=list)
    degraded: bool = False
    degrade_reason: str = ""

    def extend(self, chunks: Iterable[RetrievedChunk]) -> None:
        self.chunks.extend(chunks)


@dataclass
class RetrievalContext:
    """检索请求的上下文（通道据此决定是否参与、如何加权）。

    `enabled_channels is None` 表示"用配置默认"，空列表表示"显式全关"——
    这两者语义不同，不要合并。
    """

    query: str
    character_id: str | None = None
    enabled_channels: tuple[str, ...] | None = None
    max_chunks: int = 8
    context_max_chars: int = 4000
    language: str = ""


@runtime_checkable
class VectorStorePort(Protocol):
    """向量库最小契约。与旧 `core.rag.base.VectorStore` (ABC) 形状一致。

    用 Protocol 而非 ABC：既有实现是继承 ABC 的，Protocol 允许它们不改继承关系
    就满足契约（结构性匹配），迁移期可共存。
    """

    def add(self, texts: list[str], metadatas: list[dict] | None = None) -> None: ...

    def search(
        self,
        query: str,
        top_k: int = 3,
        namespaces: Iterable[str] | None = None,
        hybrid: bool = False,
        hybrid_alpha: float = 0.45,
        candidate_mult: int = 30,
    ) -> list[RetrievedChunk]: ...


@runtime_checkable
class RetrieverPort(Protocol):
    """单条检索通道的契约。

    加一条新通道 = 实现本协议 + 注册，**不需要改编排器**。
    这是"知识库可切换"的落点：编排器只认 registry，不认具体通道。
    """

    name: str

    def enabled(self) -> bool: ...

    async def retrieve(self, ctx: RetrievalContext) -> RetrievalResult: ...
