"""持久化知识库（多命名空间向量库）。

- 实现 VectorStore 接口（add / search / aadd / asearch），与现有 Orchestrator 兼容。
- 内部用注入的 EmbedderPort 做向量化，余弦相似度检索。
- 按命名空间分区：persona（人设）/ events（长期记忆）/ web（联网）/ episodic（情节片段）。
- 落盘到 <knowledge_dir>/<namespace>.json，原子写；启动时自动加载。
- 进程内线程安全（RLock）。
- 异步路径（aadd / asearch）使用 EmbedderPort.aembed / aembed_query，避免阻塞事件循环。
"""
from __future__ import annotations

import asyncio
import json
import logging
import math
import threading
import time
from pathlib import Path
from typing import Iterable
from urllib.parse import quote, unquote

import numpy as np

# 三个符号都自 text_algo 再导出：本模块内部用到 _BM25，而 _tokenize / _CJK_RE
# 是**历史公共面**——tests/test_rag_pipeline.py 与 RAG 审计用例从本模块按这些
# 名字导入。删掉会直接 ImportError（已实测），故显式标注 F401 豁免。
from ..text_algo import BM25 as _BM25
from ..text_algo import CJK_RE as _CJK_RE  # noqa: F401
from ..text_algo import tokenize as _tokenize  # noqa: F401
from ..types import RetrievedChunk, VectorStore
from .embedder import EmbedderPort
from .vector_index import VectorMatrixCache, cosine_scores

logger = logging.getLogger(__name__)

# 默认参与检索的命名空间及其权重（persona 权重最高，保证角色一致性）
DEFAULT_NAMESPACES = ["persona", "events", "web", "episodic"]
NAMESPACE_WEIGHTS = {
    "persona": 1.3,
    "events": 1.0,
    "web": 1.0,
    "episodic": 0.9,
    # 口吻库：第一人称"怎么说话"的示范，命中时加权上浮，
    # 让口吻条目在与主库带锚点短条目的混合检索竞争中优先进 top_k。
    "lore_wu_ming_zhe_spoken": 1.15,
}


def _ns_weight(ns: str) -> float:
    """命名空间权重：精确命中优先，其次后缀 _spoken 泛化。"""
    w = NAMESPACE_WEIGHTS.get(ns)
    if w is not None:
        return w
    if ns.endswith("_spoken"):
        return 1.15
    return 1.0

# 向量库元信息文件名（记录生成向量时的嵌入器，用于切换嵌入器时自动重建）
_KB_META_FILENAME = ".kb_meta.json"

# 混合检索默认参数：必须与 Settings.rag_hybrid_alpha / rag_hybrid_candidates 一致。
# 历史实现三处漂移（Settings 0.45 / search 0.3 / 文档 0.3），导致调试接口
# （GET /api/knowledge/search 不传 alpha）与线上对话路径排序不同。
DEFAULT_HYBRID_ALPHA = 0.45
DEFAULT_HYBRID_CANDIDATES = 30


def _cosine(a: list[float], b: list[float]) -> float:
    if not a or not b:
        return 0.0
    if len(a) != len(b):
        # 维度不一致说明两套向量不可比（嵌入器切换/重建失败/查询侧与库内不一致）。
        # 旧实现按 min(len) 截断点积却用全量范数归一化，会**静默**返回无意义分数；
        # 这里显式告警并返回 0，让问题可见且不污染排序。
        logger.warning(
            "向量维度不一致（%d vs %d），该条按 0 分处理；"
            "请检查嵌入器配置或重建知识库向量",
            len(a), len(b),
        )
        return 0.0
    num = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(v * v for v in a))
    nb = math.sqrt(sum(v * v for v in b))
    if na == 0 or nb == 0:
        return 0.0
    return num / (na * nb)


# ── BM25 稀疏检索（混合重排用，零依赖实现）──
# 中文按单字切分、英文/数字按词切分，兼顾中英混排语料的关键词命中。
# 分词器与 CJK 正则都已上移到 core/text_algo（纯算法，被 rag 层共用），
# 本模块只在顶部导入引用，不再本地重复定义。


# _tokenize 已上移到 core/text_algo.tokenize（纯算法，被 rag 层共用）。

# _BM25 已上移到 core/text_algo.BM25（纯算法，被 rag 层共用）。


class KnowledgeBase(VectorStore):
    def __init__(
        self,
        embedder: EmbedderPort,
        persist_dir: str | Path | None = None,
        retrieval_namespaces: Iterable[str] | None = None,
    ) -> None:
        self._emb = embedder
        # 记录当前嵌入器身份/维度，加载持久化数据时检测「回退 hashing ↔ 恢复 Ollama」
        # 导致的混合向量库问题。_dim 是具体实现的内部字段，避免触发 Ollama 网络探测。
        self._embedder_name = getattr(embedder, "name", "embedder")
        self._embedder_dim = getattr(embedder, "_dim", None)
        self._dir = Path(persist_dir) if persist_dir else None
        self._saved_embedder_meta: dict = {}  # 持久化向量库的嵌入器身份
        self._namespaces = list(retrieval_namespaces or DEFAULT_NAMESPACES)
        self._lock = threading.RLock()
        # ns -> list[{id, text, vec, meta, ts}]
        self._data: dict[str, list[dict]] = {ns: [] for ns in DEFAULT_NAMESPACES}
        self._seq = 0
        # BM25 索引缓存：key=(命名空间元组, 版本号) -> (all_items, _BM25)
        # 数据变更（add/remove/clear/load）会递增 _version 使缓存失效。
        self._version = 0
        self._bm25_cache: dict[tuple, tuple[list, _BM25]] = {}
        # 余弦矩阵缓存（2026-12-08）：key=(命名空间, 版本号, 桶长度) -> 矩阵。
        # 与 BM25 缓存共用 `_version` 失效机制，故五处写入路径（add/aadd/remove/
        # _load/_reembed）一处都不用改。
        self._vec_cache = VectorMatrixCache()
        if self._dir:
            try:
                self._dir.mkdir(parents=True, exist_ok=True)
                self._load_meta()
                self._load()
            except OSError:
                self._dir = None  # 不可写则退化为纯内存

    # ── 写入 ──
    def _bump_version(self) -> None:
        self._version += 1
        self._bm25_cache.clear()
        self._vec_cache.clear()

    def add(
        self,
        texts: list[str],
        metadatas: list[dict] | None = None,
        namespace: str = "episodic",
    ) -> list[str]:
        metas = metadatas or [{} for _ in texts]
        if len(metas) != len(texts):
            metas = [{} for _ in texts]
        vecs = self._emb.embed(texts)
        if self._embedder_dim is None and vecs:
            self._embedder_dim = len(vecs[0])
        ids: list[str] = []
        with self._lock:
            bucket = self._data.setdefault(namespace, [])
            for t, m, v in zip(texts, metas, vecs):
                self._seq += 1
                cid = f"{namespace}-{self._seq}"
                bucket.append(
                    {
                        "id": cid,
                        "text": t,
                        "vec": v,
                        "meta": m,
                        "ts": time.time(),
                    }
                )
                ids.append(cid)
            self._bump_version()
            self._save_ns(namespace)
        return ids

    async def aadd(
        self,
        texts: list[str],
        metadatas: list[dict] | None = None,
        namespace: str = "episodic",
    ) -> list[str]:
        metas = metadatas or [{} for _ in texts]
        if len(metas) != len(texts):
            metas = [{} for _ in texts]
        vecs = await self._emb.aembed(texts)  # 异步嵌入（网络/CPU，循环内 await）
        if self._embedder_dim is None and vecs:
            self._embedder_dim = len(vecs[0])
        # 写入 + 落盘属 CPU/同步 IO，卸载到线程池，避免阻塞事件循环
        def _run() -> list[str]:
            ids: list[str] = []
            with self._lock:
                bucket = self._data.setdefault(namespace, [])
                for t, m, v in zip(texts, metas, vecs):
                    self._seq += 1
                    cid = f"{namespace}-{self._seq}"
                    bucket.append(
                        {
                            "id": cid,
                            "text": t,
                            "vec": v,
                            "meta": m,
                            "ts": time.time(),
                        }
                    )
                    ids.append(cid)
                self._bump_version()
                self._save_ns(namespace)
            return ids
        return await asyncio.to_thread(_run)

    def remove(self, namespace: str, item_id: str) -> bool:
        with self._lock:
            bucket = self._data.get(namespace)
            if not bucket:
                return False
            before = len(bucket)
            bucket[:] = [it for it in bucket if it["id"] != item_id]
            removed = len(bucket) != before
            if removed:
                self._bump_version()
                self._save_ns(namespace)
            return removed

    async def aremove(self, namespace: str, item_id: str) -> bool:
        """remove 的异步版本：同步文件落盘卸载到线程池。"""
        return await asyncio.to_thread(self.remove, namespace, item_id)

    def clear_namespace(self, namespace: str) -> None:
        with self._lock:
            self._data[namespace] = []
            self._bump_version()
            self._save_ns(namespace)

    def filter_remove(self, namespace: str, predicate) -> int:
        """在锁内移除满足 predicate(item)->bool 的条目，返回移除条数。"""
        with self._lock:
            bucket = self._data.get(namespace)
            if not bucket:
                return 0
            before = len(bucket)
            bucket[:] = [it for it in bucket if not predicate(it)]
            removed = before - len(bucket)
            if removed:
                self._bump_version()
                self._save_ns(namespace)
            return removed

    # ── 检索 ──
    def _collect(
        self, ns: list[str], query_vec: list[float], min_score: float
    ) -> tuple[list[RetrievedChunk], list[dict]]:
        """按命名空间聚合候选，返回 (结果列表, 全量 item 列表)。

        **余弦计算走 numpy 矩阵缓存**（2026-12-08）：原实现对每条候选调一次纯
        Python ``_cosine``（两个生成器表达式 + 三次求和），实测本机知识库
        （819 条 × 1024 维）单次检索 **105 ms**，占 lore_vector 通道耗时的 99%。
        改为 ``A @ q`` 一次 matvec 后 **2.9 ms（36×）**。

        语义契约（由 ``tests/test_vector_index_equivalence.py`` 用性质测试锁定）：
        分数 = ``(A[i]·q) / (‖A[i]‖·‖q‖)``，与 ``_cosine`` 同定义；数值差在
        1e-15 量级（浮点结合律），排序在真实数据上逐位一致。
        """
        results: list[RetrievedChunk] = []
        all_items: list[dict] = []
        with self._lock:
            for n in ns:
                bucket = self._data.get(n, [])
                if not bucket:
                    continue
                all_items.extend(bucket)
                scores = self._cosine_column(n, bucket, query_vec)
                w = _ns_weight(n)
                for item, base in zip(bucket, scores):
                    if base <= 0:
                        continue
                    score = round(float(base) * w, 4)
                    if score < min_score:
                        continue
                    meta = dict(item.get("meta", {}))
                    meta.setdefault("namespace", n)
                    meta.setdefault("id", item["id"])
                    # 时间戳透传进 metadata，供长期记忆时间衰减重排使用
                    meta.setdefault("ts", item.get("ts", 0.0))
                    results.append(
                        RetrievedChunk(text=item["text"], score=score, metadata=meta)
                    )
        return results, all_items

    def _cosine_column(
        self, namespace: str, bucket: list[dict], query_vec: list[float]
    ) -> "np.ndarray":
        """算出 ``bucket`` 每条目与查询的余弦（与 bucket 等长、对齐）。

        为什么按**命名空间**分别缓存而不是一次性拼全库：不同命名空间的维度可能
        不同（嵌入器切换中途落盘的历史数据），拼在一起会让维度判定退化。
        命名空间级别的粒度也让缓存键与 ``_collect`` 的循环天然对齐。

        维度不一致的条目：原实现逐条打 warning 并返回 0。这里把它们整体剔除
        （得 0 分、不进候选），warning 只在**整批**不可用时打一次——避免
        819 条脏数据刷出 819 行日志。
        """
        key = (tuple(sorted({namespace})), self._version, len(bucket))
        # 2026-12-15 修（审查 P2-3）：把**查询向量的维度**传给缓存层，只建
        # 「与查询同维度」的那部分行。旧实现按库内众数维度建矩阵，查询维度与
        # 众数不同时下面 shape 检查直接整批返回 0 —— 少数派维度的条目本来
        # 能得分（旧 `_cosine` 逐条比长度）却被静默丢掉。
        q = np.asarray(query_vec, dtype=np.float64)
        matrix, norms, usable = self._vec_cache.get(key, bucket, dim=q.shape[0])
        if not usable:
            # 查询维度在这个命名空间里一条都匹配不上（整批不可比）→ 一次 warning
            # 说明原因，别让"检索什么都搜不到"变成无迹可寻的静默故障。
            logger.warning(
                "查询向量维度（%d）与命名空间 %s 的库内向量维度全部不一致，该批按 0 分处理；"
                "请检查嵌入器配置或重建知识库向量",
                q.shape[0], namespace,
            )
            return np.zeros(len(bucket), dtype=np.float64)
        if matrix.shape[1] != q.shape[0]:
            # 理论上不可达（get 已按 q.shape[0] 过滤）；留作防御性短路。
            logger.warning(
                "查询向量维度（%d）与命名空间 %s 的库内维度（%d）不一致，该批按 0 分处理；"
                "请检查嵌入器配置或重建知识库向量",
                q.shape[0], namespace, matrix.shape[1],
            )
            return np.zeros(len(bucket), dtype=np.float64)
        scores = cosine_scores(q, matrix, norms)
        if len(usable) == len(bucket):
            return scores
        # 有条目被剔除：把分数散射回原下标（剔除项保持 0）——顺序必须与 bucket 对齐，
        # 否则 `zip(bucket, scores)` 会把分数配给错误的条目（静默串行）。
        out = np.zeros(len(bucket), dtype=np.float64)
        pos = {id(it): i for i, it in enumerate(usable)}
        for j, it in enumerate(bucket):
            k = pos.get(id(it))
            if k is not None:
                out[j] = scores[k]
        return out

    def _bm25_scores(
        self, all_items: list[dict], ns_key: tuple, query: str
    ) -> dict[str, float]:
        """返回 {item_id: bm25_score}，BM25 索引按 (ns, 版本) 缓存，避免每次请求重复建索引。

        加锁保护缓存读写（asearch 经 asyncio.to_thread 在多线程并发时安全）。
        """
        key = (ns_key, self._version)
        with self._lock:
            cached = self._bm25_cache.get(key)
            if cached is None:
                docs = [it["text"] for it in all_items]
                bm = _BM25(docs)
                self._bm25_cache[key] = (all_items, bm)
                # 控制缓存规模
                if len(self._bm25_cache) > 32:
                    self._bm25_cache.pop(next(iter(self._bm25_cache)))
            items_cached, bm = self._bm25_cache[key]
        scores = bm.scores(query)
        return {
            items_cached[i]["id"]: scores[i] for i in range(len(items_cached))
        }

    def _rerank(
        self,
        results: list[RetrievedChunk],
        all_items: list[dict],
        ns: list[str],
        query: str,
        top_k: int,
        hybrid: bool,
        hybrid_alpha: float,
        candidate_mult: int,
    ) -> list[RetrievedChunk]:
        if not results:
            return []
        # 关键修复：先按稠密分降序排序，再取候选集，
        # 否则按命名空间遍历序切片会漏掉出现在靠后命名空间的高分结果。
        results.sort(key=lambda c: c.score, reverse=True)
        if hybrid and len(results) > top_k:
            cand = results[: max(top_k, min(len(results), top_k * candidate_mult))]
            # 混合重排：稠密向量分 + BM25 稀疏分，各自按最大值相对归一化后加权融合，
            # 提升关键词命中精度（相对归一化避免被 min-max 把弱稠密项清零）。
            bm25_by_id = self._bm25_scores(all_items, tuple(ns), query)
            bvals = [bm25_by_id.get(c.metadata["id"], 0.0) for c in cand]
            dmax = max(c.score for c in cand) or 1.0
            bmax = max(bvals) or 1.0
            for c, b in zip(cand, bvals):
                dn = c.score / dmax
                bn = b / bmax
                c.score = round((1.0 - hybrid_alpha) * dn + hybrid_alpha * bn, 4)
            cand.sort(key=lambda x: x.score, reverse=True)
            return cand[:top_k]
        return results[:top_k]

    def search(
        self,
        query: str,
        top_k: int = 3,
        namespaces: Iterable[str] | None = None,
        min_score: float = 0.0,
        hybrid: bool = False,
        hybrid_alpha: float = DEFAULT_HYBRID_ALPHA,
        candidate_mult: int = DEFAULT_HYBRID_CANDIDATES,
    ) -> list[RetrievedChunk]:
        ns = list(namespaces or self._namespaces)
        qv = self._emb.embed_query(query)  # 同步查询嵌入（离线/测试路径）
        if self._embedder_dim is None:
            self._embedder_dim = len(qv)
        results, all_items = self._collect(ns, qv, min_score)
        return self._rerank(
            results, all_items, ns, query, top_k, hybrid, hybrid_alpha, candidate_mult
        )

    async def asearch(
        self,
        query: str,
        top_k: int = 3,
        namespaces: Iterable[str] | None = None,
        min_score: float = 0.0,
        hybrid: bool = False,
        hybrid_alpha: float = DEFAULT_HYBRID_ALPHA,
        candidate_mult: int = DEFAULT_HYBRID_CANDIDATES,
    ) -> list[RetrievedChunk]:
        ns = list(namespaces or self._namespaces)
        qv = await self._emb.aembed_query(query)  # 异步查询嵌入（请求路径，不阻塞循环）
        if self._embedder_dim is None:
            self._embedder_dim = len(qv)
        # 全量余弦 + BM25 重排属 CPU 密集，卸载到线程池，避免阻塞事件循环
        def _run() -> list[RetrievedChunk]:
            results, all_items = self._collect(ns, qv, min_score)
            return self._rerank(
                results, all_items, ns, query, top_k, hybrid, hybrid_alpha, candidate_mult
            )
        return await asyncio.to_thread(_run)

    async def aclose(self) -> None:
        """关闭注入的嵌入器连接池（若有）。"""
        aclose = getattr(self._emb, "aclose", None)
        if aclose is not None:
            await aclose()

    def count(self, namespace: str | None = None) -> dict[str, int]:
        with self._lock:
            if namespace:
                return {namespace: len(self._data.get(namespace, []))}
            return {ns: len(b) for ns, b in self._data.items()}

    @property
    def version(self) -> int:
        """数据版本号：任何写入/删除/重载都会递增，供外部缓存（如图谱证据索引）失效。"""
        return self._version

    def list_items(self, namespace: str) -> list[dict]:
        """返回某命名空间全部条目（含 id/text/meta/ts），供按 key 查重等全量扫描。

        - 锁内读取，返回拷贝：item dict 与 meta dict 均复制（vec 引用即可，
          调用方只读不写；meta 复制避免调用方误改污染内部数据）。
        - 若需检索语义请用 search/asearch；本方法专为「元数据扫描」设计
          （如 UserProfile 按去重键查重、提醒扫描），条目数受硬上限约束，成本可控。
        """
        with self._lock:
            bucket = self._data.get(namespace, [])
            return [{**it, "meta": dict(it.get("meta", {}))} for it in bucket]

    # ── 持久化 ──
    def _meta_path(self) -> Path:
        return self._dir / _KB_META_FILENAME

    def _load_meta(self) -> None:
        """读取向量库元信息（生成向量时的嵌入器名与维度）。"""
        self._saved_embedder_meta = {}
        if not self._dir:
            return
        try:
            data = json.loads(self._meta_path().read_text(encoding="utf-8"))
            if isinstance(data, dict):
                self._saved_embedder_meta = data
        except (OSError, ValueError, TypeError):
            self._saved_embedder_meta = {}

    def _save_meta(self) -> None:
        """原子写回当前嵌入器元信息。"""
        if not self._dir:
            return
        try:
            tmp = self._dir / ".kb_meta.tmp"
            tmp.write_text(
                json.dumps(
                    {
                        "embedder_name": self._embedder_name,
                        "embedder_dim": int(self._embedder_dim or 0),
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            tmp.replace(self._meta_path())
        except OSError:
            pass

    def _path(self, ns: str) -> Path:
        # 命名空间可能含 Windows 非法文件名字符（如 events:<character_id> 的冒号），
        # 落盘时统一做 URL 编码转义，加载时反向解码，保证跨平台持久化不丢数据。
        return self._dir / f"{quote(ns, safe='')}.json"

    def _save_ns(self, ns: str) -> None:
        if not self._dir:
            return
        try:
            tmp = self._dir / f".{quote(ns, safe='')}.tmp"
            data = self._data.get(ns, [])
            tmp.write_text(
                json.dumps(data, ensure_ascii=False),
                encoding="utf-8",
            )
            tmp.replace(self._path(ns))  # 原子替换
            self._save_meta()
        except OSError:
            pass

    def _reembed_ns_if_needed(self, ns: str, data: list[dict]) -> None:
        """检测持久化向量与当前嵌入器是否一致，不一致则自动重嵌入。

        典型场景：Ollama 启动时不可用 → hashing 兜底写入；后续 Ollama 恢复，
        同一知识库会混存两套不可比向量。自动用当前嵌入器重建，保证余弦分数有效。
        """
        if not self._embedder_dim or not data:
            return
        current_dim = int(self._embedder_dim)
        saved_name = self._saved_embedder_meta.get("embedder_name")
        try:
            saved_dim = int(self._saved_embedder_meta.get("embedder_dim", 0))
        except (TypeError, ValueError):
            saved_dim = 0
        sample_len = len(data[0].get("vec") or [])

        # 元信息完整且与当前嵌入器一致，且样本维度吻合 → 无需重建
        if (
            saved_name
            and saved_name == self._embedder_name
            and saved_dim == current_dim
            and sample_len == current_dim
        ):
            return
        # 元信息已知但不一致（切换过 embedder/model）→ 重建；
        # 维度不一致也是明确的重建信号。
        mismatch_known = bool(
            saved_name
            and (
                saved_name != self._embedder_name
                or saved_dim != current_dim
                or sample_len != current_dim
            )
        ) or (sample_len and sample_len != current_dim)
        if not mismatch_known:
            # 历史数据没有元信息且维度恰好相同：无法判断旧向量来自哪个嵌入器，
            # 保守起见不自动重建（避免 Ollama 临时不可用回退 hashing 时把语义向量洗掉）。
            logger.info(
                "知识库命名空间 %s 缺少嵌入器元信息，且维度与当前嵌入器一致，"
                "跳过自动重建（如检索质量异常，请删除该命名空间后重新导入）",
                ns,
            )
            return
        texts = [str(it.get("text") or "").strip() for it in data]
        if not any(texts):
            return
        logger.warning(
            "知识库命名空间 %s 的嵌入器已变化（保存=%s/%d，当前=%s/%d，样本维度=%d），"
            "正在用当前嵌入器自动重建向量",
            ns, saved_name or "unknown", saved_dim,
            self._embedder_name, current_dim, sample_len,
        )
        try:
            vecs = self._emb.embed(texts)
        except Exception as exc:  # noqa: BLE001
            logger.warning(
                "自动重建命名空间 %s 的向量失败（保留旧数据，检索质量可能下降）：%s",
                ns, exc,
            )
            return
        if len(vecs) != len(data):
            return
        for it, vec in zip(data, vecs):
            it["vec"] = vec
        try:
            self._save_ns(ns)
        except Exception as exc:  # noqa: BLE001
            logger.warning("保存重嵌入后的命名空间 %s 失败：%s", ns, exc)

    def _load(self) -> None:
        try:
            for f in self._dir.glob("*.json"):
                if f.stem.startswith("."):
                    continue
                # 文件名是 URL 编码后的命名空间，解码还原（兼容历史未编码文件）
                try:
                    ns = unquote(f.stem)
                except Exception:  # noqa: BLE001
                    ns = f.stem
                # ⚠ 形状预筛，避免"解析 82MB 只为丢掉"（2026-12-08 实测）：
                # `knowledge_dir` 与剧情/正典层**共用同一个目录**，里面还有
                # graph_<cid>.json（52MB）、plot_corpus_<cid>.json（20.6MB）、
                # plot_graph_<cid>.json（9.7MB）等**不是本库数据**的文件。
                # 旧实现对每个 *.json 都 `json.loads` 全文，然后因为"顶层不是 list"
                # 走 `continue` 丢掉——净效果是把 82MB JSON 白解析一遍，
                # 占 build_knowledge_base 的 1.97s 里的绝大部分。
                # 这里先看首个非空白字符：本库落盘格式是 `json.dump(list)`，
                # 故首字符必为 `[`；不是 `[` 的文件必然不是本库命名空间，直接跳过。
                # 语义**完全等价**（旧代码对非 list 顶层同样什么都不做），
                # 但把 82MB 的解析换成了 82 次单字节读取。
                try:
                    if not self._looks_like_namespace_file(f):
                        continue
                    data = json.loads(f.read_text(encoding="utf-8"))
                except (OSError, ValueError, TypeError):
                    continue
                if isinstance(data, list):
                    self._data[ns] = data
                    # 维持自增 id 不回退
                    for it in data:
                        try:
                            num = int(str(it.get("id", "")).split("-")[-1])
                            self._seq = max(self._seq, num)
                        except (ValueError, TypeError):
                            pass
                    self._reembed_ns_if_needed(ns, data)
            # 加载完成，重置版本（使 BM25 缓存失效，重新基于磁盘内容建索引）
            self._version = 0
            self._bm25_cache.clear()
            # 2026-12-15 修（审查 P2-3）：向量矩阵缓存同样必须清 —— 版本号重置
            # 回 0 后，旧的 (ns, 0, n) 键会**命中加载前建的矩阵**（内容已变），
            # 检索静默用旧向量打分。`_bump_version` 会清两者，`_load` 这里漏了。
            self._vec_cache.clear()
        except OSError:
            pass

    @staticmethod
    def _looks_like_namespace_file(path: Path) -> bool:
        """该文件的首个非空白字符是否为 ``[``（= 本库落盘格式）。

        本库 ``_save_ns`` 写的是 ``json.dumps(list_of_items)``，顶层必为数组。
        剧情/正典层的图谱与语料文件顶层是对象，会在第一个字符就被排除——
        省掉整份解析（实测最大一份 52MB）。

        读不到（权限/IO）时返回 True：让上层走原来的异常路径，保持错误可见性不变。
        """
        try:
            with path.open("r", encoding="utf-8") as fh:
                while True:
                    ch = fh.read(1)
                    if not ch:
                        return False   # 空文件：无论如何都解析不出列表
                    if not ch.isspace():
                        return ch == "["
        except OSError:
            return True
