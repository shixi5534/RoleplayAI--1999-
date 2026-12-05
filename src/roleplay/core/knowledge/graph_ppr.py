"""个性化 PageRank（PPR）——GraphRAG 展开激活的共享实现。

被 lore 层（``graph_search``）与剧情层（``plot_graph``）共用，避免两套算法漂移。

设计（吸收 HippoRAG 2 的思路）：以链接命中的实体为种子集合、边权
``confidence × importance`` 为转移权重做无向化传播，多跳关联自然浮到前排；
迭代至收敛或达到 max_iter。

**实现分两层**（P1 性能改造，2026-12-05）：

- :func:`build_adjacency` 产出 dict 邻接表——它是 hop BFS 的唯一输入，也是
  「过滤口径唯一来源」的产物，**保持 dict 形态不变**；
- :func:`_compile_csr` 把 dict 邻接表一次性编译成 CSR 数组，PPR 迭代跑在
  numpy 上（``np.bincount`` 做按目标点的加权归约）。

为什么必须向量化：图从 7.6k 边涨到 23 345 边后，纯 Python 迭代每次查询要
做约 3340 万次 ``dict.get``；实测单次 PPR 215–568 ms，占检索总耗时 70%。
向量化后同一图降到个位数毫秒。

**数值契约**：向量化改变了浮点累加顺序，结果与 dict 版相差约 1e-17
（机器精度），**排序逐位一致**（23k 边真实图上 top-50 完全同序）。
回归契约因此锁定「排序与容差内数值」而非「逐位相等」——见
``tests/test_plotrag_p0.py`` 与 ``tests/test_ppr_vectorized.py``。
"""
from __future__ import annotations

import numpy as np

# 证据条数 < 2 的边视为「孤证」（抽取噪声风险高），默认不参与传播。
WEAK_EVIDENCE_MIN = 2

# 无向化邻接表：{节点: [(邻居, 边权)]} + {节点: 加权度}
Adjacency = tuple[dict[str, list[tuple[str, float]]], dict[str, float]]


def parse_exempt_sources(raw: object) -> frozenset[str]:
    """把配置值解析为「豁免弱证过滤」的 source 集合（逗号分隔；空/None -> 空集）。

    为什么是配置而不是硬编码：人工事实边在不同时期由不同脚本写入，实测图内同时存在
    ``manual``（apply_manual_edges.py 的规范标记）与 ``manual_probe``（早期探针写入）。
    写死一个值会让另一类人工边被弱证过滤**静默清掉**——而 R8 红线要求「手工边零丢失」，
    静默丢失正是这条红线要防的事。故做成可配置集合，默认仍是 Spec 锁定的 ``"manual"``。
    """
    if raw is None:
        return frozenset()
    if isinstance(raw, str):
        parts = [p.strip() for p in raw.split(",")]
    elif isinstance(raw, (set, frozenset, list, tuple)):
        parts = [str(p).strip() for p in raw]
    else:
        parts = [str(raw).strip()]
    return frozenset(p for p in parts if p)


def _is_exempt(edge: dict, exempt_sources: frozenset[str] | None) -> bool:
    """该边是否豁免「孤证」过滤（只看 source，不看 confidence —— 见 filter_edges 注）。"""
    if not exempt_sources:
        return False
    return str(edge.get("source") or "") in exempt_sources


def filter_edges(
    edges: list[dict],
    *,
    min_confidence: float = 0.0,
    include_weak: bool = True,
    exempt_sources: frozenset[str] | None = None,
) -> list[dict]:
    """按检索口径过滤边：``confidence >= min_confidence`` 且（``include_weak`` 或证据数达标）。

    与 :func:`build_adjacency` / :func:`hop_distance` 共用同一份判断——旧实现把这套
    条件在三个地方各写了一遍（PPR、hop、retrieve 边循环），任何一处改动都可能造成
    「邻接里有、边表里没有」的口径漂移。这里收敛成唯一来源。

    **P0-1（C4）新增 ``exempt_sources``**：``source`` 命中该集合的边**不受
    ``WEAK_EVIDENCE_MIN`` 约束**。依据：人工事实边（``manual``）天然只有 1 条证据——
    它是人写的、可溯源的，不是抽取噪声；旧口径会把它们与「孤证噪声」一视同仁地丢掉，
    造成图谱重建后手工事实静默消失（R8 红线）。**注意豁免只作用于弱证判据**：
    ``min_confidence`` 仍然照常生效（人工边也要给出置信度，不能豁免成"无条件进图"）。

    注：本函数**不含** ``confidence × importance > 0`` 的权重判断（旧 retrieve 的边循环
    同样不判它）；零权边由 :func:`build_adjacency` 在构建邻接时另行丢弃。
    """
    out: list[dict] = []
    for e in edges:
        if float(e.get("confidence", 0.0)) < min_confidence:
            continue
        if not include_weak and len(e.get("evidence") or []) < WEAK_EVIDENCE_MIN:
            if not _is_exempt(e, exempt_sources):
                continue
        out.append(e)
    return out


def build_adjacency(
    edges: list[dict],
    *,
    min_confidence: float = 0.0,
    include_weak: bool = True,
    exempt_sources: frozenset[str] | None = None,
) -> Adjacency:
    """把边表无向化为 ``(邻接表, 加权度)``（PPR 与 hop 共用的过滤口径）。

    单独抽出来是为了让调用方（剧情图谱检索）能按 store 版本**缓存**过滤结果——
    旧实现每次检索都要重扫全部边并重建邻接表（实测 5719 边 × 每查询 3 次）。
    过滤语义与 ``personalized_pagerank`` 内联版本逐条一致。

    ``exempt_sources`` 见 :func:`filter_edges`。**缓存键必须包含它**：调用方按
    (revision, min_confidence, include_weak, exempt_sources) 缓存，否则改配置后仍读旧邻接。
    """
    adj: dict[str, list[tuple[str, float]]] = {}
    deg: dict[str, float] = {}
    for e in filter_edges(
        edges, min_confidence=min_confidence, include_weak=include_weak,
        exempt_sources=exempt_sources,
    ):
        w = float(e.get("confidence", 0.0)) * float(e.get("importance", 0.7))
        if w <= 0:
            continue
        s, d = str(e.get("src")), str(e.get("dst"))
        if not s or not d:
            continue
        adj.setdefault(s, []).append((d, w))
        adj.setdefault(d, []).append((s, w))  # 无向化：关系是对称的语义关联
        deg[s] = deg.get(s, 0.0) + w
        deg[d] = deg.get(d, 0.0) + w
    for n in adj:
        deg[n] = deg.get(n, 0.0) or 1.0
    return adj, deg


class CSRGraph:
    """邻接表的 CSR（行压缩）数组形态，供 PPR 在 numpy 上迭代。

    为什么单独一个类而不是往 ``Adjacency`` 里塞数组：``Adjacency`` 是**跨模块公开
    契约**（hop BFS 消费它的 dict 形态、调用方按 store 版本缓存它），改它的形状会
    波及 6 个调用点。这里只做「同一份邻接数据的另一种表示」，两者可互相推导：

    - :attr:`node_index`：节点名 → 行号；
    - :attr:`row_ptr` / :attr:`col_idx` / :attr:`weights`：CSR 三段式；
    - :attr:`inv_deg`：加权度的倒数（度 0 已钳成 1.0，避免除零）。

    ``inv_deg`` 预先算好并**一次性**存下，是因为它在迭代的每一轮里都要参与
    ``r * inv_deg``；把它留在循环外是把 20 轮 × 8966 次除法降成 1 次。
    """

    __slots__ = ("col_idx", "inv_deg", "node_index", "nodes", "row_ptr", "weights")

    def __init__(
        self,
        nodes: list[str],
        node_index: dict[str, int],
        row_ptr: np.ndarray,
        col_idx: np.ndarray,
        weights: np.ndarray,
        inv_deg: np.ndarray,
    ) -> None:
        self.nodes = nodes
        self.node_index = node_index
        self.row_ptr = row_ptr
        self.col_idx = col_idx
        self.weights = weights
        self.inv_deg = inv_deg

    def __len__(self) -> int:
        return len(self.nodes)


def _compile_csr(adj: dict[str, list[tuple[str, float]]], deg: dict[str, float]) -> CSRGraph:
    """把 dict 邻接表编译成 :class:`CSRGraph`。

    节点顺序取 ``adj`` 的插入序（Python dict 保序），因此**同一份邻接表每次编译
    得到完全相同的数组**——PPR 的确定性依赖这一点（同样的输入必须给同样的输出）。

    ``deg`` 里可能缺少某些邻居节点的条目（``build_adjacency`` 保证不会，但本函数
    也被单独测试调用），故邻居侧用 ``deg.get(v, 1.0)``；度 <= 0 一律钳成 1.0。
    """
    nodes: list[str] = list(adj)
    node_index: dict[str, int] = {n: i for i, n in enumerate(nodes)}

    # 邻接表里作为目标出现、却不作为键存在的节点（防御性补齐：dict 邻接表理应是
    # 对称闭合的，但外部构造的 adj 未必）。补在后面，保持已有节点序号不变。
    for nbrs in adj.values():
        for v, _w in nbrs:
            if v not in node_index:
                node_index[v] = len(nodes)
                nodes.append(v)

    n = len(nodes)
    row_ptr = np.zeros(n + 1, dtype=np.int64)
    cols: list[int] = []
    ws: list[float] = []
    for i, u in enumerate(nodes):
        nbrs = adj.get(u, ())
        for v, w in nbrs:
            cols.append(node_index[v])
            ws.append(float(w))
        row_ptr[i + 1] = len(cols)

    col_idx = np.asarray(cols, dtype=np.int64)
    weights = np.asarray(ws, dtype=np.float64)

    deg_arr = np.asarray([float(deg.get(u, 1.0)) for u in nodes], dtype=np.float64)
    deg_arr = np.where(deg_arr <= 0.0, 1.0, deg_arr)
    inv_deg = 1.0 / deg_arr

    return CSRGraph(nodes, node_index, row_ptr, col_idx, weights, inv_deg)


class EdgeArrays:
    """把边表编译成**整数索引**的 numpy 数组，供边打分循环零 dict 查表地执行。

    为什么需要（P1 后续，2026-12-05 实测）
        ``retrieve()`` 里对全部 23 345 条边做打分，原写法每条边要
        ``str(e["src"])`` / ``str(e["dst"])`` / 查 ``dist`` / 查 ``ranks``，
        实测 43.7 ms（占检索 41%），其中绝大部分是 **dict 查表**
        （单次查询约 93 000 次）而不是算术。

        关键观察：``_compile_csr`` 已经产出 ``node_index: {名字 -> 行号}``。
        提前把每条边编译成 ``(src_row, dst_row, conf, weight)`` 四个数组后，
        循环里只剩 ``r_arr[E_src]`` 这样的整数索引——O(1) 直接寻址，无哈希。

    为什么不能只靠 ``np.vectorize`` / ``np.fromiter`` 就地转换
        实测过：``np.fromiter((ranks.get(x) for x in srcs))`` **更慢**
        （0.67-1.00×）。生成器仍在 Python 层逐元素执行，查表次数一次没少，
        还额外付了数组物化与 ``argsort`` 的常数。必须把查表**移出热路径**
        （提前映射成整数），而不是把逐元素循环换个包装。

    字段
        - :attr:`src_row` / :attr:`dst_row`：int32 行号；无法映射时为 -1
          （`node_ok` 标记，调用方用它整体掩掉）；
        - :attr:`conf`：float64 置信度；
        - :attr:`weight`：float64，弱证边 0.5、其余 1.0（原循环的 ``*= 0.5``）；
        - :attr:`node_ok`：bool，两端都能映射到 CSR 节点时 True。
    """

    __slots__ = ("conf", "dst_row", "is_exempt", "node_ok", "src_row", "weight")

    def __init__(
        self,
        src_row: np.ndarray,
        dst_row: np.ndarray,
        conf: np.ndarray,
        weight: np.ndarray,
        node_ok: np.ndarray,
        is_exempt: np.ndarray,
    ) -> None:
        self.src_row = src_row
        self.dst_row = dst_row
        self.conf = conf
        self.weight = weight
        self.node_ok = node_ok
        self.is_exempt = is_exempt

    def __len__(self) -> int:
        return len(self.src_row)


def _compile_edge_arrays(
    edges: list[dict],
    node_index: dict[str, int],
    *,
    weak_evidence_min: int = WEAK_EVIDENCE_MIN,
    exempt_sources: frozenset[str] | None = None,
) -> EdgeArrays:
    """把边表编译成 :class:`EdgeArrays`（一次性；应随图视图缓存）。

    与 :func:`_compile_csr` 一样，节点顺序由 ``node_index`` 决定，故同一份边表
    每次编译得到完全相同的数组——**结果确定性**依赖这一点。

    ``weight`` 只编码「弱证降权 0.5」；``is_exempt`` 单独存豁免判定结果，
    供 C4 计数用向量掩码一次算出，避免在热路径里逐边调 ``_is_exempt``。

    ⚠️ ``exempt_sources`` **必须进缓存键**（调用方负责）：它改变 ``is_exempt``，
    漏进键会让改配置后仍读到旧的豁免标记——与 M7「Registry 漏传配置」同类失效。
    """
    ex = exempt_sources or frozenset()
    n = len(edges)
    src_row = np.empty(n, dtype=np.int32)
    dst_row = np.empty(n, dtype=np.int32)
    conf = np.empty(n, dtype=np.float64)
    weight = np.empty(n, dtype=np.float64)
    is_exempt = np.zeros(n, dtype=bool)
    for i, e in enumerate(edges):
        s = str(e.get("src"))
        d = str(e.get("dst"))
        src_row[i] = node_index.get(s, -1)
        dst_row[i] = node_index.get(d, -1)
        conf[i] = float(e.get("confidence", 0.0))
        weak = len(e.get("evidence") or []) < weak_evidence_min
        weight[i] = 0.5 if weak else 1.0
        # 只对弱证边判豁免（强证边本就不受弱证门约束，豁免对它们无意义）
        if weak and ex:
            is_exempt[i] = str(e.get("source") or "") in ex
    node_ok = (src_row >= 0) & (dst_row >= 0)
    return EdgeArrays(src_row, dst_row, conf, weight, node_ok, is_exempt)


def _pagerank_on_csr(
    csr: CSRGraph,
    seeds: dict[str, float],
    *,
    damping: float,
    max_iter: int,
    tol: float,
) -> dict[str, float]:
    """在 CSR 上做 PPR 迭代（与 dict 版算式等价，仅累加顺序不同）。

    单轮推演形如::

        contrib = damping * r / deg          # 每节点流出量（度为 0 或 r<=0 时为 0）
        out     = bincount(col, contrib[row] * weight)   # 按目标点归约
        r_new   = (1 - damping) * seed + out

    ``np.bincount` 的 ``minlength`` 保证输出长度恒为节点数（否则孤立节点会
    让数组变短，下一轮广播维度就对不上）。

    收敛判据用 ``sum(|r_new - r|)``（L1），与 dict 版逐项累加绝对差**同一定义**，
    故两种实现会在同一轮停下——这让「迭代轮数一致」也成了可断言的性质。
    """
    n = len(csr)
    total = sum(seeds.values()) or 1.0

    seed_vec = np.zeros(n, dtype=np.float64)
    # 落在图外的种子：dict 版会把它们补进结果（`if n not in r: r[n] = w/total`）。
    # 向量化路径必须同口径，否则「种子里有、图里没有」的实体会被静默吞掉——
    # 那会表现为「按名字搜到了实体，但它不贡献任何排序」，比报错更难查。
    # 这类节点没有入边，故它是纯 teleport：每轮恒为 (1-damping) * seed。
    outside: dict[str, float] = {}
    for name, w in seeds.items():
        i = csr.node_index.get(name)
        if i is None:
            outside[name] = float(w) / total
        else:
            seed_vec[i] = float(w) / total

    r = seed_vec.copy()
    teleport = (1.0 - damping) * seed_vec
    row_ptr, col_idx, weights, inv_deg = (
        csr.row_ptr, csr.col_idx, csr.weights, csr.inv_deg,
    )
    # 每条边的源点行号：边序与节点序对齐，故按 row_ptr 的差值展开一次即可。
    # 放在循环外——它在迭代中不变，重复计算等于白做 20 遍。
    edge_src = np.repeat(np.arange(n), np.diff(row_ptr))

    for _ in range(max(1, max_iter)):
        # 每节点流出量；r<=0 的节点（从未被激活）直接置 0，省掉无效乘法。
        contrib = np.where(r > 0.0, damping * r * inv_deg, 0.0)
        # 把每条边的贡献按其**源点**取值后按**目标点**累加。
        out = np.bincount(
            col_idx, weights=contrib[edge_src] * weights, minlength=n,
        )
        new_r = teleport + out
        delta = float(np.abs(new_r - r).sum())
        r = new_r
        if delta < tol:
            break

    # `dict(zip(nodes, r.tolist()))` 比 `{name: float(r[i]) for ...}` 快约 2.4 倍
    # （实测 1.23 → 0.51 ms @8966 节点）：后者每个元素都要构造一次 numpy 标量
    # 再转 Python float（两次装箱），前者由 `tolist()` 在 C 层一次性转成 Python
    # float 列表，再走 `dict(zip(...))`。
    # **逐位相同**：`tolist()` 与 `float(np.float64)` 给出同一个 IEEE-754 值，
    # 已由 tests/test_plotrag_edge_loop.py 断言验证。
    result = dict(zip(csr.nodes, r.tolist()))
    if outside:
        # 图外种子：与 dict 版一致，固定为 (1-damping)*归一化权重。
        result.update({k: (1.0 - damping) * v for k, v in outside.items()})
    return result


def personalized_pagerank(
    edges: list[dict],
    seeds: dict[str, float],
    *,
    min_confidence: float = 0.0,
    include_weak: bool = True,
    damping: float = 0.85,
    max_iter: int = 50,
    tol: float = 1e-6,
    adjacency: Adjacency | None = None,
    seed_weights: dict[str, float] | None = None,
    exempt_sources: frozenset[str] | None = None,
    csr: CSRGraph | None = None,
    vectorized: bool = False,
) -> dict[str, float]:
    """返回 ``{node: ppr_score}``。

    - ``edges``：``[{src, dst, confidence, importance, evidence}]``；
    - ``seeds``：``{node: weight}``，权重无需归一（内部按总和归一）；
    - 边过滤：``confidence >= min_confidence``；``include_weak=False`` 时丢弃
      evidence 少于 ``WEAK_EVIDENCE_MIN`` 的边（``source`` 命中 ``exempt_sources``
      的人工边豁免此条，见 :func:`filter_edges`）；
    - ``adjacency``：可选的预建邻接表（见 :func:`build_adjacency`）。**提供时不再过滤
      ``edges``**，调用方须保证它已按同一口径过滤（剧情图谱检索按 store 版本缓存它，
      缓存键须含 ``exempt_sources``）；
    - ``seed_weights``（P0-4/D1，默认 ``None``）：``{node: specificity}``，在**归一化之前**
      逐乘到种子上。用于压制高频泛种子（如「洞穴」「海盗」）对传播质量的稀释；
      未列出的种子乘数按 1.0 处理。``None`` 时不做任何加权；
    - ``csr``（P1，默认 ``None``）：可选的预编译 CSR（见 :func:`_compile_csr`）。提供时
      **直接复用**，跳过 ``adjacency``/``edges`` 的邻接构建；调用方应按图版本缓存它
      （剧情图谱检索的 ``_graph_view`` 就是这么做的）；
    - ``vectorized``（P1，默认 ``False``）：是否用 numpy 内核。**默认 False 保持旧行为**
      ——既让调用方可以按需逐位回退，也让回归测试能拿两条路径互相差分；
    - 无可用边 / 无种子时原样返回 ``seeds``（调用方据此判断图谱路是否可用）。

    **回归契约（P1 起修订）**：``seed_weights=None`` 且 ``exempt_sources=None`` 时，
    ``vectorized=False`` 的输出与改造前**逐位一致**（``tests/test_plotrag_p0.py``
    用全量真实边表做差分锁定）；``vectorized=True`` 的输出与前者**排序完全一致、
    数值差 < 1e-12**（``tests/test_ppr_vectorized.py``）。

    为什么默认不开向量化：本函数的 dict 路径是「逐位一致」红线的参照实现，自动
    切换会让回归归因变难。生产热路径（``plot_graph._ppr``）显式传
    ``vectorized=True`` + 缓存的 ``csr``。
    """
    if not edges or not seeds:
        return dict(seeds)

    # D1：种子在归一化前逐乘 specificity（未列出的按 1.0）。None 时完全跳过——保证逐位一致。
    if seed_weights:
        seeds = {n: w * float(seed_weights.get(n, 1.0)) for n, w in seeds.items()}

    if vectorized:
        if csr is None:
            if adjacency is not None:
                adj, deg = adjacency
            else:
                adj, deg = build_adjacency(
                    edges, min_confidence=min_confidence, include_weak=include_weak,
                    exempt_sources=exempt_sources,
                )
            if not adj:
                return dict(seeds)
            csr = _compile_csr(adj, deg)
        elif len(csr) == 0:
            return dict(seeds)
        return _pagerank_on_csr(
            csr, seeds, damping=damping, max_iter=max_iter, tol=tol,
        )

    if adjacency is not None:
        adj, deg = adjacency
        nodes: set[str] = set(adj)
    else:
        adj, deg = build_adjacency(
            edges, min_confidence=min_confidence, include_weak=include_weak,
            exempt_sources=exempt_sources,
        )
        nodes = set(adj)
    if not nodes:
        return dict(seeds)

    total = sum(seeds.values()) or 1.0
    r: dict[str, float] = {n: (seeds.get(n, 0.0) / total) for n in nodes}
    for n, w in seeds.items():
        if n not in r:
            r[n] = w / total
            nodes.add(n)
    seed_vec = {n: (seeds.get(n, 0.0) / total) for n in r}
    # 热路径微优化（2026-09-20，compendium 入库后图谱 7.6k→23.3k 边、检索 p95 破 500ms 护栏）：
    # 把 `dict.get` 绑定到局部变量，省掉每次调用的属性查找。实测本层 dict.get 占
    # 单次 PPR 的 ~57%（cProfile：9.66M 次 / 6 次调用）。
    # **语义逐位不变**：查表次数、顺序、算式与旧写法完全一致，仅去掉属性查找开销
    # （P0 回归契约要求 seed_weights=None 时输出与改造前一致）。
    deg_get = deg.get
    adj_get = adj.get
    for _ in range(max(1, max_iter)):
        new: dict[str, float] = {}
        new_get = new.get
        delta = 0.0
        # 内层热循环：`.items()` 免一次查表、`adj_get(u, ())` 免建空列表、
        # `damping*share` 提到邻居循环外——算式与结果与旧写法逐位一致（仅是少做重复工作）。
        for u, ru in r.items():
            d = damping * (ru / deg_get(u, 1.0))
            if d <= 0:
                continue
            for v, w in adj_get(u, ()):
                new[v] = new_get(v, 0.0) + d * w
        seed_get = seed_vec.get
        new_get = new.get
        for n, rn in r.items():
            val = (1 - damping) * seed_get(n, 0.0) + new_get(n, 0.0)
            new[n] = val
            delta += val - rn if val >= rn else rn - val
        r = new
        if delta < tol:
            break
    return r


def hop_distance(
    edges: list[dict],
    seeds: set[str],
    max_hops: int,
    *,
    min_confidence: float = 0.0,
    include_weak: bool = True,
    adjacency: dict[str, list[str]] | None = None,
    exempt_sources: frozenset[str] | None = None,
) -> dict[str, int]:
    """从种子做 BFS 得到节点跳距（约束证据边离种子不过远）。

    过滤口径必须与 ``personalized_pagerank`` 一致，否则会出现
    「有跳距但零 PPR 分」的节点，令筛选逻辑难以解释。
    ``adjacency`` 提供时不再过滤 ``edges``（同 PPR，由调用方保证口径一致）。
    """
    if adjacency is None:
        adj: dict[str, list[str]] = {}
        for e in filter_edges(
            edges, min_confidence=min_confidence, include_weak=include_weak,
            exempt_sources=exempt_sources,
        ):
            s, d = str(e.get("src")), str(e.get("dst"))
            if not s or not d:
                continue
            adj.setdefault(s, []).append(d)
            adj.setdefault(d, []).append(s)
    else:
        adj = adjacency
    dist: dict[str, int] = {s: 0 for s in seeds}
    frontier = list(seeds)
    hop = 0
    while frontier and hop < max_hops:
        hop += 1
        nxt: list[str] = []
        for u in frontier:
            for v in adj.get(u, []):
                if v not in dist:
                    dist[v] = hop
                    nxt.append(v)
        frontier = nxt
    return dist
