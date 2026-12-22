"""情绪检测 LLM 层的**自愈熔断**——回归测试。

## 它防的是什么（用户可见后果）

**每轮对话白烧 1.9 秒，且永远失败**。

有些 OpenAI 兼容网关**完全无视 system 提示词**。实测本机网关的
``cn:deepseek-v4.1-flash`` 对一个明确写着「你是情绪识别助手。只输出单行 JSON，
不要任何其他文字」的系统提示词，连续 3/3 次返回：

    '你好！我是 Claude，由 Anthropic 开发的 AI 助手，可以帮你处理写作、编程…'
    '我在呢。\\n\\n难过的时候什么都不想做，这很正常，不用逼自己"振作起来"…'

于是 `_parse_json` 每次都走"解析失败"分支 → 返回 neutral → 责任链下沉到关键词层。
**结果是正确的**（关键词层正常工作），但代价是每轮多一次 LLM 往返（实测 1.9s），
而这个往返**100% 必然失败**——因为模型根本不按格式说话，重试无意义。

## 历史事故

2026-12-08 的实机网页对话（`POST /chat/stream`）日志：

    16:44:56,299  POST 11434/api/embed 200          ← 检索嵌入
    16:44:56,317  知识通道本轮供数：lore_vector
    16:44:58,193  POST /v1/chat/completions 200     ← 【情绪检测，1.9s，白烧】
    16:44:58,208  WARNING LLM 情绪输出解析失败：'你好！我是 DeepSeek…'
    16:44:59,844  POST /v1/chat/completions 200     ← 【真正的回复生成】

每轮都有中间那行。**修复前它永不停止**。

## 为什么是"熔断"而不是"删掉 LLM 层"

换一个遵循指令的模型后 LLM 层是有价值的（能识别关键词表覆盖不到的细微情绪，
如 `lonely` / `embarrassed`）。一刀切删掉是**用功能换性能**。熔断则是：
**连续失败 3 次才判"这个模型不行"，一次成功立刻清零**（网关临时抽风不该永久降级）。

## 断言的性质

=====================  ==================================================
B1 熔断触发            连续 3 次解析失败 → `enabled` 变 False
B2 熔断后不发请求      第 4 次起 `llm.generate` 调用次数不再增长
B3 责任链仍正确        熔断后仍能返回关键词层的结果（不是 neutral）
B4 成功清零计数        解析成功一次 → `_consecutive_fail` 归零（不误熔断）
B5 可手动恢复          `reset_circuit_breaker()` 后能重新尝试
B6 不误伤正常模型       正常返回 JSON 的模型永不熔断
B7 每条失败分支都计数   空返回 / 纯文本 / 非 dict JSON 三种都算失败
=====================  ==================================================
"""
from __future__ import annotations

import asyncio

import pytest

from roleplay.core.emotion.detector import (
    FallbackChainDetector,
    KeywordEmotionDetector,
    LLMEmotionDetector,
)


class _FixedLLM:
    """按预设序列返回固定文本，并统计被调用次数。"""

    def __init__(self, replies: list[str] | str):
        self._replies = [replies] if isinstance(replies, str) else list(replies)
        self.calls = 0

    async def generate(self, **kwargs) -> str:
        idx = min(self.calls, len(self._replies) - 1)
        self.calls += 1
        return self._replies[idx]


#: 实测抓到的"模型无视提示词"典型输出（身份介绍 + 安慰话术）。
_BAD_REPLY = "你好！我是 Claude，由 Anthropic 开发的 AI 助手，可以帮你处理写作、编程、分析。"
_GOOD_JSON = '{"emotion": "sad", "score": 0.8, "reason": "难过"}'


def _run(coro):
    return asyncio.run(coro)


# ── B1 / B2：熔断触发且停止发请求 ──

def test_b1_b2_breaker_trips_and_stops_calling_llm():
    """B1+B2：连续 3 次失败后熔断，且此后**不再调用 LLM**。

    这是本文件的核心断言：不是"解析失败会返回 neutral"（那本来就有兜底），
    而是"失败三次之后必须停止白烧请求"。
    """
    llm = _FixedLLM(_BAD_REPLY)
    det = LLMEmotionDetector(llm=llm, timeout=8.0, confidence=0.4)
    kw = KeywordEmotionDetector(enabled=True)
    chain = FallbackChainDetector(chain=[det, kw])

    for _ in range(3):
        _run(chain.detect("我今天真的好难过"))

    assert llm.calls == 3, f"前 3 次应各调 1 次，实际 {llm.calls}"
    assert det._enabled is False, "连续 3 次失败后应熔断"
    assert det._consecutive_fail == det._MAX_CONSECUTIVE_PARSE_FAIL

    # 第 4~6 次：一次都不该再调 LLM
    for _ in range(3):
        _run(chain.detect("我今天真的好难过"))
    assert llm.calls == 3, f"熔断后仍在发请求：calls={llm.calls}"


# ── B3：熔断后责任链仍正确 ──

def test_b3_chain_still_returns_keyword_result_after_breaker():
    """B3：熔断后必须仍能给出**关键词层**的结果，不能退化成 neutral。

    若熔断把整条链打死，用户会看到"角色永远面无表情"——那是比慢更糟的回归。
    """
    llm = _FixedLLM(_BAD_REPLY)
    det = LLMEmotionDetector(llm=llm, timeout=8.0, confidence=0.4)
    kw = KeywordEmotionDetector(enabled=True)
    chain = FallbackChainDetector(chain=[det, kw])

    for _ in range(5):        # 足够触发熔断并继续跑
        info = _run(chain.detect("我今天真的好难过"))
    assert info.emotion == "sad", f"熔断后关键词层未生效：{info}"
    assert info.source == "keyword"
    assert info.score > 0


# ── B4：成功清零 ──

def test_b4_success_resets_consecutive_counter():
    """B4：解析**成功**一次就清零连续失败计数（网关临时抽风不该导致误熔断）。

    构造「失败 2 次 → 成功 1 次 → 再失败 2 次」。若不清零，累计 4 次会触发熔断；
    清零后连续计数回到 2，不应熔断。
    """
    llm = _FixedLLM([_BAD_REPLY, _BAD_REPLY, _GOOD_JSON, _BAD_REPLY, _BAD_REPLY])
    det = LLMEmotionDetector(llm=llm, timeout=8.0, confidence=0.4)

    for _ in range(5):
        _run(det.detect("随便一句话"))

    assert det._enabled is True, (
        f"成功一次后应清零连续计数，不该熔断（consec={det._consecutive_fail}）"
    )
    assert det._consecutive_fail == 2, f"应为 2，实际 {det._consecutive_fail}"


# ── B5：可手动恢复 ──

def test_b5_reset_breaker_allows_retry():
    """B5：`reset_circuit_breaker()` 后能重新尝试（换模型后的恢复路径）。"""
    llm = _FixedLLM(_BAD_REPLY)
    det = LLMEmotionDetector(llm=llm, timeout=8.0, confidence=0.4)
    for _ in range(3):
        _run(det.detect("难过"))
    assert det._enabled is False
    before = llm.calls

    det.reset_circuit_breaker()
    assert det._enabled is True
    assert det._consecutive_fail == 0

    _run(det.detect("难过"))
    assert llm.calls == before + 1, "reset 后应重新发一次请求"


# ── B6：正常模型永不熔断 ──

def test_b6_good_model_never_trips():
    """B6：正常返回合规 JSON 的模型，跑很多次都不该熔断。"""
    llm = _FixedLLM(_GOOD_JSON)
    det = LLMEmotionDetector(llm=llm, timeout=8.0, confidence=0.4)
    for _ in range(10):
        info = _run(det.detect("开心"))
    assert det._enabled is True
    assert det._consecutive_fail == 0
    assert info.emotion == "sad"
    assert info.source == "llm"


# ── B7：每条失败分支都计数 ──

@pytest.mark.parametrize(
    "bad_reply",
    [
        "",                                  # 空返回
        "你好！我是 Claude。",                # 纯文本（模型无视提示词）
        "[1, 2, 3]",                         # 合法 JSON 但不是 dict
        "null",                              # JSON null
    ],
)
def test_b7_every_failure_branch_counts(bad_reply):
    """B7：**每条**失败分支都必须计入连续失败（漏一条会让熔断永远不触发）。

    `_parse_json` 有三条 return-失败路径：空文本 / 非 JSON 且抽不到 emotion /
    非 dict。修复时若只在其中一条加计数，就会留下"某个特定失败形态永不熔断"的暗坑。
    """
    llm = _FixedLLM(bad_reply)
    det = LLMEmotionDetector(llm=llm, timeout=8.0, confidence=0.4)
    for _ in range(3):
        _run(det.detect("测试"))
    assert det._enabled is False, f"{bad_reply!r} 这条失败分支没有计入熔断计数"
    assert llm.calls == 3


# ── B8：双保险——格式约束必须同时出现在 system 与 user ──

def test_b8_format_constraint_present_in_both_system_and_user():
    """B8：格式约束必须**同时**放在 system 和 user 里（本项目的核心修法）。

    ## 它防的是什么

    有些 OpenAI 兼容网关**读 user 但不读 system**。实测本机网关
    `cn:deepseek-v4.1-flash`：同一句话，约束只在 system 里时 **0/3 合规**
    （返回安慰话术），约束挪到 user 里后 **3/3 合规**（返回标准 JSON）。

    若将来有人"清理冗余"把 user 侧的约束删掉（看起来确实与 system 重复），
    情绪检测会在这些网关上**静默退回关键词层**——功能还在，但识别不了
    关键词表覆盖不到的细微情绪，且没有任何报错。

    ## 断言什么

    - `_USER_TEMPLATE` 含占位符 `{text}`（否则原文没被注入）；
    - 含 `emotion` 与 `score` 两个字段名（格式契约）；
    - 含 15 类清单里的代表性标签（否则模型会自创中文标签，见下方说明）；
    - **实际发给 LLM 的 user 消息**同时含原文与格式约束（不是只看模板常量）。
    """
    tmpl = LLMEmotionDetector._USER_TEMPLATE
    assert "{text}" in tmpl, "模板缺 {text} 占位符，原文无法注入"
    assert "emotion" in tmpl and "score" in tmpl, "模板缺必需字段名"

    # 15 类清单必须给足：实测 D 方案（只给 emotion/score 不给清单）虽然也合规，
    # 但模型会返回中文标签（"悲伤"/"joy"），而 `normalize_emotion_label` 的别名表
    # 只认英文，`"悲伤"` 会归一成 neutral —— 等于白抽。
    for label in ("happy", "sad", "anxious", "lonely", "sleepy"):
        assert label in tmpl, f"15 类清单缺 {label!r}"

    # 端到端：真正发出去的 user 消息里两样都在
    captured = {}

    class _Capture:
        async def generate(self, **kwargs):
            captured.update(kwargs)
            return '{"emotion": "sad", "score": 0.9}'

    det = LLMEmotionDetector(llm=_Capture(), timeout=5.0, confidence=0.4)
    _run(det.detect("我今天真的好难过"))

    assert "我今天真的好难过" in captured["user"], "原文未注入 user"
    assert "emotion" in captured["user"], "格式约束未注入 user（只放 system 会失效）"
    assert "emotion" in captured["system"], "system 侧约束不该被移除"


def test_b8b_chinese_labels_would_normalize_to_neutral():
    """B8b：**记录**为什么必须给足 15 类英文清单（否则中文标签会丢）。

    这是"图省 token 只给 emotion/score"这个看似更优方案的致命缺陷：
    实测该网关在极简约束下返回 `{"emotion":"悲伤","score":0.95}`，
    而 `normalize_emotion_label("悲伤")` → `"neutral"`（别名表只有英文）。
    于是 score=0.95 的高置信情绪被归一成中性，责任链继续下沉 —— 白抽一场。
    """
    from roleplay.core.emotion.detector import normalize_emotion_label

    # 中文标签不在别名表里 → 归一到 neutral
    assert normalize_emotion_label("悲伤") == "neutral"
    assert normalize_emotion_label("joy") == "happy"          # 英文同义词可以
    assert normalize_emotion_label("sad") == "sad"
    # 所以模板必须给英文清单（上面 test_b8 已断言）


# ── 边界：超时不触发熔断（那是网络问题，不是"模型不听话"）──

def test_timeout_does_not_trip_breaker():
    """超时**不**计入解析失败——它属于"网关慢"而非"模型不遵循格式"。

    两者要分开处理：网络问题应重试，格式不服从才该熔断。
    （本条只断言不出错；超时路径返回 neutral 且不改变 `_consecutive_fail`。）
    """

    class _SlowLLM:
        def __init__(self):
            self.calls = 0

        async def generate(self, **kwargs):
            self.calls += 1
            await asyncio.sleep(10)
            return _GOOD_JSON

    llm = _SlowLLM()
    det = LLMEmotionDetector(llm=llm, timeout=0.05, confidence=0.4)
    info = _run(det.detect("hi"))
    assert info.emotion == "neutral"
    assert info.source == "none"
    assert det._consecutive_fail == 0, "超时不应计入格式失败"
    assert det._enabled is True
