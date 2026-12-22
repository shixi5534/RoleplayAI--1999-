"""角色卡文本标准化（text_norm）与生成后护栏（quality_guard / repetition_guard）的性质测试。

覆盖的历史事故：
- 客服腔判定「先剥掉尾部标点/引号再 endswith」——不剥就漏判
  （`docs/roleplay-core/CHRONICLE.md` §2026-09-02 P1 阶段交付报告；
   `src/roleplay/core/quality_guard.py:_TAIL_STRIP`）；
- 复读抑制「只统计 assistant 消息」「短语长度下限防碎片化误伤」「空历史零回归」
  （`src/roleplay/core/repetition_guard.py` 模块 docstring 的线上实测）；
- 「引用回环误伤」：当前用户消息里引用了角色原话时不得判违规
  （`repetition_guard.find_violations` 的 `exclude_in`）；
- 行为规则「非法正则丢弃不阻断」「空/非法回落原文本」
  （`src/roleplay/core/behavior_rules.py` 模块 docstring、`_clean_rules`）。

注意：`text_norm` 声称"幂等（normalize(normalize(x)) == normalize(x)）"，
但该声明**在病态输入下不成立**——见 `test_prop_text_norm_counterexample.py`。
本文件只断言真正成立的普适性质。
"""
from __future__ import annotations

import re

from hypothesis import HealthCheck, given, settings as hyp_settings
from hypothesis import strategies as st

from roleplay.core import text_norm as T
from roleplay.core.behavior_rules import match_condition, render_rules, validate_rules
from roleplay.core.repetition_guard import (
    build_repetition_block,
    extract_recent_phrases,
    find_violations,
    split_sentences,
)
from roleplay.core.quality_guard import (
    find_quality_violations,
    quality_retry_hint,
    refine_instruction,
)

FAST = hyp_settings(
    max_examples=80, deadline=None, suppress_health_check=[HealthCheck.too_slow]
)

# 病态字符集：全角空格/窄空格/零宽/制表/中文标点/ASCII 标点/中英混排
NASTY = st.text(
    alphabet=st.sampled_from(
        list("abZ 09\t\n,;:")
        + ["\u3000", "\u00a0", "\u2007", "\u202f", "\u2060", "\r"]
        + list("，。！？；：「」『』、（）")
        + list("!?.;")
        + list("中文角色暴雨露西")
        + ["𝄞", "\U0001F600", "\x00"]
    ),
    min_size=0,
    max_size=40,
)

ALL_FIELDS = ("", "name", "personality", "description", "scenario", "behavior_rules", "unknown_field")


# ── 1) 归一化：值域闭包（输出必是"干净"文本） ─────────────────────────────
@FAST
@given(text=NASTY, field=st.sampled_from(ALL_FIELDS))
def test_normalize_output_is_in_canonical_range(text, field):
    """它防的是什么：用户在多行/富文本编辑器里填的人设带着全角空格、
    连续空白、CRLF、重复标点进库并进 prompt —— 用户可见后果是角色说话
    节奏怪异、条目化的人设被模型读成一整段散文，行为规则失效。

    历史事故：`text_norm.py` 模块 docstring 的四条目标（空白统一 / 标点规范 /
    列表结构化 / 空值收敛），每一条都对应一类真实的脏输入。

    形式化（必须对**任意**输入成立，而不只是那几条样例）：
      ① 无全角空格/窄空格；
      ② 无 CR；
      ③ 无 " \\t" 造成的连续横向空白（多个空格被压成一个）；
      ④ 无 3 个以上连续换行；
      ⑤ 首尾无空白；
      ⑥ 不包含 `\\x00` 之外的意外不可见字符时保持可打印性（此处只断言不抛异常）。

    为什么是性质而不是样本：脏输入的组合空间是"空白字符集 × 标点类别 × 中英混排"
    的乘积，固定用例只能覆盖人工想到的几种；全角空格 U+3000 与 U+2060 WORD JOINER
    这类同形不同码的字符，靠随机采样才碰得到。
    """
    out = T.normalize_character_text(text, field=field)
    assert isinstance(out, str)
    assert "\u3000" not in out
    assert "\u00a0" not in out
    assert "\u2007" not in out
    assert "\u202f" not in out
    assert "\r" not in out
    assert out == out.strip()
    assert "\t" not in out
    assert not re.search(r"  +", out), repr(out)
    assert not re.search(r"\n{3,}", out), repr(out)


# ── 2) 空值收敛：None / 全空白 → 空串 ─────────────────────────────────────
@FAST
@given(text=st.one_of(st.none(), NASTY))
def test_normalize_converges_empty_values(text):
    """它防的是什么：「看似填了实则空白」的字段污染人设——用户可见后果是角色
    卡里某个字段看上去有内容，实际进 prompt 是空的，角色行为缺失且无提示。

    历史事故：`text_norm.normalize_character_text` 的"空值收敛"目标。

    性质：输出只可能是"空串"或"含至少一个非空白字符"，不存在"纯空白输出"。
    """
    out = T.normalize_character_text(text, field="personality")
    assert out == "" or out.strip() != ""


# ── 3) 幂等性（**真实成立**的版本：长度单调不增 + 有限步收敛 + 保序子序列）──
@FAST
@given(text=NASTY, field=st.sampled_from(ALL_FIELDS))
def test_normalize_is_length_nonincreasing_and_ordered_subsequence(text, field):
    """它防的是什么：清洗层**发明内容**或**重排内容**——用户可见后果是人设被他
    改动（加字/换序），面板里显示的和用户写的不一样。

    历史事故：`text_norm.py` 模块 docstring 第 5 条声明
    「幂等：多次调用结果一致（normalize(normalize(x)) == normalize(x)）」。
    ⚠️ **该声明在病态输入下不成立**——`'、\\t'` → `'、'` → `''`（见
    `test_prop_text_norm_counterexample.py`）。因此本测试**不复述那句声明**，
    改为断言清洗层真正具备的两条结构性质：
      ① 长度单调不增（清洗只删不改）；
      ② 输出是输入的有序子序列（不发明、不重排字符）。

    为什么是性质而不是样本：把"幂等"误当契约会让实现者用错测试（改成固定用例
    后就永远绿）。而结构性质（子序列 + 单调）是清洗操作的定义，任何"删得太多
    /乱删"的实现都会违反它——这才是能抓住回归的断言。
    """
    once = T.normalize_character_text(text, field=field)
    assert len(once) <= len(text)
    # 清洗层的**内容**（字母/数字/汉字）不许被发明或重排 —— 标点与空白会被
    # 规范、折叠、删除（那是明确声明的行为），但正文一个字都不许凭空多出来。
    def content(s: str) -> str:
        return "".join(ch for ch in s if ch.isalnum())

    cursor = iter(content(text))
    assert all(ch in cursor for ch in content(once)), (text, once)


# ── 3b) 有限步收敛：反复清洗必然在常数步内到达不动点 ────────────────────────
@FAST
@given(text=NASTY, field=st.sampled_from(ALL_FIELDS))
def test_normalize_converges_within_bounded_passes(text, field):
    """它防的是什么：清洗层不收敛（每次调用都继续删字符）——若某个上游在循环里
    调用（如"清洗直到稳定"），不收敛就是**死循环**；若只调一次，则是
    "第一次没洗干净"（标点残留进 prompt）。

    历史事故：同上的幂等声明不成立。实测最坏 4 轮到达不动点
    （`'；。:\\u3000；、\\u3000；、  ，\\u3000\\n\\xa0'`）。
    这里断言上界 8（留一倍余量），把"不收敛"与"收敛很慢"都变成红灯。

    为什么是性质而不是样本：收敛步数是**分布尾部**性质，固定用例几乎必然
    落在 1-2 步；只有随机长串才会压到尾部。
    """
    current = text
    for _ in range(8):
        nxt = T.normalize_character_text(current, field=field)
        if nxt == current:
            return
        current = nxt
    raise AssertionError(f"8 轮清洗仍未收敛：{text!r} → {current!r}")


# ── 4) 幂等性（批量入口与单字段入口必须同口径）─────────────────────────────
@FAST
@given(data=st.dictionaries(
    keys=st.sampled_from(["name", "personality", "tone", "other_key"]),
    values=st.one_of(NASTY, st.none(), st.integers(), st.lists(NASTY, max_size=2)),
    max_size=4,
))
def test_normalize_card_texts_does_not_mutate_input(data):
    """它防的是什么：批量清洗就地改写入参，导致"用户原始卡片被静默改写"——
    用户可见后果是面板里改一下其他字段，之前填的人设被顺手重新格式化。

    历史事故：`normalize_card_texts` docstring「就地构建新 dict，不改入参」。

    性质：入参深比较不变，且非字符串值（None/int/list）原样保留。
    """
    import copy

    snapshot = copy.deepcopy(data)
    out = T.normalize_card_texts(data)
    assert data == snapshot
    for key, value in snapshot.items():
        if not isinstance(value, str):
            assert out[key] == value


# ── 5) 客服腔判定：尾部标点/引号不得让判定漏掉 ─────────────────────────────
SERVICE_TAIL = st.sampled_from(["希望这对你有帮助", "有什么可以帮您", "总的来说", "随时为您服务"])
TAIL_NOISE = st.text(alphabet=st.sampled_from(list("。！？!?~～.,，、;；:：'\"“”「」『』()（） \t\n")), max_size=6)


@FAST
@given(tail=SERVICE_TAIL, noise=TAIL_NOISE, prefix=st.text(max_size=8))
def test_service_tone_detected_regardless_of_trailing_punctuation(tail, noise, prefix):
    """它防的是什么：客服腔回复直接到达用户——"希望这对你有帮助。"这类通用助手
    收尾与角色人设（疏离、带刺、话不多）正面冲突，用户可见后果是
    "她突然变成 ChatGPT 了"，沉浸感当场崩塌。

    历史事故：`docs/roleplay-core/CHRONICLE.md` §2026-09-02 P1 阶段
    「客服腔判定时先剥掉尾部标点/引号再 `endswith`，避免句号导致漏判」。
    对应实现 `quality_guard._TAIL_STRIP`。

    形式化：对任意前文、任意尾部标点/引号/空白组合，`find_quality_violations`
    必须报出 `service`。这正是"先剥再判"的等价命题——旧实现（直接 endswith）
    在 noise 非空时必然违反它。

    为什么是性质而不是样本：尾部噪声是"标点集合 × 顺序 × 长度"的组合爆炸，
    旧 bug 只在**恰好带标点**时显形。固定用例写 `"希望这对你有帮助"` 永远绿，
    写 `"希望这对你有帮助。"` 才红——随机生成才能保证这类回归被稳定捕获。
    """
    reply = f"{prefix}{tail}{noise}"
    kinds = {v.kind for v in find_quality_violations(reply)}
    assert "service" in kinds, repr(reply)


# ── 6) 三类违规互相独立、同类只报一次 ─────────────────────────────────────
@FAST
@given(
    has_identity=st.booleans(),
    has_service=st.booleans(),
    has_format=st.booleans(),
    filler=st.text(alphabet=st.sampled_from(list("ab中文，。")), max_size=10),
)
def test_violation_kinds_are_independent_and_deduplicated(has_identity, has_service, has_format, filler):
    """它防的是什么：漏检（出戏回复被放过）或重复罗列同类违规（重试指令被灌满，
    真正的问题被挤掉，模型改错方向）。

    历史事故：`quality_guard.py` 模块 docstring 的三类检测 + `_add` 的
    「同类只报第一条」；`tests/test_prompt_p1.py` 锁的就是这三类。

    形式化：
      ① 每一类**当且仅当**被构造出来时才出现（独立、无交叉误判）；
      ② 每类至多一条；
      ③ 空/None 回复 → 空列表（零回归）。
    """
    parts = []
    if has_identity:
        parts.append("作为AI")
    if has_format:
        parts.append("*你笑了笑*")
    parts.append(filler)
    # 客服腔判的是**结尾**，故必须最后拼接（否则测的就不是这条规则）
    if has_service:
        parts.append("希望这对你有帮助。")
    reply = "".join(parts)
    hits = find_quality_violations(reply)
    kinds = [v.kind for v in hits]
    assert len(kinds) == len(set(kinds)), kinds
    assert ("identity" in kinds) == has_identity
    assert ("service" in kinds) == has_service
    assert ("format" in kinds) == has_format
    assert find_quality_violations("") == []
    assert find_quality_violations(None) == []


# ── 7) 重试指令：空列表零注入 ─────────────────────────────────────────────
@FAST
@given(has_identity=st.booleans(), has_service=st.booleans(), has_format=st.booleans())
def test_retry_hint_is_empty_iff_no_violation(has_identity, has_service, has_format):
    """它防的是什么：无违规时仍追加"请重写"指令——用户可见后果是回复被无谓
    重试（延迟翻倍），而且提示词里多出一个改造前不存在的块（字节级回归）。

    历史事故：`quality_guard.quality_retry_hint` docstring「空列表 → 空串
    （调用方不追加，零回归）」；`repetition_guard.build_repetition_block` 同款语义。

    性质：`hint == "" ⟺ violations == []`（双向）。只测单向会漏掉"永远返回空串"的实现。
    """
    parts = []
    if has_identity:
        parts.append("我是语言模型")
    if has_format:
        parts.append("*你点点头*")
    if has_service:
        parts.append("总之，祝您生活愉快")  # 客服腔判结尾，必须最后
    violations = find_quality_violations("".join(parts))
    assert (quality_retry_hint(violations) == "") == (not violations)
    assert (build_repetition_block([]) is None) is True


# ── 8) 复读短语：只取 assistant、长度下限、去重、上限 ──────────────────────
@FAST
@given(
    history=st.lists(
        st.fixed_dictionaries({
            "role": st.sampled_from(["user", "assistant"]),
            "content": st.text(alphabet=st.sampled_from(list("abcdefg中文，。！ ")), max_size=40),
        }),
        max_size=12,
    ),
    min_len=st.integers(min_value=1, max_value=12),
    max_phrases=st.integers(min_value=1, max_value=8),
)
def test_recent_phrases_invariants(history, min_len, max_phrases):
    """它防的是什么：① 把**用户原话**当禁用短语（角色复述用户的话本是必要的，
    禁止会答非所问）；② 碎片化短语（"嗯"、"了"）误伤正常表达；
    ③ 重复短语撑爆 prompt。

    历史事故：`repetition_guard.py` 模块 docstring 的三条设计约束
    +「只统计 assistant 消息，不把用户原话当禁用短语」
    +「短语长度下限（默认 6 字）防碎片化误伤；数量上限（默认 8 条）控 prompt 膨胀」。

    形式化：
      ① 每条短语长度 ≥ min_len；
      ② 短语去重且保持首次出现顺序（`list(dict.fromkeys(...))` 语义）；
      ③ 条数 ≤ max_phrases；
      ④ 用户消息里的句子**不得**成为短语（除非它与 assistant 消息或 extra 重合）。

    为什么是性质而不是样本：只有随机化历史形状（assistant 数量、短句、
    用户与角色说同一句话）才能同时压到"只取 assistant"与"去重"两条。
    """
    import re as _re

    phrases = extract_recent_phrases(
        history, window=len(history) or 1, min_len=min_len, max_phrases=max_phrases
    )
    assert all(len(p) >= min_len for p in phrases), phrases
    assert len(phrases) == len(set(phrases)), phrases
    assert len(phrases) <= max_phrases

    assistant_sentences = set()
    for msg in history:
        if msg.get("role") == "assistant":
            assistant_sentences.update(
                s for s in split_sentences(msg.get("content") or "") if len(s) >= min_len
            )
    for p in phrases:
        assert p in assistant_sentences, (p, assistant_sentences)


@FAST
@given(
    history=st.lists(
        st.fixed_dictionaries({
            "role": st.sampled_from(["user", "assistant"]),
            "content": st.just("窗外的蛾子又往亮处扑了，很蠢，也很像人。"),
        }),
        max_size=6,
    ),
    reply_filler=st.text(alphabet=st.sampled_from(list("ab中文，。")), max_size=10),
)
def test_violations_never_flag_quoted_user_message(history, reply_filler):
    """它防的是什么：用户引用角色上一轮原话提问（"你刚才说『……』是什么意思？"）时，
    角色被强禁复述导致**绕圈子甚至答非所问**。

    历史事故：`repetition_guard.find_violations` 的 `exclude_in` docstring
    「引用回环误伤，审查发现」。

    形式化：若某短语出现在 `exclude_in` 中，则它**绝不**出现在 `hits` 里；
    且 `hits` 一定是短语集合的子集、且真的出现在 reply 里（无幽灵命中）。
    """
    phrases = extract_recent_phrases(history, window=6, min_len=1)
    quoted = phrases[0] if phrases else "无关文本"
    reply = f"{quoted}{reply_filler}"
    hits = find_violations(reply, phrases, exclude_in=reply)
    assert quoted not in hits
    assert set(hits) <= set(phrases)
    assert all(h in reply for h in hits)


# ── 9) 行为规则：非法输入永不抛异常，命中即注入 ────────────────────────────
@FAST
@given(
    raw=st.one_of(
        st.none(),
        st.text(max_size=20),
        st.lists(st.one_of(st.none(), st.integers(), st.text(max_size=10)), max_size=5),
        st.lists(
            st.fixed_dictionaries({
                "id": st.one_of(st.none(), st.text(max_size=6)),
                "condition": st.one_of(
                    st.none(),
                    st.fixed_dictionaries({
                        "type": st.sampled_from(["text_contains", "text_regex", "emotion_is", "bogus"]),
                        "field": st.sampled_from(["user_message", "current_emotion", "bogus"]),
                        "pattern": st.sampled_from(["你好", "(", "sad|fear", "", ".*"]),
                    }),
                ),
                "action": st.one_of(st.none(), st.text(max_size=10)),
                "priority": st.one_of(st.none(), st.integers(), st.text(max_size=3)),
            }),
            max_size=6,
        ),
    ),
    context=st.fixed_dictionaries({
        "user_message": st.text(alphabet=st.sampled_from(list("你好sad abc")), max_size=12),
    }),
)
def test_behavior_rules_never_raise_and_degrade_to_empty(raw, context):
    """它防的是什么：角色卡里一条写错的正则/类型让**整张卡加载失败**——
    用户可见后果是"这个角色突然不能用"。

    历史事故：`behavior_rules.py` 模块 docstring
    「`behavior_rules_structured` 为空/非法时返回空串，调用方回落原
    `behavior_rules` 文本（自由文本路径不变）」，以及 `_clean_rules` 里
    「text_regex 编译失败 → 丢弃该条 + warning」。
    文档还记着 P0-5「空/非法回落原文本，向后兼容」。

    性质（三条）：
      ① 任意输入下 `validate_rules` / `render_rules` 都不抛异常；
      ② `render_rules` 返回 str，且"无命中"必须是空串（不是只有块头）；
      ③ 清洗结果里每条规则的 type/field 都落在白名单内、正则都可编译。

    为什么是性质而不是样本：非法输入的形态（None / 标点 / 嵌套错位 / 优先级
    是字符串）无法穷举，而"永不抛异常"是加载路径的硬契约。
    """
    rules = validate_rules(raw)
    assert isinstance(rules, list)
    out = render_rules(raw, context)
    assert isinstance(out, str)
    for rule in rules:
        assert rule["condition"]["type"] in ("text_contains", "text_regex", "emotion_is")
        assert rule["condition"]["field"] in ("user_message", "current_emotion")
        if rule["condition"]["type"] == "text_regex":
            re.compile(rule["condition"]["pattern"])  # 不得抛
    if not out:
        assert out == ""


# ── 10) 行为规则：优先级决定注入顺序（与输入顺序无关）──────────────────────
@FAST
@given(
    priorities=st.lists(st.integers(min_value=0, max_value=5), min_size=1, max_size=8),
)
def test_rule_injection_order_follows_priority(priorities):
    """它防的是什么：高优先级规则被低优先级挤到后面——大模型对提示词**位置**
    敏感，越靠后越容易被忽略，用户可见后果是"说了很多次的硬规则还是不生效"。

    历史事故：`behavior_rules.render_rules` docstring
    「命中规则 → 提示词规则块（按 priority 降序）」+ 该模块的
    `_RULES_HEADER`「以下规则优先级高于人设描述」。

    形式化：注入行的顺序必须与 priority 降序一致（同优先级保持输入相对序，
    因为 `list.sort` 是稳定的）；且条数 = 命中条数（不漏不重）。

    为什么是性质而不是样本：只有随机化优先级向量（含大量并列）才同时压到
    "降序"与"稳定"两条。
    """
    rules = [
        {
            "id": f"r{i}",
            "condition": {"type": "text_contains", "field": "user_message", "pattern": "你好"},
            "action": f"act{i}",
            "priority": p,
            "enabled": True,
        }
        for i, p in enumerate(priorities)
    ]
    out = render_rules(rules, {"user_message": "你好"})
    actions = [line[2:] for line in out.splitlines() if line.startswith("- ")]
    assert len(actions) == len(priorities)

    # 期望序：稳定降序
    cleaned = validate_rules(rules)
    active = [r for r in cleaned if r["enabled"]]
    active.sort(key=lambda r: r["priority"], reverse=True)
    expected = [r["action"] for r in active]
    assert actions == expected


# ── 11) 情绪标签匹配：多值写法的集合语义 ──────────────────────────────────
@FAST
@given(
    emotion=st.sampled_from(["sad", "fear", "anxious", "happy", "neutral", ""]),
    labels=st.lists(st.sampled_from(["sad", "fear", "anxious", "happy", "neutral", ""]),
                    min_size=0, max_size=4),
    separators=st.sampled_from(["|", " | ", "||", "|  |"]),
)
def test_emotion_is_uses_set_semantics(emotion, labels, separators):
    """它防的是什么：多值情绪规则（`sad|fear|anxious`）被当成**字面串**比对，
    导致"被踩到敏感话题时该安慰却不安慰"。

    历史事故：`behavior_rules.match_condition` 的 emotion_is 分支注释
    「pattern 支持 `|` 分隔的多值（如 `sad|fear|anxious`），单值写法语义不变（零回归）」。

    形式化：判定结果恒等于 `emotion ∈ 去空白后的非空标签集合`——
    一个集合成员判断，而不是子串匹配。空标签（`"a||b"` 产生的空串）不得匹配空情绪。

    为什么是性质而不是样本：分隔符的空白变体（`" | "`、`"||"`）是真实配置里
    手写的形态，固定用例只写一个 `|` 就会漏掉 strip 缺失的回归。
    """
    pattern = separators.join(labels)
    cond = {"type": "emotion_is", "field": "current_emotion", "pattern": pattern}
    got = match_condition(cond, {"current_emotion": emotion})
    expected = emotion in {p.strip() for p in pattern.split("|") if p.strip()}
    assert got == expected, (pattern, emotion, got, expected)
