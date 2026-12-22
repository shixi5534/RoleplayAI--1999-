"""compendium_rag 检索内核（实体链接 / CSR-PPR / 边打分向量化）的性质测试。

本文件把 `src/compendium_rag/retriever.py` 2026-12-10 那轮**性能改写**所
依赖的等价性论证，逐条钉成**可执行的**性质。改写的共同形态是
「把每次查询都重算的东西挪到构造期一次编译」，而每一次「提前算好」
都引入一个隐含前提——前提掉了，结果会**静默地**变（不报错、不抛异常，
只是检索到的东西不一样了）。这是本项目最贵的一类缺陷。

覆盖的不变量与对应的历史事故：

**I1　`_link_candidates` ≡ 参考子串扫描**
　`link()` 的候选名字表由「每次查询对全部 7945 个名字排序」改成「构造期按
　三类预编译 + 查询期枚举 ql 窗口」。钉的是：新实现与参考实现
　``[n for n in sorted(alias_index, key=lambda k:(-len(k),k)) if _name_matches(n, ql)]``
　**逐项相同、顺序也相同**。顺序重要，因为 `link()` 依赖「长名先入种子集」
　（否则「伊索」会抢「伊索尔德」）。

**I2　窗口枚举 ≡ 子串语义（数学核心）**
　多字非 ASCII 名的判定被替换成「枚举 ql 的所有等长窗口查哈希表」。
　其合法性是一条恒等式：``name in ql`` ⟺ name 等于 ql 的某个 ``len(name)``
　长度窗口。这里把这条恒等式与被替换后的实现**一起**断言。
　同时钉住反向约束：**单字非 ASCII 名绝不由窗口逻辑命中**——它需要
　汉字边界正则（否则「火」会命中「火焰」）。

**I3　`link()` 与 `alias_index` 插入序无关（H01 / #39）**
　历史事故：暖进程（Applier 落盘后的内存态）与冷启动（自 graph.json 重建）
　的 `alias_index` 插入序不同，而「只按长度降序」的排序在**同长键**上完全由
　插入序决定 ⇒ 实测 300 题里 **37 题的 seeds 因此改变**。
　修法是补显式次级键（键本身，字典序）。这里把插入序当作自由变量。

**I4　`_ppr_on_csr_array` 逐位等价于 `_ppr_on_csr`**
　数组版存在的唯一理由是省掉「5900+ 键 dict 构造 + 立刻散射回数组」。
　数值契约必须完全一致（同一迭代核、同一归一化、同一节点序），
　否则下游 ``a[edge_src]`` 的整数寻址会拿错数。
　并钉住 **G17**：CSR 必须存**已归一化权重** ``w/wsum`` 而不是 ``1/wsum``——
　旧版本在 ``w`` 是次正规数（实测 hypothesis 生成出 ``2.2e-311``）时
　``1/w`` 溢出成 ``inf``，``inf * 0`` → ``nan``，整条查询的分数全变 NaN。

**I5　`_graph_scores_vectorized` ≡ 旧逐边循环（含平局）**
　历史事故：本项目已经证明 ``np.argpartition`` 取 top-k 在平局下
　**改变输出**（``docs/refactor-2026/数学优化空间推导_2026-12-05.md`` §7.1，
　实测失效率 **44%**），故**不可用**。这里用 ``np.lexsort((idx, -score))``
　复现「稳定排序 + 原下标作次级键」，并用**刻意制造大量平局**的图去验。
　平局是常态而非例外：边的置信度只取少数几档，PPR 分数在归一化后大量重合。

**I6　`FallbackWebSearch` 按**偏好顺序**而非完成顺序取结果**
　历史事故：DDG 在大陆网络不可达、客户端超时 3.0 s，严格串行的
　``for adapter: await`` 让每次联网 p50 **3.6 s**，其中 **93% 花在被跳过的那一条上**。
　改成并发后唯一需要论证的是「输出不变」：必须等全部返回再按**原下标升序**
　取第一个非空结果。另钉住失败冷却（电路熔断）**不改变返回值**——
　它只省掉「等一个注定失败的实现」的墙钟时间。

**I7　（已存在于 `tests/property/test_prop_retrieval.py`）**
　「单通道失败不连坐其他通道」已由
　`test_channel_failure_never_escapes_and_never_kills_others` 覆盖，
　本文件不重复（见交付说明）。

写作纪律：全部用 `hypothesis` 真实生成器，不写死用例；不加载真实语料/图谱
（那要 ~4 s 与 1.4 GB），一律用合成 stub + 真实类上的未绑定方法。
"""
from __future__ import annotations

import asyncio
import random
import time
import types

import numpy as np
import pytest
from hypothesis import HealthCheck, given
from hypothesis import settings as hyp_settings
from hypothesis import strategies as st

from compendium_rag.graph_store import Edge, GraphStore
from compendium_rag.retriever import (
    GraphRetriever,
    _name_matches,
    _ppr_on_csr,
    _ppr_on_csr_array,
    _PPRAdjacencyCSR,
    build_adjacency,
)
from roleplay.core.knowledge.web_search import (
    FallbackWebSearch,
    WebResult,
    WebSearchPort,
)

FAST = hyp_settings(
    max_examples=120, deadline=None, suppress_health_check=[HealthCheck.too_slow]
)
SMALL = hyp_settings(
    max_examples=60, deadline=None, suppress_health_check=[HealthCheck.too_slow]
)

# ── 名字/查询用的字符池（都是本库真实出现过的形态）──────────────────────────
CJK_CHARS = list("中文暴雨露西重塑之手信徒门徒火风雷电伊索尔德森")
ASCII_CHARS = list("abcXYZ019_-.")
PUNCT_CHARS = list("·・，,。.！!？?「」()[]\"'")
SPACE_LIKE = [" ", "\u3000", "\t", ""]
# 汉字边界字符池（hypothesis 的 alphabet 只接受**单字符**元素，故不含 ""）
BOUNDARY_CHARS = ASCII_CHARS + PUNCT_CHARS + [" ", "\u3000", "\t"]
# 本库真实存在的短名/单字母角色（`_name_matches` docstring 点名的那些）
REAL_NAMES = ["暴雨", "露西", "重塑之手", "伊索尔德", "X", "J", "Z", "37", "APPLe"]

NAME_ST = st.one_of(
    st.sampled_from(REAL_NAMES),
    st.text(alphabet=st.sampled_from(CJK_CHARS), min_size=1, max_size=4),
    st.text(alphabet=st.sampled_from(ASCII_CHARS), min_size=1, max_size=4),
    st.text(alphabet=st.sampled_from(PUNCT_CHARS), min_size=1, max_size=2),
    st.just(""),
    st.sampled_from(SPACE_LIKE),
)

# 查询串：真实别名拼接 + 随机 CJK + 随机 ASCII + 标点 + 空白/空
QL_PART = st.one_of(
    st.sampled_from(REAL_NAMES),
    st.text(alphabet=st.sampled_from(CJK_CHARS), min_size=1, max_size=3),
    st.text(alphabet=st.sampled_from(ASCII_CHARS), min_size=1, max_size=3),
    st.text(alphabet=st.sampled_from(PUNCT_CHARS), min_size=0, max_size=2),
    st.sampled_from(SPACE_LIKE),
    st.just("\n"),
)
QL_ST = st.builds(lambda parts: "".join(parts),
                  parts=st.lists(QL_PART, min_size=0, max_size=6))


@st.composite
def _queries_embedding(draw, names):
    """从**同一份名字池**里拼查询串。

    ⚠ 非空洞性（实测踩到过）：若查询串完全独立于名字池生成，两个集合几乎
    不相交，于是 `_link_candidates` 恒返回 `[]`、参考实现也恒返回 `[]`——
    测试**空转通过**。首版就是如此（300 例里窗口命中 **0** 次）。

    故这里做两件事：
      · 随机片段里有机会直接嵌入某个名字；
      · **列表第一个元素恒为某个非空名字本身**（若有非空名字）——
        这是一条**结构性**保证，使"空转通过"不可能发生
        （不需要靠 `assert 至少命中一次` 这种脆弱的全局断言）。

    全部查询串都做 ``.lower()``：`link()` 里正是 ``ql = q.lower()``
    （`GraphRetriever.link` 第 1004 行），故小写才是真实输入口径。
    小写也让「ASCII 名自查询必须命中自己」成立（正则按小写匹配）。
    """
    nonempty = [n for n in names if n]
    checks = [draw(st.sampled_from(nonempty)).lower() if nonempty else ""]
    for _ in range(draw(st.integers(min_value=0, max_value=3))):
        parts = []
        for _ in range(draw(st.integers(min_value=1, max_value=5))):
            pick = draw(st.integers(min_value=0, max_value=3))
            if pick == 0 and names:
                parts.append(draw(st.sampled_from(names)))
            elif pick == 1:
                parts.append(draw(st.text(alphabet=st.sampled_from(CJK_CHARS),
                                          min_size=1, max_size=3)))
            elif pick == 2:
                parts.append(draw(st.text(alphabet=st.sampled_from(BOUNDARY_CHARS),
                                          min_size=1, max_size=3)))
            else:
                parts.append(draw(st.sampled_from(SPACE_LIKE)))
        checks.append("".join(parts))
    return [c.lower() for c in checks]


@st.composite
def _alias_case(draw):
    """名字池 + 查询串，**结构性保证存在同长平局**（I1/I3 共用）。

    ⚠ 为什么必须强制平局（实测踩到过）：候选名的序是 ``(-len(name), name)``，
    而「次级键真的生效」这件**唯一值得测的事**只在**同长名字同时命中**时
    才被比较。首版生成器全是不同长度的名字，200 例里只有 **8** 次平局
    （566 次查询），把次级键删掉后 I1 **照样通过**（mutation probe 实测）。
    故这里固定生成一组**等长**名字，并让第一个查询必然由其中 ≥2 个拼接而成。
    """
    tied_len = draw(st.integers(min_value=2, max_value=4))
    tied = draw(st.lists(
        st.text(alphabet=st.sampled_from(CJK_CHARS), min_size=tied_len, max_size=tied_len),
        min_size=2,
        max_size=4,
        unique=True,
    ))
    noise = draw(st.lists(NAME_ST, min_size=0, max_size=5))
    # 去重且保序：alias_index 是**映射**，重名会改变键集、让"同一映射"的断言失真
    names: list[str] = []
    for name in tied + noise:
        if name not in names:
            names.append(name)

    # 第一个查询恒含 ≥2 个**同长**名字 ⇒ 必然产生 (-len, name) 平局
    head = draw(st.lists(st.sampled_from(tied), min_size=2, max_size=len(tied),
                         unique=True))
    queries = ["".join(head).lower()]
    queries.extend(draw(_queries_embedding(names)))
    return names, queries


def _link_stub(alias_index: dict[str, str]) -> types.SimpleNamespace:
    """只带 `graph.alias_index` 的 stub + 真实的未绑定方法。

    `_build_link_name_index` 只读 ``self.graph.alias_index``，
    `_link_candidates` 只读它编译出的四个字段——已按源码核对。
    """
    stub = types.SimpleNamespace(graph=types.SimpleNamespace(alias_index=dict(alias_index)))
    GraphRetriever._build_link_name_index(stub)
    return stub


def _candidates(stub, ql: str) -> list[str]:
    """以**未绑定方法**调用真实实现（stub 只提供 `graph.alias_index`）。"""
    return GraphRetriever._link_candidates(stub, ql)


def _reference_link_candidates(alias_index: dict[str, str], ql: str) -> list[str]:
    """被固定下来的参考实现（旧代码的逐字形态）。"""
    return [n for n in sorted(alias_index, key=lambda k: (-len(k), k))
            if _name_matches(n, ql)]


# ── I1: _link_candidates == 参考子串扫描，顺序也相同 ───────────────────────
@FAST
@given(case=_alias_case())
def test_link_candidates_equals_reference_substring_scan(case):
    """它防的是什么：**候选名表被"优化"成近似** ⇒ 某些实体再也链接不上
    （或突然开始链接），而检索层不报错 ⇒ 「我明明问的是她，怎么说不知道」。

    历史事故：`_build_link_name_index` docstring 与 commit「实体链接候选表
    构造期编译」——把「每次查询对全部 7945 个名字排序 + 逐名跑三个分支的
    判定」改成「构造期预编译 + 查询期枚举窗口」。docstring 原文：
    「与旧实现 ``[n for n in sorted(alias_index, key=lambda k:(-len(k),k))
    if _name_matches(n, ql)]`` **逐项相同**（顺序也相同）」。

    形式化：对**任意** alias_index 与**任意** 查询串，
      ``_link_candidates(ql) == [n for n in sorted(alias_index, key=(-len,k))
                                 if _name_matches(n, ql)]``
    ——包括**顺序**。顺序不是装饰：`link()` 依赖「长名先入种子集」
    （`test_link_longest_name_wins`：否则「伊索」会抢「伊索尔德」）。

    非空洞性锚点：查询串是**从同一份名字池里拼出来的**（见 `_queries_embedding`），
    并且额外断言「每个非空名字作为查询时必须能链接到它自己」——
    否则两边都恒返回 `[]`，测试就空转了（首版实测 300 例里窗口命中 0 次）。

    为什么是性质而不是样本：三条分支（ascii 词边界 / 单字 CJK 边界 /
    多字子串）各自都能单独写错，而"漏掉某一类"只在对应的名字形态出现时
    显形。固定用例通常只写中文长名，永远绿。
    """
    names, queries = case
    alias_index = {name: f"eid{i}" for i, name in enumerate(names)}
    stub = _link_stub(alias_index)

    # 非空洞性锚点：自查询必须命中自己。`link()` 传入的 ql 恒为小写
    # （`ql = q.lower()`），故这里同样用小写；任何非空名字都满足
    # `_name_matches(n, n.lower())`（ascii 走词边界、CJK 走子串/汉字边界）。
    for name in names:
        if name:
            self_ql = name.lower()
            assert _name_matches(name, self_ql), name
            assert name in _candidates(stub, self_ql), (name, _candidates(stub, self_ql))

    for ql in queries:
        assert _candidates(stub, ql) == _reference_link_candidates(alias_index, ql), ql


# ── I2: 窗口枚举 ≡ 子串语义；单字 CJK 绝不由窗口命中 ───────────────────────
@SMALL
@given(data=st.data())
def test_window_enumeration_is_exact_substring_semantics_for_multichar_names(data):
    """它防的是什么：**窗口枚举漏掉某个长度档位**（例如 ``range(2, n)`` 少算一位、
    或 ``min(n, top)`` 的边界写错）⇒ 长度恰好等于边界的名字**永远链接不上**。
    这类缺陷不会报错、不会变慢，只是某些实体从检索里消失。

    历史事故：`_build_link_name_index` docstring 的那段等价性论证
    「对第三类，**「``name`` 是 ``ql`` 的子串」等价于「``name`` 等于 ``ql`` 的
    某个长度为 ``len(name)`` 的窗口」**——于是可以反过来枚举 ``ql`` 的窗口查
    哈希表……**这不是近似：窗口集合与子串集合恒等**」，
    以及「分桶同时给出一个精确的行长上界：候选名字一定是 query 的子串，
    故 ``len(name) <= len(ql)`` 恒成立 —— 长度更大的桶**整桶可跳过**。
    这条剪枝是**严格无损**的（不是启发式）」。

    形式化（三部分）：
      ① 数学恒等式：对每个 L≥2 的名字，``name in ql`` ⟺ name 等于某个
         ``ql[i:i+L]``（直接对 Python 切片断言，不经过任何实现）；
      ② 实现等价：``set(_link_candidates(ql)) ∩ 多字非 ascii 名`` ``==``
         ``{n for n in 多字非 ascii 名 if n in ql}``；
      ③ **非空洞性**：名字必须真的出现在 ql 里（否则两边都是空集，
         ①② 都空转通过）——故查询串从名字池里拼出来，并额外要求
         「至少有一次查询真的含某个名字」。

    为什么是性质而不是样本：只有当 ``len(name)`` 恰好落在 ``len(ql)`` 的
    边界上（相等、差一、远小于）时才扫到剪枝与窗口区间的所有分支。
    """
    names = data.draw(st.lists(
        st.text(alphabet=st.sampled_from(CJK_CHARS), min_size=2, max_size=4),
        min_size=1,
        max_size=6,
        unique=True,
    ))
    queries = data.draw(_queries_embedding(names))

    alias_index = {name: f"eid{i}" for i, name in enumerate(names)}
    stub = _link_stub(alias_index)
    window_names = set(stub._link_windows)
    # 所有名字都必须是"多字非 ascii"⇒ 全部进窗口表
    assert window_names == set(names)

    hit_something = False
    for ql in queries:
        # ① 数学恒等式（独立于实现）
        for name in names:
            length = len(name)
            windows = ({ql[i:i + length] for i in range(len(ql) - length + 1)}
                       if len(ql) >= length else set())
            assert (name in ql) == (name in windows), (name, ql)

        # ② 实现等价（限定在窗口类名字上）
        got = set(_candidates(stub, ql)) & window_names
        want = {n for n in window_names if n in ql}
        assert got == want, (ql, got, want)
        hit_something = hit_something or bool(want)

    # ③ 非空洞性：至少一次查询真的命中了某个名字
    assert hit_something, (names, queries)


@SMALL
@given(
    center=st.sampled_from(CJK_CHARS),
    cjk_left=st.text(alphabet=st.sampled_from(CJK_CHARS), min_size=1, max_size=3),
    cjk_right=st.text(alphabet=st.sampled_from(CJK_CHARS), min_size=1, max_size=3),
    other_left=st.text(alphabet=st.sampled_from(BOUNDARY_CHARS),
                       min_size=0, max_size=3),
    other_right=st.text(alphabet=st.sampled_from(BOUNDARY_CHARS),
                        min_size=0, max_size=3),
)
def test_single_cjk_name_needs_character_boundary_not_window(
    center, cjk_left, cjk_right, other_left, other_right
):
    """它防的是什么：**「火」命中「火焰」**——单字中文名若走子串判定，
    任何含该字的查询都会把它当成种子，图通道随即注入一堆无关剧情。
    `_name_matches` docstring 原文：「中日韩名长度 ≥ 2 做子串匹配，
    单字同样要求边界（避免「火」命中「火焰」）」。

    历史事故：同上那轮改写的第三条分支划分。单字 CJK 名在**全库有 31 个**
    （`_build_link_name_index` 的表格），它们被单独保留为汉字边界正则，
    **不进窗口表**——这里把这条「不进」钉住。

    形式化：
      ① 名字两侧都是汉字 ⇒ **不链接**（必须有边界）；
      ② 名字至少一侧是非汉字（引号/空格/ASCII/串首串尾）⇒ **链接**；
      ③ 该名字从不进入窗口表（``_link_windows`` 里没有长度 1 的键）。

    为什么是性质而不是样本：①②是一对反向约束，只测一边就会把
    "全拦"或"全放"的实现放过；而边界只在与汉字相邻时才显形。
    """
    alias_index = {center: "eid"}
    stub = _link_stub(alias_index)

    # ③ 单字名不进窗口表（窗口枚举从长度 2 起）
    assert center not in stub._link_windows
    assert all(len(k) >= 2 for k in stub._link_windows)

    # ① 两侧皆汉字 → 边界不成立 → 不链接
    buried = cjk_left + center + cjk_right
    assert center not in _candidates(stub, buried), buried
    assert _name_matches(center, buried) is False

    # ② 至少一侧非汉字 → 链接
    exposed = other_left + center + other_right
    assert _candidates(stub, exposed) == [center], exposed
    assert _name_matches(center, exposed) is True


# ── I3: link() 与 alias_index 插入序无关（H01 / #39）──────────────────────
@FAST
@given(case=_alias_case(), shuffle_seed=st.integers(min_value=0, max_value=2**31 - 1))
def test_link_candidates_are_invariant_to_alias_index_insertion_order(case, shuffle_seed):
    """它防的是什么：**同一份图、同一个问题，两次运行给出不同的种子**——
    用户可见后果：同一句话问两次，角色引用了不同剧情（回复漂移），
    且"为什么这条进来了"无法复现、无法归因。

    历史事故：H01 / #39（2026-09-27 核验）。`link()` 里的长注释原文：
    「⚠ 必须带**显式次级键**：Python 的 sorted 是稳定排序，只按 len 排时，
    同长键的先后完全由 dict 插入序决定 —— 而 alias_index 的插入序在
    **暖进程（Applier 落盘后内存态）与冷启动（自 graph.json 重建）之间不同**，
    实测 300 题里有 **37 题的 seeds 会因此改变**（#39 核验，2026-09-27）」。

    形式化：候选名表仅是 ``alias_index`` 这个**映射**的函数，
    与它的**插入序**无关：三种插入序（原序 / 反转 / 随机置换）
    必须给出**逐项相同**的列表。

    本仓库仍保留的「同长平局」风险面：Python 的 ``sorted`` 是稳定排序，
    若只按 ``-len`` 排，同长键的先后就完全由插入序决定（#39）。

    非空洞性锚点：查询串从名字池里拼出，且要求至少一次查询真的命中——
    否则三种插入序都返回 ``[]``，"插入序无关"会被平凡满足。

    为什么是性质而不是样本：`alias_index` 有 7945 个键，同长键非常多
    （中文双字名成百上千），"恰好没撞上同长"的固定用例完全掩盖这个缺陷。
    只有随机生成名字集 + 随机置换插入序才能稳定压到同长平局。
    """
    names, queries = case
    pairs = [(name, f"eid{i}") for i, name in enumerate(names)]

    shuffled = list(pairs)
    random.Random(shuffle_seed).shuffle(shuffled)
    variants = [dict(pairs), dict(reversed(pairs)), dict(shuffled)]
    # 三种插入序必须真的是同一个**映射**（否则比较无意义）
    assert all(v == variants[0] for v in variants)

    stubs = [_link_stub(v) for v in variants]

    # 非空洞性锚点 ①：自查询（小写）必须命中自己，且在三种插入序下一致
    for name in names:
        if name:
            self_ql = name.lower()
            lists = [_candidates(s, self_ql) for s in stubs]
            assert name in lists[0], (name, lists[0])
            assert all(lst == lists[0] for lst in lists), (name, lists)

    hit_something = False
    for ql in queries:
        first = _candidates(stubs[0], ql)
        for stub in stubs[1:]:
            assert _candidates(stub, ql) == first, (ql, first, _candidates(stub, ql))
        # 顺带确认：候选名表本身就是参考实现（与 I1 互锁）
        assert first == _reference_link_candidates(dict(pairs), ql)
        hit_something = hit_something or bool(first)

    # 非空洞性锚点 ②：名字池非空 ⇒ 第一次查询是某个名字的小写本身，
    # 故必然命中（结构性保证，见 `_queries_embedding`）。
    if any(names):
        assert hit_something, (names, queries)


# ── I4: _ppr_on_csr_array 与 _ppr_on_csr 逐位等价（含 G17）────────────────
WEIGHT_ST = st.one_of(
    st.just(0.0),
    st.just(1.0),
    st.floats(min_value=0.0, max_value=1.0, allow_nan=False, allow_infinity=False),
    # G17：次正规数权重（旧实现存 1/wsum 时会溢出成 inf → nan）
    st.floats(min_value=0.0, max_value=5e-320, allow_nan=False, allow_infinity=False),
    st.just(2.2e-311),
)


@st.composite
def _ppr_case(draw):
    """随机小规模**有向加权**邻接表 + 种子（可含图外种子）。"""
    n_nodes = draw(st.integers(min_value=0, max_value=4))
    nodes = [f"n{i}" for i in range(n_nodes)]
    n_edges = draw(st.integers(min_value=0, max_value=8))
    adj: dict[str, list[tuple[str, float]]] = {n: [] for n in nodes}
    for _ in range(n_edges):
        if not nodes:
            break
        u = draw(st.sampled_from(nodes))
        # 有时指向「不是键」的节点 → 非对称邻接表 → 哑汇点路径
        v = draw(st.one_of(st.sampled_from(nodes), st.just("ghost")))
        adj[u].append((v, draw(WEIGHT_ST)))
    seed_keys = st.one_of(
        st.sampled_from([*nodes, "outsider", "另外的实体"]) if nodes
        else st.just("outsider"),
        st.just("outsider"),
    )
    seeds: dict[str, float] = {}
    for _ in range(draw(st.integers(min_value=0, max_value=3))):
        seeds[draw(seed_keys)] = draw(
            st.floats(min_value=1e-3, max_value=1.0, allow_nan=False,
                      allow_infinity=False)
        )
    return adj, seeds


@FAST
@given(case=_ppr_case())
def test_ppr_array_matches_dict_bit_for_bit(case):
    """它防的是什么：**数组版与 dict 版数值不再一致** ⇒ 下游
    ``a[edge_src_idx] + a[edge_dst_idx]`` 拿到的分数与"按名字查 dict"不同，
    边排序整体漂移 ⇒ 取到的证据块换了一批，而没有任何报错。
    另外钉住 **G17**：某些边的权重是次正规数时分数**整条变 NaN**。

    历史事故（两起，都是性质测试抓到的真 bug）：
      · `_PPRAdjacencyCSR` 类 docstring：「最初版本存 ``inv_wsum = 1/wsum``，
        每轮算 ``r * inv_wsum * w``。当某行的边权小到次正规数（实测
        hypothesis 生成出 ``w = 2.2e-311``）时，``1/2.2e-311`` 溢出成 ``inf``，
        ``inf * 0`` → ``nan``，整条查询的分数全变 NaN。」（G17）
      · 图外种子：「dict 版把"种子里有、图里没有"的实体也放进 ``score``……
        这里**照原样追加为孤立节点**再迭代，而不是把它们的值写成常量——
        写成常量会让归一化基数偏小，使其余所有分数整体放大，表现为
        「按名字搜到了实体却什么都没召回」。」

    形式化：
      ① ``names == list(ppr_dict.keys())``（**节点序**逐项相同，不只是集合）；
      ② ``arr`` 与 dict 的值逐个 ``allclose(atol=1e-12)``；
      ③ 两者都**不含 NaN / inf**（G17 的直接断言）；
      ④ 被归一化后 ``max == 1.0``（非全零时），种子分数落在 (0,1]。

    为什么是性质而不是样本：次正规数、零权重行、自环、重复边、悬挂节点、
    **图外种子**各自都是一条独立分支；固定用例里 ``seeds`` 几乎总在图内，
    图外种子那条路（生产路径几乎不触发）根本不会被执行。
    """
    adj, seeds = case
    csr = _PPRAdjacencyCSR(adj)

    ppr_dict = _ppr_on_csr(csr, seeds)
    arr, names = _ppr_on_csr_array(csr, seeds)

    # ① 节点序逐项相同
    assert names == list(ppr_dict.keys())
    # ② 数值等价
    expected = np.asarray([ppr_dict[n] for n in names], dtype=np.float64)
    assert arr.shape == expected.shape
    assert np.allclose(arr, expected, rtol=0.0, atol=1e-12), (adj, seeds, arr, expected)
    # ③ 绝无 NaN / inf（G17）
    assert np.all(np.isfinite(arr)), (adj, seeds, arr)
    assert all(np.isfinite(v) for v in ppr_dict.values())

    # ④ **图外种子**必须出现在结果里（docstring 里那条「照原样追加为孤立节点」）：
    #    写成常量会让归一化基数偏小、其余分数整体放大 ⇒「按名字搜到了实体
    #    却什么都没召回」。这条只有在种子里确有图外实体时才可断言。
    outside = [s for s in seeds if s not in csr.index]
    assert set(outside) <= set(names), (outside, names)
    for name in outside:
        assert arr[names.index(name)] > 0.0, (name, adj, seeds, arr)

    # ⑤ 归一化不动点
    if arr.size:
        assert float(arr.max()) <= 1.0 + 1e-12
        if float(arr.max()) > 0.0:
            assert abs(float(arr.max()) - 1.0) <= 1e-12


# ── I5: _graph_scores_vectorized ≡ 旧逐边循环（含平局定序）──────────────────
@st.composite
def _edge_case(draw):
    """刻意制造**大量平局**的小图：少数几档置信度 × 少数几档 PPR 分数。"""
    n_nodes = draw(st.integers(min_value=0, max_value=4))
    names = [f"v{i}" for i in range(n_nodes)]
    n_edges = draw(st.integers(min_value=0, max_value=7))
    edges = []
    for _ in range(n_edges):
        if not names:
            break
        edges.append(Edge(
            src=draw(st.sampled_from(names)),
            dst=draw(st.sampled_from(names)),
            relation="rel",
            confidence=draw(st.sampled_from([0.0, 0.1, 0.5, 0.9])),
            chunk_ids=["c0"],
        ))
    graph = GraphStore()
    graph.edges = edges
    adj, _wsum, usable = build_adjacency(graph)
    csr = _PPRAdjacencyCSR(adj)
    # PPR 分数只取 3 档 → s = a[src] + a[dst] 大量重合 → 平局极多
    values = [draw(st.sampled_from([0.0, 1.0, 2.0, 1.0])) for _ in csr.nodes]
    max_edges = draw(st.integers(min_value=1, max_value=8))
    return usable, csr, values, max_edges


@FAST
@given(case=_edge_case())
def test_graph_scores_vectorized_matches_legacy_loop_including_ties(case):
    """它防的是什么：**平局下的边取舍改变输出**。本项目已实测：
    ``np.argpartition`` 取 top-k 在平局时**改变选中的边**，失效率 **44%**，
    故不可用（`docs/refactor-2026/数学优化空间推导_2026-12-05.md` §7.1）。
    若这里退化成 argpartition，同一查询两次运行会返回不同证据块，
    而且分数分布看起来完全正常——最难归因的一类漂移。

    历史事故：`_graph_scores_vectorized` docstring
    「旧式 ``scored.sort(key=lambda kv: -kv[0])`` 是**稳定**排序，等价于按
    ``(-score, 原下标)`` 全序排。这里用 ``np.lexsort((idx, -score))``——
    ``lexsort`` 以**最后一个键为主键**，故主键是 ``-score``、次键是 ``idx``，
    与 ``list.sort`` 在平局时保原序完全一致……``np.argpartition`` 在平局时会
    改变选中的边，实测失效率 44%，**不可用**」。
    另外两条：端点缺失时显式掩 0（``a[-1]`` 会取到末节点分数）、
    ``max(0.1, confidence)`` 在编译期折叠。

    形式化：对任意边表与任意 PPR 向量，新实现返回的**边下标序列**必须与
    参考循环**逐位相同**（不只是分数多重集相同）::

        scored = []
        for e in edges:
            s = ppr.get(e.src, 0.0) + ppr.get(e.dst, 0.0)
            sc = s * max(0.1, e.confidence)
            if sc > 0: scored.append((sc, e))
        scored.sort(key=lambda kv: -kv[0]); scored = scored[:max_edges]

    为什么是性质而不是样本：只有**大量同分边**时，次级键才会真的被比较。
    固定用例若用互不相同的分数/置信度，argpartition 也能"碰巧"对——
    这正是 44% 而不是 100% 的原因。
    """
    usable, csr, values, max_edges = case
    arr = np.asarray(values, dtype=np.float64)
    # 与 build_adjacency 同源 ⇒ 每条边的两端都能在 CSR 里找到行号
    ppr = dict(zip(csr.nodes, arr.tolist()))

    stub = types.SimpleNamespace(_edges=usable, _ppr_csr=csr)
    GraphRetriever._build_edge_index(stub)
    assert bool(stub._edge_ok.all()), (usable, csr.nodes)
    got = GraphRetriever._graph_scores_vectorized(stub, arr, max_edges)

    # 参考实现（旧逐边循环，逐字照抄）
    scored = []
    for i, e in enumerate(usable):
        s = ppr.get(e.src, 0.0) + ppr.get(e.dst, 0.0)
        sc = s * max(0.1, e.confidence)
        if sc > 0:
            scored.append((sc, i))
    scored.sort(key=lambda kv: -kv[0])      # 稳定排序 → 平局保原下标序
    scored = scored[:max_edges]

    assert [i for _sc, i in got] == [i for _sc, i in scored], (
        [(e.src, e.dst, e.confidence) for e in usable], values, max_edges, got, scored)
    for (got_sc, _i), (ref_sc, _j) in zip(got, scored):
        assert abs(got_sc - ref_sc) <= 1e-12, (got_sc, ref_sc)
    # (score, index) 必须是 (-score, index) 全序升序 —— 平局次级键生效的等价命题
    keys = [(-sc, i) for sc, i in got]
    assert keys == sorted(keys)


# ── I6: FallbackWebSearch 按偏好顺序而非完成顺序取结果 ─────────────────────
class _FakeAdapter(WebSearchPort):
    """可控延迟 / 可控结果 / 可控异常的假适配器。"""

    def __init__(self, tag: str, payload: list[WebResult], delay: float,
                 boom: bool = False) -> None:
        self.tag = tag
        self.payload = payload
        self.delay = delay
        self.boom = boom
        self.calls: list[tuple[str, int]] = []

    async def search(self, query: str, max_results: int = 5):
        self.calls.append((query, max_results))
        if self.delay:
            await asyncio.sleep(self.delay)
        if self.boom:
            raise RuntimeError(f"{self.tag} down")
        return list(self.payload)


def _results(tag: str, n: int) -> list[WebResult]:
    return [WebResult(url=f"https://example.invalid/{tag}/{i}",
                      title=f"{tag}-{i}", snippet=f"snippet-{tag}-{i}",
                      content=f"content-{tag}-{i}") for i in range(n)]


@FAST
@given(
    query=QL_ST,
    max_results=st.integers(min_value=1, max_value=10),
    slow_delay=st.floats(min_value=0.01, max_value=0.05, allow_nan=False),
    fast_delay=st.floats(min_value=0.0, max_value=0.001, allow_nan=False),
    n0=st.integers(min_value=0, max_value=3),
    n1=st.integers(min_value=0, max_value=3),
    forward=st.booleans(),
    boom_first=st.booleans(),
)
def test_fallback_web_search_picks_by_preference_not_completion_order(
    query, max_results, slow_delay, fast_delay, n0, n1, forward, boom_first
):
    """它防的是什么：**并发化悄悄改变了检索结果**。改前是严格串行
    ``for adapter: await``，改后是 ``asyncio.gather``——若用"谁先返回"决定结果，
    快的那条就会顶掉偏好更高的那条。用户可见后果：同一句话问两次，
    联网证据换了一批（而且只在网络抖动时发生，几乎不可能复现）。

    历史事故：`FallbackWebSearch` docstring 的「⚠ **输出等价性（这是本改动
    唯一需要论证的地方）**」：旧实现每次联网 p50 **3.6 s**，其中 **93%**
    花在「等一个注定失败的 DDG」上；改成并发后
    「这里**不用**完成顺序决定结果，而是等全部返回后，仍按**原偏好顺序**
    取第一个非空结果——与串行版逐项相同」
    （``rs = await gather(*adapters); for a, r in zip(adapters, rs): if r: return r``）。

    形式化：
      ① 偏好序在前者返回非空 ⇒ 结果**恒等于该适配器的返回值**
         （与两者耗时相对大小、与谁先完成**无关**）；
      ② 偏好序在前者失败/抛异常/返回空 ⇒ 用后者的返回值；
      ③ ``max_results`` 与 ``query`` 原样透传给适配器。

    为什么是性质而不是样本：延迟大小关系、谁先完成、结果是否为空、是否抛异常
    是四个独立维度；固定用例（都是非空 + 固定延迟）根本区分不出
    "按偏好序"和"按完成序"两种实现。
    """
    slow = _FakeAdapter("slow", _results("A", n0), slow_delay,
                        boom=boom_first and n0 == 0)
    fast = _FakeAdapter("fast", _results("B", n1), fast_delay)
    # forward=True → slow 那条是偏好序第一位；False → 反转偏好（fast 优先）
    chain = FallbackWebSearch(slow, fast) if forward else FallbackWebSearch(fast, slow)
    first, second = (slow, fast) if forward else (fast, slow)
    live = [a for a in (first, second) if not a.boom]

    got = asyncio.run(chain.search(query, max_results=max_results))

    expected = None
    for adapter in live:
        if adapter.payload:
            expected = adapter.payload
            break
    if expected is None:
        assert got == []
    else:
        assert got == expected, (forward, n0, n1, got, expected)
        # ① 非空时必须来自**偏好序更前**的那一个
        assert got[0].title.startswith("A" if expected is slow.payload else "B")

    # ③ 透传
    for adapter in live:
        assert adapter.calls == [(query, max_results)], adapter.calls


@SMALL
@given(
    query=QL_ST,
    max_results=st.integers(min_value=1, max_value=10),
    n1=st.integers(min_value=1, max_value=3),
    rounds=st.integers(min_value=1, max_value=5),
)
def test_fallback_circuit_breaker_never_changes_returned_value(query, max_results, n1, rounds):
    """它防的是什么：**熔断（失败冷却）顺手改变了输出**。冷却只应省掉
    「等一个注定失败的实现」的墙钟时间；一旦它影响到"用谁的结果"，
    就等于"网络不好时检索结果会变"，且随进程状态漂移、不可复现。

    历史事故：`FallbackWebSearch` docstring 的
    「⚠ **这不改变检索输出**：冷却只发生在该实现「本来就会失败」之后。
    旧行为 = 花 3 s 等 DDG 失败 → 用 Bing 的结果；
    新行为 = 不花这 3 s      → 用 Bing 的结果。**返回的字节完全相同**。
    若 DDG 恢复（冷却期满探测成功），偏好顺序照旧回到 DDG 优先。」
    以及冷却实现里「全部在冷却中：仍尝试最后一个（最不易失败的那个），
    避免完全不可用」。

    形式化：设适配器 0 恒失败、适配器 1 恒返回 R。则无论跑多少轮
    （跨越 ``_FAIL_THRESHOLD`` 前后），返回值**恒等于 R**；
    且第 ``_FAIL_THRESHOLD`` 轮之后适配器 0 确实进入冷却（被跳过）。

    为什么是性质而不是样本：这条只在"跨过阈值"之后才显形——
    单次调用的用例永远测不到熔断生效后的分支。
    """
    failing = _FakeAdapter("bad", [], 0.0, boom=True)
    good = _FakeAdapter("good", _results("B", n1), 0.0)
    chain = FallbackWebSearch(failing, good)
    expected = good.payload

    for _ in range(rounds):
        assert asyncio.run(chain.search(query, max_results=max_results)) == expected

    # 跨过阈值后失败者被跳过（否则它每轮都要白等一次超时）
    if rounds >= FallbackWebSearch._FAIL_THRESHOLD:
        assert chain._fails.get(0, 0) >= FallbackWebSearch._FAIL_THRESHOLD
        assert chain._skip(0, time.monotonic()) is True
        # 跳过之后它连调用都不再发生
        calls_before = len(failing.calls)
        assert asyncio.run(chain.search(query, max_results=max_results)) == expected
        assert len(failing.calls) == calls_before
    else:
        assert chain._skip(0, time.monotonic()) is False

    # 冷却中不允许出现"空结果"（那会变成用户可见的检索失败）
    assert expected


# ── I7: 单通道失败不连坐其他通道 —— 已存在于 test_prop_retrieval.py ─────────
@pytest.mark.skip(
    reason="等价性质已存在于 tests/property/test_prop_retrieval.py:"
           "test_channel_failure_never_escapes_and_never_kills_others"
           "（断言 retrieve 永不抛异常、失败通道在 trace 可见、成功通道一条不少、"
           "跨通道合并后仍按分数降序）。按任务约定不重复。"
)
def test_channel_failure_isolation_is_pinned_elsewhere():  # pragma: no cover
    """占位：说明 I7 在别处已被钉住，不重复实现。"""
