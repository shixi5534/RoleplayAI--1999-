"""STT 语种硬编码 + 中文署名幻觉——回归测试。

## 它防的是什么（用户可见后果）

1. **英文语音转文字变成一坨中文乱码。**
   实测（2026-12-09）把 edge-tts 合成的英文音频喂给 `/voice/stt`，返回：

   > 转写语音识别，译试证。这是一个运输的诗词。这些人都不认识

   而正确结果应是：

   > The quick brown fox jumps over the lazy dog. This is a speech recognition test.

   根因：`stt.py` 里 `language="zh"` 是**写死**的，同时 `initial_prompt` 也是
   写死的中文串。两者与 `voice_language="en"` 的默认配置直接矛盾。

2. **中文音频尾部挂一条"作词 作曲 某某"的幻觉。**
   实测某个中文短句在 auto 检测 + 中文 prompt 下输出：

   > 这本书读了三遍,每次都有新的感受。作词 作曲 赵晓晦

   既有黑名单里只有**无空格**的 `作词作曲`，`endswith("作词 作曲")` 匹配不上；
   末尾那个凭空生成的人名更不在任何表里，于是整段原样返回给用户。

## 实测对照（本测试的依据）

同一个 `base` 模型、同一段英文音频（`backups/_probe_tts.mp3` 同源内容）：

============================  ==================================================
参数                           结果
============================  ==================================================
`language="zh"` + 中文 prompt  ❌「转写语音识别，译试证。这是一个运输的诗词…」
`language=None`（自动检测）     ✅「The quick brown fox jumps over…」（prob 0.996）
============================  ==================================================

中英共 6 段样本在自动检测下 `language_probability` 全部落在 0.989~1.000，
所以默认走自动检测是安全的，且从根上消除了「配置语种 vs 音频语种」矛盾。

## 设计取舍（为什么不是"简单地把 zh 改成 en"）

只改成 `en` 会让中文音频反过来出错。真正的修复是把语种做成**可配置项**，
默认 `""`（自动检测），并且让 `initial_prompt` 只在语种匹配时才注入——
跨语种的 prompt 会被小模型当成「必须输出该语言」的强指令。

中文 prompt 并非有害：实测它能把繁体输出纠正成简体、把"识别"从"时别"纠正回来。
所以自动检测模式下**检测到中文才注入中文 prompt**，英文音频则完全不带 prompt。
"""
from __future__ import annotations

import pytest

from roleplay.core.voice.stt import (
    _prompt_matches_language,
    _strip_tail_hallucination,
)


# ═══════════════════ 1) initial_prompt 语种匹配护栏 ═══════════════════
class TestPromptLanguageGuard:
    """跨语种 prompt 是小模型「翻译成该语言」的直接诱因，必须在注入前拦掉。"""

    @pytest.mark.parametrize(
        "prompt",
        [
            "以下是普通话简体中文的语音转写。迭代，语音识别，语音合成。",
            "简体中文",
            "こんにちは",  # 日文假名也是 CJK
        ],
    )
    def test_cjk_prompt_matches_zh(self, prompt: str) -> None:
        assert _prompt_matches_language(prompt, "zh") is True

    @pytest.mark.parametrize(
        "prompt",
        [
            "以下是普通话简体中文的语音转写。",
            "简体中文",
        ],
    )
    def test_cjk_prompt_rejected_for_english(self, prompt: str) -> None:
        """这次的 bug：英文音频带了中文 prompt → 输出被"翻译"成近音中文。"""
        assert _prompt_matches_language(prompt, "en") is False

    @pytest.mark.parametrize("language", ["en", "ja", "de", "zh-TW"])
    def test_empty_prompt_always_matches(self, language: str) -> None:
        """空 prompt = 无引导，不存在跨语种诱导，任何语种都放行。"""
        assert _prompt_matches_language("", language) is True

    def test_latin_prompt_matches_english(self) -> None:
        assert _prompt_matches_language("speech recognition test", "en") is True

    def test_latin_prompt_rejected_for_zh(self) -> None:
        assert _prompt_matches_language("speech recognition test", "zh") is False


# ═══════════════════ 2) 中文署名幻觉剥离 ═══════════════════
class TestCreditTailHallucination:
    """Whisper 的音乐/视频片尾幻觉几乎总是「角色标记 + 姓名」的空格分隔链。"""

    @pytest.mark.parametrize(
        "text,expected",
        [
            # 本次实测命中的真实形态
            (
                "这本书读了三遍,每次都有新的感受。作词 作曲 赵晓晦",
                "这本书读了三遍,每次都有新的感受。",
            ),
            # 带冒号的常见变体
            ("今天天气很好。作词: 张三 作曲: 李四 编曲: 王五", "今天天气很好。"),
            # 字幕类署名（既有 _RE_SUBTITLE_CREDIT_ZH 未覆盖空格分隔形态）
            ("他说的话我都记得。字幕制作 张三", "他说的话我都记得。"),
        ],
    )
    def test_credit_tail_is_stripped(self, text: str, expected: str) -> None:
        assert _strip_tail_hallucination(text) == expected

    @pytest.mark.parametrize(
        "text",
        [
            # 「翻译」「字幕」「制作」出现在正文中间/结尾，必须原样保留
            "我真的很喜欢翻译这本小说的工作",
            "他在做字幕制作这份工作",
            # 以人名结尾的**正常**句子：人名剥除必须先命中署名关键词才允许
            "这是我的朋友小明",
            "我想起了我的父亲",
            # ── 2026-12-15 修（审查 P1-2）：这些曾被署名过滤器误删 ──
            # 关键词出现在正文中间 = 正常句子，不是片尾署名。
            # 旧 `_RE_CREDIT_TAIL_ZH` 的 `[\s:：]*` 允许零个分隔符，把
            # 「标记 + 任意汉字」都当署名；旧 name-tail 分支更是只要**任何位置**
            # 出现关键词就删尾部 2-4 个汉字。
            "视频不错，翻译得很好",
            "这本书的翻译，我很喜欢",
            "我看了翻译，很好",
            "我们约好，后期再聊",
            "这个字幕组真不错",
            "今天看了字幕组做的视频",
            "今天的字幕是自动生成的",
            "字幕组真厉害",
            # 完全正常的句子
            "今天天气很好,我们一起去公园散步吧。语音识别测试。",
            "你昨天说要带我去看海,还记得吗?",
        ],
    )
    def test_normal_text_is_untouched(self, text: str) -> None:
        assert _strip_tail_hallucination(text) == text

    def test_pure_hallucination_clears(self) -> None:
        assert _strip_tail_hallucination("谢谢观看") == ""

    def test_existing_phrase_still_works(self) -> None:
        """回归保护：既有的「有效文本+谢谢大家」路径不能被新逻辑打断。"""
        assert _strip_tail_hallucination("好的，分享就到这里，谢谢大家") == (
            "好的，分享就到这里"
        )

    def test_sentence_punctuation_is_preserved(self) -> None:
        """幻觉是**追加**在完整句子后的，正文自己的句号不能被一起吃走。

        这是实现过程中的真实失误：初版用 `rstrip("，。…")` 清理截断点，
        导致每个命中句都丢掉句号（"新的感受。" → "新的感受"）。
        """
        out = _strip_tail_hallucination("新的感受。作词 作曲 赵晓晦")
        assert out == "新的感受。"


# ═══════════════════ 3) 配置与实现的一致性 ═══════════════════
class TestConfigWiring:
    """语种必须来自配置，而不是模块里的字面量。

    这条测试的价值：它能在**有人把 language 写回硬编码**时立刻失败，
    而那正是这次 bug 的形态。
    """

    def test_whisper_language_defaults_to_autodetect(self) -> None:
        from roleplay.config import Settings

        s = Settings()
        assert s.whisper_language == "", (
            "默认必须为自动检测（空串）。写死任何语种都会在另一种语种的音频上出错。"
        )

    def test_whisper_initial_prompt_defaults_to_empty(self) -> None:
        from roleplay.config import Settings

        assert Settings().whisper_initial_prompt == ""

    def test_stt_module_reads_language_from_settings(self) -> None:
        """反向守卫：stt.py 里不得再出现 `language="zh"` 这类硬编码。"""
        from pathlib import Path

        src = Path("src/roleplay/core/voice/stt.py").read_text(encoding="utf-8")
        assert 'language="zh"' not in src, (
            "STT 语种又变回硬编码了——这正是 2026-12-09 那次英文音频转出"
            "中文乱码的根因。请从 settings.whisper_language 读取。"
        )
        assert "language=stt_language" in src
