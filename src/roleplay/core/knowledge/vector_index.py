"""向量矩阵缓存：把「每查询全量 Python 余弦」换成「一次 matvec」。

**为什么需要（2026-12-08 实测）**

``KnowledgeBase._collect`` 对每个候选条目调一次 ``_cosine(query_vec, item["vec"])``，
而 ``_cosine`` 是纯 Python 双生成器：``sum(x*y for ...)`` + 两个 ``sum(v*v ...)``。
实测本机知识库（819 条 × 1024 维）：

============================  ==========
实现                             p50
============================  ==========
纯 Python ``_cosine`` 全扫        105.0 ms
numpy ``A @ q`` 一次 matvec        2.9 ms
============================  ==========

**36×**，而且 numpy 那条还顺带算了第二个范数（下面解释为什么必须算）。

**为什么不能简单地"预归一化后点积"**

最省事的做法是把每条向量预先归一化、查询也归一化，然后 ``sim = A @ q``，
省掉两次开方。但那要求**在建索引时**就知道向量范数并且数据不可变——而本库的
写入路径有 ``add`` / ``aadd`` / ``remove`` / ``_load`` / ``_reembed_ns_if_needed``
五处，任何一处漏更新归一化缓存，检索结果就会**静默错**（分数不再等于余弦，
而是「残缺余弦」，排序在长文本上系统性地偏向模长大的条目）。

因此这里选择**只缓存原始矩阵 + 行范数**，查询侧照常算余弦：

    sim[i] = (A[i] · q) / (‖A[i]‖ · ‖q‖)

结果与 ``_cosine`` **数学同定义、数值差 ≤ 1e-15**（浮点结合律）。缓存键是
``(命名空间元组, 数据版本号)``——与本模块既有的 BM25 缓存同一套失效机制
（``_bump_version`` 递增 ``_version``），所以五处写入路径一处都不用改。

**零依赖退化**：numpy 在本项目是基线依赖（``pyproject.toml`` 的 ``dependencies``
已声明，理由见那里的注释），但仍保留纯 Python 路径——维度不一致的判定、
空向量、以及"某条 vec 是 list 而非 ndarray"的历史数据都走原实现，保证
行为不因向量化而改变。
"""
from __future__ import annotations

import math
import threading

import numpy as np

__all__ = ["VectorMatrixCache", "cosine_scores"]


class VectorMatrixCache:
    """命名空间 → (矩阵, 行范数, 条目 id 顺序) 的缓存。

    线程安全（与 ``KnowledgeBase._lock`` 同一把锁由调用方持有，这里只做
    「按版本号判定是否重建」）。

    缓存规模上限 8 个条目：命名空间组合在生产里只有 ``(persona, events, web,
    episodic)`` 默认集与 ``lore_*`` / ``events:<cid>`` 等少数几种，8 足够且能
    挡住"每个 session_id 一个命名空间"这类调用方把缓存打爆（每个矩阵 819×1024
    float64 约 6.7 MB，无上限会 OOM）。
    """

    MAX_ENTRIES = 8

    def __init__(self) -> None:
        self._cache: dict[tuple, tuple[np.ndarray, np.ndarray, list[dict]]] = {}
        self._hits = 0
        self._builds = 0

    def get(
        self, key: tuple, items: list[dict], dim: int | None = None
    ) -> tuple[np.ndarray, np.ndarray, list[dict]]:
        """取（或重建）该 key 的矩阵。

        返回 ``(matrix, norms, usable_items)``：
        - ``matrix``：``(n, d)`` float64；
        - ``norms``：``(n,)`` 行范数（已把 0 范数钳成 ``inf``，等价于原实现的
          "范数是 0 → 返回 0 分"，见 :func:`cosine_scores`）；
        - ``usable_items``：与矩阵行对齐的条目子集（**维度不一致的条目被剔除**，
          它们在原实现里会打 warning 并得 0 分，剔除等价）。

        ``dim``（2026-12-15 新增，修审查 P2-3）：**指定矩阵列数**（= 查询向量的
        维度）。给了 ``dim`` 就只收 ``len(vec) == dim`` 的条目，缓存键自动带上
        ``dim``。

        ⚠️ 为什么必须有这个参数：旧实现只按**库内众数维度**建矩阵，而
        ``_cosine_column`` 在"查询维度 ≠ 矩阵列数"时整批返回全 0。于是当命名
        空间里混了两种维度（嵌入器切换中途落盘/部分重建）且查询恰好是**少数派
        维度**时，原本能得分的那几条（旧 ``_cosine`` 是逐条比长度的）全被静默
        丢掉——检索"突然什么都搜不到"，无异常无日志（只有一条 warning）。
        传 ``dim=查询维度`` 后，矩阵只含与查询**可比**的行，其余散射为 0，
        与逐条 ``_cosine`` 的口径完全一致。

        ``dim=None`` 保持旧行为（取库内众数维度），仅供直接调用缓存层的测试用。
        """
        ckey = key if dim is None else (key, int(dim))
        cached = self._cache.get(ckey)
        if cached is not None:
            self._hits += 1
            return cached

        if dim is not None:
            # 指定列数：只留与查询同维度的行（其余在逐条 _cosine 口径下本来就
            # 是 0 分，剔除等价）。
            usable = [
                it for it in items
                if it.get("vec") and len(it["vec"]) == int(dim)
            ]
            if not usable:
                entry = (np.zeros((0, 0), dtype=np.float64),
                         np.zeros(0, dtype=np.float64), [])
                self._put(ckey, entry)
                return entry
            matrix = np.asarray([it["vec"] for it in usable], dtype=np.float64)
            norms = np.linalg.norm(matrix, axis=1)
            norms = np.where(norms > 0.0, norms, np.inf)
            entry = (matrix, norms, usable)
            self._put(ckey, entry)
            return entry

        # 维度取众数：历史库里可能混有不同维度的条目（嵌入器切换中途落盘）。
        # 用众数而非"第一条的维度"，避免一条脏数据把整个命名空间判成不可用。
        dims: dict[int, int] = {}
        for it in items:
            vec = it.get("vec")
            if vec:
                dims[len(vec)] = dims.get(len(vec), 0) + 1
        if not dims:
            entry = (np.zeros((0, 0), dtype=np.float64),
                     np.zeros(0, dtype=np.float64), [])
            self._put(ckey, entry)
            return entry
        dim = max(dims, key=lambda d: (dims[d], d))

        usable = [it for it in items if it.get("vec") and len(it["vec"]) == dim]
        matrix = np.asarray([it["vec"] for it in usable], dtype=np.float64)
        norms = np.linalg.norm(matrix, axis=1) if len(usable) else np.zeros(0)
        # 0 范数 → 用 inf 代替，使 1/(‖A‖‖q‖) 恰为 0（与原实现 "return 0.0" 等价，
        # 且不会产生 0/0 的 NaN 污染整个数组）。
        norms = np.where(norms > 0.0, norms, np.inf)
        entry = (matrix, norms, usable)
        self._put(ckey, entry)
        return entry

    def _put(self, key: tuple, entry) -> None:
        if len(self._cache) >= self.MAX_ENTRIES:
            # FIFO 淘汰（dict 保序）：够用且比 LRU 少一次写入时的移动
            self._cache.pop(next(iter(self._cache)))
        self._cache[key] = entry
        self._builds += 1

    def clear(self) -> None:
        self._cache.clear()

    def stats(self) -> dict:
        """缓存命中率（供 /health 与测试观察，不参与业务）。"""
        total = self._hits + self._builds
        return {
            "entries": len(self._cache),
            "hits": self._hits,
            "builds": self._builds,
            "hit_rate": round(self._hits / total, 4) if total else 0.0,
        }


def cosine_scores(
    query: np.ndarray, matrix: np.ndarray, norms: np.ndarray
) -> np.ndarray:
    """``query`` 与 ``matrix`` 每行的余弦相似度（与 ``_cosine`` 同定义）。

    边界（全部与纯 Python 版对齐）：
    - 空矩阵 → 空数组；
    - 查询全零 → 全 0（不是 NaN）；
    - 某行全零 → 该行 0（``norms`` 为 ``inf``，``1/(inf*x)=0``）；
    - 查询维度与矩阵不一致 → **全 0**（原实现逐条打 warning 并返回 0；
      这里由调用方在维度不一致时直接短路，见 :func:`_scores_for_query`）。
    """
    if matrix.size == 0:
        return np.zeros(0, dtype=np.float64)
    qn = float(np.linalg.norm(query))
    if qn == 0.0 or not math.isfinite(qn):
        return np.zeros(matrix.shape[0], dtype=np.float64)
    dots = matrix @ query
    scores = dots / (norms * qn)
    # 钳到合法值域 [-1, 1]。
    #
    # 为什么必须钳（2026-12-09 属性测试发现）：余弦相似度的**数学定义**域就是
    # [-1, 1]，越界在数学上不可能，所以出现越界一定是浮点误差，不是真实结果。
    #
    # 成因是**次正规数**（subnormal，约 < 2.2e-308）区间的精度坍塌：
    #   输入 a=[1.0]，b=[5.20881126e-161]
    #   np.linalg.norm(b) 得到 5.208090240835352e-161（而非 b 本身）
    #   于是 (a·b)/(‖a‖·‖b‖) = 1.0001384421…  ← 越界 1.4e-4
    # 注意误差量级与真实向量的数量级无关：`norms` 在**每个分量都很小**时
    # 才会丧失精度，所以正常嵌入（1024 维、量级 1e-2~1e0）不受影响。
    #
    # 不改成"放宽测试容差"：容差放宽会同时掩盖真实的计算错误（比如漏乘范数
    # 会让分数整体跑到 1e0 量级）；钳位只修掉数学上不可能的那一小段。
    # 对排序的影响：越界值本来就会排在最前，钳成 1.0 后**排序不变**。
    return np.clip(scores, -1.0, 1.0)


class _NoLock:
    """占位锁，供不需要加锁的调用方（测试）复用同一接口。"""

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def lock_or_noop(lock: threading.RLock | None) -> threading.RLock | _NoLock:
    return lock if lock is not None else _NoLock()
