"""向量数值域与缓存契约的性质测试（把"静默算错"钉死成红灯）。

覆盖的历史事故（每一条都是**静默**故障：不抛异常、只是分数错，排序被污染）：

- **F01** `vector_store._cosine` 维度不一致时**静默**返回无意义分数。
  旧实现 `sum(x*y for x,y in zip(a,b))` 按 `min(len)` 截断点积，却仍除以**两个向量
  的完整范数** ⇒ 嵌入器切换/重建中途落盘时（查询维度 ≠ 库内维度），每条候选都
  得到一个"看起来正常"的分数并参与排序，无人察觉。现实现显式告警并返回 0。
- **F02** `vector_index.cosine_scores` 的越界值（次正规数区精度坍塌）。
  `np.linalg.norm([5.20881126e-161])` 因为平方下溢成次正规数而丢精度
  （得到 5.208090240835352e-161），于是 `[1.0]` 与它的余弦算出 **1.0001384**——
  超出余弦的**数学值域** [-1, 1]。任何越界都只可能是浮点误差，所以实现用
  `np.clip` 钳位（而不是放宽测试容差：容差会同时掩盖真正的计算错误）。
- **F03** 矩阵缓存剔除维度不一致的行之后，`score[i]` 与 `bucket[i]` 的**错位**。
  `VectorMatrixCache.get` 返回的 `usable_items` 是 `items` 的子集，分数数组只与
  `usable_items` 对齐；旧的 `zip(bucket, scores)` 会把分数配给**错误的条目**
  （静默串行：A 的记忆拿到 B 的分数）。
- **F10**（**2026-12-10 已修复**，原先以 `xfail(strict=True)` 登记的验收项）
  `rag/memory.py` `InMemoryVectorStore.search(namespaces=...)` **接受但不使用**
  `namespaces` 参数 ⇒ 角色 A 的记忆可以被角色 B 召回（隐私级）。同文件
  `metadatas[i]` 在 `metadatas` 比 `texts` 短时抛 `IndexError`（`chroma_store`
  反而有守卫，两实现口径不一致）。
  两条现在都是**普通断言**（不再是 xfail）：实现已改为与 `chroma_store` 同口径
  （`search` 按 `metadata["namespace"]` 过滤、`add` 越界补 `{}`）。
  这也验证了 `strict=True` 双向哨兵的价值——修好的那一刻两条同时 XPASS 变红，
  提示来摘标记，而不是"修好了却没人知道"。
- **D05/D19 家族** `voice/settings._read` 的假值兜底：`int(x or 8)` 把用户显式
  设的 `0`（= 不排队）悄悄改成 `8`；`volume=0` 被 `0.0 or 1.0` 变成全音量。
  项目刻意选择"字段被改名就当场 AttributeError"而不是静默回退默认值。

为什么这些必须写成**性质**而不是固定用例：三个数值 bug 都只在"退化输入"下显形
（维度恰好不同、范数恰好落在次正规区、恰好有脏行被剔除）。正常向量（1024 维、
量级 1e-2~1e0）永远绿——这正是它们能潜伏下来的原因。
"""
from __future__ import annotations

import math
import warnings

import numpy as np
import pytest
from hypothesis import HealthCheck, given
from hypothesis import settings as hyp_settings
from hypothesis import strategies as st

from roleplay.core.knowledge.vector_index import VectorMatrixCache, cosine_scores
from roleplay.core.knowledge.vector_store import _cosine
from roleplay.core.rag.memory import InMemoryVectorStore
from roleplay.core.voice.settings import (
    DEFAULT_QUEUE_MAX_DEPTH,
    VoiceSettings,
    _read,
)

FAST = hyp_settings(
    max_examples=120, deadline=None, suppress_health_check=[HealthCheck.too_slow]
)

# 跨 ~1e-320 … 1e0 的浮点（**刻意允许次正规数**）：F02 的成因就在这一段。
MAGNITUDE = st.builds(
    lambda sign, mant, exp: sign * mant * (10.0 ** exp),
    sign=st.sampled_from([-1.0, 1.0]),
    mant=st.sampled_from([1.0, 3.0, 5.0, 7.0]),
    exp=st.integers(min_value=-320, max_value=0),
)
COMPONENT = st.one_of(MAGNITUDE, st.just(0.0))
VEC = st.lists(COMPONENT, min_size=1, max_size=5)


def _norms_for(matrix: np.ndarray) -> np.ndarray:
    """与 `VectorMatrixCache.get` 同一口径：0 范数 → inf（不是 0，也不是 NaN）。"""
    norms = np.linalg.norm(matrix, axis=1)
    return np.where(norms > 0.0, norms, np.inf)


def _raw_scores(query: np.ndarray, matrix: np.ndarray, norms: np.ndarray):
    """钳位**之前**的原始余弦；`None` 表示实现走了短路分支（全 0）。"""
    qn = float(np.linalg.norm(query))
    if qn == 0.0 or not math.isfinite(qn):
        return None
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")  # 次正规区乘法会发 invalid value 警告
        return (matrix @ query) / (norms * qn)


# ── V1 / F01) 维度不一致 → 恰好 0.0（不是"截断后的怪数"）──────────────────────
@st.composite
def mismatched_length_vectors(draw):
    """两个**都非空**、长度**必然不同**的浮点向量。"""
    a = draw(st.lists(
        st.floats(min_value=-5.0, max_value=5.0, allow_nan=False, allow_infinity=False),
        min_size=1, max_size=6,
    ))
    shorter_enough = len(a) >= 2
    if shorter_enough and draw(st.booleans()):
        # 变短：至少保留 1 个分量（保证 b 非空且 len(b) < len(a)）
        b = a[: draw(st.integers(min_value=1, max_value=len(a) - 1))]
    else:
        # 变长：尾部追加 1~4 个分量
        b = a + [draw(st.floats(min_value=-5.0, max_value=5.0,
                                allow_nan=False, allow_infinity=False))
                 for _ in range(draw(st.integers(min_value=1, max_value=4)))]
    return a, b


@FAST
@given(vectors=mismatched_length_vectors())
def test_cosine_dimension_mismatch_is_exactly_zero(vectors):
    """它防的是什么：**显示维度不一致时期的分数参与排序**。旧实现
    `sum(x*y for x, y in zip(a, b))` 按 `min(len)` 截断点积，却用**两个完整范数**
    归一化 ⇒ 返回一个"看起来正常"的分数（既非 0 也不报错），把这一批不可比的
    候选按某种顺序塞进 top-k。用户可见后果：换了嵌入器/重建失败之后，检索
    结果整体"略微变味"而没有任何报错，只有逐条对比才能发现。

    历史事故：F01（`vector_store._cosine` 注释「旧实现按 min(len) 截断点积却用
    全量范数归一化，会**静默**返回无意义分数；这里显式告警并返回 0」）。

    形式化：`a`、`b` 都非空且 `len(a) != len(b) ⇒ _cosine(a, b) == 0.0`
    （**恰好** 0.0，不是 0+eps），且双向对称（两个方向都是"不可比"），且不是 NaN。

    为什么是性质而不是样本：b 的长度必须**恰好**不等于 a 才触发；而且只要
    `a`、`b` 恰好等长，旧实现就算得对，任何"正常流程"的测试都绿。
    """
    a, b = vectors
    assert a and b
    assert len(a) != len(b), (a, b)
    assert _cosine(a, b) == 0.0
    assert _cosine(b, a) == 0.0
    assert not math.isnan(_cosine(a, b))

    # 空向量同样按 0 处理（不是"除零"、不是 NaN）
    assert _cosine([], a) == 0.0
    assert _cosine(a, []) == 0.0


NORMAL_COMPONENT = st.one_of(
    st.just(0.0),
    st.builds(
        lambda mant, exp: mant * (10.0 ** exp),
        mant=st.sampled_from([1.0, 2.5, 7.0]),
        # [1e-100, 1e3]：刻意避开 F02 的次正规区（见下条 docstring 的定义域说明）
        exp=st.integers(min_value=-100, max_value=3),
    ),
)


@FAST
@given(pairs=st.lists(st.tuples(NORMAL_COMPONENT, NORMAL_COMPONENT), min_size=1, max_size=6))
def test_cosine_same_length_positive_vectors_score_positive(pairs):
    """**反向约束**：只测"维度不一致给 0"会让一个"永远返回 0.0"的实现全绿，
    而那样的实现会让**整个向量通道恒为空**（一模一样是静默故障，只是方向相反）。

    形式化：非负向量、同长度 ⇒ 余弦 **≥ 0**（正交时恰好 0，这是对的）；
    且**只要点积 > 0**（存在一对同号的正分量），余弦就**严格 > 0**；
    向量与自身 ⟹ 恰为 1。第二条正是"恒 0 实现"的克星：它在大量随机输入上
    必然被要求给出严格正值。

    ⚠️ **定义域限制（不是放宽断言，是排除另一条已声明的退化分支）**：
    分量量级限定在 ~1e-100…1e3。若分量小到 ~1e-232，`_cosine` 里的
    `math.sqrt(sum(v*v for v in b))` **自身就下溢成 0**，于是走 `nb == 0 → return 0.0`
    这条既定分支（"范数为 0 的向量与任何向量相似度记 0"）——那是 F02 同源的
    浮点极限，不是 F01 的静默错分。断言一个连范数都算不出来的向量"余弦 > 0"
    本身就没有数学意义，故把它排除在域外，并在下一条里单独钉死那个分支的行为。

    为什么是性质而不是样本：配合 V1 的 0 断言，"恒 0"与"恒非 0"两种偷懒实现
    都会被其中一条打红。
    """
    a = [x for x, _ in pairs]
    b = [y for _, y in pairs]
    if not any(a) or not any(b):
        return  # 全零向量的余弦按定义是 0（_cosine 的 na==0 分支），不在此约束内

    # 非负向量的余弦恒 ≥ 0（正交时为恰好 0——那是对的，不是"恒 0 实现"的证据）
    assert _cosine(a, b) >= 0.0, (a, b)
    assert _cosine(b, a) >= 0.0

    # 喂对"恒 0 实现"的那一刀：只要存在一对同号的正分量（点积 > 0），
    # 余弦就**必须严格为正**。`_cosine` 恒返回 0.0 时这条必红。
    if sum(x * y for x, y in zip(a, b)) > 0.0:
        assert _cosine(a, b) > 0.0, (a, b)

    # 自相似的不动点
    assert abs(_cosine(a, a) - 1.0) <= 1e-12


def test_cosine_norm_underflow_is_a_stated_zero_not_a_wrong_number():
    """把上一条排除掉的那条分支**单独钉住**：分量小到范数平方下溢（~1e-232）
    时，`_cosine` 返回**恰好 0.0**（"范数为 0"分支），而不是某个越界/无意义的数。

    这条是 F02 的近亲：`sqrt(sum(v*v))` 在次正规区会得到 0 或严重失真的值。
    实现在这里选择"记 0"（与 `cosine_scores` 的 `norms → inf → 分数 0` 同口径），
    所以两侧口径一致、且都不会把 NaN 带进排序。
    """
    tiny = 1.934775589666293e-232
    assert _cosine([1.0], [tiny]) == 0.0
    assert not math.isnan(_cosine([1.0], [tiny]))
    # 同一个输入在矩阵口径下也必须是 0（两条实现口径一致）
    matrix = np.asarray([[tiny]], dtype=np.float64)
    assert float(cosine_scores(np.asarray([1.0]), matrix, _norms_for(matrix))[0]) == 0.0


# ── V2 / F02) 余弦恒在 [-1, 1]：无容差，次正规区也不例外 ──────────────────────
@FAST
@given(rows=st.lists(VEC, min_size=1, max_size=4), q_index=st.integers(min_value=0, max_value=100))
def test_cosine_scores_are_within_closed_interval_without_epsilon(rows, q_index):
    """它防的是什么：**越界分数**让"相似度阈值"这条业务逻辑失效——
    `score >= 0.85` 的门在 1.0001384 这种值上看起来"永远开"，在 -1.0001 上
    "永远关"；而余弦的数学值域就是 [-1, 1]，越界**只可能是浮点误差**。

    历史事故：F02（`cosine_scores` 的钳位注释；实测反例
    `a=[1.0], b=[5.20881126e-161]` → 1.0001384421…，成因是 `np.linalg.norm`
    在"所有分量都很小"时平方下溢进次正规区而丢精度）。

    形式化：
      ① `-1.0 <= score <= 1.0`，**不加任何 epsilon**；
      ② 不是 NaN、不是 inf（NaN 会污染整条排序：`nan` 的比较全 False，
         于是该条目在排序里"随机"落到某处）；
      ③ 与"钳位前原始值 + `np.clip`"**逐位相同**——即钳位是实现里唯一的修正，
         没有别的（比如漏乘范数）偷偷在改分数。

    为什么是性质而不是样本：越界只在"每个分量都极小"（次正规数区）或
    "分量尺度相差极大"时出现，正常量级的随机向量永远绿。
    """
    dim = len(rows[0])
    # 统一维度（保住对齐），不足补 0、超出截断
    padded = [(r + [0.0] * dim)[:dim] for r in rows]
    matrix = np.asarray(padded, dtype=np.float64)
    query = np.asarray(padded[q_index % len(padded)], dtype=np.float64)
    norms = _norms_for(matrix)

    scores = cosine_scores(query, matrix, norms)
    assert len(scores) == len(padded)

    # ① 值域：无容差
    assert np.all(scores >= -1.0), (padded, scores)
    assert np.all(scores <= 1.0), (padded, scores)
    # ② 无 NaN / inf
    assert not np.any(np.isnan(scores)), (padded, scores)
    assert not np.any(np.isinf(scores)), (padded, scores)

    # ③ 钳位前 → 钳位后，逐位一致（短路分支时原始值无定义，跳过）
    raw = _raw_scores(query, matrix, norms)
    if raw is None:
        assert np.all(scores == 0.0)
    else:
        assert np.array_equal(scores, np.clip(raw, -1.0, 1.0)), (padded, raw, scores)


@FAST
@given(rows=st.lists(VEC, min_size=2, max_size=5), q_index=st.integers(min_value=0, max_value=100))
def test_clamping_is_monotone_so_ranking_is_unchanged(rows, q_index):
    """它防的是什么：钳位把**排序**改掉了——比如把所有 |score| > 1 的值都按
    0.99 处理，或按"出现顺序"打平，于是 top-k 边界悄悄换了条目。
    钳位的正当性只建立在一条数学事实上：`np.clip` 是**单调非减**的，
    所以它只能"压平"越界的那一小段，绝不会调换任意两行的相对顺序。

    历史事故：F02 修复注释「对排序的影响：越界值本来就会排在最前，钳成 1.0 后
    **排序不变**」——这条断言就是那句话的形式化版本。

    形式化：对任意 i, j，若 `raw[i] <= raw[j]`，则 `score[i] <= score[j]`；
    且 `scores == np.clip(raw, -1, 1)`。

    为什么是性质而不是样本：只有让同一批里**既有越界又有界内**的行（需要一个
    量级跨 1e-160 的混合矩阵）才检验得到"钳位只压平、不重排"。
    """
    dim = len(rows[0])
    padded = [(r + [0.0] * dim)[:dim] for r in rows]
    matrix = np.asarray(padded, dtype=np.float64)
    query = np.asarray(padded[q_index % len(padded)], dtype=np.float64)
    norms = _norms_for(matrix)

    scores = cosine_scores(query, matrix, norms)
    raw = _raw_scores(query, matrix, norms)
    if raw is None:
        assert np.all(scores == 0.0)
        return

    assert np.array_equal(scores, np.clip(raw, -1.0, 1.0))
    n = len(raw)
    for i in range(n):
        for j in range(n):
            if raw[i] <= raw[j]:
                assert scores[i] <= scores[j], (padded, list(raw), i, j)


def test_documented_subnormal_counterexample_is_clamped():
    """把 F02 的**最小原始反例**固化成固定用例（数值不再靠随机撞）。

    `np.linalg.norm([5.20881126e-161])` 因为平方下溢进次正规区而丢精度
    （得到 5.208090240835352e-161），于是 `[1.0]` 与它的余弦是 1.0001384…。
    断言：钳位**之前**确实越界（证明这个输入仍在触发那条路径），
    钳位**之后**恰好 1.0。
    """
    matrix = np.asarray([[5.20881126e-161]], dtype=np.float64)
    norms = _norms_for(matrix)
    query = np.asarray([1.0], dtype=np.float64)

    raw = _raw_scores(query, matrix, norms)
    assert raw is not None and float(raw[0]) > 1.0, raw  # 反例仍然越界
    assert float(cosine_scores(query, matrix, norms)[0]) == 1.0


# ── V3 / F03) 剔除错维度行之后，score[i] 必须仍对应 usable_items[i] ──────────
@st.composite
def mixed_dim_items(draw):
    """构造**故意混维度**的条目表：多数是 dim、少数 dim±1、还有空 vec / 全零 vec。

    返回 `(dim, items, mags)`：`mags` 是足够长的量级池，供调用方在**知道矩阵
    实际列数之后**拼一个维度一致的查询向量（`cosine_scores` 本身不做维度宽容——
    维度不一致时由调用方 `_cosine_column` 先行短路返回全 0，那是另一条路径，见
    `src/roleplay/core/knowledge/vector_store.py:_cosine_column`）。
    """
    dim = draw(st.integers(min_value=1, max_value=4))
    n = draw(st.integers(min_value=0, max_value=8))
    kinds = draw(st.lists(st.sampled_from(["base", "base", "base", "plus", "minus", "empty", "zeros"]),
                          min_size=n, max_size=n))
    items = []
    for i, kind in enumerate(kinds):
        if kind == "empty":
            vec = []
        elif kind == "zeros":
            vec = [0.0] * dim
        else:
            width = dim if kind == "base" else (dim + 1 if kind == "plus" else max(1, dim - 1))
            vec = [draw(MAGNITUDE) for _ in range(width)]
        items.append({"id": f"item{i}", "text": f"text{i}", "vec": vec})
    mags = [draw(MAGNITUDE) for _ in range(8)]
    return dim, items, mags


@FAST
@given(case=mixed_dim_items())
def test_cache_drops_wrong_dimension_rows_but_keeps_score_alignment(case):
    """它防的是什么：**分数张冠李戴**。`get()` 会把维度不一致 / 空 vec 的条目
    从 `usable_items` 里剔除，分数数组只与 `usable_items` 对齐；一旦调用方
    用 `zip(原 items, scores)`（或旧实现里剔除后没把下标散射回去），分数就会
    配给**另一个条目**：A 的记忆拿到 B 的相似度，排序按错误分数决定。
    全程不抛异常、分数也都"在合法范围内"，所以是彻头彻尾的静默故障。

    历史事故：F03（`VectorMatrixCache.get` docstring「`usable_items`：与矩阵行
    对齐的条目子集（**维度不一致的条目被剔除**）」+ `_cosine_column` 的
    「把分数散射回原下标……顺序必须与 bucket 对齐，否则 `zip(bucket, scores)`
    会把分数配给错误的条目（静默串行）」）。

    形式化（四条同时成立）：
      (a) `len(usable_items) == matrix.shape[0] == len(scores)`；
      (b) 每个 `usable_items[k]` 的 vec 长度 == `matrix.shape[1]`（剔除判据真的生效）；
      (c) 第 k 行**就是**该条目的向量：`cosine_scores(q, matrix[k:k+1], norms[k:k+1])[0]`
          与 `cosine_scores(q, matrix, norms)[k]` 一致，且都等于纯 Python
          `_cosine(q, item["vec"])`——这是"没有错位"的直接证据；
      (d) 存活条目是原列表的**子序列**（相对顺序不变，没有重排）。

    为什么是性质而不是样本：只有当"混维度 + 空 vec + 全零 vec"同时出现、
    且被剔除的行**不在末尾**时，错位才会发生；全维度一致的数据永远绿。
    """
    dim, items, mags = case
    cache = VectorMatrixCache()
    matrix, norms, usable = cache.get(("k",), items)
    # 查询向量的维度必须等于**矩阵实际列数**：`cosine_scores` 不做维度宽容
    # （维度不一致由调用方 `_cosine_column` 短路成全 0，是另一条路径）。
    width = matrix.shape[1] if matrix.size else dim
    query = np.asarray((mags * 2)[:width], dtype=np.float64)
    scores = cosine_scores(query, matrix, norms)
    assert len(usable) == matrix.shape[0] == len(scores), (matrix.shape, len(usable), len(scores))

    if usable:
        # (b) 剔除判据：vec 非空且长度 == 矩阵列数
        for it in usable:
            assert it["vec"], it
            assert len(it["vec"]) == matrix.shape[1], (len(it["vec"]), matrix.shape)

        # (c) 行 ↔ 条目对齐（两条口径：切片单行 + 纯 Python 参考实现）
        for k, it in enumerate(usable):
            single = cosine_scores(query, matrix[k:k + 1], norms[k:k + 1])
            assert abs(float(single[0]) - float(scores[k])) <= 1e-12, (k, it["id"], single, scores)
            reference = min(1.0, max(-1.0, _cosine([float(v) for v in query], list(it["vec"]))))
            assert abs(float(scores[k]) - reference) <= 1e-9, (k, it["id"], float(scores[k]), reference)

    # (d) 存活条目 = 原列表的子序列（相对顺序保持）
    ids = [it["id"] for it in items]
    usable_ids = [it["id"] for it in usable]
    cursor = 0
    for uid in usable_ids:
        while cursor < len(ids) and ids[cursor] != uid:
            cursor += 1
        assert cursor < len(ids), (ids, usable_ids)
        cursor += 1

    # 补一条：维度取众数（并列取大），一条脏数据不得让整个命名空间退化
    dims: dict[int, int] = {}
    for it in items:
        if it["vec"]:
            dims[len(it["vec"])] = dims.get(len(it["vec"]), 0) + 1
    if dims:
        assert matrix.shape[1] == max(dims, key=lambda d: (dims[d], d))
    else:
        assert matrix.shape == (0, 0) and len(usable) == 0


# ── V4a/b/c) 缓存契约：同一键同一对象、不同键不同对象、条数有上限 ────────────
@FAST
@given(
    dim=st.integers(min_value=1, max_value=4),
    n=st.integers(min_value=1, max_value=4),
    extra_keys=st.integers(min_value=1, max_value=6),
)
def test_cache_identity_hits_and_entry_bound(dim, n, extra_keys):
    """它防的是什么：
      · **同一键返回同一对象**被破坏 ⇒ 每轮请求都重建 6.7 MB 矩阵（性能回归，
        更糟的是若"重建"读到的是不同快照，同一次对话里两处调用分数不一致）；
      · **没有条数上限** ⇒ "每个 session_id 一个命名空间"的调用方把缓存打爆
        （819×1024 float64 ≈ 6.7 MB/条，无上限直接 OOM）。

    历史事故：F03 同文件的 `VectorMatrixCache` 契约（`MAX_ENTRIES = 8` 的
    docstring「8 足够且能挡住"每个 session_id 一个命名空间"这类调用方把缓存
    打爆……无上限会 OOM」；`_hits` / `_builds` 供 `/health` 观察）。

    形式化：
      (a) 同键两次 `get` → **同一对象**（`is`），且 `_hits` 恰好 +1、`_builds` 不变；
      (b) 不同键 → 新条目（矩阵/列表都不是同一对象）；
      (c) 插入 `MAX_ENTRIES + k` 个不同键后 `stats()["entries"] <= MAX_ENTRIES`。

    为什么是性质而不是样本：上限只在"插入数 > MAX_ENTRIES"时才生效，
    固定用例通常只插一两条。
    """
    items = [{"id": f"i{j}", "text": f"t{j}", "vec": [1.0] * dim} for j in range(n)]
    cache = VectorMatrixCache()

    m1, n1, u1 = cache.get(("same",), items)
    stats1 = cache.stats()
    m2, n2, u2 = cache.get(("same",), items)

    # (a) 身份不变 + 命中计数
    assert m2 is m1 and n2 is n1 and u2 is u1
    assert cache.stats()["hits"] == stats1["hits"] + 1
    assert cache.stats()["builds"] == stats1["builds"]

    # (b) 不同键 → 不同条目
    m3, n3, u3 = cache.get(("other",), items)
    assert m3 is not m1
    assert n3 is not n1 and u3 is not u1

    # (c) 上限
    for k in range(VectorMatrixCache.MAX_ENTRIES + extra_keys):
        cache.get(("key", k), items)
    assert cache.stats()["entries"] <= VectorMatrixCache.MAX_ENTRIES


# ── V4d) 全零行：范数是 inf（不是 0、不是 NaN）⇒ 分数恰好 0.0 ───────────────
@FAST
@given(
    dim=st.integers(min_value=1, max_value=4),
    zero_rows=st.lists(st.booleans(), min_size=1, max_size=6),
)
def test_zero_rows_get_inf_norm_and_score_exactly_zero(dim, zero_rows):
    """它防的是什么：**整批分数被 NaN 污染**。若全零行的范数保留 0，则
    `dots / (norms * qn)` 是 `0 / 0` → NaN；NaN 参与比较全为 False，排序会把
    该条目**随机**塞到任意位置（并且 `round(nan)` 之后的输出是不可复现的）。
    实现把 0 范数钳成 `inf`，使 `1 / (inf * x)` **恰好** 为 0。

    历史事故：F03 同文件（`VectorMatrixCache.get` 注释「0 范数 → 用 inf 代替，
    使 `1/(‖A‖‖q‖)` 恰为 0（与原实现 "return 0.0" 等价，且不会产生 0/0 的
    NaN 污染整个数组）」；`cosine_scores` docstring「某行全零 → 该行 0」）。

    形式化：
      (a) 全零行的 `norms[k]` **是 inf**（不是 0.0、不是 NaN、符号为正）；
      (b) 该行分数 **恰好 == 0.0**（`== 0.0` 而非 `< eps`），且不是 NaN；
      (c) 非零行不受影响（仍是合法余弦）。

    为什么是性质而不是样本：只有当某一行的 vec 恰好全零（"记忆被清空但记录还在"、
    或占位条目）才会触发；正常录入的向量永远非零。
    """
    items = []
    for i, is_zero in enumerate(zero_rows):
        # 全零行 → 范数为 0（实现会钳成 inf）；非零行 → 首分量为正，其余补 0
        vec = [0.0] * dim if is_zero else [1.0 + i] + [0.0] * (dim - 1)
        items.append({"id": f"r{i}", "text": f"t{i}", "vec": vec})
    cache = VectorMatrixCache()
    matrix, norms, usable = cache.get(("zero",), items)
    assert len(usable) == len(items)  # 全零 vec 是"可用"条目，不该被剔除

    query = np.asarray([1.0] * dim, dtype=np.float64)
    scores = cosine_scores(query, matrix, norms)

    for k, is_zero in enumerate(zero_rows):
        if is_zero:
            # (a) 范数恰好是 inf
            assert math.isinf(float(norms[k])) and float(norms[k]) > 0.0, norms[k]
            # inf 的倒数是正的零 —— 这是"分数恰好 0"的代数来源
            assert 1.0 / (float(norms[k]) * 1.0) == 0.0
            # (b) 分数恰好 0.0，且不是 NaN
            assert float(scores[k]) == 0.0, float(scores[k])
            assert not math.isnan(float(scores[k]))
        else:
            assert -1.0 <= float(scores[k]) <= 1.0
            assert not math.isnan(float(scores[k]))


# ── V4e) 全零查询：任意矩阵都给全 0（不是 NaN）────────────────────────────────
@FAST
@given(rows=st.lists(VEC, min_size=1, max_size=5))
def test_all_zero_query_scores_all_zero_for_any_matrix(rows):
    """它防的是什么：**空查询把整条检索变成 NaN**。用户发一个纯标点/纯空白消息时
    查询向量可能全零；若实现照常做 `0 / (norms * 0)`，整批分数变 NaN，
    排序结果变成"由 NumPy 排序算法对 NaN 的实现细节决定"——不崩溃，但结果随机。

    历史事故：`cosine_scores` docstring「查询全零 → 全 0（不是 NaN）」。

    形式化：`query == 0` ⇒ 所有分数 **恰好 0.0**，无 NaN/inf，长度与矩阵行数一致。

    为什么是性质而不是样本：矩阵侧的形状（行数、维度、含零行与否）必须随机，
    否则"只在某种形状下短路"的实现能蒙过去。
    """
    dim = len(rows[0])
    padded = [(r + [0.0] * dim)[:dim] for r in rows]
    matrix = np.asarray(padded, dtype=np.float64)
    norms = _norms_for(matrix)
    query = np.zeros(dim, dtype=np.float64)

    scores = cosine_scores(query, matrix, norms)
    assert len(scores) == matrix.shape[0]
    assert np.all(scores == 0.0), scores
    assert not np.any(np.isnan(scores))
    assert not np.any(np.isinf(scores))


# ── V5 / F10) 【已知未修缺陷】search(namespaces=...) 必须按命名空间隔离 ───────
PROBE_WORD = "chronicle"


@FAST
@given(
    namespaces=st.lists(st.sampled_from(["A", "B", "C", "D"]), min_size=2, max_size=4, unique=True),
    wanted=st.sampled_from(["A", "B", "C", "D"]),
    top_k=st.integers(min_value=1, max_value=10),
)
def test_memory_search_respects_namespaces(namespaces, wanted, top_k):
    """命名空间隔离（**本性质已从 xfail 翻正**，2026-12-10 修好）。

    它防的是什么（隐私级）：`InMemoryVectorStore.search(query, namespaces=[...])`
    曾接受 `namespaces` 却**从不使用**它，于是角色 A 的记忆可以被角色 B 召回。
    用户可见后果：换个角色聊天，对方却"记得"上一个角色跟你说过的事；
    这在多角色共享一个 store 的部署里是**记忆串味/隐私泄漏**，而且没有任何
    报错或日志——它的表现只是"这个角色怎么知道这个"。

    历史事故：F10（`deliverables/qa_reports/00-SUMMARY.md` 表格：
    「`InMemoryVectorStore.search(namespaces=[...])` **静默忽略命名空间**
    （实测返回 `namespace=None` 的内容），而它正是默认实现」；
    `src/roleplay/core/rag/memory.py` 的 `search` 里 `namespaces` 形参确实未被引用，
    也没有任何 `namespace` 字段的读写——**已逐行确认**）。

    形式化：∀ 条目写入不同 namespace，
    `search(q, namespaces=[N])` 返回的**每一个** chunk 的
    `metadata["namespace"] == N`（N 未被写入时应返回空）。

    ⚠️ 本条曾是 `xfail(strict=True)`：实现修好后它 XPASS 立刻变红，提示摘标记
    ——`strict=True` 是**双向哨兵**，"修好了却没人知道"同样是被抓的对象。
    现在实现已遵守 namespaces，本条转为普通断言。
    """
    store = InMemoryVectorStore()
    for ns in namespaces:
        # 每条都含 PROBE_WORD，保证任何查询都能在**所有**命名空间里命中，
        # 泄漏必然发生（不会因为分数为 0 而"碰巧"看起来正确）
        store.add([f"{PROBE_WORD} {ns} {PROBE_WORD} {ns}"], [{"namespace": ns}])

    chunks = store.search(f"{PROBE_WORD} {wanted} {PROBE_WORD}", top_k=top_k,
                          namespaces=[wanted])
    leaked = [(c.metadata.get("namespace"), c.text) for c in chunks
              if c.metadata.get("namespace") != wanted]
    assert not leaked, (
        f"namespaces 隔离失效：请求 namespaces=[{wanted!r}]，"
        f"却返回了其它命名空间的 {len(leaked)} 条：{leaked}"
        f"（已写入的命名空间：{namespaces}）"
    )


@st.composite
def shorter_metadatas(draw):
    """保证 `n_metas < n_texts`（少 1~3 条元数据），交给被测的 add()。"""
    n_texts = draw(st.integers(min_value=2, max_value=6))
    n_metas = draw(st.integers(min_value=0, max_value=n_texts - 1))
    return n_texts, n_metas


@FAST
@given(case=shorter_metadatas())
def test_memory_add_tolerates_metadatas_shorter_than_texts(case):
    """`add()` 必须容忍 `metadatas` 短于 `texts`（**已从 xfail 翻正**）。

    它防的是什么：同一份调用在默认实现（`memory`）上抛 `IndexError`、
    在 Chroma 实现上正常工作 ⇒ "测试环境过、生产环境过、默认实现炸"
    这类只在某条实现上出现的分歧；而且 `IndexError` 会冒到检索路径上，
    把"少一条元数据"升级成**整轮对话 500**。

    历史事故：F10 同族（`00-SUMMARY.md`：「`memory.py:59` `metadatas[i]` 越界 →
    实测 `IndexError`（chroma 实现反而有守卫，两实现不一致）」；
    `chroma_store.add` 的守卫写作 `metadatas[i] if metadatas and i < len(metadatas) else {}`）。

    形式化：∀ `n_metas < n_texts`，`add(texts, metadatas)` 不得抛异常；
    缺元数据的位置按 `{}` 处理（与 Chroma 实现同口径）。

    ⚠️ 本条也曾是 `xfail(strict=True)`；实现已改为与 `chroma_store` 一致的守卫
    （`metadatas and i < len(metadatas)`），故转为普通断言。
    """
    n_texts, n_metas = case
    store = InMemoryVectorStore()
    texts = [f"doc {i}" for i in range(n_texts)]
    metadatas = [{"idx": i} for i in range(n_metas)]
    assert len(metadatas) < len(texts)

    try:
        store.add(texts, metadatas)
    except IndexError as exc:  # 当前实际行为：两实现口径不一致 → 直接炸
        raise AssertionError(
            f"add() 在 metadatas({len(metadatas)}) 比 texts({len(texts)}) 短时抛 "
            f"{type(exc).__name__}: {exc}；chroma_store 同场景有守卫（不抛）"
        ) from exc

    assert len(store.search("doc", top_k=len(texts))) == len(texts)


# ── V6 / D05、D19 家族) 配置读取不得把假值兜底成默认值 ────────────────────────
@FAST
@given(
    value=st.one_of(
        st.just(0),
        st.just(False),
        st.just(0.0),
        st.just(""),
        st.just(()),
        st.integers(min_value=0, max_value=5),
    )
)
def test_read_preserves_falsy_values_verbatim(value):
    """它防的是什么：**显式配置被静默改写**。`int(x or 8)` 把用户设的
    `voice_queue_max_depth=0`（"不排队"，一个刻意的运维选择）改成 8；
    `volume = 0.0 or 1.0` 把"静音"变成**满音量**——用户以为自己关掉了声音。
    两者都表现为"这个开关怎么调都没反应"，而且没有任何日志。

    历史事故：D05/D19 家族（`voice/settings.py:_read` docstring
    「为什么不用 `or` 兜底：`0` / `False` / 空串都是合法配置值。
    `int(x or 8)` 会把用户显式设的 `0`（= 不排队）悄悄改成 8，于是这个开关又
    「看起来可配、实际不可配」——正是本次要修的病」；
    `voice/service.py:442` 同一条纪律的另一个落点：「不能写 `or 1.0`——
    volume=0.0 是"静音"这个合法取值」）。

    形式化：∀ 假值 v，`_read(stub, name, default) is`/`==` **v 本身**，
    且**类型不变**（`0` 不得被写成 `0.0`，`False` 不得被写成 `0`）。

    为什么是性质而不是样本：假值有多个成员（0 / False / "" / () / 0.0），
    而"只修了 int 那条、漏了 float / bool 那条"正是本项目反复出现的形态。
    """
    class _Stub:
        probe = value

    got = _read(_Stub(), "probe", 999)
    assert got == value
    assert type(got) is type(value), (got, type(got), type(value))


def test_read_fails_loudly_on_absent_field_and_uses_default_only_for_none():
    """它防的是什么：**"配置项被改名/删掉"退化成"这个开关怎么不生效"**。
    `getattr(settings, name, default)` 是本项目反复点名的最坏模式：字段改名后
    永远返回默认值，没有栈可查。项目刻意选择"当场 AttributeError"（fail loudly）。

    历史事故：D05/D19 家族（`_read` docstring
    「其余情况**不带 default** 地读 —— 字段名对不上会当场 AttributeError」）。

    形式化：
      ① 字段缺失 → `AttributeError`（不是返回 default）；
      ② `settings is None`（手工构造视图：测试/脚本）→ 唯一允许用 default 的路径。
    """
    class _Missing:
        pass

    with pytest.raises(AttributeError):
        _read(_Missing(), "probe", 999)
    assert _read(None, "probe", 999) == 999


@FAST
@given(
    depth=st.sampled_from([0, 1, 2, 8, 64, -1, -100]),
    segment=st.sampled_from([False, True]),
)
def test_voice_settings_keeps_explicit_zero_queue_depth_and_false_flag(depth, segment):
    """端到端版本：`VoiceSettings.from_settings` 真的把 `0` / `False` 传下去，
    而不是被 `or 8` / `or False` 兜底。

    历史事故：D05/D19 家族（`from_settings` 注释
    「0 是合法值（"不排队"），所以绝对不能写 `or 8`——那会把用户显式设的 0
    悄悄改成 8，等于这个开关又"动不了"」；`voice_segment_by_sentence` 同理）。

    形式化：
      ① `queue_max_depth == max(0, 显式值)`——负值被**钳到 0**（这是刻意的下限，
        不是"回退默认 8"）；`0` 必须原样保留；
      ② `segment_by_sentence` 与配置**逐值相同**（False 不得变成 True）。
    """
    class _Stub:
        voice_queue_max_depth = depth
        voice_segment_by_sentence = segment

    view = VoiceSettings.from_settings(_Stub())
    assert view.limits.queue_max_depth == max(0, depth), (depth, view.limits.queue_max_depth)
    assert view.segment_by_sentence is segment
    if depth == 0:
        # 显式 0（= 不排队）必须活到视图里，绝不能被改成 DEFAULT_QUEUE_MAX_DEPTH
        assert view.limits.queue_max_depth == 0
        assert view.limits.queue_max_depth != DEFAULT_QUEUE_MAX_DEPTH


# ── V6 补充：`_read` 的调用点必须保留 inf/nan 之外的极端合法值 ──────────────
@FAST
@given(n=st.integers(min_value=0, max_value=10_000))
def test_read_is_identity_on_the_whole_nonnegative_int_domain(n):
    """把 V6 的域扩到"全部非负整数"：`_read` 是**纯取值**，不是"取值 + 兜底"
    ——对任何合法 int 都必须逐值返回，不存在"某个小值被视为未设置"。

    与第一条互补：那条覆盖假值集合，这条覆盖"假值邻域"（1、2、3…），
    防止实现改成"极小值当未设置"的另一类偷懒。
    """
    class _Stub:
        probe = n

    assert _read(_Stub(), "probe", 8) == n


