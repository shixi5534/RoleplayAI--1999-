"""实体名/别名/graph 归一化的性质测试。

覆盖的历史事故：
- 「全角形漏网」：`is_noise_entity("???")` → True 但 `is_noise_entity("？？？")` → False
  ——旧实现只在比对噪声表时归一，**标点正则仍看原串**；
  后果：compendium 正典里作为未具名说话人占位符的「？？？」被抽成别名，
  任何「？？？」查询都会点火（负样本护栏实测新增 1 条离题注入）
  （`src/roleplay/core/knowledge/plot_graph.py:329`）；
- 「别名完全绕过建图期过滤」：实体 `Shamane` 挂着别名 `me`、`Calabona` 挂着 `I`
  ⇒ "tell me a joke" 命中种子 Shamane → 注入 8 块无关剧情
  （`plot_graph.is_pronoun_or_filler` 的「实测踩到的真缺陷」）；
- 「`_coerce_aliases` 对字符串 value 逐字符迭代」⇒ `["m","a","d","a","m"]`
  这种单字符"别名"污染别名索引并抢占正牌实体的链接
  （`plot_graph._coerce_aliases` 的「实测踩过」）；
- 「裸泛称 alias 污染实体链」（commit `7daf657`「剥除 17 个裸泛称 alias
  消除实体链污染」）；
- 「`组织·成员角色` 构造被当全名合并」⇒ 「重塑之手」（敌对组织）与其**杂兵**
  「重塑·信徒」被合并成同一实体（`compendium_rag/graph_store.py:GENERIC_ROLE_SUFFIX`）；
- 「`canonical_pick` 只按含分隔符+长度排序」⇒ 「重塑之手」（出现 37 次）被选成
  「重塑·信徒」（杂兵标签）（`graph_store.canonical_pick` docstring）；
- 「`tokenize("暴。雨")` 返回 `['暴','雨','暴雨']`——`zip(cjk, cjk[1:])` 在
  **扁平化后的 CJK 序列**上拼二元组，把不相邻的字拼成假词元」
  （`plot_corpus.tokenize` 的 P4 缺陷修复注释）；
- 「BM25 分词旧实现 buf 从未被填充导致英文被拆成单字母」
  （`core/text_algo.py` 模块 docstring）；
- 「向量维度不一致时按 min(len) 截断点积却用全量范数归一化，
  会**静默**返回无意义分数」（`vector_store._cosine` 注释）。
"""
from __future__ import annotations

import math

import pytest
from hypothesis import HealthCheck, given, settings as hyp_settings
from hypothesis import strategies as st

from compendium_rag.graph_store import (
    GENERIC_ROLE_SUFFIX,
    canonical_pick,
)
from roleplay.core.knowledge.graph_store import norm_name
from roleplay.core.knowledge.plot_corpus import tokenize as plot_tokenize
from roleplay.core.knowledge.plot_graph import (
    _coerce_aliases,
    is_noise_entity,
    is_pronoun_or_filler,
    rescue_noise_entity,
    _is_name_variant,
)
from roleplay.core.knowledge.vector_index import cosine_scores
from roleplay.core.knowledge.vector_store import _cosine
from roleplay.core.text_algo import tokenize

FAST = hyp_settings(
    max_examples=90, deadline=None, suppress_health_check=[HealthCheck.too_slow]
)

# 名字字母表：中文、拉丁、全角标点、敬称前缀、冠词、数字、连字符
# 注意：hypothesis 的 alphabet 只接受**单字符**元素，故前缀（"The " 等）
# 走 st.lists(st.sampled_from(...)) + "".join 的组合策略。
NAME_CHARS = st.sampled_from(
    list("abcXYZ019 -._")
    + list("中文暴雨露西重塑之手信徒门徒")
    + list("？？?！!，,。.…—")
    + ["\u3000", "·", "・"]
)
NAME_PREFIXES = st.sampled_from(["", "The ", "the ", "a ", "an ", "Madam ", "Dr. ", "St. "])
NAME_ALPHA = st.builds(
    lambda prefix, pieces: prefix + "".join(pieces),
    prefix=NAME_PREFIXES,
    pieces=st.lists(NAME_CHARS, min_size=0, max_size=14),
)


# ── 1) norm_name：值域（NFKC + 小写 + strip）、幂等、全角折半角 ─────────────
@FAST
@given(name=NAME_ALPHA)
def test_norm_name_is_idempotent_and_normalizes_width(name):
    """它防的是什么：**同一实体在索引里出现两份**——全角/半角、大小写、首尾空格
    三种写法各成一个节点 ⇒ 查询只命中其中一个 ⇒ "我明明问的是她，怎么说不知道"。

    历史事故：`graph_store.norm_name`
    「实体名/别名归一：NFKC（全角→半角）+ 小写 + 去首尾空白」
    + `plot_graph.py:329` 的「整个判定必须跑在**全库唯一归一化口径** `norm_name`
    （NFKC 全角→半角 + 小写）上。旧实现只在比对噪声表时归一，**标点正则仍看原串**
    ——于是全角形漏网」。

    形式化：
      ① 幂等：norm(norm(x)) == norm(x)；
      ② 输出无首尾空白、无 ASCII 大写字母；
      ③ **全角字符折成半角**（同形字符归一到同一码位）。

    为什么是性质而不是样本：NFKC 的折半角涉及大量码位（Ａ→A、１→1、？→?、
    （→( …），固定用例列不完；而"某一类全角漏网"正是已发生过的真 bug。
    """
    once = norm_name(name)
    assert norm_name(once) == once
    assert once == once.strip()
    assert once.lower() == once
    # ③ 全角 ASCII 区（U+FF01..U+FF5E）必须已折成半角
    assert not any("\uff01" <= ch <= "\uff5e" for ch in once), once


# ── 2) is_noise_entity：必须只依赖归一化后的形态（全角/半角同判）────────────
@FAST
@given(name=NAME_ALPHA)
def test_is_noise_entity_depends_only_on_normalized_form(name):
    """它防的是什么：**全角形漏网**——`is_noise_entity("???")` 为 True 但
    `is_noise_entity("？？？")` 为 False。后果：compendium 正典里作为未具名
    说话人占位符的「？？？」被抽成别名，**任何「？？？」查询都会点火**
    （负样本护栏实测新增 1 条离题注入）。用户可见后果：输入几个问号就触发了
    一段毫不相干的剧情（"我就打了三个问号，她开始讲别人的故事"）。

    历史事故：`plot_graph.py:329-340` 的注释与修复
    「旧实现只在比对噪声表时归一，**标点正则仍看原串**——
    于是全角形漏网：`is_noise_entity("???")` → True（`_RE_SENTENCE_MARK` 命中
    ASCII 问号）；`is_noise_entity("？？？")` → False（全角问号不在标点类里）」。

    形式化：`is_noise_entity(x) == is_noise_entity(norm_name(x))`——
    判定必须对归一化**不敏感**。这正是"整个判定跑在 norm_name 上"的等价命题；
    旧实现（正则看原串）必然违反它。

    为什么是性质而不是样本：全角标点有几十个码位，而"只漏掉其中一类"就足以
    让护栏出现缺口。随机化名字字符集才能保证覆盖到全角分支。
    """
    assert is_noise_entity(name) == is_noise_entity(norm_name(name)), name


# ── 3) is_pronoun_or_filler：同样的归一化不敏感性 + 单字母拉丁名必须放行 ────
@FAST
@given(name=NAME_ALPHA)
def test_pronoun_gate_is_normalization_insensitive(name):
    """它防的是什么：**任何英文句子都会命中实体**——旧实现里 `Shamane` 挂着别名
    `me`、`Calabona` 挂着 `I`，于是「tell me a joke」→ 种子 Shamane（度数 3、
    mentions 44）→ 图传播 20 块 + 语义 5 块 → **8 块无关剧情被注入**。
    用户可见后果：用英文随便说句话，角色就开始讲别的角色的剧情。

    历史事故：`plot_graph.is_pronoun_or_filler` docstring
    「为什么必须在**链接期**加这道门（实测踩到的真缺陷）：
    `is_noise_entity` 只在**建图时对正名**生效，**别名完全绕过**……
    后果不是"多召回一点"，而是**任何英文句子都会命中**」。

    形式化（两条）：
      ① 判定对归一化不敏感（同 `is_noise_entity`）；
      ② 单字母拉丁别名（`J`，人工别名表里 `Jay: ["J"]` 是刻意允许的）
         必须**放行**——`is_noise_entity` 的"长度 < 2 即噪声"不能套到别名上。

    为什么是性质而不是样本：①是护栏完整性；②是**反向**约束（不许过度拦），
    两者必须同时成立——只测一边就会把"全拦"或"全放"的实现放过。
    """
    assert is_pronoun_or_filler(name) == is_pronoun_or_filler(norm_name(name)), name
    # ② 单字母拉丁名（含人工别名表里的 J）必须放行
    # —— 这正是 `is_noise_entity` 的"长度 < 2 即噪声"不能套到别名上的原因。
    for single in ("J", "j", "Z", "K"):
        assert is_pronoun_or_filler(single) is False, single
    # 明显的代词/填充词必须拦（这些是 `_PRONOUN_CANONICAL` 的成员）
    for filler in ("me", "I", "you", "it", "我们", "他们", "她们"):
        assert is_pronoun_or_filler(filler) is True, filler


# ── 4) _coerce_aliases：字符串不许被逐字符拆开 ──────────────────────────────
@FAST
@given(alias=st.text(alphabet=st.sampled_from(list("abcXYZ 中文·0123-_")), min_size=1, max_size=12))
def test_coerce_aliases_never_splits_into_characters(alias):
    """它防的是什么：**单字符"别名"污染别名索引并抢占正牌实体的链接**——
    `"Madam"` 被拆成 `["m","a","d","a","m"]`，于是任何含字母 `m`/`a`/`d` 的查询
    都以极高权重命中该实体。用户可见后果：检索结果系统性地偏向某几个实体，
    答非所问，而且从数据里看不出病根。

    历史事故：`plot_graph._coerce_aliases` docstring
    「防御点（实测踩过）：旧实现 `[str(a).strip() for a in (v or [])]` 在 value
    是**字符串**时会逐字符迭代，产出 `["m","a","d","a","m"]` 这种单字符"别名"，
    污染别名索引并抢占正牌实体的链接」。

    形式化：
      ① 字符串 value → **至多一个**别名，且等于去空白的原串（不是字符列表）；
      ② 列表/tuple value → 逐项 str().strip() 去空，长度等于非空项数；
      ③ 其它类型 → `([], True)`（丢弃并报告"类型非法"），且**绝不**抛异常；
      ④ 返回值恒为 `(list[str], bool)` 形状。

    为什么是性质而不是样本：这个 bug 只在 value **恰好是 str** 时出现，
    而固定用例通常只写 `{"name": ["alias1","alias2"]}`（list 形态）——永远绿。
    """
    out, dropped = _coerce_aliases(alias)
    assert isinstance(out, list) and isinstance(dropped, bool)
    assert dropped is False
    assert len(out) <= 1, out
    stripped = alias.strip()
    if stripped:
        assert out == [stripped]
    else:
        assert out == []


@FAST
@given(
    items=st.lists(
        st.one_of(st.none(), st.text(max_size=8), st.integers(), st.booleans()),
        max_size=5,
    )
)
def test_coerce_aliases_list_form_matches_str_semantics(items):
    """列表形态的补充：逐项 str().strip() 去空，None 跳过，其它类型转字符串。

    与上一条互补——两条一起才能钉住"按类型分派"这件事（只测 str 会漏掉
    list 里混入 int/None 的情形；只测 list 会漏掉 str 分支的逐字符 bug）。
    """
    out, dropped = _coerce_aliases(items)
    assert dropped is False
    expected = []
    for item in items:
        if item is None:
            continue
        s = str(item).strip()
        if s:
            expected.append(s)
    assert out == expected

    # ③ 其它类型（dict / int / bool）→ 丢弃 + 报告
    for bad in ({"a": 1}, 5, True, 3.5, object()):
        out2, dropped2 = _coerce_aliases(bad)
        assert out2 == []
        assert dropped2 is True


# ── 5) rescue_noise_entity：打捞后正名必须干净、别名集合无损 ─────────────────
@FAST
@given(
    aliases=st.lists(NAME_ALPHA, max_size=5),
    name=NAME_ALPHA,
)
def test_rescue_noise_entity_preserves_alias_information(name, aliases):
    """它防的是什么：打捞时**丢信息**——把一个本来干净的名字/别名弄丢，
    或打捞出的正名本身仍是噪声（打捞白做）。

    历史事故：`plot_graph.rescue_noise_entity` docstring
    「`is_noise_entity` 5 类误杀（`T.Kettler` / `the Sixes` / `mine` / 单字母 `Z` /
    ≥4 词机构名）的打捞路径：过滤器保持严格（句子片段绝不进图），
    但 worker 把完整形式写进 `aliases` 时信息不再丢——取第一个干净别名当正名，
    原噪声 name 降级为别名（端点解析靠别名索引仍可命中）」。

    形式化：
      ① 若返回非 None，则新正名不是噪声（`is_noise_entity` 为 False）；
      ② 名字集合（正名 ∪ 别名）在打捞前后**完全相同**（不丢信息）；
      ③ 原 name 必在新别名里（降级而非删除）；
      ④ 无可打捞别名时返回 None（不许硬造一个）。

    为什么是性质而不是样本：打捞逻辑要同时满足"正名变干净"与"信息不丢"，
    而这两条只在特定别名组合下才同时收紧；随机别名列表才能压到
    "第一个别名恰好等于原 name"与"全是噪声别名"这些分支。
    """
    entity = {"name": name, "aliases": list(aliases)}
    rescued = rescue_noise_entity(entity)

    # 实现在入口做 `str(...).strip()`，故比较时先用同一口径
    stripped_name = name.strip()
    stripped_aliases = [a.strip() for a in aliases if a.strip()]
    before_names = {stripped_name} | set(stripped_aliases)

    if rescued is None:
        # ④ 只有在没有干净别名时才允许返回 None
        assert all(
            a == stripped_name or is_noise_entity(a) for a in stripped_aliases
        ), (name, aliases)
        return

    new_name = rescued["name"]
    new_aliases = rescued["aliases"]
    assert is_noise_entity(new_name) is False, new_name           # ①
    assert ({new_name} | set(new_aliases)) == before_names         # ②
    assert stripped_name in new_aliases                           # ③


# ── 6) _is_name_variant：在"两边都有实质词元"的域上必须对称 ─────────────────
MULTI_TOKEN_NAME = st.builds(
    lambda prefix, pieces: prefix + "".join(pieces),
    prefix=st.sampled_from(["", "Madam ", "Dr. "]),
    pieces=st.lists(
        st.sampled_from(list("abc XYZ中文暴雨露西手")), min_size=2, max_size=8
    ),
)


@FAST
@given(a=MULTI_TOKEN_NAME, b=MULTI_TOKEN_NAME)
def test_name_variant_relation_is_symmetric_on_substantial_names(a, b):
    """它防的是什么：A 被判为 B 的变体而 B 不被判为 A 的变体 ⇒
    可信名集合取决于**遍历顺序** ⇒ 别名可信度分层随 dict 序漂移
    （用户可见：同一个问题两次运行检索到不同剧情块）。

    历史事故：`plot_graph._is_name_variant`（短名编辑距离收紧到 1 的理由：
    「两字中文名两两距离恒 ≤2（玩偶↔牙仙），放 2 会让任意两个两字名互相"相近"」）
    + `plot_alias_trust_ratio` 的「可信名 = 人工表别名 ∪ 正名 ∪ 其形态相近变体」
    要求这个关系确定。

    形式化（限定到"两边都通过实义词元准入"的定义域）：
    `_is_name_variant(a, {b}) == _is_name_variant(b, {a})`。

    ⚠️ 定义域之外**已知不对称**，且都是**刻意的准入检查**而非比较规则：
      · 单字名：`_is_name_variant("中", {"中中"})` 为 False、反向为 True——
        因为 `_name_tokens` 对 CJK 单字返回空集并早退（"CJK 单字太泛，弃用"）；
      · 短拉丁名同理：`_is_name_variant("aa", {"aaaa"})` 为 False、反向为 True——
        `_name_tokens` 只收 ≥4 字符的拉丁词。
    这两类名字本来就会被 `is_noise_entity` 判为噪声，故不在此断言；
    但它们是"不对称来自准入而非比较"的证据，`_name_tokens` 非空时必然对称。

    为什么是性质而不是样本：不对称只在特定长度组合下显形
    （`limit = 2 if max(len) >= 6 else 1` 这个条件看起来有方向性；
    以及新增的"唯一共享段"护栏）。
    """
    from roleplay.core.knowledge.plot_graph import _name_tokens

    # 只保留两边都能过实义词元准入的名字对（定义域）
    if not _name_tokens(a) or not _name_tokens(b):
        return
    forward = _is_name_variant(a, {b})
    backward = _is_name_variant(b, {a})
    assert forward == backward, (a, b, forward, backward)


# ── 7) canonical_pick：出现次数优先，且对成员顺序不敏感 ─────────────────────
@FAST
@given(
    members=st.lists(
        st.text(alphabet=st.sampled_from(list("重塑之手信徒门徒 abc")), min_size=1, max_size=6),
        min_size=1,
        max_size=5,
    ),
    counts=st.dictionaries(
        keys=st.text(alphabet=st.sampled_from(list("重塑之手信徒门徒 abc")), min_size=1, max_size=6),
        values=st.integers(min_value=0, max_value=40),
        max_size=5,
    ),
)
def test_canonical_pick_prefers_most_frequent_and_is_order_insensitive(members, counts):
    """它防的是什么：**用杂兵标签当组织正名**——「重塑之手」（敌对组织，出现 37 次）
    被选成「重塑·信徒」（杂兵标签）。用户可见后果：角色把整个敌对组织说成
    一个杂兵，世界观描述系统性错误（而且这类错误在几百条边里静默传播）。

    历史事故：`graph_store.canonical_pick` docstring
    「修复背景：早期只按"含分隔符 + 长度"排序，导致「重塑之手」（组织，
    出现 37 次）被选成「重塑·信徒」（杂兵标签）——次数优先级能避免这类误选」。

    形式化：
      ① 结果必须属于 members；
      ② 在给定 counts 下，结果的 count 必须是 members 里的**最大值**
         （即"出现次数最多"这条优先级真的生效）；
      ③ 结果对 members 的顺序不敏感（同一集合任意排列给同一答案）。

    为什么是性质而不是样本：只有随机化 counts（含大量并列 0）才能区分
    "先按次数"与"先按形态"两种实现；固定用例写死 37 vs 1 时，
    一个"只看长度"的实现照样能选对。
    """
    if not members:
        return
    pick = canonical_pick(members, counts)
    assert pick in members                                    # ①
    if counts:
        max_count = max(counts.get(m, 0) for m in members)
        assert counts.get(pick, 0) == max_count, (members, counts, pick)  # ②
    # ③ 顺序不敏感
    assert canonical_pick(list(reversed(members)), counts) == pick
    assert canonical_pick(sorted(members), counts) == pick


# ── 8) 组织·成员 构造不得与组织合并 ────────────────────────────────────────
@FAST
@given(role=st.sampled_from(sorted(GENERIC_ROLE_SUFFIX)))
def test_generic_role_suffix_is_not_merged_as_fullname(role):
    """它防的是什么：**「重塑之手」（敌对组织）与其杂兵「重塑·信徒」被合并成
    同一实体**——组织与成员是语义完全不同的两类节点，合并后所有成员关系、
    所有组织事实都串在一起。用户可见后果：角色说"重塑之手是一个信徒"，
    全部相关剧情描述崩塌。

    历史事故：`graph_store.py` 的 `GENERIC_ROLE_SUFFIX` 注释
    「本作大量使用 `组织·身份` 的写法指代该组织的**无名成员**：
    重塑·信徒 / 重塑·门徒 / 重塑·暴徒 / 重塑·坏蛋。它**不是** `名·姓` 式的全名，
    而是"某组织的一个信徒"。若按全名规则 `重塑` + `·` + `信徒`
    会把「重塑之手」这个**敌对组织**与其**杂兵**合并成同一实体（实测发生：
    重塑之手 → 重塑·信徒，两者语义完全不同）」。

    另外 `RE_MEMBER_INDEX` 的注释补了第二形态：
    「`重塑·门徒Ⅰ` / `重塑·门徒2` 与 `重塑·门徒` 是同一类写法，编号只是
    同台分身的标记。不先剥掉它，`tail in GENERIC_ROLE_SUFFIX` 会漏判，
    组织又被焊回成员身上」。

    形式化（直接测真实实现 `_merge_candidates`，而不是相近的辅助函数）：
      ① 每个 role 都确实是 GENERIC_ROLE_SUFFIX 的元素（数据自洽）；
      ② `组织` 与 `组织·role` 必须落在**不同**的并查集分组里（不合并）；
      ③ `组织·roleⅠ` / `组织·role2` 与 `组织·role` 也不得与组织合并
         （编号先剥掉的第二形态）；
      ④ 反面对照：真正的全名（`伊索尔德` + `伊索尔德·冯·迪塔斯多夫`）
         **必须**合并——否则说明处理过严，把同一角色拆成两个节点。

    为什么是性质而不是样本：GENERIC_ROLE_SUFFIX 有 30+ 个词，
    而"漏掉一个"就足以让某一类杂兵被焊回组织；随机遍历词表才能保证
    每个词都被检查到。④ 是不可缺的反向约束——只测"不合并"会让
    "永不合并"的实现通过。
    """
    from compendium_rag.graph_store import _merge_candidates

    # ① 数据自洽
    assert role in GENERIC_ROLE_SUFFIX

    org = "重塑之手"
    member = f"重塑·{role}"
    numbered = [f"重塑·{role}Ⅰ", f"重塑·{role}2"]
    fullname = "伊索尔德·冯·迪塔斯多夫"
    names = [org, member, *numbered, "伊索尔德", fullname]

    dsu = _merge_candidates(names, [])
    # ②③ 组织与成员（含编号变体）必须分组不同
    assert dsu.find(member) != dsu.find(org), (org, member)
    for variant in numbered:
        assert dsu.find(variant) != dsu.find(org), (org, variant)
    # ④ 真正的全名必须合并（防过度拦截）
    assert dsu.find("伊索尔德") == dsu.find(fullname)


# ── 9) 分词：CJK 二元组必须**真相邻**（P4 修复）────────────────────────────
@FAST
@given(text=st.text(alphabet=st.sampled_from(list("暴雨。！，,; ab1\n\t")), min_size=0, max_size=30))
def test_plot_tokenize_bigrams_are_adjacent_in_source(text):
    """它防的是什么：**假二元组**——`tokenize("暴。雨")` 返回 `['暴','雨','暴雨']`，
    让 BM25 与实体名兜底链接都出现**跨标点/换行**的伪命中。
    用户可见后果：搜"暴雨"命中一段其实写着"暴……雨"的无关文本，
    而且这类假命中在 BM25 里权重不低（idf 可能很高）。

    历史事故：`plot_corpus.tokenize` 的缺陷修复（P4）
    「旧实现用 `zip(cjk, cjk[1:])` 在**扁平化后的 CJK 字序列**上拼二元组，
    会把文本里并不相邻的两个字拼成假词元——实测 `tokenize("暴。雨")`
    返回 `['暴','雨','暴雨']`……现按 CJK 连续段（`CJK_RUN_RE`）分别拼二元组，
    只保留真正相邻的组合」。

    形式化：每个长度为 2 且纯 CJK 的 token，必须**作为子串**出现在原文里。
    这条是"只保留真正相邻的组合"的直接等价命题；扁平化实现必然违反它。

    为什么是性质而不是样本：只有随机化标点位置与 CJK 段长度，才能让
    "两段 CJK 被一个标点隔开"这种构造成规模出现。固定用例
    （只写 `"暴雨"`）永远绿。
    """
    for token in plot_tokenize(text):
        if len(token) == 2 and all("\u4e00" <= ch <= "\u9fff" for ch in token):
            assert token in text, (text, token)


# ── 10) 分词（lore 侧）：英文不得被拆成单字母，中文字级 + 词级并存 ──────────
@FAST
@given(text=st.text(alphabet=st.sampled_from(list("abXY 019_.，。中文暴雨")), min_size=0, max_size=24))
def test_lore_tokenize_keeps_words_whole(text):
    """它防的是什么：**英文被拆成单字母**——旧实现 `buf` 从未被填充，
    于是 `"hello"` 变成 `['h','e','l','l','o']`。用户可见后果：英文关键词检索
    几乎完全失效（每个字母都是独立 token，idf 里全是噪声）。

    历史事故：`core/text_algo.py` 模块 docstring
    「英文/数字先按单字符累进 buf、再合并成词——旧实现 buf 从未被填充导致
    英文被拆成单字母，已在原处修复，这里的实现是修复后的版本」。

    形式化：
      ① 原文里每个连续 ASCII 字母数字串（≥2 字符）必须**整体**出现在 token 列表里
         （大小写归一后）；
      ② 结果里不得出现"孤立的单 ASCII 字母"，除非它在原文里就是孤立的；
      ③ tokenize("") == []。

    为什么是性质而不是样本：① 与 ② 是一对（"合并不足" vs "合并不该发生"），
    只有随机混排中英文才能同时检验。
    """
    import re as _re

    tokens = tokenize(text)
    lower_tokens = set(tokens)
    # ① 每个 ≥2 字符的 ASCII 字母数字串必须整体出现
    for match in _re.finditer(r"[A-Za-z0-9]{2,}", text):
        assert match.group(0).lower() in lower_tokens, (text, match.group(0), tokens)
    # ② 孤立的单 ASCII 字母只允许出现在原文里本来就孤立的位置
    standalone_in_source = set(_re.findall(r"(?<![A-Za-z0-9])[a-z0-9](?![A-Za-z0-9])",
                                           text.lower()))
    for token in tokens:
        if len(token) == 1 and token.isascii() and token.isalnum():
            assert token in standalone_in_source, (text, token, tokens)
    assert tokenize("") == []


# ── 11) 余弦相似度：值域 [-1,1]、自相似为 1、维度不一致返回 0（不许静默）──
@FAST
@given(
    dim=st.integers(min_value=1, max_value=12),
    n=st.integers(min_value=0, max_value=6),
    values=st.lists(
        st.lists(st.floats(min_value=-5, max_value=5, allow_nan=False), min_size=1, max_size=12),
        max_size=6,
    ),
)
def test_cosine_is_bounded_and_matches_reference(dim, n, values):
    """它防的是什么：**分数越界**（>1 或 <-1）让"相似度阈值"失效——阈值 0.85
    的门在越界分数下要么永远不开要么永远开；以及**维度不一致时静默返回无意义分数**
    （旧实现按 `min(len)` 截断点积却用全量范数归一化）。

    历史事故：`vector_store._cosine` 注释
    「维度不一致说明两套向量不可比（嵌入器切换/重建失败/查询侧与库内不一致）。
    旧实现按 min(len) 截断点积却用全量范数归一化，会**静默**返回无意义分数；
    这里显式告警并返回 0，让问题可见且不污染排序」；
    `vector_index.cosine_scores` docstring 记录的两条边界
    「查询全零 → 全 0（不是 NaN）」「某行全零 → 该行 0」。

    形式化：
      ① numpy 快路径与纯 Python 参考实现**逐元素一致**（≤1e-9）；
      ② 全部结果 ∈ [-1-ε, 1+ε]；
      ③ 自相似 == 1（非零向量）；
      ④ 全零查询 → 全 0（**不是 NaN**）；
      ⑤ 维度不一致 → 0（不是"截断后算出来的怪数"）。

    为什么是性质而不是样本：③④⑤ 三条各自是一个 bug 的形状，
    而且越界只在极端方向（同向 vs 反向、极小范数）才显形。
    """
    import numpy as np

    rows = []
    for row in values[:n]:
        padded = (row + [0.0] * dim)[:dim]
        rows.append(padded)

    if not rows:
        assert list(cosine_scores(np.zeros(dim), np.zeros((0, dim)), np.zeros(0))) == []
        return

    matrix = np.asarray(rows, dtype=float)
    norms = np.linalg.norm(matrix, axis=1)
    norms = np.where(norms > 0, norms, np.inf)
    query = np.asarray([((i % 7) - 3) / 3.0 for i in range(dim)], dtype=float)

    got = cosine_scores(query, matrix, norms)
    reference = [_cosine(list(query), list(row)) for row in rows]

    # ① 与参考实现一致
    for a, b in zip(got, reference):
        assert abs(a - b) <= 1e-9, (a, b)
    # ② 值域
    assert all(-1.0 - 1e-9 <= v <= 1.0 + 1e-9 for v in got), got

    # ③ 自相似 == 1（该行非零时）
    for i, row in enumerate(rows):
        if any(abs(v) > 1e-12 for v in row):
            self_sim = cosine_scores(np.asarray(row, dtype=float),
                                     matrix[i:i + 1], norms[i:i + 1])
            assert abs(float(self_sim[0]) - 1.0) <= 1e-9

    # ④ 全零查询 → 全 0，且不是 NaN
    zero = cosine_scores(np.zeros(dim), matrix, norms)
    assert all(v == 0.0 for v in zero)
    assert not any(math.isnan(v) for v in zero)

    # ⑤ 维度不一致 → 0
    assert _cosine([1.0] * dim, [1.0] * (dim + 1)) == 0.0
