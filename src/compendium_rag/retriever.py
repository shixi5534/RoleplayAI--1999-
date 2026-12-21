"""图谱检索：实体链接 → PPR 展开激活 → 证据收集 → 三通道融合。

算法来源与取舍：
- **个性化 PageRank（PPR）** 作为图上的"展开激活"：以查询命中的实体为种子，
  边权 = confidence × 观察次数（对数压缩）作为转移权重，迭代至收敛。
  相比朴素 k-hop BFS，PPR 能让多跳关联自然浮到前排，且天然抑制热门节点的
  无差别扩散（这是 HippoRAG 系列在 multi-hop 上的核心增益点）。
- **三通道召回**：图通道（PPR 高分边挂的原文块）+ 提及通道（种子实体自身的
  出现块，覆盖属性类问题）+ 向量通道（bge-m3 语义兜底，覆盖图谱漏抽时）。
  三路用 RRF 融合——避免各通道分数量纲不一致导致的权重调参地狱。
"""
from __future__ import annotations

import math
import re
import threading
from collections import Counter
from dataclasses import dataclass, field
from itertools import pairwise
from pathlib import Path

import numpy as np

from .chunker import Chunk
from .graph_store import Edge, GraphStore


@dataclass
class Seed:
    eid: str
    name: str
    score: float
    how: str      # exact | alias | vector


@dataclass
class Evidence:
    chunk_id: str
    score: float
    channels: dict[str, float] = field(default_factory=dict)
    # 图通道的块分数（= 该块上最强那条边的分数），**不是**节点 PPR。
    # 原名 `ppr` 是误标：它来自 graph_channel 返回的 chunk_scores（见 retrieve）。
    graph_score: float = 0.0
    reasons: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {"chunk_id": self.chunk_id, "score": round(self.score, 6),
                "channels": {k: round(v, 6) for k, v in self.channels.items()},
                "graph_score": round(self.graph_score, 6), "reasons": self.reasons}


# ── 池宽 / 输出宽（G1）──

def default_pool_top_n(top_k: int) -> int:
    """池宽的历史公式：``max(top_k * 4, 24)``。

    单独抽成函数是为了让**所有**消费者引用同一处（计划 D2-5）：这个字面量
    原先散落在 ``retrieve`` 与十余个影子/诊断脚本里，改一处漏一处就会让
    "同一口径"的对照脚本悄悄跑在不同池宽上。
    """
    return max(int(top_k) * 4, 24)


def resolve_pool_top_n(top_k: int, pool_top_n: int | None = None) -> int:
    """显式池宽优先；``None`` → 回落 :func:`default_pool_top_n`（等价旧行为）。"""
    return default_pool_top_n(top_k) if pool_top_n is None else max(1, int(pool_top_n))


@dataclass
class RetrievalResult:
    """检索结果。

    **两个宽度的分工（G1 修复）**：``evidence`` 是**输出窗口**，条数 = ``top_k``；
    ``evidence_pool`` 是**融合候选池**（宽 = ``pool_top_n``，默认 ``max(top_k*4,24)``），
    只有显式索要时才填充（影子脚本 / 诊断 / 二次重排需要看池外的东西）。
    池宽与输出数曾经被同一个 ``top_k`` 绑死（``top_n=max(top_k*4,24)`` 又把结果原样
    返回），于是「``top_k`` 只控输出条数」这个契约名不副实——照 Elasticsearch 的
    ``rank_window_size`` / ``size`` 拆分。
    """

    query: str
    seeds: list[Seed] = field(default_factory=list)
    evidence: list[Evidence] = field(default_factory=list)
    edges: list[tuple[str, str, str, float]] = field(default_factory=list)
    graph_ok: bool = True
    note: str = ""
    # 融合候选池（宽 = pool_top_n）。None = 未索要，``to_dict`` 不输出该键
    # （默认关闭是为了不让工件/报告无谓膨胀——池比窗口大 4 倍）。
    evidence_pool: list[Evidence] | None = None

    def to_dict(self) -> dict:
        d = {
            "query": self.query,
            "graph_ok": self.graph_ok,
            "note": self.note,
            "seeds": [{"eid": s.eid, "name": s.name,
                       "score": round(s.score, 6), "how": s.how} for s in self.seeds],
            "edges": [{"src": s, "relation": r, "dst": d, "edge_score": round(p, 6)}
                      for s, r, d, p in self.edges],
            "evidence": [e.to_dict() for e in self.evidence],
        }
        if self.evidence_pool is not None:
            d["evidence_pool"] = [e.to_dict() for e in self.evidence_pool]
        return d


class ChunkIndex:
    """块向量索引（npz：向量矩阵 + chunk_id 顺序）。"""

    def __init__(self, chunk_ids: list[str], matrix: np.ndarray) -> None:
        self.chunk_ids = chunk_ids
        self.matrix = matrix
        self._pos = {c: i for i, c in enumerate(chunk_ids)}

    @property
    def size(self) -> int:
        return len(self.chunk_ids)

    @staticmethod
    def build(chunk_ids: list[str], vectors: list[list[float]]) -> "ChunkIndex":
        if not vectors:
            return ChunkIndex(list(chunk_ids), np.zeros((0, 0), dtype=np.float32))
        m = np.asarray(vectors, dtype=np.float32)
        if m.ndim == 1:                      # 空输入或单条退化情形
            m = m.reshape(1, -1) if m.size else np.zeros((0, 0), dtype=np.float32)
        if m.size == 0:
            return ChunkIndex(list(chunk_ids), np.zeros((0, 0), dtype=np.float32))
        norms = np.linalg.norm(m, axis=1, keepdims=True)
        norms[norms == 0] = 1.0
        return ChunkIndex(list(chunk_ids), m / norms)

    def search(self, qvec: list[float], top_k: int,
               min_score: float | None = None) -> list[tuple[str, float]]:
        """向量近邻检索。

        ``min_score``（G2）：**可选**的余弦相似度下限，``None`` = 完全关闭，
        此时逐结果与接线前完全一致（本仓库 bge-m3 中文语料实测分布
        0.32–0.67 / 中位 0.50，绝对阈值很容易把证据砍空，LightRAG 就因为这个
        副作用撤掉过 cosine threshold，所以默认必须关）。

        为什么过滤要放在**截断之前**：先取 top_k 再过滤，会出现「top_k 全是低分块
        → 过滤后空手」；而阈值语义是「这个查询没有足够相似的块」，应当是
        「在全部超阈值块里取前 top_k」。
        """
        if self.matrix.size == 0:
            return []
        q = np.asarray(qvec, dtype=np.float32)
        n = np.linalg.norm(q)
        if n == 0:
            return []
        q = q / n
        sims = self.matrix @ q
        if min_score is not None:
            keep = np.flatnonzero(sims >= float(min_score))
            if keep.size == 0:
                return []
            k = min(top_k, keep.size)
            idx = keep[np.argpartition(-sims[keep], k - 1)[:k]]
        else:
            k = min(top_k, len(sims))
            idx = np.argpartition(-sims, k - 1)[:k]
        idx = idx[np.argsort(-sims[idx], kind="stable")]
        # 次级键 chunk_id：`argsort` 在并列（同 cos、重复块）时保留的是
        # `argpartition` 的候选序，那是选择算法的内部产物，不该决定证据先后。
        # 全序 (-score, chunk_id) 与 rrf_fuse / LexicalIndex 的纪律一致。
        hits = [(self.chunk_ids[i], float(sims[i])) for i in idx]
        hits.sort(key=lambda kv: (-kv[1], kv[0]))
        return hits

    def save(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        np.savez_compressed(path, chunk_ids=np.array(self.chunk_ids, dtype=object),
                            matrix=self.matrix)

    @staticmethod
    def load(path: Path) -> "ChunkIndex":
        d = np.load(path, allow_pickle=True)
        return ChunkIndex([str(x) for x in d["chunk_ids"]], d["matrix"])


class EntityVectorIndex:
    """实体名向量索引（查询侧实体链接的向量兜底）。"""

    def __init__(self, eids: list[str], names: list[str], matrix: np.ndarray) -> None:
        self.eids = eids
        self.names = names
        self.matrix = matrix

    @staticmethod
    def build(eids: list[str], names: list[str],
              vectors: list[list[float]]) -> "EntityVectorIndex":
        if not vectors:
            return EntityVectorIndex(list(eids), list(names),
                                     np.zeros((0, 0), dtype=np.float32))
        m = np.asarray(vectors, dtype=np.float32)
        if m.ndim == 1:
            m = m.reshape(1, -1) if m.size else np.zeros((0, 0), dtype=np.float32)
        if m.size == 0:
            return EntityVectorIndex(list(eids), list(names),
                                     np.zeros((0, 0), dtype=np.float32))
        norms = np.linalg.norm(m, axis=1, keepdims=True)
        norms[norms == 0] = 1.0
        return EntityVectorIndex(list(eids), list(names), m / norms)

    def search(self, qvec: list[float], top_k: int,
               min_score: float | None = None) -> list[tuple[str, str, float]]:
        """实体向量近邻。

        ``min_score``（G2）与 :meth:`ChunkIndex.search` 同语义：过滤在截断之前，
        ``None`` = 关闭（默认）。实体名向量由名称拼串编码，短名/单字母名的
        向量本身区分度就低，阈值在这里比在块上更危险，所以同样默认关。
        """
        if self.matrix.size == 0:
            return []
        q = np.asarray(qvec, dtype=np.float32)
        n = np.linalg.norm(q)
        if n == 0:
            return []
        q = q / n
        sims = self.matrix @ q
        if min_score is not None:
            keep = np.flatnonzero(sims >= float(min_score))
            if keep.size == 0:
                return []
            k = min(top_k, keep.size)
            idx = keep[np.argpartition(-sims[keep], k - 1)[:k]]
        else:
            k = min(top_k, len(sims))
            idx = np.argpartition(-sims, k - 1)[:k]
        idx = idx[np.argsort(-sims[idx], kind="stable")]
        # 并列时按 eid 定序（理由同 ChunkIndex.search）。
        hits = [(self.eids[i], self.names[i], float(sims[i])) for i in idx]
        hits.sort(key=lambda kv: (-kv[2], kv[0]))
        return hits

    def save(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        np.savez_compressed(path,
                            eids=np.array(self.eids, dtype=object),
                            names=np.array(self.names, dtype=object),
                            matrix=self.matrix)

    @staticmethod
    def load(path: Path) -> "EntityVectorIndex":
        d = np.load(path, allow_pickle=True)
        return EntityVectorIndex([str(x) for x in d["eids"]],
                                 [str(x) for x in d["names"]], d["matrix"])


# ── 实体名匹配 ──

RE_ASCII_WORD = re.compile(r"[A-Za-z0-9_]")


def _name_matches(name: str, ql: str) -> bool:
    """判断实体名是否出现在查询里（对短名/西文名做词边界约束）。

    为什么不能直接 ``name in query``：本作有大量**单字符/短西文角色名**——
    ``X``（语料 841 行）、``J``（622）、``Z``（557）、``37``（999）、``APPLe``，
    它们是货真价实的角色。朴素的子串匹配会让 ``X`` 命中任何含 x 的英文单词
    （如 "max"），也会让查询里顺便出现的字母污染种子集。
    因此：纯 ASCII 名要求**词边界**；中日韩名长度 ≥ 2 做子串匹配，
    单字同样要求边界（避免「火」命中「火焰」）。
    """
    if not name or not ql:
        return False
    is_ascii = all(ord(c) < 128 for c in name)
    if is_ascii:
        pat = re.compile(r"(?<![A-Za-z0-9_])" + re.escape(name.lower()) +
                         r"(?![A-Za-z0-9_])")
        return bool(pat.search(ql))
    if len(name) >= 2:
        return name in ql
    return bool(re.search(r"(?<![\u4e00-\u9fff])" + re.escape(name) +
                          r"(?![\u4e00-\u9fff])", ql))


def _lex_tokens(s: str) -> list[str]:
    """词面检索的分词：英文数字按词 + 中文字符 bigram。

    中文无空格，用字符 bigram 是最省事且对专名/术语召回稳健的近似
    （实测在盲测集上 graph_only 口径 0.50 -> 0.84）。

    **性能（2026-12-08）**：这条路在 3695 块建索引时被调 3695 次，原实现用
    ``"".join(zh[i:i+2]) for i in range(len(zh)-1)`` 逐 bigram 拼接字符串——
    实测全量建索引期间产生 **248 万次 ``str.join``**（1.43 s，占冷启动 38%）。
    改成 ``list(zip(zh, zh[1:]))``（C 层 pair 生成）+ 一次 ``map`` 拼接，语义
    完全等价（都是「相邻两个字组成一个 token，按出现顺序」），但避免了
    Python 层逐次索引切片。输出逐位不变，由 ``test_lexical_index_equivalence`` 锁定。
    """
    s = (s or "").lower()
    toks = re.findall(r"[a-z0-9]+", s)
    zh = re.findall(r"[\u4e00-\u9fff]", s)
    if len(zh) > 1:
        # 相邻二字组；`pairwise` 的迭代序 = 原 `range(len(zh)-1)` 的下标序
        toks += list(map("".join, pairwise(zh)))
    return toks


# ── 图算法 ──

def build_adjacency(graph: GraphStore) -> tuple[
        dict[str, list[tuple[str, float]]], dict[str, float], list[Edge]]:
    """构造无向加权邻接表（关系是有方向的，但激活应当双向传播）。

    权重 = confidence（下限 0.1）× (1 + log(1 + count))，即"出现多次的边更可信"，
    但对数压缩防止高频边垄断转移概率。
    """
    adj: dict[str, list[tuple[str, float]]] = {}
    weight_sum: dict[str, float] = {}
    usable: list[Edge] = []
    for e in graph.edges:
        w = max(0.1, e.confidence) * (1.0 + math.log1p(max(0, e.count - 1)))
        adj.setdefault(e.src, []).append((e.dst, w))
        adj.setdefault(e.dst, []).append((e.src, w))
        weight_sum[e.src] = weight_sum.get(e.src, 0.0) + w
        weight_sum[e.dst] = weight_sum.get(e.dst, 0.0) + w
        usable.append(e)
    return adj, weight_sum, usable


class _PPRAdjacencyCSR:
    """无向加权邻接表的 CSR 数组形态（PPR 的 numpy 内核输入）。

    **为什么存在**（2026-12-08 实测）：``personalized_pagerank`` 在本仓库真实
    图上（5900 节点 / 54 220 条有向邻接）单次查询 **930–1050 ms**，占 compendium
    通道整轮耗时的 95% 以上。cProfile 显示钱全花在两件事上：

    1. 每轮对**每个节点**重算 ``sum(w for _, w in nbrs)``——这个行权重和在整条
       查询里是常量，却被重算了 47–50 遍（实测 350k 次 ``sum`` / 5 次查询）；
    2. 每轮 5.3 万次 dict 读写（``nxt[m] = nxt.get(m, 0.0) + ...``），
       单次查询约 455 万次 ``dict.get``。

    本类把这两件事都消掉：行权重和预编译成 ``inv_wsum``（含 ``wsum or 1.0``
    的原始语义），邻居归约改用 ``np.bincount``，于是 5.3 万次 dict 读写变成
    一次 O(nnz) 的数组散射。

    **字段语义必须与 dict 版逐项对应**（任何一项错了都会静默改变排序）：
    - ``nodes``：节点名，``sorted`` 顺序。刻意用 sorted 而非 dict 插入序——
      dict 序依赖 JSON 解析顺序，跨 Python 版本/平台不保证；sorted 让
      「同一份图 → 同一套数组」成为可断言的性质（见测试）。
    - ``ptr`` / ``col`` / ``wnorm``：标准 CSR 三段，但第三段存的是**已归一化的
      边权** ``w / wsum(src)`` 而不是原始权重。这一步是刻意提前的：dict 版每轮
      都要算一次 ``w / wsum``，而它在整条查询里是常量。提前归一化还有一个
      **正确性**收益——见下条。
    - ``edge_src``：每条边所属行号，预展开一次（``np.repeat``），供散射用。
    - ``is_dangling``：空行掩码，用于一次算出的悬挂质量。

    ⚠️ **为什么存归一化权重而不是存 ``1/wsum``**（性质测试抓到的真 bug）：
    最初版本存 ``inv_wsum = 1/wsum``，每轮算 ``r * inv_wsum * w``。当某行的边权
    小到次正规数（实测 hypothesis 生成出 ``w = 2.2e-311``）时，``1/2.2e-311``
    溢出成 ``inf``，``inf * 0`` → ``nan``，整条查询的分数全变 NaN。
    而 dict 版算的是 ``w/wsum``，单边行恒等于 ``1.0``，永远不会溢出。
    改成预归一化后逐项等价，且把除法从「每轮每节点」降到「编译期每边」。

    ⚠️ **非对称邻接表**（性质测试抓到的第二个真 bug）：若 ``adj`` 里有指向
    「不是键」的节点的边（``build_adjacency`` 不会产出这种表，但本类可被单独
    调用），dict 版的行为是：该目标每轮收到质量、但不参与下一轮传播、不计入
    dangling 累加、却**计入末尾的 max 归一化与返回值**。这里必须照做（把它们
    作为「哑汇点」追加在节点表尾部、``is_dangling=False``），否则会抛
    ``KeyError``——而不是像 dict 版那样静默给出一个（虽然可疑但确定的）结果。
    """

    __slots__ = ("col", "edge_src", "index", "is_dangling", "nodes", "ptr", "wnorm")

    def __init__(self, adj: dict[str, list[tuple[str, float]]]) -> None:
        nodes = sorted(adj)
        self.nodes = nodes
        index = {n: i for i, n in enumerate(nodes)}
        # 非对称邻接表：指向非键节点的边 → 追加为哑汇点（见类文档最后一段）
        sinks: list[str] = []
        for u in nodes:
            for v, _w in adj[u]:
                if v not in index:
                    index[v] = len(nodes) + len(sinks)
                    sinks.append(v)
        all_nodes = nodes + sinks
        n = len(all_nodes)
        ptr = np.zeros(n + 1, dtype=np.int64)
        cols: list[int] = []
        ws: list[float] = []
        for i, u in enumerate(nodes):
            for v, weight in adj[u]:
                cols.append(index[v])
                ws.append(float(weight))
            ptr[i + 1] = len(cols)
        # 哑汇点没有出边（ptr 尾部全部相等）
        for k in range(1, len(sinks) + 1):
            ptr[len(nodes) + k] = len(cols)
        self.nodes = all_nodes
        self.index = index
        self.ptr = ptr
        self.col = np.asarray(cols, dtype=np.int64)
        raw_w = np.asarray(ws, dtype=np.float64)

        edge_src = np.repeat(np.arange(n, dtype=np.int64), np.diff(ptr))
        self.edge_src = edge_src
        # 空行掩码 = 悬挂节点（质量按 teleport 回流）。
        # ⚠️ 哑汇点**不算**悬挂：dict 版的 `nodes` 只来自 `set(adj.keys())`，
        # 哑汇点不在其中，因此既不累加进 dangling、也不参与下一轮传播——
        # 每轮被重新加上一份贡献后就地定住，并参与末尾 max 归一化。
        # 这个不对称是 dict 版的既有行为，必须逐项保住（见测试 test_p4c）。
        self.is_dangling = np.zeros(n, dtype=bool)
        self.is_dangling[: len(nodes)] = np.diff(ptr[: len(nodes) + 1]) == 0

        # 行权重和（一次 bincount 取代「每轮每节点 sum(...)」）
        wsum = np.bincount(edge_src, weights=raw_w, minlength=n)
        # 语义对齐 dict 版 `sum(w for _, w in nbrs) or 1.0`：空行用 1.0 兜底
        # （它们走 dangling 分支，本来就不产生流出，除以 1 无害且避免 0/0）。
        wsum = np.where(wsum > 0.0, wsum, 1.0)
        self.wnorm = raw_w / wsum[edge_src]

    def __len__(self) -> int:
        return len(self.nodes)


def _ppr_on_csr(
    csr: _PPRAdjacencyCSR,
    seeds: dict[str, float],
    *,
    damping: float = 0.85,
    max_iter: int = 50,
    tol: float = 1e-6,
) -> dict[str, float]:
    """在 CSR 上做 PPR 幂迭代——与 :func:`personalized_pagerank` 数值等价。

    单轮形态（与 dict 版逐项对应）::

        contrib    = damping * r / wsum(r 的行)      # r<=0 或空行 → 0
        out        = bincount(col, contrib[edge_src] * w)
        dangling   = sum(r[空行])                    # dict 版的 dangling 累加
        r_new      = (1-damping)*teleport + out + damping*dangling*teleport
        stop       = sum(|r_new - r|) < tol          # 与 dict 版同一定义（L1）

    **等价性边界（重要，别把它当逐位相等）**：``np.bincount`` 的累加顺序与
    dict 的逐次 ``+=`` 不同，结果差在 1 ulp 量级（实测 max|Δ| ≈ 1e-14，见
    ``tests/compendium_rag/test_ppr_csr_equivalence.py``）。排序契约因此锁定
    「top-N 完全同序 + 数值差 < 1e-9」，而不是逐位相等。这与项目既有的
    ``roleplay/core/knowledge/graph_ppr.py``（P1 向量化）口径一致。

    **图外种子**：dict 版把"种子里有、图里没有"的实体也放进 ``score``，而它们在
    ``adj`` 里没有邻居 → 每轮走 dangling 分支，质量按 teleport 回流，最终收敛到
    一个**大于** ``(1-d)*t`` 的不动点（``t/(1-d*T)`` 量级），并参与末尾的 ``max``
    归一化。这里**照原样追加为孤立节点**再迭代，而不是把它们的值写成常量——
    写成常量会让归一化基数偏小，使其余所有分数整体放大，表现为「按名字搜到了实体
    却什么都没召回」。追加只在确有图外种子时发生（``link()`` 的种子来自图内，
    生产路径几乎不会触发），成本是几个节点的数组加长。
    """
    if not seeds:
        return {}
    n_base = len(csr.nodes)
    total = sum(seeds.values()) or 1.0

    tp_base = np.zeros(n_base, dtype=np.float64)
    outside: list[tuple[str, float]] = []
    for name, weight in seeds.items():
        i = csr.index.get(name)
        if i is None:
            outside.append((name, float(weight) / total))
        else:
            tp_base[i] = float(weight) / total

    if outside:
        m = len(outside)
        n = n_base + m
        tp = np.zeros(n, dtype=np.float64)
        tp[:n_base] = tp_base
        for k, (_name, val) in enumerate(outside):
            tp[n_base + k] = val
        # 图外种子是孤立节点：没有任何出边，故不会产生流出。
        col, wnorm, edge_src = csr.col, csr.wnorm, csr.edge_src
        is_dangling = np.ones(n, dtype=bool)
        is_dangling[:n_base] = csr.is_dangling
        names = list(csr.nodes) + [name for name, _ in outside]
    else:
        n = n_base
        tp = tp_base
        col, wnorm, edge_src = csr.col, csr.wnorm, csr.edge_src
        is_dangling = csr.is_dangling
        names = csr.nodes

    r = tp.copy()
    teleport = (1.0 - damping) * tp
    any_dangling = bool(is_dangling.any())

    for _ in range(max(1, max_iter)):
        # contrib[edge_src] * wnorm == damping * r[src] * (w / wsum(src))
        # —— 与 dict 版的 `damping * s * (w / wsum)` 逐项对应，无除法在循环内。
        contrib = np.where(r > 0.0, damping * r, 0.0)
        out = np.bincount(col, weights=contrib[edge_src] * wnorm, minlength=n)
        new_r = teleport + out
        if any_dangling:
            dangling = float(r[is_dangling].sum())
            if dangling > 0.0:
                new_r = new_r + (damping * dangling) * tp
        delta = float(np.abs(new_r - r).sum())
        r = new_r
        if delta < tol:
            break

    mx = (float(r.max()) if n else 0.0) or 1.0
    return dict(zip(names, (r / mx).tolist()))


def _ppr_on_csr_array(
    csr: _PPRAdjacencyCSR,
    seeds: dict[str, float],
    *,
    damping: float = 0.85,
    max_iter: int = 50,
    tol: float = 1e-6,
) -> tuple[np.ndarray, list[str]]:
    """:func:`_ppr_on_csr` 的数组版：返回 ``(已归一化分数数组, 节点名列表)``。

    存在的唯一理由是**消掉每次查询的 dict 构造与回填**。``graph_channel``
    紧接着要做「27,110 条边逐条 ``ppr.get(src) + ppr.get(dst)``」，而
    ``_ppr_on_csr`` 把它返回成一个 5900+ 键的 dict，下游又立刻把它散射回数组——
    实测这一步 ``dict(zip(...))`` 约 1.3 ms + 散射约 3 ms，白付两次。

    返回数组后，下游直接用 ``idx[edge_src_array]`` 做整数寻址，零 dict 查找。

    **数值契约与 :func:`_ppr_on_csr` 完全一致**：同一迭代核、同一归一化，
    只是最后不装箱成 dict。两者对同一输入给出**逐位相同**的数组
    （``dict(zip(names, (r/mx).tolist()))`` 与返回值是同一份浮点数）。
    """
    if not seeds:
        return np.zeros(0, dtype=np.float64), []
    n_base = len(csr.nodes)
    total = sum(seeds.values()) or 1.0

    tp_base = np.zeros(n_base, dtype=np.float64)
    outside: list[tuple[str, float]] = []
    for name, weight in seeds.items():
        i = csr.index.get(name)
        if i is None:
            outside.append((name, float(weight) / total))
        else:
            tp_base[i] = float(weight) / total

    if outside:
        m = len(outside)
        n = n_base + m
        tp = np.zeros(n, dtype=np.float64)
        tp[:n_base] = tp_base
        for k, (_name, val) in enumerate(outside):
            tp[n_base + k] = val
        col, wnorm, edge_src = csr.col, csr.wnorm, csr.edge_src
        # 图外种子**算悬挂**（与 _ppr_on_csr 逐项一致）：它们没有出边，质量按
        # teleport 回流，最终收敛到 t/(1-d*T) 量级并参与末尾 max 归一化。
        is_dangling = np.ones(n, dtype=bool)
        is_dangling[:n_base] = csr.is_dangling
        names = list(csr.nodes) + [name for name, _ in outside]
    else:
        n = n_base
        tp = tp_base
        col, wnorm, edge_src = csr.col, csr.wnorm, csr.edge_src
        is_dangling = csr.is_dangling
        names = csr.nodes

    r = tp.copy()
    teleport = (1.0 - damping) * tp
    any_dangling = bool(is_dangling.any())

    for _ in range(max(1, max_iter)):
        contrib = np.where(r > 0.0, damping * r, 0.0)
        out = np.bincount(col, weights=contrib[edge_src] * wnorm, minlength=n)
        new_r = teleport + out
        if any_dangling:
            dangling = float(r[is_dangling].sum())
            if dangling > 0.0:
                new_r = new_r + (damping * dangling) * tp
        delta = float(np.abs(new_r - r).sum())
        r = new_r
        if delta < tol:
            break

    mx = (float(r.max()) if n else 0.0) or 1.0
    return r / mx, names


def personalized_pagerank(
    adj: dict[str, list[tuple[str, float]]],
    seeds: dict[str, float],
    damping: float = 0.85,
    max_iter: int = 50,
    tol: float = 1e-6,
) -> dict[str, float]:
    """PPR 幂迭代。seeds 会先归一化为个性化向量。

    **dangling 质量按 teleport 向量回流**（G4 修复，2026-10-21）。

    旧实现把悬挂/孤立节点的质量 ``damping * dangling / len(nodes)`` **均摊给全图**，
    这不是 PPR，而是「把种子质量稀释进所有节点」：本仓库 7033 实体里 1133 个是
    孤立节点，于是一个**孤立种子**查询会让全图 5901 个节点全部非零、27110 条边
    全部 ``sc > 0``，top-30 边裁剪退化成「按置信度随机抽边」，``graph_channel``
    产出 91 个与该查询无关的块。修完后同一查询 ``nonzero = 1``、``edges = 0``、
    自然回落到 lex/vector 通道——这才是「图谱零命中」应有的语义。

    依据（教科书 + 主流实现一致）：NetworkX ``pagerank`` 的 ``dangling`` 参数默认
    按 personalization 向量分配；igraph ``personalized_pagerank`` 源码注释原文
    「Dangling nodes also distribute according to norm_reset」，其
    ``isolated_vertices_with_biased_reset`` 测试断言孤立节点上 reset=1.0、其余=0。

    归一化语义保持不变（末尾除以 max，故 ``seed_score = 1.0``），ppr 字段的
    下游消费方无感。
    """
    if not seeds:
        return {}
    total = sum(seeds.values()) or 1.0
    teleport = {k: v / total for k, v in seeds.items()}
    nodes = set(adj.keys()) | set(teleport.keys())
    score = {n: 0.0 for n in nodes}
    for n in nodes:
        score[n] = teleport.get(n, 0.0)

    for _ in range(max_iter):
        nxt = {n: (1.0 - damping) * teleport.get(n, 0.0) for n in nodes}
        dangling = 0.0
        for n in nodes:
            s = score[n]
            if s <= 0.0:
                continue
            nbrs = adj.get(n)
            if not nbrs:
                dangling += s
                continue
            wsum = sum(w for _, w in nbrs) or 1.0
            for m, w in nbrs:
                nxt[m] = nxt.get(m, 0.0) + damping * s * (w / wsum)
        if dangling:
            # 回流到 teleport 向量（而非均摊全图）。dangling 节点本身若同时是
            # 种子，这里会把自己那份质量收回去，符合 igraph 的 reset 语义。
            share = damping * dangling
            for n in nodes:
                tp = teleport.get(n, 0.0)
                if tp:
                    nxt[n] = nxt.get(n, 0.0) + share * tp
        delta = sum(abs(nxt[n] - score[n]) for n in nodes)
        score = nxt
        if delta < tol:
            break
    mx = max(score.values()) or 1.0
    return {k: v / mx for k, v in score.items()}


# ── 检索引擎 ──

class LexicalIndex:
    """词面检索索引（BM25 变体）：中文用字符 bigram、英文数字用词。

    为什么需要它（2026-09-28 盲测验收发现）：
      既有三通道（graph/mention/vector）都建立在**实体链接**之上；
      当查询用描述性指代（"那位自称自囚于此的囚徒"）或目标实体未进图时，
      三个通道会**同时**漏掉正确的块 —— 实测盲测 206 题中 23% 的题
      "无任何通道命中"，而实体链接零命中仅占 1.3%。
      词面通道不依赖实体链接，直接对块文本做词面匹配，补的正是这部分候选。

    实测（w=1.0，权重仅在 300cn 上选定、盲测留出）：
      盲测 206 题裸检索 0.6748 -> 0.8301（up=32 / down=0）；
      graph_only 口径 0.5000 -> 0.8355。

    确定性：块按固定顺序建索引；排序用 (-score, chunk_id) 全序，与插入序无关。
    """

    def __init__(self, chunks: list[Chunk]) -> None:
        self.N = len(chunks)
        self.tf: dict[str, dict[str, int]] = {}
        self.L: dict[str, int] = {}
        # 性能（2026-12-08 实测）：建索引占 compendium 冷启动的主要部分。
        # 原实现对每块先 f-string 拼 4 个字段再分词、再逐 token `d[g]=d.get(g,0)+1`
        # 两次 dict 操作、再逐 token `df[g]=df.get(g,0)+1` 又一次。全量 3695 块
        # 实测产生 **262 万次 dict.get**（0.92 s）。
        #
        # 改为两阶段：
        #   1. 逐块分词 → `Counter` 一次 C 层归约得到块内 tf；
        #   2. **所有块的 token 合并后**用一次 `Counter` 归约出 df
        #      （df 的定义就是「含该 token 的块数」，故每个块的 token **集合**参与计数，
        #       与 `for g in t: df[g]+=1` 逐块遍历去重后的键完全等价）。
        #
        # 输出逐位不变，由 `tests/compendium_rag/test_lexical_index_equivalence.py`
        # 与旧实现做差分断言。
        per_chunk_tokens: list[tuple[str, list[str]]] = []
        df_counter: Counter[str] = Counter()
        for c in chunks:
            toks = _lex_tokens(
                "\n".join((c.text, c.chapter_title, c.scene_title, c.part_title)))
            t = dict(Counter(toks))
            self.tf[c.chunk_id] = t
            # `len(toks) or 1`：空 token 列表时记 1（原 `sum(t.values()) or 1` 同义，
            # 因为 sum(t.values()) == len(toks)）
            self.L[c.chunk_id] = len(toks) or 1
            df_counter.update(t.keys())
            per_chunk_tokens.append((c.chunk_id, toks))
        self.df: dict[str, int] = dict(df_counter)
        self.avg = (sum(self.L.values()) / self.N) if self.N else 1.0
        # 查询期常量预计算：idf 只依赖 df 与 N，与查询无关。
        # 原 `search()` 在**每个 (块, token) 命中对**上重算一次 `math.log(...)`——
        # 实测一次 top-30 检索里重复计算数千次。预计算成 dict 后按 token 查表。
        # 语义等价：idf 公式一字未改，只是把「每次重算」换成「每 token 算一次」。
        self.idf: dict[str, float] = {
            g: math.log(1 + (self.N - df + 0.5) / (df + 0.5))
            for g, df in self.df.items()
        }

    def search(self, query: str, top_k: int = 30,
               k1: float = 1.2, b: float = 0.6) -> list[tuple[str, float]]:
        qt = _lex_tokens(query)
        if not qt or not self.tf:
            return []
        out: list[tuple[str, float]] = []
        idf_map = self.idf
        avg = self.avg
        tf_map = self.tf
        L_map = self.L
        for cid, d in tf_map.items():
            sc = 0.0
            L = L_map[cid]
            norm = k1 * (1 - b + b * L / avg)  # 与 token 无关，提到内层循环外
            for g in qt:
                f = d.get(g, 0)
                if not f:
                    continue
                sc += idf_map[g] * (f * (k1 + 1)) / (f + norm)
            if sc > 0:
                out.append((cid, sc))
        out.sort(key=lambda kv: (-kv[1], kv[0]))
        return out[:top_k]


# ── 上下文预算分配（P4.0）──

# 分配器版本标：审计报告必须回写此标，`v1_tailcut` 与 `v2_perblock` 的读数
# **不得混表**（v8/v9 不混表纪律的延伸）。v1_tailcut = `out[:max_chars]` 整体尾切
# （历史行为，代码路径已从本模块移除，冻结参考实现只存在于
# `scripts/compendium_rag_p4_allocator_ab.py`）；v2_perblock = 按块分配预算、禁止半块。
CONTEXT_ALLOCATOR = "v2_perblock"
CONTEXT_ALLOCATOR_LEGACY = "v1_tailcut"
# R4 保底标记：一块都装不下时，取排序第一块**截断**注入并显式标此记号。
# 它是可观测的（报告据此单列 `fallback_truncated`），绝不允许静默丢证据。
FALLBACK_MARK = "[节选]"


def plan_block_window(costs: list[int], budget: int) -> tuple[list[int], int]:
    """按块预算分配：均分份额 → 超份额块整块跳过 → 释放份额回收给更短的块。

    规则（P4.0 预登记，不许放宽）：
    - **R1 禁止半块**：入选即整块渲染，落选即整块不渲染，绝不出现截断正文。
    - **R3 均分 + 余量回收**：份额 = 剩余预算 // 剩余块数；成本超份额的块整块跳过，
      其份额自动并入剩余预算供后面的短块使用；迭代至稳定（至多 ``len(costs)`` 轮）。
      收尾再做一轮「按排序贪心填充」，把整除余数等零头预算用掉。
      目的：一块 1206 字长块不得吃掉其余五块的份额。

    返回 ``(入选下标列表（升序 = 窗口顺序）, 未用尽预算)``。
    不变量：``sum(costs[i] for i in 入选) <= max(0, budget)``（份额判定保证不越界）。
    """
    remaining = list(range(len(costs)))
    picked: list[int] = []
    left = max(0, int(budget))
    rounds = 0
    cap = len(costs)
    while remaining and rounds < cap:
        share = left // len(remaining)
        fits = [i for i in remaining if costs[i] <= share]
        if not fits:
            break
        picked.extend(fits)
        for i in fits:
            left -= costs[i]
        taken = set(fits)
        remaining = [i for i in remaining if i not in taken]
        rounds += 1
    # 余量回收的第二步：零头预算按**排序**给还能整块装下的块（同样不切正文）。
    for i in list(remaining):
        if costs[i] <= left:
            picked.append(i)
            left -= costs[i]
    picked.sort()
    return picked, left


class GraphRetriever:
    """Compendium 图谱检索器。全部数据在内存，查询毫秒级。"""

    def __init__(self, graph: GraphStore, chunks: list[Chunk],
                 chunk_index: ChunkIndex | None = None,
                 entity_index: EntityVectorIndex | None = None) -> None:
        self.graph = graph
        self.chunks = {c.chunk_id: c for c in chunks}
        self.chunk_index = chunk_index
        self.entity_index = entity_index
        self._adj, self._wsum, self._edges = build_adjacency(graph)
        # PPR 的 numpy 内核输入（CSR）。**构造期编译一次**：5900 节点 / 54k 邻接
        # 条目编译实测 22.6 ms，而它代替的是**每次查询 ~1 秒**的 dict 迭代。
        # 放在 __init__ 而不是首次检索：图在 GraphRetriever 生命周期内不变
        # （数据重建会换新 retriever 实例），所以这是一次性成本。
        self._ppr_csr = _PPRAdjacencyCSR(self._adj)
        self._edge_chunks: dict[str, list[int]] = {}
        for i, e in enumerate(self._edges):
            for cid in e.chunk_ids:
                self._edge_chunks.setdefault(cid, []).append(i)
        # 实体 -> 直接提及块
        self._ent_chunks: dict[str, list[str]] = {
            eid: list(ent.chunk_ids) for eid, ent in graph.entities.items()}
        # 词面通道索引（不依赖实体链接；见 LexicalIndex 文档）。
        #
        # **惰性构建（2026-12-10，冷启动优化）**：`LexicalIndex.__init__` 要对全部
        # 3695 块分词（3.5 MB 正文、248 万个 CJK bigram），实测 **1.87 s**，
        # 是 `load_kb` 2.6 s 里的最大单项。但它只在「词面通道」被用到时才需要
        # （`lex_weight > 0` 且查询真的走到 lex 分支），而进程启动时**一次都用不到**。
        #
        # 故改为首次访问时构建（`_lex_index_for` 里的双检锁）。`lex_index` 保留为
        # 只读属性以维持既有调用面（全仓库只有 `retrieve` 的 1192 行读它），
        # 语义等价：惰性构建的结果与急切构建逐字节相同（同一函数、同一 chunks 序）。
        #
        # 用锁是因为 `retrieve` 会在 `asyncio.to_thread` 里并发调用（见
        # `roleplay/core/knowledge/channels/compendium.py`），两个线程同时首访会
        # 各建一份 1.87 s 的索引 —— 除了慢，还会让两份索引分别持有内存。
        self._lex_index: LexicalIndex | None = None
        self._lex_index_built = False
        self._lex_index_lock = threading.Lock()
        self._lex_chunks: list[Chunk] = list(chunks) if chunks else []
        # 实体链接的候选名表：按 (长度降序, 名字升序) 编译一次（见 _link_candidates）
        self._build_link_name_index()
        # 边打分用的整数索引（见 _compile_edge_index）
        self._build_edge_index()

    @property
    def lex_index(self) -> LexicalIndex | None:
        """词面索引（首次访问时构建，之后复用）。见 `__init__` 的惰性构建说明。"""
        if self._lex_index_built:
            return self._lex_index
        with self._lex_index_lock:
            # 双检：等锁期间别的线程可能已经建好
            if not self._lex_index_built:
                self._lex_index = (
                    LexicalIndex(self._lex_chunks) if self._lex_chunks else None
                )
                self._lex_index_built = True
        return self._lex_index

    # ── ① 实体链接 ──

    def _build_edge_index(self) -> None:
        """把 27,110 条边编译成整数三元组，供 :meth:`graph_channel` 做向量化打分。

        **为什么**：旧实现逐边执行
        ``ppr.get(e.src, 0.0) + ppr.get(e.dst, 0.0)``，即**每条边两次 dict 查表**
        ——实测 27110 条边 × 2 = 54,220 次 ``dict.get``，单次查询 21.9 ms
        （其中「打分 + 全量排序」占 compendium 通道 47 ms 的 46%）。
        这与会话里 ``roleplay/core/knowledge/graph_ppr.py`` 已修的
        「边循环 dict 查表」是**同一个缺陷**，只是那份代码修好了、这份没有。

        本方法在构造期把每条边的两个端点映射成 ``_ppr_csr.index`` 里的**行号**，
        此后每查询只需一次数组散射 + 整数寻址。

        三个必须守住的性质（都用测试钉住）：

        1. **端点必须能在 CSR 里找到行号**。``build_adjacency`` 产出的邻接表与
           ``_edges`` 同源，正常情况下恒成立；万一某端点缺失（数据受损），
           标记 ``node_ok=False`` 并在打分时得 0 分——与旧实现
           ``ppr.get(name, 0.0)`` 的「查不到按 0 算」**语义相同**。
        2. **置信度下限 ``max(0.1, conf)`` 在编译期就做掉**（旧实现在每条边上
           现算 ``max``）。这是纯粹的一次性常量折叠。
        3. **``sc > 0`` 的筛选条件不能提前折叠**：它同时排除「两端 PPR 皆 0」
           与「置信度为负」两类边，但 PPR 分数依赖查询，故必须留在每次查询里。

        与 ``pos`` 的配合：``_ppr_csr.nodes`` 来自 ``sorted(adj)``，是**定长**的，
        故行号在 retriever 生命周期内稳定，编译结果可以长期持有。
        """
        index = self._ppr_csr.index
        n_edges = len(self._edges)
        src = np.full(n_edges, -1, dtype=np.int64)
        dst = np.full(n_edges, -1, dtype=np.int64)
        conf = np.ones(n_edges, dtype=np.float64)
        for i, e in enumerate(self._edges):
            s = index.get(e.src)
            d = index.get(e.dst)
            if s is not None:
                src[i] = s
            if d is not None:
                dst[i] = d
            conf[i] = max(0.1, float(getattr(e, "confidence", 1.0) or 0.0))
        self._edge_src_idx = src
        self._edge_dst_idx = dst
        self._edge_conf = conf
        self._edge_ok = (src >= 0) & (dst >= 0)
        # 端点齐全的边占比：供 /health 与测试观察，1.0 表示无损
        self._edge_ok_ratio = float(self._edge_ok.mean()) if n_edges else 1.0

    def _graph_scores_vectorized(
        self, ppr_arr: np.ndarray, max_edges: int, confidence_floor: float = 0.1
    ) -> list[tuple[float, int]]:
        """:meth:`graph_channel` 的打分 + 排序段（整数索引，零 dict 查表）。

        返回 ``[(score, edge_index), ...]``，**已按 (-score, edge_index) 排序并
        截断到 max_edges**。

        等价性论证（逐项对应旧实现）：

        - 旧式 ``ppr.get(e.src,0.0) + ppr.get(e.dst,0.0)`` → ``a[src]+a[dst]``，
          端点缺失时旧值取 0.0；这里 ``_edge_ok`` 为假的边整条按 0 处理
          （它的两个 ``a[...]`` 会是 ``a[-1]``，不是 0），故必须显式掩掉。
        - 旧式 ``s * max(0.1, confidence)`` → 置信度已在编译期折叠为 ``conf``。
          为保持「任意 confidence_floor 都等价」，floor 参与编译期值的一致性
          由调用方保证（本模块只用默认 0.1）。
        - 旧式 ``if sc > 0`` → ``keep = ok & (sc > 0)``；``NaN > 0`` 为假，两边一致。
        - 旧式 ``scored.sort(key=lambda kv: -kv[0])`` 是**稳定**排序，等价于按
          ``(-score, 原下标)`` 全序排。这里用 ``np.lexsort((idx, -score))``——
          ``lexsort`` 以**最后一个键为主键**，故主键是 ``-score``、次键是
          ``idx``，与 ``list.sort`` 在平局时保原序完全一致（同 graph_ppr.py 的结论）。
          这是本项目已经踩过的坑：``np.argpartition`` 在平局时会改变选中的边，
          实测失效率 44%，**不可用**。
        """
        del confidence_floor  # 置信度下限已在 _build_edge_index 折叠
        if ppr_arr.size == 0 or not self._edges:
            return []
        a = ppr_arr
        ok = self._edge_ok
        # 端点缺失的边整条按 0 分（a[-1] 会取到末节点分数，必须显式掩掉）
        s = np.where(ok, a[self._edge_src_idx] + a[self._edge_dst_idx], 0.0)
        sc = s * self._edge_conf
        keep = ok & (sc > 0.0)
        idx = np.nonzero(keep)[0]
        if idx.size == 0:
            return []
        order = np.lexsort((idx, -sc[idx]))
        picked = idx[order[:max_edges]]
        return [(float(sc[i]), int(i)) for i in picked]

    def _build_link_name_index(self) -> None:
        """把 ``link()`` 需要的名字匹配器件编译成构造期一次性的产物。

        **被固定下来的不变量**：``link()`` 依赖的名字遍历序是
        ``sorted(alias_index, key=lambda k: (-len(k), k))``——它只依赖
        **(长度, 名字)**，与 query 无关，也与 ``alias_index`` 的插入序无关
        （后者正是 #39「暖冷不一致」缺陷的根因）。因此这个序是图的一个
        **静态属性**，可且应当在 ``GraphRetriever`` 构造期算一次。

        ``_name_matches`` 有三个分支，成本结构完全不同，故**分三类**预编译：

        ==========  =========================  ============================
        类别         判定方式                    本库实际数量（7945 个名字）
        ==========  =========================  ============================
        ascii       词边界正则                  55
        单字 CJK     汉字边界正则                31
        多字非 ascii  **纯子串**（无边界约束）    7859  ← 全表扫描的代价就在这
        ==========  =========================  ============================

        前两类合计仅 86 个，逐个正则扫描很便宜；第三类才是热项。对第三类，
        「``name`` 是 ``ql`` 的子串」**等价于**「``name`` 等于 ``ql`` 的某个
        长度为 ``len(name)`` 的窗口」——于是可以反过来**枚举 ql 的窗口**查哈希表，
        把 O(名字数 7945) 换成 O(len(ql)²)；查询串十几字时约 100 次哈希查找。
        这不是近似：窗口集合与子串集合**恒等**。

        正则本身也在此预编译。原实现每次调用都对每个 ascii 名
        ``re.compile(...)``（正则缓存虽命中，但 ``re.escape`` + 拼串 +
        ``all(ord(c)<128 for c in name)`` 的生成器仍逐名执行）。
        """
        ascii_names: list[tuple[str, re.Pattern[str]]] = []
        single_cjk: list[tuple[str, re.Pattern[str]]] = []
        window_names: dict[str, str] = {}  # 名字 -> 名字（用 dict 当 set，便于 O(1) 判存在）
        for name in self.graph.alias_index:
            if not name:
                # `_name_matches` 对空名恒为 False，直接不收录
                continue
            if all(ord(c) < 128 for c in name):
                ascii_names.append((
                    name,
                    re.compile(r"(?<![A-Za-z0-9_])" + re.escape(name.lower()) +
                               r"(?![A-Za-z0-9_])"),
                ))
            elif len(name) == 1:
                single_cjk.append((
                    name,
                    re.compile(r"(?<![\u4e00-\u9fff])" + re.escape(name) +
                               r"(?![\u4e00-\u9fff])"),
                ))
            else:
                window_names[name] = name

        # 同一类别内按 (-len, name) 排序，与旧全局序在本类别上的**相对序**一致；
        # 跨类别最后由 _link_candidates 统一归并排序（见那里）。
        key = lambda kv: (-len(kv[0]), kv[0])  # noqa: E731
        self._link_ascii: tuple[tuple[str, re.Pattern[str]], ...] = tuple(sorted(ascii_names, key=key))
        self._link_cjk1: tuple[tuple[str, re.Pattern[str]], ...] = tuple(sorted(single_cjk, key=key))
        self._link_windows: dict[str, str] = window_names
        self._link_window_maxlen: int = max((len(n) for n in window_names), default=0)

    def _link_candidates(self, ql: str) -> list[str]:
        """返回**可能**匹配 ``ql`` 的全部名字，按 ``(-len, name)`` 排序。

        与旧实现 ``[n for n in sorted(alias_index, key=lambda k:(-len(k),k))
        if _name_matches(n, ql)]`` **逐项相同**（顺序也相同）。三条分支各自
        只可能命中自己那一类，故合并后统一排序即可复原全局序。

        为什么要统一排序而不是按类别先后喂给调用方：``link()`` 的种子集合
        在**内容**上其实与遍历序无关（同一 eid 取最大分，且最终
        ``(-score, -len(name), eid)`` 是全序），但依赖这个论证太脆，
        直接还原旧序可以零论证地保证等价。
        """
        if not ql:
            return []
        matched: list[str] = []
        n = len(ql)

        # ascii：词边界正则（名长超过 query 的必然不匹配，先剪掉）
        for name, pat in self._link_ascii:
            if len(name) <= n and pat.search(ql):
                matched.append(name)
        # 单字 CJK：汉字边界正则
        for name, pat in self._link_cjk1:
            if pat.search(ql):
                matched.append(name)
        # 多字非 ascii：枚举 ql 的窗口查表（等价于子串判定）
        windows = self._link_windows
        if windows:
            seen: set[str] = set()
            top = self._link_window_maxlen
            for length in range(2, min(n, top) + 1):
                for i in range(n - length + 1):
                    w = ql[i:i + length]
                    if w in windows and w not in seen:
                        seen.add(w)
                        matched.append(w)
        matched.sort(key=lambda k: (-len(k), k))
        return matched

    def link(self, query: str, top_k: int = 6,
             threshold: float = 0.0) -> list[Seed]:
        """实体链接：名字/别名直接匹配优先，向量相似兜底。"""
        q = (query or "").strip()
        if not q:
            return []
        seeds: dict[str, Seed] = {}
        ql = q.lower()

        # 长名优先，避免「伊索」抢「伊索尔德」。
        # ⚠ 必须带**显式次级键**：Python 的 sorted 是稳定排序，只按 len 排时，
        #   同长键的先后完全由 dict 插入序决定 —— 而 alias_index 的插入序在
        #   暖进程（Applier 落盘后内存态）与冷启动（自 graph.json 重建）之间不同，
        #   实测 300 题里有 37 题的 seeds 会因此改变（#39 核验，2026-09-27）。
        #   次级键取键本身（字典序），使排序结果与插入序无关，暖冷恒等。
        #
        # 性能（2026-12-10）：原实现每次查询都对**全部 7945 个名字**排序
        # （实测 3.42 ms/查询，占整条 link() 的 46%）。但该排序只依赖 (len, name)，
        # **与 query 无关**，且 alias_index 由 GraphRetriever 构造期一次性建好、
        # 生命周期内不变（数据重建会换新 retriever 实例）。故改为构造期编译一次，
        # 并将结果按「名字长度降序」分桶存为**定长元组的定长元组**（见 _link_name_index）。
        # 分桶同时给出一个精确的行长上界：候选名字一定是 query 的子串，
        # 故 len(name) <= len(ql) 恒成立 —— 长度更大的桶**整桶可跳过**。
        # 这条剪枝是**严格无损**的（不是启发式）：被跳过的名字不可能匹配。
        cands = self._link_candidates(ql)
        for name in cands:
            if not _name_matches(name, ql):
                continue
            eid = self.graph.alias_index[name]
            ent = self.graph.entities[eid]
            how = "exact" if name == ent.name else "alias"
            sc = 1.0 if how == "exact" else 0.9
            cur = seeds.get(eid)
            if cur is None or sc > cur.score:
                seeds[eid] = Seed(eid, ent.name, sc, how)

        # 次级键 = **名长降序**再 eid（计划 §4 遗漏 #3）：只按 -score 排时，并列种子
        # 的先后由 dict 插入序决定，而插入序在暖进程/冷启动之间不同；端点提及（D4）
        # 会让并列变多，届时不加次级键就会重新引入 #39 那类"暖冷不一致"缺陷。
        # 名长优先不是随手取的：`cands` 按 (-len, k) 处理就是为了让「伊索尔德」
        # 先于「伊索」入种子集，最终排序必须保持同一偏好，否则长名又会被短名顶掉
        # （`test_link_longest_name_wins` 正是钉这一条）。
        return sorted(seeds.values(),
                      key=lambda s: (-s.score, -len(s.name), s.eid))[:top_k]

    def merge_vector_seeds(self, seeds: list[Seed], hits: list[tuple[str, str, float]],
                           threshold: float, top_k: int) -> list[Seed]:
        by_eid = {s.eid: s for s in seeds}
        for eid, name, sim in hits:
            if sim < threshold:
                continue
            cur = by_eid.get(eid)
            sc = sim * 0.85       # 向量命中略低于精确匹配
            if cur is None:
                by_eid[eid] = Seed(eid, name, sc, "vector")
            elif sc > cur.score:
                cur.score, cur.how = sc, "vector"
        return sorted(by_eid.values(),
                      key=lambda s: (-s.score, -len(s.name), s.eid))[:top_k]

    # ── ② 图通道：PPR → 边 → 证据块 ──

    def graph_channel(self, seeds: list[Seed], damping: float = 0.85,
                      max_iter: int = 50, max_edges: int = 30
                      ) -> tuple[dict[str, float], list[tuple[str, str, str, float]]]:
        """图通道：种子 → PPR → 边打分 → 证据块。

        PPR 走 :func:`_ppr_on_csr`（numpy 内核）。数值契约：与 dict 版
        :func:`personalized_pagerank` 的差在 1e-14 量级、边顺序完全一致
        （见 ``tests/compendium_rag/test_ppr_csr_equivalence.py``）。
        """
        if not seeds:
            return {}, []
        seed_map = {s.eid: s.score for s in seeds}
        # 数组版 PPR：直接拿数组，下游整数寻址，省掉 dict 构造 + 回填两次散射。
        ppr_arr, names = _ppr_on_csr_array(
            self._ppr_csr, seed_map, damping=damping, max_iter=max_iter
        )
        picked = self._graph_scores_vectorized(ppr_arr, max_edges)
        if not picked:
            return {}, []
        # 注意：这里**不再**构造 `ppr` 的 dict 视图。下游两条路径（边打分、证据块
        # 归并）全部走 `ppr_arr` 的整数寻址与 `picked` 的下标，没有任何一处需要
        # 按名字查分。原实现的 `dict(zip(names, (r/mx).tolist()))` 在这里纯粹是
        # 白付 —— 实测 1.25 ms/查询（占当时 compendium 通道 6%）。
        # 若将来确有调用方需要 dict，用 `dict(zip(names, ppr_arr.tolist()))` 现造，
        # 不要把它塞回热路径。
        del names  # 名字列表仅用于构造上面的可选 dict 视图；此处显式表明不再需要

        scored = [(sc, self._edges[i]) for sc, i in picked]
        edges = [(e.src, e.relation, e.dst, sc) for sc, e in scored]
        chunk_scores: dict[str, float] = {}
        for sc, e in scored:
            for cid in e.chunk_ids:
                chunk_scores[cid] = max(chunk_scores.get(cid, 0.0), sc)
        return chunk_scores, edges

    # ── ③ 提及通道：种子实体自身的出现块 ──

    def mention_channel(self, seeds: list[Seed],
                        per_entity: int = 3) -> dict[str, float]:
        out: dict[str, float] = {}
        for s in seeds:
            cids = self._ent_chunks.get(s.eid, [])
            for cid in cids[:per_entity]:
                out[cid] = max(out.get(cid, 0.0), s.score)
        return out

    # ── ④ 向量通道 ──

    def vector_channel(self, qvec: list[float], top_k: int,
                       min_score: float | None = None) -> dict[str, float]:
        """向量通道。``min_score`` 是**keyword、可选**参数（G2），位置参数保持
        向后兼容——现有十余处脚本都以 ``vector_channel(qv, 30)`` 位置传参。
        ``None`` = 关闭过滤，逐结果与接线前一致。"""
        if self.chunk_index is None:
            return {}
        hits = self.chunk_index.search(qvec, top_k, min_score=min_score)
        return {cid: sc for cid, sc in hits}

    # ── 融合（RRF）──

    @staticmethod
    def rrf_fuse(channels: dict[str, dict[str, float]], k: int = 60,
                 weights: dict[str, float] | None = None,
                 top_n: int = 20) -> list[Evidence]:
        """Reciprocal Rank Fusion：按各通道排名融合，规避量纲不一致。

        确定性（2026-09-28 追加，作战书 §4bis「排序必须带显式次级键」）：
          两处排序都补了次级键 `chunk_id`。原因：RRF 分数是 `1/(k+rank)` 的加和，
          平局极常见 —— 实测 120 题中 **116 题**存在并列（单题最多 42 个元素并列），
          而原先只按分数排序时，平局先后完全由 **dict 插入序**决定，
          等于 top-6 的边界取舍是任意的（与 #39 Phase 2 修掉的 link() 同类缺陷）。
        """
        weights = weights or {}
        agg: dict[str, Evidence] = {}
        for ch in sorted(channels):          # 通道遍历序确定（不依赖调用方构造顺序）
            scored = channels[ch]
            if not scored:
                continue
            w = weights.get(ch, 1.0)
            ranked = sorted(scored.items(), key=lambda kv: (-kv[1], kv[0]))
            for rank, (cid, raw) in enumerate(ranked, start=1):
                ev = agg.setdefault(cid, Evidence(chunk_id=cid, score=0.0))
                ev.channels[ch] = raw
                ev.score += w * (1.0 / (k + rank))
                ev.reasons.append(f"{ch}#{rank}")
        out = sorted(agg.values(), key=lambda e: (-e.score, e.chunk_id))
        return out[:top_n]

    # ── 端到端 ──

    def retrieve(self, query: str, qvec: list[float] | None = None,
                 *, top_k: int = 6, entity_link_top: int = 6,
                 seed_threshold: float = 0.34,
                 entity_vec_hits: list[tuple[str, str, float]] | None = None,
                 vector_top: int = 30, weights: dict[str, float] | None = None,
                 lex_weight: float = 0.0, lex_top: int = 30,
                 lex_first: int = 0, rrf_k: int = 60,
                 ppr_damping: float = 0.85, ppr_max_iter: int = 50,
                 graph_max_edges: int = 30,
                 pool_top_n: int | None = None,
                 vector_min_score: float | None = None,
                 want_pool: bool = False,
                 ) -> RetrievalResult:
        """端到端检索。

        ``lex_weight > 0`` 时启用**词面通道**（默认 0 = 保持历史行为，便于回滚与
        逐位对照）。该通道不依赖实体链接与嵌入，实测（权重仅在 300cn 上选定、
        盲测 206 题留出）把裸检索从 0.6748 提到 0.8301，up=32 / down=0。

        **``top_k`` 只控输出条数**（G1 修复）。池宽是另一个参数 ``pool_top_n``：
        - ``pool_top_n=None`` → 取 ``max(top_k*4, 24)``，**与改造前逐位等价**；
        - ``res.evidence`` 截断到 ``top_k``；全池另放 ``res.evidence_pool``
          （仅 ``want_pool=True`` 时填充，默认不填以免工件膨胀 4 倍）。
        先例：Elasticsearch RRF 的 ``rank_window_size``（池）vs ``size``（输出），
        LlamaIndex 的 ``similarity_top_k``（召回池）+ ``LLMRerank(top_n=)``（输出）。

        ``vector_min_score``（G2）：向量通道余弦下限，``None`` = 完全关闭
        （默认；关掉时逐结果与改造前一致）。不要用 BGE 模型卡那个 [0.6,1] 区间
        硬套——本仓库 bge-m3 中文语料实测分布 0.32–0.67 / 中位 0.50。
        """
        res = RetrievalResult(query=query)
        pool = resolve_pool_top_n(top_k, pool_top_n)
        seeds = self.link(query, top_k=entity_link_top)
        if entity_vec_hits:
            seeds = self.merge_vector_seeds(seeds, entity_vec_hits,
                                            seed_threshold, entity_link_top)
        # 低分种子丢弃（防止向量兜底的噪声实体污染 PPR 种子集）
        seeds = [s for s in seeds if s.score >= seed_threshold] or seeds[:2]
        res.seeds = seeds

        # 词面通道（不依赖实体链接/嵌入）：既补"有种子但通道漏召回"的候选，
        # 也处理"零种子"的情形。权重为 0 时行为与接线前完全一致。
        channels: dict[str, dict[str, float]] = {}
        if lex_weight > 0 and self.lex_index is not None:
            lex_hits = dict(self.lex_index.search(query, lex_top))
            if lex_hits:
                channels["lex"] = lex_hits

        if not seeds:
            res.graph_ok = False
            res.note = "实体链接零命中，图谱通道为空"
            if channels:
                # 零种子但有词面候选：直接以词面通道出结果（原先只能空手或靠向量兜底）
                evs = self.rrf_fuse(channels, k=rrf_k, weights=weights,
                                    top_n=pool)
                res.evidence = evs
                res.note += "；已回落词面通道"
        else:
            g_chunks, edges = self.graph_channel(
                seeds, damping=ppr_damping, max_iter=ppr_max_iter,
                max_edges=graph_max_edges)
            res.edges = edges
            channels["graph"] = g_chunks
            channels["mention"] = self.mention_channel(seeds)
            if qvec is not None:
                channels["vector"] = self.vector_channel(
                    qvec, vector_top, min_score=vector_min_score)
            if not g_chunks and not channels.get("mention"):
                # D1 修复后新增的真实状态：**有种子但图谱通道零产出**。
                # 旧 PPR 把 dangling 质量均摊全图，这种情形永远不会发生（它总是
                # 伪造出 91 个无关块）。现在孤立种子诚实地零命中，`graph_ok` 必须
                # 跟着说真话（计划 §4 遗漏 #4），否则下游拿 True 却看到空图证据。
                res.graph_ok = False
                res.note = "种子实体在图谱中孤立，图通道零产出"
            evs = self.rrf_fuse(channels, k=rrf_k, weights=weights, top_n=pool)
            # 这里原先是**再跑一遍** graph_channel 只为取同一个 chunk 分数 map：
            # 默认 damping/max_iter 与上面完全相同，两次返回值逐位相等（2026-10-09 实测
            # 24 条证据 0 处不一致），而单次调用要 1.5–2.1 s，等于每题白烧 22–36% 墙钟。
            for e in evs:
                e.graph_score = g_chunks.get(e.chunk_id, 0.0)
            res.evidence = evs

        # 融合重构（默认关闭，lex_first=0 时行为与接线前逐位一致）：
        # 把词面通道的前 lex_first 名**提到最前**，其余按融合序补足（去重）。
        # 动机（2026-09-28 实测）：RRF 是排名制，graph/mention/vector 会把词面通道
        # 真正命中的块挤出前 6 —— 盲测 206 上 **lex-only 0.9320 > 融合 0.8301**。
        # 实测 lex_first=3（仅在 300cn 上选定）：裸检索 300cn 0.8316->0.8469、
        # 盲测 0.8301->0.9126（两集同升）。
        # ⚠ 与**冻结重排**的交互是集合相关的（见 docs/目标①_收口报告），
        #   故默认关闭，启用需按 §4bis 冷启动重新校准。
        if lex_first > 0 and channels.get("lex") and res.evidence:
            lex_ranked = [cid for cid, _ in sorted(channels["lex"].items(),
                                                   key=lambda kv: (-kv[1], kv[0]))]
            out, seen = [], set()
            for cid in lex_ranked[:lex_first] + [e.chunk_id for e in res.evidence] + lex_ranked:
                if cid not in seen:
                    seen.add(cid)
                    out.append(cid)
            by_id = {e.chunk_id: e for e in res.evidence}
            rebuilt = [by_id[cid] for cid in out if cid in by_id]
            # 词面通道独有的块（融合序里没有）补一个最小 Evidence，保证只增不减
            for cid in out:
                if cid not in by_id and cid in self.chunks:
                    rebuilt.append(Evidence(chunk_id=cid, score=0.0,
                                            channels={"lex": channels["lex"][cid]}))
            res.evidence = rebuilt
        if not res.evidence and qvec is not None:
            # 图谱零命中时的向量兜底，保证不空手而归
            v = self.vector_channel(qvec, vector_top, min_score=vector_min_score)
            res.evidence = self.rrf_fuse({"vector": v}, top_n=pool)
            res.note = (res.note + "；" if res.note else "") + "图谱零命中，回落向量通道"

        # ── 池 / 窗口分离（G1）──
        # 全池留在 evidence_pool（可选），窗口 evidence 按契约只到 top_k。
        if want_pool:
            res.evidence_pool = list(res.evidence)
        res.evidence = res.evidence[:max(0, int(top_k))]
        return res

    def context(self, res: RetrievalResult, top_k: int = 6,
                max_chars: int = 3000) -> str:
        """把检索结果渲染成可注入 LLM 的上下文（含实体卡与关系路径）。

        P4.0：尾切改成**按块预算分配**（``CONTEXT_ALLOCATOR`` = ``v2_perblock``）。
        v1 的整体尾切（``out[:max_chars]``）会把最后一块**从中间切断**，模型拿到的
        半块既不能当依据也不能被引用（P3 步骤3 实测 144 块里 20 块半块、53.5% 整块
        掉出窗外）。现在的规则是：先扣头段（【图谱实体】+【关系脉络】+分隔符）实测
        长度，余量在 ``top_k`` 块之间均分，超出份额的块**整块跳过**并把份额让给
        更短的块，**任何情况下都不切正文**。
        """
        sep = "\n\n"
        parts: list[str] = []
        if res.seeds:
            lines = ["【图谱实体】"]
            for s in res.seeds[:6]:
                ent = self.graph.entities.get(s.eid)
                if not ent:
                    continue
                ali = f"（别名：{'、'.join(ent.aliases[:4])}）" if ent.aliases else ""
                d = f" — {ent.desc}" if ent.desc else ""
                lines.append(f"- {ent.name}·{ent.type}{ali}{d}")
            parts.append("\n".join(lines))
        if res.edges:
            lines = ["【关系脉络】"]
            for s, r, d, _ in res.edges[:15]:
                lines.append(f"- {s} —{r}→ {d}")
            parts.append("\n".join(lines))

        # R2 头段先扣：头段与它的分隔符都从预算里出，余量才是证据段预算。
        head = sep.join(parts)
        blocks = self._collect_evidence_blocks(res, top_k)

        if not blocks:
            return head[:max_chars]

        # 成本按**最终窗口宽度**上界计（S1 与 S10 差一位），保证入选块渲染后
        # 逐字完整、绝不被末尾 `out[:max_chars]` 碰到（R1）。
        width = len(str(len(blocks)))
        costs = [b.cost(width) for b in blocks]
        budget = max_chars - len(head) - len(sep) - len("【原文证据】")
        selected, _left = plan_block_window(costs, max(0, budget))
        lines = ["【原文证据】"]
        if selected:
            # R5 编号跟**窗口顺序**走（不是原排序号）：i 从 1 连续、不留空号，
            # 「引用 S2」必须能回查到窗口里第 2 块（P4 compose 的引用契约）。
            for i, bi in enumerate(selected, 1):
                lines.append(blocks[bi].render(i))
        else:
            # R4 保底：一块都装不下（短窗口或超长块）。取**排序第一块**截断注入，
            # 显式打 [节选] 标记，绝不静默丢证据。三集真实数据上该次数应为 0。
            # ⚠ 标记本身要**先扣**：它拼在截断正文之后，若不留位就会被末尾
            #   `out[:max_chars]` 切掉半截（变成"[节"），保底路径反而变成静默的。
            avail = (max_chars - len(head) - len(sep) - len("【原文证据】")
                     - len(sep) - len(FALLBACK_MARK))
            lines.append(f"{blocks[0].truncate(avail)}{FALLBACK_MARK}")
        if len(lines) > 1:
            parts.append(sep.join(lines))
        return sep.join(parts)[:max_chars]

    def _collect_evidence_blocks(self, res: RetrievalResult, top_k: int
                                 ) -> list["_EvidenceBlock"]:
        """按排序渲染证据块（含溯源头与定位），返回可重编号的块对象。

        溯源头：`S{i}` 是 P4「只准引用带编号片段」的引用锚点，chunk/doc/cat 让每条
        引用能被逐条回查到原文（2026-10-09 P3）。`i` 在这里**不写死**——它在
        ``context()`` 里按**窗口顺序**填入（R5），否则块一旦被整块跳过就会留空号。
        """
        out: list[_EvidenceBlock] = []
        for e in res.evidence[:top_k]:
            c = self.chunks.get(e.chunk_id)
            if not c:
                continue
            loc = f"{c.chapter_title}"
            if c.scene_title:
                loc += f" / {c.scene_title}"
            meta = " ".join(f"{k}={v}" for k, v in
                            (("chunk", c.chunk_id), ("doc", c.doc_id),
                             ("cat", c.category)) if v)
            out.append(_EvidenceBlock(meta, loc, c.text))
        return out


@dataclass(frozen=True)
class _EvidenceBlock:
    """一条证据块的未编号渲染件（编号在入选后按窗口顺序填）。"""

    meta: str          # `chunk=… doc=… cat=…`
    loc: str           # `篇名 / 场景名`
    text: str          # 块正文（原样，绝不改写）

    def render(self, index: int) -> str:
        return f"[S{index} {self.meta}] [{self.loc}] {self.text}"

    def cost(self, width: int) -> int:
        """整块成本 = 块文本 + 块间分隔符；``width`` = 编号位宽上界。"""
        return len(self.render(10 ** (width - 1))) + 2      # "\n\n"

    def truncate(self, avail: int) -> str:
        """R4 保底专用：显式截断（只在这一条路径上允许出现半块）。"""
        full = self.render(1)
        return full if avail >= len(full) else full[:max(0, avail)]
