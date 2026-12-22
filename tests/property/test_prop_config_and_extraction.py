"""配置自洽 / 画像 key 抽取 / 语音打点陈旧 的性质测试（另加一条日期类型坍缩）。

本文件钉的是四条**"静默给错值、不报异常"**的缺口——它们都不会抛栈，
只会让面板/画像里出现"完全合情合理但是错的"数字或字符串：

- **D13｜配置自洽：成对的语言字段必须互相一致**
  `src/roleplay/config.py` 的 `voice_language`（默认 `"en"`）与
  `edge_tts_default_voice` 是一对**必须同语种**的字段。历史事故：默认值互相
  矛盾（`voice_language="en"` + `edge_tts_default_voice="zh-CN-XiaoxiaoNeural"`），
  于是**出厂默认配置本身不可用**——按默认值合成英文回复时，Edge 用一个中文音色
  去念英文（实测能出声但口音错位），反过来英文音色念中文则直接
  `NoAudioReceived`（空音频，三次重试后表现为「全部引擎均失败」，
  见 `voice/tts.py:_ASCII_VOICE_LANGS` 的实测表）。修法是把默认音色改成英文的
  `en-US-AriaNeural`（`config.py:547` 的注释「必须与 voice_language 默认值同语种」）。

- **A16｜画像 key 抽取不得产出断头碎片**
  `src/roleplay/core/knowledge/extractors.py` 的 `_FACT` / `_key_from_value` /
  `_QUESTION_TAIL`。线上实测到的三种碎片形状（2026-12-08，7 条画像里 3 条）：
  `我有个女儿上小学` → key `个女儿上小学`（量词漏到 key 开头）、
  `我今年32岁` → key `岁`（量词/助词吃掉数字）、
  `你还记得我是谁吗` → key `谁吗`（疑问句当成了用户属性）。
  修法：量词吸收进动词组、数字单独保留、疑问句整句丢弃。

- **D09｜生成器被提前放弃时 `last_stats` 不得停在上一轮**
  `src/roleplay/core/voice/pipeline.py:speak` 的 `last_stats`。历史事故：只在
  函数尾部赋值，于是 SSE 断开 / `async for` + `break` 时 `last_stats` 保留**上一
  次调用**的数字——面板上「排队耗时 / 三段耗时」突然跳回上一句的，而且看起来
  毫无破绽（数字合理、来源真实）。修法：改成 `try/finally` 落盘，并在 `notes`
  里写明「调用方提前结束（k/n 段）」。

- **G4｜生日与纪念日不得坍缩成同一个 key**（本轮读源码时发现的**未修**缺陷）
  `RuleProfileExtractor._date_key` 的分支
  `return "生日" if "生日" in value or re.match(<数字开头>, value) else "纪念日"`
  里，`_DATE` 捕获的 `value` **永远只能是日期字面量**（`5月1日` / `2020-05-01`），
  既不含「生日」二字、又必然以数字开头 ⇒ `"纪念日"` 分支是**死代码**，所有
  重要日期都被命名成「生日」。后果是静默覆盖：`纪念日是10月1日` 与
  `我生日是5月1日` 的去重键完全相同（`important_date:生日`），
  `UserProfile._find_exact` 会把前一条**改写成**后一条，且 `check_reminders`
  对纪念日也说「今天是用户的生日」。见 `test_g4_*`（已 `xfail(strict=True)`）。

关于 env：`Settings` 读 `.env`，而本仓库开发机的 `.env` 恰好写着
`ROLEPLAY_VOICE_LANGUAGE=en` + `ROLEPLAY_EDGE_TTS_DEFAULT_VOICE=zh-CN-XiaoxiaoNeural`
（即 D13 的历史组合）。所以本文件**只用 `Settings(_env_file=None, **显式)` 与
`Settings.model_fields[...].default`** 断言"出厂默认值"，绝不断言"本机 .env 一定
自洽"——那是部署数据，不是 shipped 默认值。
"""
from __future__ import annotations

import asyncio

import pytest
from hypothesis import HealthCheck, given
from hypothesis import settings as hyp_settings
from hypothesis import strategies as st

from roleplay.config import Settings
from roleplay.core.knowledge.extractors import RuleProfileExtractor
from roleplay.core.voice.engine import SynthResult
from roleplay.core.voice.pipeline import SpeechPipeline
from roleplay.core.voice.queue import SynthesisQueue

FAST = hyp_settings(
    max_examples=100, deadline=None, suppress_health_check=[HealthCheck.too_slow]
)


# ══════════════════════════════════════════════════════════════════════════
# D13：成对语言字段的一致性判定（可复用谓词）
# ══════════════════════════════════════════════════════════════════════════
def voice_language_prefix(voice: str) -> str:
    """Edge 音色 ID 的语言前缀：`en-US-AriaNeural` → `en`，`zh-TW-YunJheNeural` → `zh`。

    取第一个 `-` 之前的部分并小写：Edge 的命名约定是 `<lang>-<REGION>-<Name>`，
    语言段就是它，区域段（US/TW/HK/CN/GB）不影响"这个音色能念什么语言"。
    空串/无分隔符的音色返回空串（= 与任何具体语言都不一致）。
    """
    return (voice or "").strip().split("-")[0].strip().lower()


def pair_is_consistent(language: str, voice: str) -> bool:
    """一对 `(voice_language, edge_tts_default_voice)` 是否自洽。

    这是本文件对 D13 的**可复用判据**：音色语种前缀必须等于配置语言。
    刻意做成"前缀比较"而不是"字符串相等"——`en` 与 `en-US-AriaNeural`
    本来就该算一致（一个语言可以有多个区域音色）。
    """
    return voice_language_prefix(voice) == (language or "").strip().lower()


#: 当前仓库实际在用的合法组合（含多个区域变体）。
#: 它们的意义是 REVERSE 约束：判定器必须**接受**它们，
#: 否则一个"永远返回 False"的实现也能让 D13 的断言通过。
SHIPPED_PAIRS: tuple[tuple[str, str], ...] = (
    ("en", "en-US-AriaNeural"),      # config.py 的 shipped 默认
    ("en", "en-GB-RyanNeural"),      # 同语言、不同区域
    ("en", "en-US-GuyNeural"),
    ("zh", "zh-CN-XiaoxiaoNeural"),  # voice/settings.py 的 shipped 中文默认
    ("zh", "zh-TW-HsiaoChenNeural"), # 同语言、不同区域（繁体）
    ("zh", "zh-HK-HiuMaanNeural"),
    ("zh", "zh-CN-liaoning-XiaobeiNeural"),  # tts.py 白名单里的方言音色
)

#: 明确不自洽的组合（D13 的历史故障形态 + 反向跨语种）。
BROKEN_PAIRS: tuple[tuple[str, str], ...] = (
    ("en", "zh-CN-XiaoxiaoNeural"),  # ← 历史默认值就是这一对
    ("zh", "en-US-AriaNeural"),
    ("en", ""),
    ("", "en-US-AriaNeural"),
)

#: 生成用的音色区域/名字池（与语言正交，用来证明判据是"前缀"而非"白名单"）。
REGIONS = ("US", "GB", "CN", "TW", "HK", "AU", "liaoning")
NAMES = ("Aria", "Ryan", "Guy", "Xiaoxiao", "Yunxi", "HsiaoChen", "HiuMaan")


# ── D13-a）判定器语义：语言相同的任意区域/名字都接受，跨语言一律拒绝 ───────
@FAST
@given(
    language=st.sampled_from(["en", "zh", "EN", " zh ", "Zh"]),
    voice_language=st.sampled_from(["en", "zh"]),
    region=st.sampled_from(REGIONS),
    name=st.sampled_from(NAMES),
)
def test_d13_pairing_predicate_is_prefix_based(language, voice_language, region, name):
    """它防的是什么：**出厂默认配置本身不可用**——语言字段说英文、音色却是中文，
    于是每一次合成都在用错的音色：英文音色念中文直接返回空音频
    （`NoAudioReceived`），用户看到的是「点了播放没声音 / 全部引擎均失败」，
    而日志里没有任何"配置不对"的线索。

    历史事故：`src/roleplay/config.py` 的
    `voice_language="en"` + `edge_tts_default_voice="zh-CN-XiaoxiaoNeural"`
    （修复后默认音色改为 `en-US-AriaNeural`，见 `config.py:547` 注释
    「必须与 voice_language 默认值同语种」与 `voice/tts.py:_ASCII_VOICE_LANGS`
    的实测表）。

    形式化（对任意"区域 × 名字 × 大小写/空白变体"）：
      ① 音色语言 == 配置语言 ⇒ 判定为一致（**区域与名字自由**）；
      ② 音色语言 != 配置语言 ⇒ 判定为不一致；
      ③ 语言字段的大小写与首尾空白不影响结论（`" zh "` 等价于 `"zh"`）。

    为什么是性质而不是样本：旧 bug 是"默认值这一对恰好配错"，
    固定用例只会写 `("en", "en-US-AriaNeural")` 这一对永远绿；
    而真实面板/档案里音色来自枚举（含 zh-HK / zh-TW / 方言音色），
    只有把区域与名字随机化，才能证明判据按**语言段**而不是按整串比较——
    后者会把 `en` vs `en-GB-RyanNeural` 误判成不一致（过度拦截，也是回归）。
    """
    voice = f"{voice_language}-{region}-{name}Neural"
    expected = voice_language == (language or "").strip().lower()
    assert pair_is_consistent(language, voice) is expected, (language, voice)


# ── D13-b）REVERSE：必须接受全部 shipped 组合，必须拒绝全部错配组合 ─────────
def test_d13_predicate_accepts_every_shipped_pair():
    """它防的是什么：判定器**过度严格**（例如要求 `voice == language`），
    于是所有合法音色都被判成不一致——这种"永远返回 False"的实现会让
    上面那条断言全部通过，却把 D13 保护成一句空话。

    形式化：
      ① 全部 shipped 组合（含区域变体）必须判为一致；
      ② 全部错配组合（含跨语种与空串）必须判为不一致；
      ③ 判定结果与"前缀是否相等"这一个量完全等价（不存在第三态）。
    """
    for language, voice in SHIPPED_PAIRS:
        assert pair_is_consistent(language, voice) is True, (language, voice)
    for language, voice in BROKEN_PAIRS:
        assert pair_is_consistent(language, voice) is False, (language, voice)

    # ③ 等价性：判定器不得引入白名单/后缀等额外规则
    for language, voice in SHIPPED_PAIRS + BROKEN_PAIRS:
        assert pair_is_consistent(language, voice) == (
            voice.strip().split("-")[0].lower() == language.strip().lower()
        )


# ── D13-c）出厂默认值自身必须自洽（这就是 D13 的那一条） ────────────────────
def test_d13_shipped_defaults_are_mutually_consistent():
    """它防的是什么：把默认值改回去（`zh-CN-XiaoxiaoNeural`）——那会让
    **零配置启动的默认组合**不可用，且只在大声朗读英文/中文时暴露。

    历史事故：同 D13。修复即 `config.py` 的默认音色由中文音色改为
    `en-US-AriaNeural`。

    形式化：
      ① 用 `Settings.model_fields[...].default` 读**出厂默认值**（不受本机
         `.env` / 环境变量影响——仓库开发机的 `.env` 恰好还写着 D13 的错配组合，
         断言"本机 .env 自洽"会让测试随机器漂移）；
      ② 这一对必须自洽；
      ③ 显式 kwargs 构造的 `Settings` 逐值回显（证明断言对象是真配置、
         而不是某个常量），且错配组合确实会被判定为违反——即判据
         **能抓到**当初那个 bug。
    """
    fields = Settings.model_fields
    default_language = fields["voice_language"].default
    default_voice = fields["edge_tts_default_voice"].default

    # ② 出厂默认组合自洽
    assert pair_is_consistent(default_language, default_voice) is True, (
        default_language,
        default_voice,
    )

    # ③ 真配置对象上同一结论（显式 kwargs 优先于 .env / 环境变量）
    explicit = Settings(
        _env_file=None,
        voice_language=default_language,
        edge_tts_default_voice=default_voice,
    )
    assert explicit.voice_language == default_language
    assert explicit.edge_tts_default_voice == default_voice
    assert pair_is_consistent(
        explicit.voice_language, explicit.edge_tts_default_voice
    ) is True

    # 判据确实能抓住历史 bug 形态（否则这条测试是空的）
    broken = Settings(
        _env_file=None, voice_language="en", edge_tts_default_voice="zh-CN-XiaoxiaoNeural"
    )
    assert pair_is_consistent(broken.voice_language, broken.edge_tts_default_voice) is False


# ══════════════════════════════════════════════════════════════════════════
# A16：画像 key 抽取不得产出断头碎片
# ══════════════════════════════════════════════════════════════════════════
_EXTRACTOR = RuleProfileExtractor()

#: 量词/计量字：出现在 key 或 value 的**开头**就是断头碎片
#: （`个女儿上小学` / `岁` / `名图书管理员`）。
QUANTIFIER_CHARS = frozenset("个只条位岁名件")

#: `_FACT` 模板覆盖的动词（"我" + 动词 [+ 量词] + 实词 ...）。
FACT_VERBS = ("有", "是", "养了", "住在", "今年")
#: 进 preference / correction 模板的动词（A16 的量词剥除**只做在 `_FACT` 上**）。
PREFERENCE_VERBS = ("喜欢", "叫")
ALL_VERBS = FACT_VERBS + PREFERENCE_VERBS

QUANTIFIERS = ("", "个", "只", "条", "位")
NOUNS = ("女儿", "儿子", "猫", "狗", "孩子", "学生", "妈妈", "朋友", "房子", "妹妹")
DIGITS = ("", "32", "7", "2020", "5")
SUFFIXES = ("", "岁", "了", "的", "岁了", "了呀")
QUESTION_TAILS = ("吗", "呢", "什么", "谁", "哪", "？", "?", "多少")


def _entries(text: str) -> list:
    """按规则提取器提取一条 user 轮（永不抛异常，异常路径也返回列表）。"""
    return _EXTRACTOR.extract([{"role": "user", "content": text}])


def _facts(text: str) -> list:
    return [e for e in _entries(text) if e.type == "fact"]


def _sentence(verb: str, quantifier: str, noun: str, digits: str, suffix: str) -> str:
    """复刻 A16 的生成式：`我` + 动词 + 可选量词 + 实词 + 可选数字 + 可选后缀。"""
    return f"我{verb}{quantifier}{noun}{digits}{suffix}"


# ── A16-a）key / value 不得以量词或计量字开头 ────────────────────────────────
@FAST
@given(
    verb=st.sampled_from(FACT_VERBS),
    quantifier=st.sampled_from(QUANTIFIERS),
    noun=st.sampled_from(NOUNS),
    digits=st.sampled_from(DIGITS),
    suffix=st.sampled_from(SUFFIXES),
)
def test_a16_fact_key_never_starts_with_quantifier(verb, quantifier, noun, digits, suffix):
    """它防的是什么：用户画像里出现「个女儿上小学」这种断头 key——它会被当成
    一条独立的用户属性入库，之后注入提示词时模型读到的是一段没有主语的碎片，
    表现为"角色记得用户有女儿，但说不出是什么关系"，且没有任何报错。

    历史事故：`extractors.py:_FACT` 的 `⚠️` 注释
    「量词必须吸收在动词侧，不能留在 value 开头（2026-12-08 实测）：
     `我有个女儿上小学` 会被 `有` 命中，若量词 `个` 落在 value 里，
     抽出的 key 就是 `个女儿上小学`（断头碎片）。实测 7 条画像里 3 条是这类碎片
     （`个女儿上小学` / `一名图书管理员` / `谁吗`）。」

    形式化（`_FACT` 模板覆盖的全域）：
      ① key 的首字符不得是量词/计量字（个/只/条/位/岁/名/件）；
      ② value 同理（value 就是被展示给用户/模型的那句属性值）；
      ③ 每条语句都必须**真的提取出**一条 fact（不许"靠什么都不提取"来满足 ①②）。

    为什么是性质而不是样本：碎片只在"量词紧跟动词 + 后面还有实词"时出现，
    固定用例写 `我养了猫`（无量词）永远绿；而"动词 × 量词 × 实词 × 后缀"
    是几百种组合，人工挑不全。

    域说明：`喜欢`/`叫` 这两个走的是 `_PREFERENCE` / 无名模板，A16 的修复
    只落在 `_FACT` 上——它们的残留碎片见
    `test_a16_residual_fragments_still_leak`（已 xfail，是**另一个**未修缺陷）。
    """
    text = _sentence(verb, quantifier, noun, digits, suffix)
    facts = _facts(text)
    # ③ 必须真的提取到（否则"永远返回空"的实现也能过）
    assert facts, f"{text!r} 未提取到 fact —— 抽取器退化了"
    for entry in facts:
        assert entry.key[0] not in QUANTIFIER_CHARS, (text, entry.key)
        assert entry.value[0] not in QUANTIFIER_CHARS, (text, entry.value)


# ── A16-b）语句里的数字必须留在 key 里（不许被量词/助词吃掉） ────────────────
@FAST
@given(
    verb=st.sampled_from(ALL_VERBS),
    quantifier=st.sampled_from(QUANTIFIERS),
    noun=st.sampled_from(NOUNS),
    digits=st.sampled_from(("32", "7", "2020", "5")),
    suffix=st.sampled_from(SUFFIXES),
)
def test_a16_digits_survive_in_key(verb, quantifier, noun, digits, suffix):
    """它防的是什么：用户说「我今年32岁」，画像里存的却是 key=`岁`——
    年龄这个**唯一的实质信息**丢了，只剩下一个量纲字。之后问"我多大了"，
    画像注入的是一条没有任何信息的属性，模型只能瞎猜；而这一路完全不报错。

    历史事故：`extractors.py:_FACT` 的注释
    「量词剥除：**但必须留住数字**（`我今年32岁` 的数字是核心信息，
     旧写法把 `32` 当量词前缀吞掉，只剩 `岁`）。故只在「量词后面还有实词」时
     才剥…」。

    形式化：输入里出现的数字串必须**逐字**出现在 key 里。

    域说明：实词（noun）非空。`我今年32岁了`（无实词、后缀「岁了」）这一族
    目前仍把数字吞成 `了`——那是未修缺陷，见
    `test_a16_residual_fragments_still_leak`，此处不隐瞒、单独 xfail。

    为什么是性质而不是样本：`32` 与 `32岁` 的差别只在后面有没有字，
    人工用例几乎必然只写「我今年32岁」（正确）而漏掉「我今年32岁了」。
    """
    text = _sentence(verb, quantifier, noun, digits, suffix)
    for entry in _entries(text):
        assert digits in entry.key, (text, entry.type, entry.key)


# ── A16-c）疑问句不是用户属性：必须零提取 ───────────────────────────────────
@FAST
@given(
    verb=st.sampled_from(ALL_VERBS),
    quantifier=st.sampled_from(QUANTIFIERS),
    noun=st.sampled_from(NOUNS),
    digits=st.sampled_from(("", "32")),
    tail=st.sampled_from(QUESTION_TAILS),
)
def test_a16_questions_yield_no_facts(verb, quantifier, noun, digits, tail):
    """它防的是什么：把用户的**提问**当成用户属性存进画像——「你还记得我是谁吗」
    被抽成 key=`谁吗` 的 fact，此后每次注入画像都在告诉模型"用户叫『谁吗』"，
    表现为角色反复答非所问，而且用户完全无法理解为什么会这样。

    历史事故：`extractors.py:_extract_one` 的注释
    「疑问句不是画像（2026-12-08 实测：旧实现把「你还记得我是谁吗」
     抽成 key=`谁吗` 的 fact，作为用户属性存进 profile 命名空间）。
     判据同时看"原句含问号"与"疑问词收尾"——`_TOKEN_SPLIT` 切分后片段可能
     已不带问号」。

    形式化：句尾是 吗/呢/什么/谁/哪/多少 或含 ？/? 的输入，**零条 fact**。

    为什么是性质而不是样本：疑问词集合与"疑问词 + 数字 + 尾字"的组合是交错的，
    固定用例只会写一句「你还记得我是谁吗」；而 `我今年32岁呢` 这类
    "陈述句外壳 + 疑问尾"才是真实对话里最常见的形态。
    """
    text = _sentence(verb, quantifier, noun, digits, tail)
    assert _facts(text) == [], (text, [(e.type, e.key) for e in _entries(text)])


# ── A16-d）REVERSE：正常陈述句必须仍能提取（防"一律拦掉"） ──────────────────
@pytest.mark.parametrize(
    ("text", "expected_key"),
    [
        ("我养了一只猫", "猫"),
        ("我有一只猫", "猫"),
        ("我有只狗", "狗"),
        ("我有个女儿", "女儿"),
        ("我有三个孩子", "孩子"),
        ("我住在北京", "北京"),
        ("我是学生", "学生"),
        ("我今年32岁", "32岁"),
    ],
)
def test_a16_plain_statements_still_extract(text, expected_key):
    """它防的是什么：把量词剥除做成"整句丢弃"——用户明明说了「我养了一只猫」，
    画像却一条都不记（"这个角色记不住我说过的话"，且没有任何日志）。

    历史事故：同 A16。`_FACT` 的修法是"量词吸收进动词组"，不是"含量词就不提取"；
    `docs/` 里记的那三条碎片（`个女儿上小学` / `名图书管理员` / `谁吗`）
    都来自**仍然提取、只是 key 断头**，不是"该提取却没提取"。

    形式化（这是对上面三条断言的 REVERSE 约束）：
      一条合法的 plain 陈述句必须提取出 key 恰好等于实词本体
      —— 因此"永远返回空列表"或"剥量词时顺手把实词一起丢掉"的实现无法通过。
    """
    facts = _facts(text)
    assert facts, f"{text!r} 未提取到 fact —— 抽取器退化成「一律不提取」"
    assert facts[0].key == expected_key, (text, facts[0].key, expected_key)
    assert facts[0].value == expected_key, (text, facts[0].value)


# ── A16-e）三条线上实测形状的直接回归（形状级，非样本级） ────────────────────
@pytest.mark.parametrize(
    ("text", "forbidden_prefix", "forbidden_key", "must_contain"),
    [
        # ① 量词漏到 key 开头：`我有个女儿上小学` → `个女儿上小学`
        ("我有个女儿上小学", "个", None, "女儿"),
        # ② 量词/量纲吃掉数字：`我今年32岁` → `岁`
        ("我今年32岁", None, "岁", "32"),
        # ③ 疑问句被当成属性：`你还记得我是谁吗` → `谁吗`
        ("你还记得我是谁吗", None, None, None),
    ],
)
def test_a16_three_historic_shapes_are_fixed(
    text, forbidden_prefix, forbidden_key, must_contain
):
    """它防的是什么：A16 记录的三条碎片**逐条**回归。上面三条性质断言覆盖的是
    生成域（"动词 × 量词 × 实词 × 后缀"），而这三条是线上**真实出现过**的句子；
    性质测试能抓住同类，但抓不住"某人为了过性质测试而把这三句硬编码进白名单"
    这类作弊——形状级回归把它们钉死。

    历史事故：`extractors.py:_FACT` 的 `⚠️` 注释
    「`我有个女儿上小学` 会被 `有` 命中，若量词 `个` 落在 value 里，抽出的 key
     就是 `个女儿上小学`（断头碎片）。实测 7 条画像里 3 条是这类碎片
     （`个女儿上小学` / `一名图书管理员` / `谁吗`）」；
    `_extract_one` 的「旧实现把「你还记得我是谁吗」抽成 key=`谁吗` 的 fact」。

    形式化：
      ① `我有个女儿上小学` 的 key 不得以量词开头，且必须含实词「女儿」；
      ② `我今年32岁` 的 key 不得是裸量纲「岁」，且必须含数字「32」；
      ③ `你还记得我是谁吗` 必须零提取。
    """
    entries = _entries(text)
    if must_contain is None and forbidden_key is None and forbidden_prefix is None:
        assert entries == [], (text, [(e.type, e.key) for e in entries])
        return
    facts = [e for e in entries if e.type == "fact"]
    assert facts, f"{text!r} 未提取到 fact"
    for entry in facts:
        if forbidden_prefix is not None:
            assert not entry.key.startswith(forbidden_prefix), (text, entry.key)
        if forbidden_key is not None:
            assert entry.key != forbidden_key, (text, entry.key)
    if must_contain is not None:
        assert any(must_contain in e.key for e in facts), (text, [e.key for e in facts])


# ── A16-f）兄弟模板与残余碎片：**已全部修复**（原 xfail，2026-12-10 翻正）────
def test_a16_residual_fragments_are_now_fixed():
    """原先的两族残余碎片现在都被修掉，本条为**正向**回归断言。

    历史：A16 的修复最初只落在 `_FACT` 模板上，另有两族同类碎片残留：
      ① 量词剥除没做进兄弟模板：`我喜欢个猫` → key `个猫`（preference）、
         `我习惯个早起` → key `个早起`（habit）；
      ② 无实词时 `_FACT` 的量词/助词组会把唯一内容吃掉：
         `我今年32岁了` → key `了`（数字丢失）、`我有岁` → key `岁`。
    另一条更隐蔽：`ProfileEntry.key` 有 `min_length=1`，空 key 会抛
    `ValidationError` 被外层 `except Exception` 吞成**整轮降级为空**，
    把同批其它正常条目一起丢掉。

    修法：① 把 `_QUANT` 同时放进 `_PREFERENCE` / `_PREFERENCE_NEG` / `_HABIT`；
    ② `_key_from_value` 拒收"纯量词残片"与"纯虚词残片"（**但保留含数字的 `32岁`**）；
    ③ `_entry` 在 key 为空时返回 `None`，`_add` 跳过它，出口再统一过滤。
    """
    # ① 兄弟模板的量词剥除
    pref = [e for e in _entries("我喜欢个猫") if e.type == "preference"]
    assert pref and pref[0].key == "猫", [e.key for e in pref]
    hab = [e for e in _entries("我习惯个早起") if e.type == "habit"]
    assert hab and hab[0].key == "早起", [e.key for e in hab]
    # ② 无实词时不得产出断头 key（拒收优于存脏 key）
    assert _facts("我今年32岁了") == [], [e.key for e in _facts("我今年32岁了")]
    assert _facts("我有岁") == [], [e.key for e in _facts("我有岁")]
    assert _facts("我有的") == [], [e.key for e in _facts("我有的")]
    # ③ 但**含数字的实义片段必须保留**（否则用户年龄会被整条丢掉）
    facts_age = _facts("我今年32岁")
    assert facts_age and facts_age[0].key == "32岁", [e.key for e in facts_age]
    # ④ 任何 key 都非空（ProfileEntry 的 min_length=1 契约）
    for text in ("我喜欢个猫", "我习惯个早起", "我今年32岁了", "我有的", "我住在上海"):
        for e in _entries(text):
            assert e.key, (text, e.type)


# ══════════════════════════════════════════════════════════════════════════
# D09：生成器被提前放弃时，`last_stats` 必须是**本轮**的数字且标明不完整
# ══════════════════════════════════════════════════════════════════════════
#: 每段"引擎自报推理耗时"。两轮用**不同**的值，才能区分"本轮的 7ms"与
#: "上一轮残留的 1000ms"——用相同值会让陈旧数字与新鲜数字无法分辨（测试失效）。
MS_PREVIOUS_RUN = 1000
MS_CURRENT_RUN = 7

#: 造句子用的字池（每段一个不同字，避免队列按文本合并掩盖段数）。
_CHARS = "甲乙丙丁戊己庚辛壬癸子丑寅卯辰巳午未申酉戌亥"


def _text_of(n_segments: int, offset: int = 0) -> str:
    """n 段文本（每段以「。」结尾，`segment_by_sentence=True` 会切成 n 段）。"""
    return "".join(_CHARS[(offset + i) % len(_CHARS)] + "。" for i in range(n_segments))


def _stream(text: str):
    """把文本拆成逐字符的异步流（模拟 LLM 增量输出）。"""

    async def gen():
        for ch in text:
            yield ch

    return gen()


def _pipeline(ms_store: dict) -> SpeechPipeline:
    """极简假 pipeline：不联网、不合成真音频，只用固定毫秒数回报。

    `synth_fn` 从可变 dict 读耗时，于是同一条 pipeline 可以在两轮之间
    "换一个引擎速度"——这正是复现 D09（陈旧数字）所需的形状。
    """

    async def synth(text: str) -> SynthResult:
        await asyncio.sleep(0)
        return SynthResult(
            audio=b"\x00\x00\x00\x00",
            media_type="audio/mpeg",
            engine="edge",
            voice_id="fake-voice",
            params={},
            elapsed_ms=ms_store["ms"],
        )

    return SpeechPipeline(
        queue=SynthesisQueue(slots=1, max_depth=8),
        synth_fn=synth,
        segment_by_sentence=True,
        engine_fingerprint=lambda: "edge",
    )


async def _consume_fully(pipeline: SpeechPipeline, text: str) -> int:
    """完整消费（正常路径：用户听完这一轮）。"""
    n = 0
    async for _chunk in pipeline.speak(_stream(text)):
        n += 1
    return n


async def _consume_then_abandon(pipeline: SpeechPipeline, text: str, k: int) -> int:
    """消费 k 段后 `break` 并 `aclose()` —— 复刻 SSE 断开 / 前端关页面。"""
    agen = pipeline.speak(_stream(text))
    seen = 0
    async for _chunk in agen:
        seen += 1
        if seen >= k:
            break
    await agen.aclose()  # 生成器被提前关闭 → GeneratorExit 进 finally
    return seen


# ── D09-a）提前 break：统计必须是本轮的，且标明"不完整" ────────────────────
@FAST
@given(n_segments=st.integers(min_value=3, max_value=8), data=st.data())
def test_d09_abandoned_run_reports_current_run_and_marks_partial(n_segments, data):
    """它防的是什么：**面板上显示的是一组"完全合情合理但是错的"耗时**。
    用户点了停止 / 关了页面之后再问一句，面板里的「排队耗时 / 三段耗时」
    其实是**上一句**的数字：数字合理、来源真实、看不出破绽，于是任何
    "语音为什么慢"的排查都会照着错误的数字走。

    历史事故：`voice/pipeline.py:speak` 的 docstring
    「SSE 断开、前端关页面、`async for` 提前 `break` 时，Python 会往生成器里抛
     `GeneratorExit`。此时队列槽位由 `SynthesisQueue.submit` 自己的 finally 归还
     （已验证 inflight/sem 都归零），但 `self.last_stats` 若只在函数尾部赋值，
     就会**保留上一次调用的数字**——面板上表现为"排队耗时/三段耗时突然跳回上一句
     的"，而且看起来毫无破绽（数字合理、来源真实）。所以用 try/finally 落盘：
     中途放弃时至少 stats 反映"这次只出了几块"，`notes` 里写明是被放弃的。」

    形式化（跑一轮"慢引擎"→ 中途放弃"快引擎"那轮，两轮每段耗时不同）：
      ① `chunks == k`（本轮的块数，不是上一轮的 n）；
      ② `synth_ms == k × 本轮单段耗时`（数字来自本轮，不是上一轮的
         `MS_PREVIOUS_RUN`——用不同值才能把"陈旧"与"新鲜"区分开）；
      ③ `notes` 非空（标明不完整），且带有 `k/total` 的段数信息；
      ④ `cancelled` / `refused` 均为 False（这不是用户叫停，也不是背压）；
      ⑤ 之后完整消费一轮 ⇒ 统计切回那一轮且**不被**打上残留标记（REVERSE，
         见下一条测试）。

    为什么是性质而不是样本：陈旧只在"上一轮存在 + 本轮被提前放弃"时显形。
    固定用例（只跑一次、且跑完）永远绿；必须让两轮耗时不同才看得出串味。
    """
    k = data.draw(st.integers(min_value=1, max_value=n_segments - 1))
    ms = {"ms": MS_PREVIOUS_RUN}
    pipeline = _pipeline(ms)

    # 先制造"上一轮"：慢引擎、完整消费
    assert asyncio.run(_consume_fully(pipeline, _text_of(n_segments, 0))) == n_segments
    previous = pipeline.last_stats
    assert previous.synth_ms == n_segments * MS_PREVIOUS_RUN
    assert previous.notes == []

    # 本轮：换快引擎，消费 k 段后放弃
    ms["ms"] = MS_CURRENT_RUN
    total = n_segments + 3
    got = asyncio.run(_consume_then_abandon(pipeline, _text_of(total, 5), k))
    stats = pipeline.last_stats

    assert got == k, (got, k)
    # ① 块数是本轮的
    assert stats.chunks == k, (n_segments, k, stats.chunks)
    # ② 耗时是本轮的（不是上一轮残留）
    assert stats.synth_ms == k * MS_CURRENT_RUN, (n_segments, k, stats.synth_ms)
    assert stats.synth_ms != previous.synth_ms, "stats 仍停在上一轮（D09 复发）"
    assert stats is not previous, "last_stats 未被本轮覆盖（D09 复发）"
    # ③ 标明不完整，并给出段数
    assert stats.notes, (n_segments, k, stats.as_dict())
    assert f"{k}/{total}" in " ".join(stats.notes), stats.notes
    # ④ 不是叫停、不是背压
    assert stats.cancelled is False, stats.as_dict()
    assert stats.refused is False, stats.as_dict()


# ── D09-b）REVERSE：完整消费的一轮不得被标记为不完整 ────────────────────────
@FAST
@given(n_segments=st.integers(min_value=1, max_value=8))
def test_d09_completed_run_is_not_marked_incomplete(n_segments):
    """它防的是什么：把 `notes` 写成"只要走了 finally 就加一条"——那样**每一轮**
    正常播放都被标成"调用方提前结束"，面板上全是假告警，真问题（确实被中断的
    那一轮）反而淹没在噪声里。

    历史事故：同 D09。修法里的判据是有条件的：
    `if stats.chunks < total and not stats.notes:` 才补
    `f"调用方提前结束（{stats.chunks}/{total} 段）"` —— 完整消费时
    `chunks == total`，既不补 note 也不该被覆盖成别的状态。

    形式化（REVERSE 约束）：
      ① 完整消费 n 段 ⇒ `chunks == n`；
      ② `notes == []`（没有"提前结束"之类的假标记）；
      ③ `synth_ms == n × 单段耗时`（数字对得上，不是别的轮次）；
      ④ `cancelled` / `refused` 均为 False。

    为什么必须有这条：只断言"被中断 ⇒ 有 note"的话，一个
    "永远加 note" 的实现照样通过 —— 那会把"中断"这个信号彻底废掉。
    """
    ms = {"ms": MS_CURRENT_RUN}
    pipeline = _pipeline(ms)
    got = asyncio.run(_consume_fully(pipeline, _text_of(n_segments)))
    stats = pipeline.last_stats

    assert got == n_segments
    assert stats.chunks == n_segments
    assert stats.notes == [], stats.as_dict()
    assert stats.synth_ms == n_segments * MS_CURRENT_RUN, stats.as_dict()
    assert stats.cancelled is False
    assert stats.refused is False


# ══════════════════════════════════════════════════════════════════════════
# G4：生日与纪念日不得坍缩成同一个去重键（本轮发现的**未修**缺陷，xfail）
# ══════════════════════════════════════════════════════════════════════════
DATE_VALUES = ("5月1日", "10月1日", "12月25日", "6月1日", "3月8日", "2020-05-01", "1999-12-31")
BIRTHDAY_TEMPLATES = ("我生日是{0}", "我的生日在{0}", "我生日{0}")
ANNIVERSARY_TEMPLATES = ("我纪念日是{0}", "我的纪念日是{0}", "纪念日{0}")


def _date_entries(text: str) -> list:
    """该句提取出的全部 important_date 条目。"""
    return [e for e in _entries(text) if e.type == "important_date"]


def test_g4_birthday_and_anniversary_have_distinct_keys():
    """它防的是什么：两种**语义不同**的重要日期挤进同一个去重键，于是后写的那条
    把先写的**静默覆盖**掉（`versions+1`、旧值进 history，用户视角是"我的生日
    被改成了纪念日"），并且提醒文案把纪念日叫成「生日」。

    历史事故（本轮读源码发现，尚未修复）：`extractors.py` 的
    `_date_key` 写着
    `return "生日" if "生日" in value or re.match(<数字开头>, value) else "纪念日"`，
    注释/意图显然是"纪念日 → 纪念日"，但 `_DATE` 的 `value` 组只捕获
    `\\d{1,2}月\\d{1,2}日 | \\d{4}-\\d{1,2}-\\d{1,2}`，永远以数字开头 ⇒
    条件恒为真 ⇒ `"纪念日"` 分支是死代码。

    形式化（双向，防止"一律返回纪念日"也能通过）：
      ① 同一日期值下，生日句与纪念日句的 `dedup_key` 必须不同（不互相覆盖）；
      ② 生日句的 key 必须仍是「生日」（锁住已经正确的那一半）；
      ③ 纪念日句的 key 必须是「纪念日」。

    为什么是性质而不是样本：`_date_key` 的输入来自正则的捕获组，
    只有把"模板 × 日期形态"这一组组合都跑一遍，才能证明那个 else 分支
    对**任意**输入都不可达（而不是某个日期恰好落进去）。
    """
    for value in DATE_VALUES:
        for birth_tpl in BIRTHDAY_TEMPLATES:
            birth = birth_tpl.format(value)
            birth_entries = _date_entries(birth)
            assert birth_entries, birth
            # ② 生日仍然是生日
            assert birth_entries[0].dedup_key == "important_date:生日", birth
            for anniv_tpl in ANNIVERSARY_TEMPLATES:
                anniv = anniv_tpl.format(value)
                anniv_entries = _date_entries(anniv)
                assert anniv_entries, anniv
                # ③ 纪念日必须是纪念日（当前失败：也是「生日」）
                assert anniv_entries[0].key == "纪念日", (anniv, anniv_entries[0].key)
                # ① 两者不得同键（否则静默覆盖）
                assert anniv_entries[0].dedup_key != birth_entries[0].dedup_key, (
                    anniv,
                    birth,
                    anniv_entries[0].dedup_key,
                )

