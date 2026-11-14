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

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any, Iterable, Protocol, runtime_checkable

__all__ = [
    "RetrievedChunk",
    "RetrievalTraceEntry",
    "RetrievalResult",
    "VectorStore",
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

    `character_card` 为什么在这里（2026-11-14 知识库通道化时新增，纯加法）：
        有两条通道**必须拿到角色卡**才能保持既有行为——
          · 向量通道：`resolve_knowledge_namespaces(card, cid)` 按卡的 knowledge_scope
            决定检索哪些命名空间（人设资料 / 记忆 / 联网）；
          · 图 RAG 通道：`role_names_from_card(card)` 取「她」的全部称呼，用于在场重排。
        不放进上下文，适配器就只能靠闭包/全局变量偷偷带卡，那会让同一条通道
        在不同调用点行为不一致——比多一个字段难查得多。
        类型用 `object`：types 层零依赖，不能 import models.character；
        取用方自己按鸭子类型读字段（`getattr(card, "knowledge_scope", None)`）。
    """

    query: str
    character_id: str | None = None
    enabled_channels: tuple[str, ...] | None = None
    max_chunks: int = 8
    context_max_chars: int = 4000
    language: str = ""
    character_card: object | None = None


class VectorStore(ABC):
    """向量库抽象基类（**保留 ABC，不要改成 Protocol**）。

    为什么此处是 ABC 而非 Protocol：
    既有实现 `class KnowledgeBase(VectorStore)` 继承它，ABC 的 `@abstractmethod`
    会在实例化时强制实现完整性检查。若改成 Protocol，继承会静默退化为普通类、
    丢失抽象约束（实测：`_is_protocol` 为 False，缺方法也能实例化）。
    abc 属于标准库，不违反本模块"零第三方依赖"的约束。

    `VectorStorePort`（下方 Protocol）供只做类型标注的新代码使用，两者形状一致。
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


@runtime_checkable
class VectorStorePort(Protocol):
    """向量库最小契约（结构化类型，供类型标注）。

    与 ABC `VectorStore` 形状一致。用 Protocol 便于对**已存在但不继承本体系**的
    第三方实现做类型标注，无需它们改继承关系。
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
