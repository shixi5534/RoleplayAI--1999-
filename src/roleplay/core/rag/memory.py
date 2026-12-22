"""内存向量库：纯 Python TF-IDF 余弦相似度，零依赖，便于离线测试。

生产环境用 build_vector_store 切换到 Chroma；接口完全一致。
"""
import math
from typing import Iterable

from .base import RetrievedChunk, VectorStore


def _tokenize(text: str) -> list[str]:
    """轻量中英混合分词：ASCII 字母数字按词、CJK 逐字。

    注意：str.isalnum() 对中文也返回 True，因此必须用 isascii() 过滤，
    否则整句中文会被当成一个英文词，导致检索完全失效。
    """
    tokens: list[str] = []
    buf: list[str] = []
    for ch in text.lower():
        if ch.isascii() and ch.isalnum():
            buf.append(ch)
        else:
            if buf:
                tokens.append("".join(buf))
                buf = []
            if ch.strip():
                tokens.append(ch)
    if buf:
        tokens.append("".join(buf))
    return tokens


def _tf(tokens: list[str]) -> dict[str, float]:
    vec: dict[str, float] = {}
    for t in tokens:
        vec[t] = vec.get(t, 0.0) + 1.0
    return vec


def _cosine(a: dict[str, float], b: dict[str, float]) -> float:
    common = set(a) & set(b)
    if not common:
        return 0.0
    num = sum(a[t] * b[t] for t in common)
    na = math.sqrt(sum(v * v for v in a.values()))
    nb = math.sqrt(sum(v * v for v in b.values()))
    if na == 0 or nb == 0:
        return 0.0
    return num / (na * nb)


class InMemoryVectorStore(VectorStore):
    """内存向量库（离线/测试用的默认实现）。

    ⚠ **命名空间隔离是安全属性，不是可选优化（2026-12-10 修复）**

    此前 `search(namespaces=...)` **接受该参数却完全不使用**：签名收下了
    `namespaces`，函数体里从未出现任何 `namespace` 判断。后果不是性能问题，
    而是**跨命名空间串味**——角色 A 的记忆会被召回进角色 B 的上下文，
    而 `metadata["namespace"]` 明明就存在。Chroma 实现一直是对的
    （按 `meta.get("namespace") not in wanted` 过滤），两个实现行为不一致，
    而内存库恰恰是**默认实现**（`rag_impl` 未配置时用它）。

    同类第二个缺陷：`add()` 里 `metadatas[i] if metadatas else {}` 在
    `len(metadatas) < len(texts)` 时抛 `IndexError`；Chroma 那边写的是
    `metadatas[i] if metadatas and i < len(metadatas) else {}`，两个实现又一次分叉。
    这里统一到 Chroma 的写法。

    两条不变式（由 `tests/property/test_prop_vector_and_cache.py` 的 V5 钉住）：
      1. `search(q, namespaces=N)` 返回的每一块，其 `metadata["namespace"] ∈ N`；
      2. `add(texts, metadatas)` 在 `len(metadatas) < len(texts)` 时不抛。
    """

    def __init__(self) -> None:
        # 预计算文档向量：(归一化前的 tf 向量, 文本, 元数据)
        self._docs: list[tuple[dict[str, float], str, dict]] = []

    def add(
        self,
        texts: list[str],
        metadatas: list[dict] | None = None,
        namespace: str = "default",
    ) -> None:
        for i, text in enumerate(texts):
            # 越界守卫与 Chroma 一致：metadatas 短于 texts 时补空字典而非抛 IndexError
            meta = dict(metadatas[i]) if metadatas and i < len(metadatas) else {}
            # 命名空间打标：调用方已在元数据里显式给出时不覆盖（尊重显式意图），
            # 否则用 namespace 参数补齐——两种写法都让下面的 search 过滤生效。
            if "namespace" not in meta:
                meta["namespace"] = namespace
            # 写入时即完成分词+TF，避免每次查询重复计算（性能优化）
            self._docs.append((_tf(_tokenize(text)), text, meta))

    def search(
        self,
        query: str,
        top_k: int = 3,
        namespaces: Iterable[str] | None = None,
        hybrid: bool = False,
        hybrid_alpha: float = 0.45,
        candidate_mult: int = 30,
    ) -> list[RetrievedChunk]:
        # 与 chroma_store.search 同语义：namespaces=None 表示不过滤；
        # 给了就只保留 metadata["namespace"] ∈ wanted 的条目。
        wanted = set(namespaces) if namespaces is not None else None
        qv = _tf(_tokenize(query))
        scored = [
            RetrievedChunk(
                text=t,
                score=round(_cosine(qv, vec), 4),
                metadata=m,
            )
            for vec, t, m in self._docs
            if wanted is None or m.get("namespace") in wanted
        ]
        scored.sort(key=lambda x: x.score, reverse=True)
        return [c for c in scored[:top_k] if c.score > 0.0]
