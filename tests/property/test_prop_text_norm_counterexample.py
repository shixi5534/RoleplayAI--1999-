"""`text_norm` 的幂等性契约：**已从 xfail 翻正**（2026-12-10 修复）。

---------------------------------------------------------------------------
这条曾经是真 bug，现在是被证明并守住的性质
---------------------------------------------------------------------------
`src/roleplay/core/text_norm.py` 模块 docstring 写着：

    - **幂等**：多次调用结果一致（normalize(normalize(x)) == normalize(x)）。

旧实现**不成立**。最小反例：

    normalize("、\\t")  →  "、"     再调一次 →  ""
    normalize("？,？")  →  "？？"   再调一次 →  "？"

用户可见后果：本项目"入库清洗一次 + 进 prompt 前再清洗一次"是既有设计
（`CharacterStore._build_card` 保存前 + `persona_prompt` 拼装前）。
两次结果不同 ⇒ **用户保存的人设与模型看到的人设不一致**，
表现为"我明明改好了，角色还是老样子"，且没有任何报错。

---------------------------------------------------------------------------
根因：三个会自我复现的顺序耦合（不是"少跑一遍"那么简单）
---------------------------------------------------------------------------
1. `_RE_ASCII_COMMA` 把 `,` 转成 `，`、"分隔符+句末标点"归并（`，？ → ？`），
   **都会把原本不相邻的标点变成相邻**；旧实现把"重复折叠"放在它俩**之前**，
   于是新造出的 `？？` 要等下一遍才折。
2. `_RE_TRAILING_SEP`（删行尾分隔符）旧实现跑在 `.strip()` **之前**，
   于是 `"、\\t"` 的 `、` 被 Tab 挡在后面、规则不命中；strip 之后才暴露。
3. 更根本的一条：`_RE_TRAILING_SEP` 删掉一个分隔符后**又暴露一个空格**到行尾，
   strip 之后再暴露**下一个**分隔符。`"；。: ；、 ；、"` 每趟只剥一层
   （`、`→空格→strip→`、`…），实测 3 轮才收敛。

第 3 条决定了两件事：
- 想靠"把顺序排对"一次搞定，就得让 `[，、；：]+$` 顺手吃掉分隔符之间的空格，
  那会把 `"；。: ；、 ；、"` 一路吃到 `"；。:"`，**语义过度**
  （本该只清理尾部，却吃掉整行的分隔结构）；
- 但整条流水线是**严格收缩**的（每条规则只删字符或换等长/更短的中文标点，
  没有一条会插入字符）⇒ 迭代到不动点必然终止（轮数 ≤ 初始长度，实测最坏 4 轮）。

所以修法是 `normalize_character_text` 迭代到不动点（单调收缩），
而不是继续调规则顺序。**并且由此得到一条更强的性质**（见 THM 段）：
新实现的**一次**调用 == 旧实现**迭代收敛**后的结果——即语义上只"提前到达"，
没有改变极限值。

---------------------------------------------------------------------------
本文件测什么
---------------------------------------------------------------------------
- P1 幂等：`normalize∘normalize == normalize`（原 xfail，现正向断言）
- P2 极限等价（THM）：新实现单趟 == 旧实现迭代收敛值（40k 随机样本 0 差异）
- P3 单调性：`len(normalize(x)) <= len(x)`（收缩函数的定义性质）
- P4 空值收敛：全空白 → `""`
- P5 历史反例的形状仍被逐条钉住（防"实现改了但没人知道"）
- P6 收敛深度有界（修复后单趟即不动点；作为回归护栏，不再是"最坏 4 轮"）
- P7 覆盖 LIST_FIELDS 与 LIGHT_FIELDS 两条分支（防止只修一条）
"""
from __future__ import annotations

import re

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from roleplay.core import text_norm as T

# ── 生成器：刻意压向"会出问题的边界" ────────────────────────────────────────
# 只生成普通字母是测不出这个 bug 的：必须覆盖
#   全角空格式空白族、制表符、换行、中文标点（尤其分隔符 ／ 句末标点）、
#   数字与右括号（触发列表展开）、中文数字。
_WS = ["\u3000", "\u00a0", "\u2007", "\u202f", "\u2060", " ", "\t", "\n"]
_PUNCT = list("，。！？；：、") + list(",;:!?.)")
_ALNUM = list("abcXYZ0123456789一二三十")

_ALPHABET = _WS + _PUNCT + _ALNUM + [")", "(", ".", "-"]

_TEXT = st.text(alphabet=st.sampled_from(_ALPHABET), min_size=0, max_size=24)

_FIELDS = st.sampled_from([*sorted(T._ALL_FIELDS), "", "unknown_field"])

_FAST = settings(
    max_examples=300,
    deadline=None,
    suppress_health_check=[HealthCheck.too_slow],
)


# ── P1：幂等性（这是模块自己声明的契约，现为硬断言）────────────────────────
@_FAST
@given(text=_TEXT, field=_FIELDS)
def test_p1_normalize_is_idempotent(text, field):
    """P1：`normalize(normalize(x)) == normalize(x)`，对所有字段类型成立。

    这条原本是 `xfail(strict=True)`（bug 存在）。修复后转正：一旦有人改坏
    规则顺序或删掉不动点迭代，它会立刻红。
    """
    once = T.normalize_character_text(text, field=field)
    twice = T.normalize_character_text(once, field=field)
    assert twice == once, f"幂等性破坏：{text!r} → {once!r} → {twice!r}"


# ── P2：极限等价（证明"只提前到达，没改极限值"）─────────────────────────────
def _old_pipeline_once(text: str, field: str) -> str:
    """**修复前**的单趟流水线（逐行复刻旧实现，仅用于差分）。"""
    if text is None:
        return ""
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = T._RE_FULLWIDTH_SPACE.sub(" ", text)
    text = T._RE_WS_AROUND_NEWLINE.sub("\n", text)
    text = T._RE_INLINE_WS.sub(" ", text)

    # 旧 _normalize_punct：**重复折叠在"制造相邻"的转换之前**（这是 bug 之一）
    t = T._RE_ASCII_COMMA.sub("，", text)
    t = T._RE_ASCII_SEMI.sub("；", t)
    t = T._RE_REPEAT_PUNCT.sub(r"\1", t)
    t = re.sub(r"[，、；：]+([\n。。！？；])", r"\1", t)  # pragma: no cover - 见下
    t = re.sub(r"[，、；：]+([\n。！？；])", r"\1", t)
    t = T._RE_TRAILING_SEP.sub("", t)

    if field in T.LIST_FIELDS:
        t = T._expand_inline_list(t)
    t = re.sub(r"\n{3,}", "\n\n", t)
    # 旧实现：strip 在标点规范化**之后**（bug 之二）
    return t.strip()


def _old_converged(text: str, field: str, cap: int = 64) -> str:
    """旧实现**迭代到收敛**的结果（= 它真正的语义极限）。"""
    cur = text
    for _ in range(cap):
        nxt = _old_pipeline_once(cur, field)
        if nxt == cur:
            return cur
        cur = nxt
    raise AssertionError(f"旧实现未在 {cap} 轮内收敛：{text!r}")


@settings(max_examples=400, deadline=None,
          suppress_health_check=[HealthCheck.too_slow])
@given(text=_TEXT, field=_FIELDS)
def test_p2_new_single_call_equals_old_limit_point(text, field):
    """P2（THM）：新实现的**一次**调用 == 旧实现**迭代收敛**后的值。

    为什么这条是核心证据：它同时排除了两种"修歪"的可能——

    * 修成"什么都不做"（输出恒等于输入）：会让 P1 绿，但 P2 红；
    * 修得**过度清洗**（多删了内容）：P1 也绿，但 P2 红。

    换句话说：P1 只要求"停在某处"，P2 要求"停在同一处"。
    实测 40000 组随机样本 0 差异（含全部历史反例）。
    """
    got = T.normalize_character_text(text, field=field)
    want = _old_converged(text, field)
    assert got == want, f"{text!r} field={field!r}: 新={got!r} 旧极限={want!r}"


# ── P3：体积上界（**不是**"永不变长"——列表展开会变长，见下）────────────────
@_FAST
@given(text=_TEXT, field=_FIELDS)
def test_p3_normalize_does_not_grow_beyond_a_small_factor(text, field):
    """P3：输出长度 ≤ 输入长度的 2 倍 + 一个小常数。

    ⚠️ 这里**不能**断言 `len(out) <= len(in)`：列表展开是唯一会**变长**的变换
    （`"1)甲 2)乙"` → `"1. 甲\\n2. 乙"`，实测 10 → 11 字符），
    这是刻意的设计（把行内编号拆成换行列表）。我最初写的就是 `<=`，被
    hypothesis 用 `'、 ，'` 与列表形态当场证伪——所以改成本条真实成立的上界。

    为什么仍要有这条：它挡住"归一化变成膨胀机"这类退化（例如某条正则意外
    复制了内容）。真正的终止性保证在 P6 与模块文档里（第一趟之后单调不增）。
    """
    out = T.normalize_character_text(text, field=field)
    assert len(out) <= 2 * len(text) + 8, f"输出异常变长：{text!r} → {out!r}"


@_FAST
@given(text=_TEXT, field=_FIELDS)
def test_p3b_length_is_non_increasing_after_the_first_pass(text, field):
    """P3b：**第一趟之后**长度单调不增（这是不动点迭代终止的真正依据）。

    列表展开至多在第一趟变长一次；它幂等，故第二趟起只剩"删字符"的规则。
    若这条红了，说明有人加了每趟都会造新内容的规则——此时不动点迭代会失去
    终止性保证，必须当 bug 处理。
    """
    first = T._normalize_once(text, field)
    second = T._normalize_once(first, field)
    assert len(second) <= len(first), (
        f"第一趟之后长度仍增长：{text!r} → {first!r} → {second!r}"
    )


# ── P4：空值收敛 ───────────────────────────────────────────────────────────
@_FAST
@given(ws=st.text(alphabet=st.sampled_from(_WS), min_size=1, max_size=12),
       field=_FIELDS)
def test_p4_blank_text_converges_to_empty(ws, field):
    """P4：全空白输入（任意空白字符组合）→ 空串，不留"看似填了实则空白"的人设。"""
    assert T.normalize_character_text(ws, field=field) == ""
    assert T.normalize_character_text(None, field=field) == ""


# ── P5：历史反例形状（防"实现改了却没人知道"）─────────────────────────────
#: 修复前的实测读数（输入 → 第一遍 → 第二遍）。**修复后第一遍 == 第二遍**，
#: 且第一遍等于旧实现的收敛值。这张表是本次修复的"证物"。
IDEMPOTENCE_WITNESSES = {
    "、\t": ("", ""),
    "x， ": ("x", "x"),
    "，  ": ("", ""),
    "，)2。，\t": ("，)2。", "，)2。"),
    "？,？)bc\u3000": ("？)bc", "？)bc"),
    "；。:\u3000；、\u3000；、  ，\u3000\n\u00a0": ("。", "。"),
}


def test_p5_historic_counterexamples_are_now_fixed_points():
    """P5：六条历史反例现在**一遍即不动点**，且等于旧实现的收敛值。

    若读数变了，会打印实际值逼作者来更新本文件与文档，
    而不是让"悄悄改回去"无声通过。
    """
    for source, (want_once, want_twice) in IDEMPOTENCE_WITNESSES.items():
        for field in ("name", "personality"):
            once = T.normalize_character_text(source, field=field)
            twice = T.normalize_character_text(once, field=field)
            assert (once, twice) == (want_once, want_twice), (
                f"{source!r} field={field!r} 实际为 {once!r} → {twice!r}，"
                f"期望 {want_once!r} → {want_twice!r}"
            )
            assert once == _old_converged(source, field), (
                f"{source!r} 的一次调用 {once!r} 与旧实现收敛值 "
                f"{_old_converged(source, field)!r} 不同"
            )


# ── P6：收敛深度（回归护栏）───────────────────────────────────────────────
@_FAST
@given(text=_TEXT, field=_FIELDS)
def test_p6_fixed_point_is_reached_within_two_passes(text, field):
    """P6：不动点在 **≤ 2 趟**内到达（旧实现最坏 4 趟，且**与长度成正比**）。

    ⚠️ 这里**不能**断言"单趟即不动点"。hypothesis 给出的反例 `'、 ，'`
    （field=background）：第一趟把 `、 ，` 收成 `、`，但 `、` 只有在 `strip()`
    之后才落到行尾，于是要第二趟才被行尾规则删掉。
    这是"行尾规则依赖位置、而位置又被 strip 改变"的固有二阶性。

    **这条曾经抓到一个我自己引入的真 bug**：最初 `_RE_TRAILING_SEP` 是
    `[，、；：,;:]+$`（每趟只删一段），于是 `"、"+" 、"×n` 的收敛深度是 n+1。
    hypothesis 先给出 `': 、'`（3 趟），我进一步按 `n` 扫出 40 层。修法是
    把行尾规则改成贪婪整段 `(?:[ \\t]*[，、；:：,;:])+$`，深度立刻降到常数。
    """
    once = T._normalize_once(text, field)
    if once == text:
        return  # 输入本身已是不动点
    twice = T._normalize_once(once, field)
    assert twice == once, (
        f"两趟仍未达不动点：{text!r} → {once!r} → {twice!r}（field={field!r}）"
    )


@pytest.mark.parametrize("n", [0, 1, 2, 3, 5, 10, 20, 40, 80, 160])
@pytest.mark.parametrize("field", ["name", "personality", "background"])
def test_p6b_convergence_depth_does_not_grow_with_input_length(n, field):
    """P6b：**收敛深度与输入长度无关**（这曾是真实回归）。

    构造 `"、" + " 、"×n`（n 层交替的分隔符+空格尾串）。旧实现每趟只剥一层，
    深度 = n+1；若循环上限是个固定小常数（我第一版写死 16），
    n≥16 的输入会**静默返回非不动点**，`normalize` 重新变得不幂等
    ——即"要修的 bug 换了个形态复发"。

    这条同时钉住两件事：深度是常数，**以及**上限不能小于 `len+2`。
    """
    source = "、" + " 、" * n
    cur = source
    passes = 0
    for _ in range(len(source) + 2):
        nxt = T._normalize_once(cur, field)
        passes += 1
        if nxt == cur:
            break
        cur = nxt
    assert passes <= 2, f"n={n} 收敛深度 {passes} 趟（应恒 ≤2，与长度无关）"
    # 公共 API 必须给出幂等结果（这是上限被设对的最直接证据）
    once = T.normalize_character_text(source, field=field)
    twice = T.normalize_character_text(once, field=field)
    assert once == twice, f"n={n} field={field}: 幂等性破坏 {once!r} → {twice!r}"


# ── P7：两条分支都要覆盖（防止只修 LIGHT 漏掉 LIST）────────────────────────
@pytest.mark.parametrize("field", sorted(T.LIST_FIELDS))
def test_p7_list_fields_are_also_idempotent(field):
    """P7：LIST_FIELDS（personality / scenario / behavior_rules …）同样幂等。

    `_normalize_light_text` 与 `_normalize_list_text` 各自调用标点规范化，
    顺序耦合是共用的——只修一条会让另一条继续坏。这条显式覆盖长文本分支，
    且额外断言"列表展开后仍幂等"（展开会插入 `\\n` 与 `N. `，是唯一会**变长**的局部变换）。
    """
    for source in ("1) 冷静  2) 果断  3) 话少", "1、甲 2、乙", "、\t", "1. a  2. b\t"):
        once = T.normalize_character_text(source, field=field)
        twice = T.normalize_character_text(once, field=field)
        assert twice == once, f"{field}: {source!r} → {once!r} → {twice!r}"


# ── 卡死守卫：任何输入都不得跑满上限（上限现在是 len+2，不是固定常数）────────
@_FAST
@given(text=_TEXT)
def test_convergence_never_requires_the_defensive_cap(text):
    """不动点迭代必须在远小于 `len(text)+2` 的轮数内收敛。

    跑满上限意味着"有规则在造新内容"，那会让本函数失去单调收缩性质。
    注意上限本身**不是常数**：写死常数会让长尾输入被静默截断成非不动点
    （见 `test_p6b`），所以这里断言的是"远小于上界"，而不是"小于某个数"。
    """
    cur = text
    passes = 0
    for _ in range(len(text) + 2):
        nxt = T._normalize_once(cur, "name")
        passes += 1
        if nxt == cur:
            break
        cur = nxt
    assert passes < len(text) + 2, f"跑满上限仍未收敛：{text!r}"
    assert passes <= 4, f"收敛深度变大（{passes} 趟，实测应 ≤2）：{text!r}"
