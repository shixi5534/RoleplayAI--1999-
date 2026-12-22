"""属性测试：STT 幻觉剥离器的「幂等」与「不误伤」不变量。

## 为什么这里值得做属性测试

`_strip_tail_hallucination` 是一个"越剥越短"的循环。这类循环有两个典型的
隐式不变量，靠举例测试永远测不全：

**不变量 A（幂等 / 终止性）**
    剥一次之后，尾部不应再匹配任何黑名单。
    形式化：`strip(strip(x)) == strip(x)`。
    违反后果：调用方若循环调用（未来某次重构做了），会无限循环或反复丢字。
    实测反例来源：黑名单里同时有 `作词作曲` 与 `作词`，长度降序匹配后
    仍可能残留新的可匹配尾部——单看代码很难确认，属性测试可以证伪。

**不变量 B（不误伤：无幻觉则恒等）**
    若文本尾部不含任何署名/黑名单特征，剥离器必须**逐字节**返回原文。
    形式化：`is_clean(x) ⇒ strip(x) == x`。
    违反后果：用户说"我很喜欢翻译这本小说的工作"，结果只剩"我很喜欢"。
    这是实现过程中真实发生过的误伤（`翻译` 被当成署名标记）。

**不变量 C（前缀保持）**
    剥离只删尾部，正文前缀必须保留。
    形式化：`x.startswith(strip(x))` 或 `strip(x)` 是 x 的前缀（忽略标点归还）。

## 生成策略

用 hypothesis 生成"正文 + 可选署名后缀"的组合，正文部分刻意混入
黑名单关键词（翻译/字幕/制作/谢谢等）放在中间或结尾，用来逼出误伤；
后缀部分生成真实的署名链形态。
"""
from __future__ import annotations

import pytest
from hypothesis import HealthCheck, assume, given, settings as hyp_settings
from hypothesis import strategies as st

from roleplay.core.voice.stt import _strip_tail_hallucination

# 容易被误判成署名的正常词（必须能安全出现在正文里）
RISKY_WORDS = [
    "翻译", "字幕", "制作", "作曲", "作词", "演唱", "导演", "剪辑",
    "谢谢", "感谢", "音乐", "校对",
]

# 中文正文片段（不含幻觉特征）
BODY_FRAGMENTS = [
    "今天天气很好",
    "我们一起去看海吧",
    "这本书我读了三遍",
    "你还记得昨天说的话吗",
    "窗外的雨一直没停",
    "我想起了小时候的事",
]

# 真实署名链形态（空格/冒号分隔，末尾常挂人名）
CREDIT_TAILS = [
    "作词 作曲 赵晓晦",
    "作词: 张三 作曲: 李四",
    "编曲：王五",
    "字幕制作 张三",
    "字幕翻译 李四 校对 王五",
    "演唱 陈某某 制作人 周某",
    "导演 刘某某",
]


def _contains_credit_marker(text: str) -> bool:
    """文本是否含署名特征（用于区分"应该有幻觉"与"应该干净"的样本）。"""
    markers = (
        "作词", "作曲", "编曲", "填词", "谱曲", "演唱", "主唱",
        "制作人", "出品人", "监制", "导演", "剪辑", "录音", "混音",
        "母带", "字幕", "翻译", "压制", "校对", "后期",
    )
    return any(m in text for m in markers)


# ═══════════════════ 不变量 A：幂等 ═══════════════════
@hyp_settings(
    max_examples=300,
    deadline=None,
    suppress_health_check=[HealthCheck.function_scoped_fixture],
)
@given(
    body=st.one_of(
        st.sampled_from(BODY_FRAGMENTS),
        st.text(
            alphabet=st.characters(
                whitelist_categories=("Lo", "Ll", "Nd", "Po", "Zs")
            ),
            min_size=0,
            max_size=40,
        ),
    ),
    tail=st.one_of(st.sampled_from(CREDIT_TAILS), st.just("")),
    sep=st.sampled_from(["", "。", "，", " ", "\n", "！"]),
)
def test_strip_is_idempotent(body: str, tail: str, sep: str) -> None:
    """不变量 A：剥一次之后再剥不应再变化。

    违反即说明循环可能不收敛（未来若有人把单次调用改成 while 循环会死循环）。
    """
    text = f"{body}{sep}{tail}" if tail else body
    once = _strip_tail_hallucination(text)
    twice = _strip_tail_hallucination(once)
    assert twice == once, (
        f"剥离不幂等：\n  输入 {text!r}\n  一次 {once!r}\n  两次 {twice!r}"
    )


def _ends_with_hallucination_feature(text: str) -> bool:
    """文本尾部是否真的构成了幻觉特征。

    只有**尾部**构成幻觉特征时，剥离器才被允许改动文本。这个判据必须包含
    两类：署名链（CREDIT_TAILS 形态）与既有黑名单短语（如「作词作曲」——
    它本身就在 `_HALLUCINATION_PHRASES_ZH` 里，属合法剥离对象）。
    """
    s = text.rstrip(" ，。、！？.,!?\n\r\t")
    if not s:
        return False
    if any(m in s for m in CREDIT_TAILS):
        # 只要整条署名链出现在尾部附近就认为有特征
        if s.endswith(tuple(CREDIT_TAILS)):
            return True
    # 既有黑名单（长度 >= 4 才参与尾部截断，见实现）
    from roleplay.core.voice.stt import (
        _HALLUCINATION_PHRASES_ZH,
        _HALLUCINATION_STRONG_ZH,
    )

    for phrase in list(_HALLUCINATION_PHRASES_ZH) + list(_HALLUCINATION_STRONG_ZH):
        if len(phrase) >= 4 and s.endswith(phrase):
            return True
    return False


# ═══════════════════ 不变量 B：无幻觉则逐字节恒等 ═══════════════════
@hyp_settings(
    max_examples=300,
    deadline=None,
    suppress_health_check=[HealthCheck.function_scoped_fixture],
)
@given(
    body=st.sampled_from(BODY_FRAGMENTS),
    risky=st.lists(st.sampled_from(RISKY_WORDS), min_size=0, max_size=2),
    joiner=st.sampled_from(["", "的", "和", "这本", "那份", "工作", "小说"]),
)
def test_clean_text_is_returned_verbatim(
    body: str, risky: list[str], joiner: str
) -> None:
    """不变量 B：正文里出现"翻译/字幕/制作"等词，只要**尾部不构成幻觉特征**，
    就必须原样保留。

    这是实现中真实发生过的误伤：初版正则把 `翻译` 当标记，
    "我真的很喜欢翻译这本小说的工作" 被截成 "我真的很喜欢"。
    """
    mid = joiner.join(risky)
    text = f"{body}{mid if mid else ''}"
    assume(not _ends_with_hallucination_feature(text))
    out = _strip_tail_hallucination(text)
    # 允许的唯一变化：末尾标点被 rstrip（既有行为）
    assert out == text or out == text.rstrip(" ，。、！？.,!?\n\r\t"), (
        f"干净文本被误改：\n  输入 {text!r}\n  输出 {out!r}"
    )


# ═══════════════════ 不变量 C：前缀保持（只删尾部） ═══════════════════
@hyp_settings(
    max_examples=300,
    deadline=None,
    suppress_health_check=[HealthCheck.function_scoped_fixture],
)
@given(
    body=st.sampled_from(BODY_FRAGMENTS),
    sep=st.sampled_from(["。", "，", " ", "！"]),
    tail=st.sampled_from(CREDIT_TAILS),
)
def test_body_prefix_survives(body: str, sep: str, tail: str) -> None:
    """不变量 C：剥离只作用于尾部幻觉，正文不能被吃掉。"""
    text = f"{body}{sep}{tail}"
    out = _strip_tail_hallucination(text)
    assert body in out, (
        f"正文被吃了：\n  正文 {body!r}\n  输入 {text!r}\n  输出 {out!r}"
    )
    assert tail.split()[0] not in out or tail.split()[0] in body, (
        f"幻觉未被剥净：\n  输入 {text!r}\n  输出 {out!r}"
    )


# ═══════════════════ 不变量 D：长度单调不增 ═══════════════════
@hyp_settings(max_examples=300, deadline=None)
@given(
    text=st.text(
        alphabet=st.characters(whitelist_categories=("Lo", "Ll", "Zs", "Po")),
        max_size=60,
    )
)
def test_output_never_grows(text: str) -> None:
    """剥离器永远不应让文本变长（它在做减法，出现变长就是逻辑错误）。"""
    assert len(_strip_tail_hallucination(text)) <= len(text)


# ═══════════════════ 定点反例（已被属性测试锁定的真实 bug） ═══════════════════
class TestKnownCounterexamples:
    """这些是实际观测到并修掉的具象反例，作为文档化的回归锚点。"""

    def test_false_positive_translation(self) -> None:
        """误伤反例：'翻译' 在正文中间/结尾时不得触发截断。"""
        text = "我真的很喜欢翻译这本小说的工作"
        assert _strip_tail_hallucination(text) == text

    def test_false_positive_subtitle(self) -> None:
        assert _strip_tail_hallucination("他在做字幕制作这份工作") != "他在做"

    def test_punctuation_loss(self) -> None:
        """初版用 rstrip 清理截断点，导致正文句号被一起吃走。"""
        out = _strip_tail_hallucination("新的感受。作词 作曲 赵晓晦")
        assert out.endswith("。"), f"句号被吃掉了：{out!r}"

    def test_name_tail_requires_credit_context(self) -> None:
        """无署名关键词时，以人名结尾的正常句子不得被人名剥离逻辑误伤。"""
        for text in ("这是我的朋友小明", "我想起了我的父亲"):
            assert _strip_tail_hallucination(text) == text

    def test_body_keyword_is_not_a_credit_chain(self) -> None:
        """2026-12-15（审查 P1-2）：**关键词出现在正文里 ≠ 片尾署名**。

        旧 `_RE_CREDIT_TAIL_ZH` 用 `[\\s:：]*`（允许零个分隔符），把
        「标记 + 任意汉字」都当署名；旧 name-tail 分支只要任何位置出现关键词
        就删尾部 2-4 个汉字。实测误删（全部回归锁定）：
          「视频不错，翻译得很好」→「视频不错」
          「这本书的翻译，我很喜欢」→「这本书的翻译」
          「我们约好，后期再聊」→「我们约好」
          「这个字幕组真不错」→「这个」
        """
        for text in (
            "视频不错，翻译得很好",
            "这本书的翻译，我很喜欢",
            "我看了翻译，很好",
            "我们约好，后期再聊",
            "这个字幕组真不错",
            "今天看了字幕组做的视频",
            "今天的字幕是自动生成的",
        ):
            assert _strip_tail_hallucination(text) == text, text


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(pytest.main([__file__, "-v"]))
