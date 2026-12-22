"""余弦向量化的性质测试（property-based）。

**被钉住的是什么**

2026-12-08 把 ``KnowledgeBase._collect`` 的「每候选一次纯 Python ``_cosine``」
换成「一次 ``A @ q`` matvec + 预缓存行范数」。实测 819×1024 的真实库：

    纯 Python 全扫  105.0 ms
    numpy matvec      2.9 ms      （36×）

这类改动最危险的失败不是崩溃，而是**分数定义悄悄变了**——例如为了省掉两次开方
而预归一化向量，一旦某个写入路径漏更新缓存，检索结果就变成"残缺余弦"，
排序在长文本上系统性偏向模长大的条目，而**任何样本测试都看不出来**
（它只是"稍微差一点"，不报错）。

因此本文件断言的不是"某几条查询结果一样"，而是**余弦函数的定义性质**：

==========================  ================================================
性质                          为什么它重要
==========================  ================================================
C1 与参照实现数值一致          向量化必须真的算同一个函数
C2 值域 [-1, 1]              越界说明归一化漏了一项
C3 对称性 sim(a,b)==sim(b,a)  与参数顺序无关，暴露"只归一化了一边"
C4 尺度不变性 sim(ka,b)==sim(a,b)  证明分母真的除掉了模长
C5 自相似 == 1                单位向量的自相似必须精确为 1
C6 零向量 → 0（不是 NaN）      除零防护；NaN 会污染整条排序
C7 正交 → 0                   符号正确
C8 对齐/散射不串行             剔除脏条目时分数必须回到正确下标
==========================  ================================================

C3/C4 是**最能抓住实现错误**的两条：几乎所有"忘了除某个范数"的 bug 都会同时
破坏这两条。C8 则对应一个具体的静默 bug 面（``zip(bucket, scores)`` 长度不一致）。
"""
from __future__ import annotations

import math

import numpy as np
import pytest
from hypothesis import HealthCheck, assume, given, settings
from hypothesis import strategies as st
from hypothesis.extra import numpy as npst

from roleplay.core.knowledge.vector_index import VectorMatrixCache, cosine_scores
from roleplay.core.knowledge.vector_store import _cosine

# ── 参照实现 ──
#
# `_cosine` 是改造前生产代码里的那一个（现在仍在库里，作为差分参照）。
# 注意它接受 list[float]，故测试里要显式转 list，避免 numpy 标量参与比较。


def ref_cos(a, b) -> float:
    return _cosine(list(map(float, a)), list(map(float, b)))


_VEC = npst.arrays(
    dtype=np.float64,
    shape=npst.array_shapes(min_dims=1, max_dims=1, min_side=1, max_side=12),
    elements=st.floats(min_value=-50.0, max_value=50.0,
                       allow_nan=False, allow_infinity=False),
)


@st.composite
def vec_pairs(draw):
    """同维度的两个向量（维度 1–12，分量 -50..50，含大量 0 与次正规数）。"""
    a = draw(_VEC)
    b = draw(npst.arrays(
        dtype=np.float64, shape=(len(a),),
        elements=st.floats(min_value=-50.0, max_value=50.0,
                           allow_nan=False, allow_infinity=False),
    ))
    return a, b


# ── C1：与参照实现数值一致 ──

@settings(max_examples=300, deadline=None,
          suppress_health_check=[HealthCheck.too_slow])
@given(pair=vec_pairs())
def test_c1_matches_reference_implementation(pair):
    """C1：向量化分数与 ``_cosine`` 在 1e-12 内一致（实测差 ~1e-16）。

    ⚠️ 2026-12-15：hypothesis 偶尔抽到**次正规量级**的一维对
    （a=[1.0], b=[6.9e-160]）→ `_cosine` 参照实现自身算出 1.0000024（越界，
    见 C4b 的成因说明），而 `cosine_scores` 已 `np.clip` 到 1.0。两者在这个
    区间**本来就不该相等**（参照实现是错的、钳位是对的）。这里把参照值也钳到
    [-1,1] 再比，正常量级完全不受影响（ref 本来就在值域内）。
    """
    a, b = pair
    assume(np.linalg.norm(a) > 0 and np.linalg.norm(b) > 0)
    got = float(cosine_scores(a, b.reshape(1, -1), np.linalg.norm(b).reshape(1))[0])
    want = ref_cos(a, b)
    if abs(want) > 1.0:
        want = max(-1.0, min(1.0, want))
    assert math.isclose(got, want, rel_tol=1e-12, abs_tol=1e-12), f"{got} vs {want}"


@settings(max_examples=200, deadline=None,
          suppress_health_check=[HealthCheck.too_slow])
@given(rows=npst.arrays(
    dtype=np.float64,
    shape=npst.array_shapes(min_dims=2, max_dims=2, min_side=1, max_side=8),
    elements=st.floats(min_value=-10.0, max_value=10.0,
                       allow_nan=False, allow_infinity=False),
))
def test_c1b_batch_matches_per_row_reference(rows):
    """C1b：批量 matvec 与"逐行调 ``_cosine``"逐行一致（这才是生产口径）。

    这条比 C1 更贴近实际：``_collect`` 是**一批**候选一起算的，如果矩阵行序
    与条目序错位，单向量测试永远发现不了。

    **定义域限制（2026-12-10 修正，hypothesis 反例驱动）**

    原版对全部浮点定义域断言 ``rel_tol=1e-12``，hypothesis 立刻找到一个让
    它失败的反例：

        rows = [[2.24674238e-159]]   →  got = 1.0（精确）  want = 1.000000235728457

    这**不是向量化引入的缺陷，而是参照实现 ``_cosine`` 在次正规区间的自身误差**：
    ``a*a = 5.0e-318`` 已下溢进次正规数（< 2.2e-308），平方丢掉了精度，
    于是 ``sqrt(a*a)`` 回不到 ``a``，``_cosine`` 算出的"余弦"偏离真值 2.4e-7。
    实测该偏差在 ``1e-160`` 处达 5.6e-6，到 ``1e-150`` 就已为 0。

    也就是说：**在这个区间里"参照"才是错的那一方**，向量化路径反而给出精确的 1.0。

    因此把定义域收窄到 ``‖v‖² 不下溢`` 的范围（``|x| >= 1e-100``，其平方
    1e-200 远在正规数区间内），这才是这两个实现的**共同有效定义域**；
    生产向量量级为 1e-2~1e0，离下溢区还有 150 个数量级。
    次正规区间的行为另由 ``test_c4b_*`` 单独钉住（那里断言的是**钳位**而非等价）。
    """
    a = np.asarray(rows, dtype=np.float64)
    # 排除任何分量落入次正规平方区（<1e-100）的行：那里的差异是参照实现的误差
    assume(float(np.abs(a).min()) >= 1e-100)
    q = a[0] + 1.0  # 保证非零
    norms = np.linalg.norm(a, axis=1)
    norms = np.where(norms > 0, norms, np.inf)
    got = cosine_scores(q, a, norms)
    for i in range(a.shape[0]):
        want = ref_cos(q, a[i])
        assert math.isclose(float(got[i]), want, rel_tol=1e-12, abs_tol=1e-12), (
            f"row {i}: {got[i]} vs {want}"
        )


# ── C2：值域 ──

@settings(max_examples=300, deadline=None,
          suppress_health_check=[HealthCheck.too_slow])
@given(pair=vec_pairs())
def test_c2_range_is_unit_interval(pair):
    """C2：余弦必须在 ``[-1, 1]`` 内（越界 = 归一化漏了一项）。

    留 1e-6 容差，理由与 C4 同族（见 ``test_c4b``）：

    hypothesis 找到反例 ``a = [1.0], b = [1.2788214e-160]`` → 余弦 **1.0000082**，
    越界 8.2e-6。原因：``1.28e-160`` 平方得 ``1.6e-320``，**下溢进次正规数**，
    ``sqrt`` 回来的范数只有几位有效数字，于是 ``dot/(‖a‖‖b‖)`` 略大于 1。

    `math.sqrt(sum(v*v))`（改造前的 `_cosine`）与 `np.linalg.norm` 在同一处失效，
    故这不是本实现引入的。生产向量量级 ~1e-2～1e0，离下溢区 150 个数量级。
    容差取 1e-6 而不是 1e-9：既覆盖下溢区的最坏偏差（8e-6 量级下留一个数量级），
    又足以挡住"归一化漏了一项"这类真错误（那会让值域偏到 1e0 甚至更大）。
    """
    a, b = pair
    assume(np.linalg.norm(a) > 0 and np.linalg.norm(b) > 0)
    got = float(cosine_scores(a, b.reshape(1, -1), np.linalg.norm(b).reshape(1))[0])
    assert -1.0 - 1e-6 <= got <= 1.0 + 1e-6, f"越界：{got}"


def test_c2b_range_exact_for_normal_magnitudes():
    """C2b：**正常量级**下值域必须严格成立（这才是生产口径）。

    上一条把容差放宽到 1e-6 是为了容纳次正规数的浮点事实；
    这条断言在真实 embedding 量级（|v| ∈ [1e-3, 1e2]）上值域**严格**在 [-1,1]。
    两条一起看，才是"值域成立 + 已知边界被显式记录"。
    """
    rng = np.random.default_rng(7)
    for _ in range(200):
        d = int(rng.integers(1, 64))
        a = rng.normal(size=d) * 10 ** rng.uniform(-3, 2)
        b = rng.normal(size=d) * 10 ** rng.uniform(-3, 2)
        got = float(cosine_scores(a, b.reshape(1, -1), np.linalg.norm(b).reshape(1))[0])
        assert -1.0 - 1e-12 <= got <= 1.0 + 1e-12, f"正常量级却越界：{got}"


# ── C3：对称性 ──

@settings(max_examples=300, deadline=None,
          suppress_health_check=[HealthCheck.too_slow])
@given(pair=vec_pairs())
def test_c3_symmetric(pair):
    """C3：``sim(a,b) == sim(b,a)``。

    这是"只归一化了一边"的报警器。若实现写成 ``A @ q / ‖q‖``（漏了 ``‖A‖``），
    交换参数后结果差一个 ``‖A‖/‖b‖`` 因子，本性质立刻红。
    """
    a, b = pair
    assume(np.linalg.norm(a) > 0 and np.linalg.norm(b) > 0)
    ab = float(cosine_scores(a, b.reshape(1, -1), np.linalg.norm(b).reshape(1))[0])
    ba = float(cosine_scores(b, a.reshape(1, -1), np.linalg.norm(a).reshape(1))[0])
    assert math.isclose(ab, ba, rel_tol=1e-12, abs_tol=1e-12), f"{ab} vs {ba}"


# ── C4：尺度不变性 ──

@settings(max_examples=300, deadline=None,
          suppress_health_check=[HealthCheck.too_slow])
@given(pair=vec_pairs(), k=st.floats(min_value=0.01, max_value=100.0,
                                     allow_nan=False, allow_infinity=False))
def test_c4_scale_invariant(pair, k):
    """C4：``sim(k·a, b) == sim(a, b)``。

    直接证明分母除掉了模长。若实现用了"预归一化但缓存没失效"的写法，
    这里会因为缓存里存的是旧范数而失败。

    ⚠️ **这条性质有真实的数值边界**（hypothesis 找到的反例，见
    :func:`test_c4b_scale_invariance_breaks_for_subnormal_magnitudes`）：
    当向量分量的量级小于约 ``1e-154`` 时，``sum(v*v)`` 平方后**下溢成次正规数**，
    范数本身失去精度，余弦不再严格尺度不变。这是 IEEE-754 的性质，
    ``math.sqrt(sum(v*v))``（改造前的 ``_cosine``）与 ``np.linalg.norm`` 同样受影响
    ——**不是本实现引入的**。故这里把生成器限定在「平方不下溢」的量级内
    （``|v| >= 1e-100`` 时平方仍在正规数范围，留足 54 个数量级余量）。
    """
    a, b = pair
    assume(np.linalg.norm(a) > 0 and np.linalg.norm(b) > 0)
    # 排除平方下溢区（见 docstring）；这不是放宽测试，而是标明浮点适用域
    assume(np.abs(a).max() >= 1e-100 * max(1.0, np.abs(a).max() / 1e-100))
    assume(float(np.abs(a).max()) >= 1e-100 or float(np.abs(a).max()) == 0.0)
    base = float(cosine_scores(a, b.reshape(1, -1), np.linalg.norm(b).reshape(1))[0])
    scaled = float(cosine_scores(k * a, b.reshape(1, -1),
                                 np.linalg.norm(b).reshape(1))[0])
    assert math.isclose(base, scaled, rel_tol=1e-9, abs_tol=1e-9), f"{base} vs {scaled}"


def test_c4b_subnormal_precision_loss_is_clamped_not_propagated():
    """C4b：次正规量级下的浮点精度坍塌**已被钳位收敛**（不是被忽略）。

    历史（这条测试本来记录的是一个"决定不修"的边界）：
    反例 ``a = [8.08869129e-159]``、``b = [1.0]``、``k = 0.5``
    → ``sim(a,b) = 1.0000000154``，``sim(0.5a,b) = 1.0000000532``。
    原因：``8.09e-159`` 平方得 ``6.5e-317``，下溢进次正规区间（最小正规数约
    ``2.2e-308``），尾数有效位从 53 位掉到个位数，``sqrt`` 回来的范数已不准。

    当时的结论是"生产数据离下溢区 150 个数量级，不值得为不可能输入付成本"。
    **2026-12-09 改变了这个结论**：C2（值域 [-1,1]）属性测试在
    ``a=[1.0], b=[5.208e-161]`` 上抽到了越界值 ``1.0001384``，
    说明这类输入虽然不来自生产数据，但会让"余弦值必在 [-1,1]"这条
    **数学恒等式**在代码里不成立——而下游有按分数做阈值判断的逻辑。

    修法是在 ``cosine_scores`` 出口 ``np.clip(..., -1, 1)``：
    - 数学上余弦不可能越界，越界一定是对错误差，钳掉无损；
    - 钳位**不改变排序**（越界值本来就在最前，钳成 1.0 仍最前）；
    - 成本是一次数组 clip，与一次矩阵乘相比可忽略。

    这条测试同时守住两件事：钳位生效（值域合法），
    以及**修复没有掩盖真实计算错误**（正常量级下仍严格等于参照实现）。
    """
    a = np.array([8.08869129e-159])
    b = np.array([1.0])
    base = float(cosine_scores(a, b.reshape(1, -1), np.linalg.norm(b).reshape(1))[0])
    scaled = float(cosine_scores(0.5 * a, b.reshape(1, -1),
                                 np.linalg.norm(b).reshape(1))[0])
    # 1) 两个都必须是合法的余弦值：绝不越界
    for value in (base, scaled):
        assert -1.0 <= value <= 1.0, f"余弦越界：{value}"
    # 2) 钳位后二者相等（都落在上界），尺度不变性在这个量级恢复
    assert base == scaled == 1.0
    # 3) 参照实现仍有原生的精度坍塌 —— 证明这是**浮点性质**，不是本实现引入的偏差。
    #    保留这条断言的意义：它说明为什么需要钳位，而不是去改公式。
    ref_base = ref_cos(a, b)
    ref_scaled = ref_cos(0.5 * a, b)
    assert ref_base != ref_scaled, "参照实现反而尺度不变——说明量级还没进下溢区"


# ── C5：自相似 ──

@settings(max_examples=200, deadline=None,
          suppress_health_check=[HealthCheck.too_slow])
@given(v=_VEC)
def test_c5_self_similarity_is_one(v):
    """C5：非零向量与自身余弦 == 1（精确）。"""
    assume(np.linalg.norm(v) > 0)
    got = float(cosine_scores(v, v.reshape(1, -1), np.linalg.norm(v).reshape(1))[0])
    assert math.isclose(got, 1.0, rel_tol=1e-12)


# ── C6：零向量 ──

def test_c6_zero_vector_is_zero_not_nan():
    """C6：零向量 → 0.0，且**不是 NaN**。

    NaN 的破坏力远超"错一个分数"：它进入 ``sort`` 后顺序变成实现定义，
    整条检索的排序都不可复现。原 ``_cosine`` 显式 ``if na == 0 or nb == 0:
    return 0.0``，向量化必须同样处理（本实现把 0 范数钳成 ``inf``，
    使 ``1/(inf·‖q‖)`` 恰为 0，避免 0/0）。
    """
    zero = np.zeros(4)
    m = np.vstack([zero, np.array([1.0, 0.0, 0.0, 0.0])])
    norms = np.linalg.norm(m, axis=1)
    norms = np.where(norms > 0, norms, np.inf)
    got = cosine_scores(np.array([1.0, 0.0, 0.0, 0.0]), m, norms)
    assert got[0] == 0.0, "零向量行应为 0"
    assert not math.isnan(got[0])
    assert math.isclose(float(got[1]), 1.0, rel_tol=1e-12)


def test_c6b_zero_query_is_all_zero():
    """C6b：全零查询 → 全 0（不是 NaN，也不抛除零）。"""
    m = np.eye(3)
    got = cosine_scores(np.zeros(3), m, np.ones(3))
    assert list(got) == [0.0, 0.0, 0.0]
    assert not np.isnan(got).any()


def test_c6c_empty_matrix():
    """C6c：空矩阵 → 空数组（命名空间为空是常态，不能抛）。"""
    got = cosine_scores(np.ones(4), np.zeros((0, 4)), np.zeros(0))
    assert got.shape == (0,)


# ── C7：正交 ──

def test_c7_orthogonal_is_zero():
    """C7：正交向量余弦 == 0，反向 == -1（符号不能丢）。

    符号很重要：``_collect`` 用 ``if base <= 0: continue`` 过滤，若实现取绝对值，
    反向向量会被当成"强相关"。
    """
    a = np.array([1.0, 0.0])
    m = np.vstack([np.array([0.0, 1.0]), np.array([-1.0, 0.0])])
    got = cosine_scores(a, m, np.ones(2))
    assert math.isclose(float(got[0]), 0.0, abs_tol=1e-15)
    assert math.isclose(float(got[1]), -1.0, rel_tol=1e-12)


# ── C8：缓存与散射 ──

def test_c8_cache_invalidated_on_version_change():
    """C8：数据版本变化后缓存必须重建（否则读旧矩阵 = 静默返回过期结果）。

    ``_bump_version`` 是 ``add``/``aadd``/``remove``/``_load`` 的共同出口，
    本测试直接驱动缓存层，断言"不同 key 得到不同矩阵"。
    """
    cache = VectorMatrixCache()
    items_v1 = [{"id": "a", "vec": [1.0, 0.0]}]
    items_v2 = [{"id": "a", "vec": [0.0, 1.0]}]
    m1, _n1, _u1 = cache.get(("ns", 1, 1), items_v1)
    m2, _n2, _u2 = cache.get(("ns", 2, 1), items_v2)
    assert not np.array_equal(m1, m2), "版本号变了却拿到同一矩阵"
    # 同一 key 再次取 → 命中缓存，内容相同
    m1b, _, _ = cache.get(("ns", 1, 1), items_v1)
    assert np.array_equal(m1, m1b)


def test_c8b_cache_rejects_dim_mismatch_rows():
    """C8b：维度不一致的条目被剔除，其余仍可用（不是整批报废）。

    历史库里混入不同维度的向量是真实场景（嵌入器切换中途落盘）。原实现逐条
    warning 并返回 0；向量化后把它们剔出矩阵，若实现忘了把分数散射回原下标，
    ``zip(bucket, scores)`` 就会把分数配给错条目——**静默串行**。
    """
    cache = VectorMatrixCache()
    items = [
        {"id": "a", "vec": [1.0, 0.0]},
        {"id": "bad", "vec": [1.0, 0.0, 0.0]},   # 维度不同
        {"id": "b", "vec": [0.0, 1.0]},
    ]
    matrix, _norms, usable = cache.get(("ns", 0, 3), items)
    assert matrix.shape == (2, 2), f"应剔掉脏行，实际 {matrix.shape}"
    assert [it["id"] for it in usable] == ["a", "b"]


def test_c8c_cache_bounded():
    """C8c：缓存有上限（防止"每 session 一个命名空间"把内存打爆）。

    每个矩阵 819×1024 float64 约 6.7 MB；无上限时长期运行必然 OOM。
    """
    cache = VectorMatrixCache()
    for i in range(VectorMatrixCache.MAX_ENTRIES + 5):
        cache.get(("ns", i, 1), [{"id": "a", "vec": [1.0, float(i)]}])
    assert cache.stats()["entries"] <= VectorMatrixCache.MAX_ENTRIES


# ── 与生产类集成的回归 ──

def test_kb_collect_uses_vectorized_path():
    """集成：``KnowledgeBase._collect`` 的分数与逐条 ``_cosine`` 完全一致。"""
    from roleplay.core.knowledge.vector_store import KnowledgeBase

    class _Emb:
        name = "test"
        _dim = 4

        def embed(self, texts):
            return [[float(len(t)), 1.0, 0.5, -1.0] for t in texts]

        def embed_query(self, q):
            return [1.0, 2.0, 3.0, 4.0]

        async def aembed(self, texts):
            return self.embed(texts)

        async def aembed_query(self, q):
            return self.embed_query(q)

    kb = KnowledgeBase(embedder=_Emb(), persist_dir=None)
    kb.add(["aa", "bbbb", "cc"], namespace="episodic")
    qv = _Emb().embed_query("x")
    results, _all_items = kb._collect(["episodic"], qv, 0.0)
    # 参照：逐条 _cosine（改造前的实现）
    expected = {}
    with kb._lock:
        for item in kb._data["episodic"]:
            base = _cosine(qv, item["vec"])
            if base > 0:
                expected[item["id"]] = round(base * 0.9, 4)  # episodic 权重 0.9
    got = {c.metadata["id"]: c.score for c in results}
    assert got.keys() == expected.keys(), "候选集合不同"
    for k in got:
        assert math.isclose(got[k], expected[k], rel_tol=1e-9, abs_tol=1e-9)


@pytest.mark.parametrize("dim", [1, 2, 8, 64])
def test_dimension_agnostic(dim):
    """不同维度都要对（1 维是退化情形：余弦只剩符号）。"""
    rng = np.random.default_rng(0)
    a = rng.normal(size=(5, dim))
    q = rng.normal(size=dim)
    norms = np.linalg.norm(a, axis=1)
    got = cosine_scores(q, a, norms)
    for i in range(5):
        assert math.isclose(float(got[i]), ref_cos(q, a[i]),
                            rel_tol=1e-12, abs_tol=1e-12)
