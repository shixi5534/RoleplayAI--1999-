"""`normalize_params` 的**不抛异常**契约——性质测试。

## 它防的是什么（用户可见后果）

`normalize_params` 是语音合成参数的最后一道闸：面板 / 脚本 / API 三个入口都
能把脏 dict 写进档案与绑定。它的 docstring 写着「参数清洗：只保留已知键 +
值域约束」，而**隐含契约是「任意脏输入进来，清洗后出去，绝不抛异常」**——
因为任何一处抛异常都会让整条语音合成链路失败（`_build_tts_params` 在请求
路径上直接调它），表现为「点了语音没反应」。

## 历史事故

- 原始设计动机（`voice/profiles.py:normalize_params` docstring）：
  「面板/脚本/API 三个入口都能写这套参数，一处漏校验就会在合成时把温度当
  top_k 传下去（形式正确但语义错乱）」。
- **2026-12-08 性质测试抓到的真 bug**：`seed` 的字符串分支用
  `value.strip().lstrip("-").isdigit()` 做准入，而 `isdigit()` 与 `int()`
  的接受集合**不同**：

      >>> "¹".isdigit(), int("¹")
      (True, ValueError: invalid literal for int() with base 10: '¹')

  于是 `normalize_params({"seed": "¹"})` 抛 `ValueError`。
  触发面：任何把面板输入/JSON 原样透传的路径（`¹²³` 是排版上标，
  Unicode 里 `Numeric_Type=Digit` 但不属 `Nd` 类别）。

## 为什么是性质而不是样本

这是"准入判定与执行判定不一致"的经典形态，人工挑用例几乎必然只挑
`"12"` / `"abc"` / `"-5"` 三个，永远碰不到 `¹`。hypothesis 的 `st.text()`
会生成上标、下标、罗马数字、圈码数字、各种 `Nd` 数字系统——
恰好是这个 bug 的整个触发域。

## 形式化命题

对**任意** `dict[str, Any]`：

- **N1（不抛）**：`normalize_params(raw)` 永不抛异常；
- **N2（键闭包）**：输出键 ⊆ `_KNOWN_PARAM_KEYS`；
- **N3（值域）**：每个数值键落在自己的 `[lo, hi]` 内；
- **N4（布尔不当数字）**：`True`/`False` 不得变成 `1.0`/`0.0`；
- **N5（显式 0 保留）**：值域含 0 的键，输入 0 则输出 0；
- **N6（幂等）**：`normalize(normalize(x)) == normalize(x)`；
- **N7（`isdigit` 陷阱）**：`isdigit()==True` 但 `int()` 会失败的所有字符
  都必须被安全丢弃，不得抛异常。
"""
from __future__ import annotations

import pytest
from hypothesis import HealthCheck, given, settings as hyp_settings
from hypothesis import strategies as st

from roleplay.core.voice.profiles import (
    _KNOWN_PARAM_KEYS,
    _parse_int_literal,
    normalize_params,
)

FAST = hyp_settings(
    max_examples=200, deadline=None, suppress_health_check=[HealthCheck.too_slow]
)

#: 已知键（含测试里用到的）与其值域。刻意写成表，让 N3 可以逐键断言。
BOUNDS: dict[str, tuple[float, float]] = {
    "speed": (0.5, 2.0),
    "pitch_hz": (-50.0, 50.0),
    "volume": (0.0, 1.0),
    "temperature": (0.0, 2.0),
    "top_p": (0.0, 1.0),
    "top_k": (0, 100000),
    "max_new_tokens": (0, 100000),
    "cfg_scale": (0.0, 20.0),
    "repetition_penalty": (0.5, 4.0),
    "seed": (-1, 2**31 - 1),
}

#: 任意脏值：None / 布尔 / 大整数 / 极值浮点 / 各类怪异字符串。
NASTY_VALUES = st.one_of(
    st.none(),
    st.booleans(),
    st.integers(min_value=-10**9, max_value=10**9),
    st.floats(min_value=-1e6, max_value=1e6, allow_nan=False,
              allow_infinity=False),
    st.text(max_size=8),
    # 专攻 isdigit/int 分歧的字符集
    st.text(alphabet=st.sampled_from(list("¹²³⁴⁵⁶⁷⁸⁹⁰₁₂₃ⅠⅡⅢ½٣٤٥٠१२३１２３-+ e.")),
            max_size=6),
)


@FAST
@given(
    raw=st.dictionaries(
        keys=st.sampled_from(list(_KNOWN_PARAM_KEYS) + ["bogus", "", "  ", "SEED"]),
        values=NASTY_VALUES,
        max_size=8,
    )
)
def test_n1_never_raises(raw):
    """N1：**任意**脏 dict 都不得抛异常。

    这是本文件存在的核心理由。`normalize_params` 在语音请求路径上，
    抛异常 = 语音功能整条挂掉，而输入来自用户面板/JSON，形状不受控。
    """
    out = normalize_params(raw)
    assert isinstance(out, dict)


@FAST
@given(
    raw=st.dictionaries(
        keys=st.sampled_from(list(_KNOWN_PARAM_KEYS) + ["bogus"]),
        values=NASTY_VALUES,
        max_size=8,
    )
)
def test_n2_keys_are_known(raw):
    """N2：输出键 ⊆ 已知键（不认识的静默丢弃，不扩散到合成请求）。"""
    out = normalize_params(raw)
    assert set(out) <= _KNOWN_PARAM_KEYS, f"未知键泄漏：{set(out) - _KNOWN_PARAM_KEYS}"


@FAST
@given(
    raw=st.dictionaries(
        keys=st.sampled_from(list(BOUNDS)),
        values=NASTY_VALUES,
        max_size=8,
    )
)
def test_n3_values_within_bounds(raw):
    """N3：每个数值键落在自己的值域内（钳制生效）。"""
    out = normalize_params(raw)
    for key, value in out.items():
        lo, hi = BOUNDS[key]
        assert lo <= value <= hi, f"{key}={value} 越界 [{lo}, {hi}]"


@FAST
@given(
    raw=st.dictionaries(
        keys=st.sampled_from(list(BOUNDS)),
        values=st.one_of(st.booleans(), st.just(None)),
        min_size=1, max_size=6,
    )
)
def test_n4_bools_are_not_numbers(raw):
    """N4：`True`/`False` 不得被当成 `1.0`/`0.0`。

    历史事故同族：`settings.py` 的 `int(x or 8)` 把 `False` 当成"未设置"。
    这里断言布尔**根本不进输出**（既不是数字也不是布尔）。
    """
    out = normalize_params(raw)
    assert out == {}, f"布尔/None 被写进了输出：{out}"


@pytest.mark.parametrize("key", ["volume", "temperature", "top_p", "top_k"])
def test_n5_explicit_zero_is_preserved(key):
    """N5：显式 `0` 是合法配置值，不得被 `or` 兜底改写成默认值。

    历史事故：commit `18cb541`（`volume=0` 被当成未设置 → 静音变满音量）。
    """
    out = normalize_params({key: 0})
    assert key in out, f"{key}=0 被吃掉了"
    assert out[key] == 0, f"{key} 被改写成了 {out[key]}"


@FAST
@given(
    raw=st.dictionaries(
        keys=st.sampled_from(list(BOUNDS)),
        values=NASTY_VALUES,
        max_size=8,
    )
)
def test_n6_idempotent(raw):
    """N6：清洗是幂等的（`normalize(normalize(x)) == normalize(x)`）。

    语音参数会在多处被反复清洗（档案读取 → 绑定合并 → 请求构造）。
    不幂等意味着"配一次参数，链路越深它越走样"。
    """
    once = normalize_params(raw)
    twice = normalize_params(once)
    assert twice == once, f"不幂等：{once} → {twice}"


# ── N7：`isdigit` / `int` 分歧——本 bug 的直接回归 ──

SUPERSCRIPTS = ["¹", "²", "³", "⁴", "⁵", "⁶", "⁷", "⁸", "⁹", "⁰"]
SUBSCRIPTS = ["₁", "₂", "₃"]
ROMAN = ["Ⅰ", "Ⅱ", "Ⅲ", "Ⅳ"]
DIGIT_ND = ["٠", "١", "\u0660", "\u0966", "０", "１"]


def test_n7_digit_true_but_int_raises_is_dropped_not_crash():
    """N7：`isdigit()==True` 但 `int()` 会抛的字符，必须**丢弃**而不是崩溃。

    这是本次修复的那个 bug 的直接回归。逐字符验证 `isdigit` 与 `int` 分歧，
    然后断言 `normalize_params` 对它们安静地返回空（不是抛异常）。
    """
    crashing = []
    for ch in SUPERSCRIPTS + SUBSCRIPTS + ROMAN + DIGIT_ND:
        if ch.isdigit():
            try:
                int(ch)
            except ValueError:
                crashing.append(ch)
    # 确认测试确实覆盖到分歧字符（否则这条测试是空的）
    assert crashing, "未找到 isdigit/int 分歧字符，测试前提不成立"

    for ch in crashing:
        out = normalize_params({"seed": ch})
        assert out == {}, f"{ch!r} 应被丢弃，实际 {out!r}"


def test_n7b_parse_int_literal_returns_none_instead_of_raising():
    """N7b：`_parse_int_literal` 的契约是"返回 None"而非抛异常。"""
    for bad in SUPERSCRIPTS + SUBSCRIPTS + ROMAN + ["abc", "", " ", "1e5", "1.5"]:
        assert _parse_int_literal(bad) is None, f"{bad!r} 不该被解析"


def test_n7c_parse_int_literal_keeps_previously_working_inputs():
    """N7c：修复不得**缩小** `int()` 原本的接受集合（行为回归）。

    `int()` 其实接受全角数字（`int("１２") == 12`）与阿拉伯-印度数字
    （`int("٠") == 0`）。若修 bug 时图省事改成 `[0-9]+` 正则，这些历史可用的
    输入会被**悄悄丢掉**。以 `int()` 为唯一真值来源就不会有这个问题。
    """
    cases = {
        "12": 12, "-5": -5, " 7 ": 7, "+3": 3,
        "１２": 12,          # 全角
        "٠": 0,              # 阿拉伯-印度
        "　5　": 5,          # 表意空格
    }
    for text, expected in cases.items():
        assert _parse_int_literal(text) == expected, f"{text!r} -> {_parse_int_literal(text)}"
        assert normalize_params({"seed": text}) == {"seed": expected}


@FAST
@given(s=st.text(max_size=10))
def test_n7d_any_text_never_crashes_the_seed_path(s):
    """N7d：任意字符串喂给 `seed` 都不得抛异常（随机版）。"""
    out = normalize_params({"seed": s})
    if "seed" in out:
        lo, hi = BOUNDS["seed"]
        assert lo <= out["seed"] <= hi


# ── 端到端：脏输入不得打断语音参数构造 ──

def test_params_pipeline_survives_garbage():
    """集成：从"脏档案"到"TTS 参数"的整条链路不因垃圾输入而失败。"""
    from roleplay.core.voice.tts import _build_tts_params

    class _S:
        edge_tts_default_voice = "zh-CN-XiaoxiaoNeural"
        voice_audio8_supported_params = ["speed"]
        voice_audio8_timeout = 30.0

    garbage_sets = [
        {"seed": "¹"},
        {"seed": "²²", "speed": "0.9"},
        {"speed": None, "pitch_hz": None, "seed": "¹"},
        {"volume": 0},
        {"temperature": "abc", "top_p": True},
    ]
    for g in garbage_sets:
        cleaned = normalize_params(g)
        # `_build_tts_params` 只认 speed/pitch/volume 三个 kwarg，
        # 其余（seed / temperature / …）走 Audio8 通道，不进这里。
        kw = {k: cleaned[k] for k in ("speed", "pitch", "volume") if k in cleaned}
        if "pitch_hz" in cleaned and "pitch" not in kw:
            kw["pitch"] = cleaned["pitch_hz"]
        params = _build_tts_params(settings=_S(), **kw)
        assert isinstance(params, dict)
