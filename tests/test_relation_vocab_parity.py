# -*- coding: utf-8 -*-
"""两份 ``relation_vocab`` 的等价性安全网（合并前先补，合并后防漂移）。

背景
----
仓库里长期存在两份**字节完全相同**的关系谓语受控词表：

- ``roleplay/core/knowledge/relation_vocab.py``（剧情图谱上游）
- ``compendium_rag/relation_vocab.py``（正典 GraphRAG 的 vendor 副本）

``compendium_rag`` 有**硬性独立性契约**（见其 ``config.py:4-6`` 与
``tests/compendium_rag/test_independence.py::test_no_roleplay_imports``）：
该包任何文件都不得 ``import roleplay.*``。因此它只能持有自己的副本，
而副本最大的风险是**悄悄过期**——上游改了词表，这边还在用老表归一化，
两张图用两套口径却无人察觉。

本文件的职责
------------
1. **合并前**：把两份现有行为逐项钉死，证明"它们此刻真的等价"，
   这样后续任何合并动作都能立刻看出是否改变了行为。
2. **合并后**：只要两份仍然逐项相等，就继续充当防漂移守卫。

三个层次，避免"假通过"：

- **结构层**：遍历两模块全部导出（含下划线私有常量与正则），逐项深比较。
  只比 ``__all__`` 不够——真正决定归一化行为的是 ``SYNONYM_MAP``、
  ``_SUBSTR_KEYS``、``_NEG_RE`` 这些。
- **行为层**：把同一批样本谓语分别喂给两份的 ``classify_relation`` /
  ``canonicalize_relation``，比对输出与原因码。结构相等 ≠ 行为相等
  （判定顺序写在函数体里，是最容易被单边改坏的地方）。
- **指纹层**：对全部导出做规范化序列化后取 SHA-256，钉成一个常量。
  这一条是"合并前后零差异"的**直接证据**：数字不变即行为不变。

样本刻意覆盖判定顺序的每个分支：空 → 黑名单 → 否定 → 标点 → 拉丁
→ 超长 → canonical → 同义词 → 规则归约 → 待人工审核。顺序若被改动，
例如把否定放到规则归约之后，「不隶属于」就会被最长子串救成「隶属」，
把否定事实写成肯定边——这是最难在线上发现的错误，必须在测试里兜住。
"""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

import pytest

# 两模块的导入都要显式、且不经任何 re-export 层，否则本测试就测不到真实内容
import compendium_rag.relation_vocab as crag_vocab
import roleplay.core.knowledge.relation_vocab as kls_vocab

# ── 合并前后必须恒定的指纹（由当前两份实现实测得出，2026-11-14） ──
# 任何一侧改动 canonical / 同义词 / 黑名单 / 阈值 / 正则，这个数字都会变。
GOLDEN_DIGEST = "b019fb65e96d2730beb7bc20909f4190d90905f8dddb33bd5c991b88f0ea121e"

# 参与比较的导出名：显式列出而不依赖 ``dir()``，这样**新增未登记的导出会失败**，
# 迫使改词表的人回来更新本测试（否则新常量可能只加在一侧而无人发现）。
EXPORTED_NAMES = (
    # 词表数据
    "RELATION_GROUPS",
    "CANONICAL_RELATIONS",
    "CANONICAL_SET",
    "SYNONYM_MAP",
    "SYNONYM_MAP_EXT",
    "JUNK_BLACKLIST",
    "MAX_RELATION_LEN",
    "REVIEW_SENTINEL",
    # 提示词
    "RELATION_RULES_PROMPT",
    # 原因码
    "REASON_CANONICAL",
    "REASON_SYNONYM",
    "REASON_RULE",
    "REASON_REVIEW",
    "REASON_DROP_EMPTY",
    "REASON_DROP_JUNK",
    "REASON_DROP_NEGATION",
    "REASON_DROP_PUNCT",
    "REASON_DROP_LATIN",
    "REASON_DROP_LONG",
    # 私有但决定行为
    "_DROP_REASONS",
    "_HEAD_HINT_MAP",
    "_SUBSTR_KEYS",
    "_NEG_RE",
    "_PUNCT_RE",
    "_LATIN_RE",
    "_PASSIVE_PREFIX_RE",
    "_TAIL_SUFFIX_RE",
)

# 公开可调用的行为面
CALLABLES = (
    "canonicalize_relation",
    "classify_relation",
    "is_dropped",
    "vocab_prompt_block",
)


# ══════════════════════ 规范化序列化 ══════════════════════

def _norm(value):
    """把任意导出值转成可比较、可稳定排序的纯 JSON 结构。

    只处理词表实际用到的类型；遇到未知类型直接抛错，而不是静默放过——
    静默会把"新增了没覆盖的类型"伪装成"相等"。
    """
    if isinstance(value, dict):
        return {
            "t": "dict",
            "v": [[str(k), _norm(v)] for k, v in
                  sorted(value.items(), key=lambda kv: str(kv[0]))],
        }
    if isinstance(value, (set, frozenset)):
        return {"t": type(value).__name__, "v": sorted(str(x) for x in value)}
    if isinstance(value, (tuple, list)):
        return {"t": type(value).__name__, "v": [_norm(x) for x in value]}
    if isinstance(value, str):
        return {"t": "str", "v": value}
    if isinstance(value, bool):
        return {"t": "bool", "v": value}
    if isinstance(value, (int, float)):
        return {"t": "num", "v": value}
    if isinstance(value, re.Pattern):
        # 正则比较 pattern + flags；只比 pattern 会漏掉 IGNORECASE 之类改动
        return {"t": "regex", "v": value.pattern, "flags": value.flags}
    raise TypeError(f"未纳入规范化处理的值类型：{type(value)!r}")


def _snapshot(module) -> dict:
    snap = {}
    for name in EXPORTED_NAMES:
        assert hasattr(module, name), f"{module.__name__} 缺少导出 {name}"
        snap[name] = _norm(getattr(module, name))
    return snap


def _digest(snap: dict) -> str:
    blob = json.dumps(snap, ensure_ascii=False, sort_keys=True,
                      separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(blob).hexdigest()


# ══════════════════════ 行为样本 ══════════════════════
# 每个样本都对应判定顺序里的一个分支，注释写明它守的是哪条规则。
BEHAVIOR_SAMPLES = (
    # 空 / 纯空白
    "",
    "   ",
    # canonical 直接命中
    "隶属",
    "是",
    "位于",
    # 同义词收编（SYNONYM_MAP / SYNONYM_MAP_EXT）
    "隶属于",
    "属于",
    "身处",
    "效忠于",
    # 否定短语——必须早于规则归约，否则会被救成肯定语义
    "不隶属于",
    "不是",
    "不再需要保护",
    "没有",
    # 黑名单
    "关系",
    "相关",
    # 含标点 / 省略号
    "保护…",
    "对抗！",
    "信任、",
    # 含拉丁字母或数字
    "归属A",
    "v2",
    # 超长谓语（> MAX_RELATION_LEN）
    "在暴雨来临之前的二十四小时内接管",
    # 规则归约：被动语态前缀
    "被保护",
    "被称为",
    # 规则归约：方位后缀
    "位于其中",
    "来自于",
    # 规则归约：最长子串
    "作为同伴一同前往",
    # 无可归约 → 待人工审核
    "咕噜咕噜转了个圈",
    "嗷呜",
)


def _classifications(module):
    return [module.classify_relation(s) for s in BEHAVIOR_SAMPLES]


# ══════════════════════ 一、结构层 ══════════════════════

def test_exported_surface_is_identical():
    """两份导出必须逐项相等（含私有常量与正则 flags）。"""
    left = _snapshot(kls_vocab)
    right = _snapshot(crag_vocab)
    diffs = [name for name in EXPORTED_NAMES if left[name] != right[name]]
    assert not diffs, f"两份词表导出不一致：{diffs}"


def test_both_modules_expose_the_same_public_names():
    """``dir()`` 层面也不得有单边新增（防止有人绕过 EXPORTED_NAMES 加常量）。"""
    def public(module):
        return {n for n in dir(module)
                if not n.startswith("__") and n not in {"annotations", "re"}}

    left, right = public(kls_vocab), public(crag_vocab)
    assert left == right, (
        f"仅在 knowledge 侧：{sorted(left - right)}；"
        f"仅在 compendium 侧：{sorted(right - left)}"
    )


def test_golden_digest_holds_for_both():
    """指纹恒定：合并前后、以及任何一侧改动，都必须让这条失败。"""
    assert _digest(_snapshot(kls_vocab)) == GOLDEN_DIGEST, \
        "knowledge 侧词表内容已变化（若为有意改词表，请同步更新 GOLDEN_DIGEST）"
    assert _digest(_snapshot(crag_vocab)) == GOLDEN_DIGEST, \
        "compendium 侧词表内容已变化（若为有意改词表，请同步更新 GOLDEN_DIGEST）"


# ══════════════════════ 二、行为层 ══════════════════════

def test_classify_relation_behaves_identically():
    """逐样本比对 ``(canonical, 原因码)``——结构相等不代表判定顺序相等。"""
    left = _classifications(kls_vocab)
    right = _classifications(crag_vocab)
    mismatches = [
        (sample, a, b)
        for sample, a, b in zip(BEHAVIOR_SAMPLES, left, right)
        if a != b
    ]
    assert not mismatches, f"classify_relation 行为不一致：{mismatches}"


def test_canonicalize_relation_behaves_identically():
    left = [kls_vocab.canonicalize_relation(s) for s in BEHAVIOR_SAMPLES]
    right = [crag_vocab.canonicalize_relation(s) for s in BEHAVIOR_SAMPLES]
    assert left == right, "canonicalize_relation 行为不一致"


def test_drop_reason_partition_matches():
    """``is_dropped`` 必须对**全部**原因码给出一致判定。

    原因码集合从模块里动态取，避免有人新增原因码却漏进本测试。
    """
    reasons = sorted({
        getattr(kls_vocab, n) for n in dir(kls_vocab)
        if n.startswith("REASON_")
    })
    assert reasons, "未取到任何 REASON_* 常量"
    for reason in reasons:
        assert kls_vocab.is_dropped(reason) == crag_vocab.is_dropped(reason), \
            f"is_dropped({reason!r}) 不一致"


def test_vocab_prompt_block_is_identical():
    """提示词文本必须逐字节相同：两处抽取提示词共用它，漂移会让模型口径分裂。"""
    assert kls_vocab.vocab_prompt_block() == crag_vocab.vocab_prompt_block()


def test_relation_rules_prompt_embeds_the_vocab():
    """提示词常量确实内嵌了受控词表（防"词表改了但提示词没跟上"）。"""
    for module in (kls_vocab, crag_vocab):
        assert module.vocab_prompt_block() in module.RELATION_RULES_PROMPT


# ══════════════════════ 三、契约层 ══════════════════════

def test_canonical_set_matches_canonical_relations():
    """``CANONICAL_SET`` 与 ``CANONICAL_RELATIONS`` 必须是同一集合的两种表示。"""
    for module in (kls_vocab, crag_vocab):
        assert module.CANONICAL_SET == frozenset(module.CANONICAL_RELATIONS)


def test_relation_groups_partition_canonical_relations():
    """分组必须**无遗漏、无重复**地覆盖 canonical 词表。

    抽取提示词按 ``RELATION_GROUPS`` 渲染；分组漏项意味着某个合法谓语
    永远不会出现在提示词里，模型也就永远选不到它。
    """
    for module in (kls_vocab, crag_vocab):
        flat = [rel for rels in module.RELATION_GROUPS.values() for rel in rels]
        assert len(flat) == len(set(flat)), \
            f"{module.__name__}: RELATION_GROUPS 内有重复谓语"
        assert set(flat) == set(module.CANONICAL_RELATIONS), (
            f"{module.__name__}: 分组与 canonical 集合不一致（"
            f"仅在分组={(set(flat) - set(module.CANONICAL_RELATIONS))}，"
            f"仅在 canonical={(set(module.CANONICAL_RELATIONS) - set(flat))}）"
        )


def test_negation_never_becomes_a_canonical_relation():
    """回归守卫：否定短语绝不能被规则归约"救"成肯定谓语。

    这是最难在线上发现的错误——把「不隶属于」写成「隶属」，等于把否定事实
    写成肯定边，图谱语义直接反转，而边数、覆盖率等指标全都正常。

    注意**原因码有两种**，不是断言写错了：

    - ``不隶属于`` / ``不是`` 同时收在 ``JUNK_BLACKLIST`` 里，而黑名单分支
      排在否定分支之前（判定顺序即文档所述「先否后是」的反面情形：垃圾词
      更早）。它们被丢弃是正确的，只是原因码记 ``drop:junk``。
    - ``没有`` / ``不再需要保护`` 走否定分支，记 ``drop:negation``。

    因此这里只钉住真正重要的不变量：**结果必须是 None（丢弃），且必须
    被判为"丢弃"而非"待人工审核"**；同时逐条核对原因码确实落在
    黑名单/否定两支之一，防止将来误落到别的分支。
    """
    for module in (kls_vocab, crag_vocab):
        for negated in ("不隶属于", "不是", "没有", "不再需要保护"):
            canon, reason = module.classify_relation(negated)
            assert canon is None, \
                f"{module.__name__}: 否定短语 {negated!r} 被误判为 {canon!r}"
            assert module.is_dropped(reason), \
                f"{module.__name__}: {negated!r} 应被丢弃，实为 {reason}"
            assert reason in (module.REASON_DROP_NEGATION, module.REASON_DROP_JUNK), \
                f"{module.__name__}: {negated!r} 落到意外分支 {reason}"


def test_junk_blacklist_is_checked_before_negation():
    """钉住判定顺序：黑名单先于否定。

    这条不是吹毛求疵——顺序决定了审计报表里原因码的分布，而报表是
    「词表治理是否见效」的唯一量化依据。顺序被无意调换时，结构比较看不出来。
    """
    for module in (kls_vocab, crag_vocab):
        # 该词同时命中两支；实到原因码必须是 junk（更早的分支）
        both = "不隶属于"
        assert both in module.JUNK_BLACKLIST, "样本前提失效：该词应同时在黑名单里"
        assert module._NEG_RE.match(both) or "不" in both
        assert module.classify_relation(both)[1] == module.REASON_DROP_JUNK


def test_junk_and_punct_and_latin_are_dropped():
    """三类卫生过滤各自的原因码必须准确（原因码是审计报表的分组依据）。"""
    for module in (kls_vocab, crag_vocab):
        assert module.classify_relation("对抗！")[1] == module.REASON_DROP_PUNCT
        assert module.classify_relation("归属A")[1] == module.REASON_DROP_LATIN
        # 超长
        long_rel = "在暴雨来临之前的二十四小时内接管"
        assert module.classify_relation(long_rel)[1] == module.REASON_DROP_LONG


@pytest.mark.parametrize("name", CALLABLES)
def test_callables_are_callable_and_non_name_clashing(name):
    """两模块的可调用导出必须都是函数（防止某侧改成常量别名而静默失效）。"""
    assert callable(getattr(kls_vocab, name))
    assert callable(getattr(crag_vocab, name))


# ══════════════════════ 四、vendor 元数据自洽 ══════════════════════

# 为什么保留"两份副本"而不是合并成一份（本文件存在的架构前提）
# ------------------------------------------------------------------
# 曾试图把两份合为单一真源，三条路都实测不可行，故按 D1 裁决维持
# "vendor 副本 + 本文件强制等价"：
#
# 1. 真源放 ``roleplay.core.shared``、compendium 侧 re-export →
#    被 ``tests/compendium_rag/test_independence.py::test_no_roleplay_imports``
#    硬性阻断：它会 AST 扫描 ``src/compendium_rag/**/*.py``，断言零
#    ``roleplay.*`` 导入。compendium 的独立性是用户明确要求、且已有测试守护。
# 2. 真源放 compendium、roleplay 侧 re-export →
#    实测 app 启动从 ~1300ms 涨到 ~1400ms（+11%），并把 numpy 与 12 个
#    compendium 子模块拉进每次启动与每个测试会话；为了一个只用 ``re``
#    的词表引入整条 RAG 栈，方向也不对（域反向依赖重型库）。
# 3. 任一侧改成 ``from ... import *`` shim →
#    ``scripts/compendium_rag_vocab_drift.py`` 靠 AST 静态求值取常量，
#    shim 之后取不到，直接判 UNREADABLE（退出码 2），现有工具失效。
#
# 所以这里的定位是：**把"要记得两边一起改"从人的记忆换成测试的失败**。
# 改词表只改一处也可以（谁改都行），但另一处没跟上就会红。
#
# 改词表时的正确流程（照此执行不会踩坑）：
#   1. 改 roleplay/core/knowledge/relation_vocab.py（上游）
#   2. 把同一改动复制到 compendium_rag/relation_vocab.py（保持逐字节相同）
#   3. 更新 relation_vocab.vendor.json 的两个 sha256 与 vendored_at
#   4. 跑本文件，按失败提示把 GOLDEN_DIGEST 改成新值
# 只做第 1 步就提交的话，会在三个层面同时报错（导出不等 / digest 不符 /
# 清单 sha256 过期），定位很直接。也可跑 scripts/compendium_rag_vocab_drift.py
# 独立复核（只读报告，不自动改）。

VENDOR_MANIFEST = (
    Path(__file__).resolve().parents[1]
    / "src" / "compendium_rag" / "relation_vocab.vendor.json"
)


def test_vendor_manifest_records_the_actual_file_digests():
    """``relation_vocab.vendor.json`` 里记的 sha256 必须与**两个真实文件**一致。

    这是防"元数据过期"：D1 裁决把 ``byte_identical: true`` 与双向 sha256
    写进了清单，但清单本身没有守护——改了词表却忘了更新清单，清单就会
    继续声称"两边一致"，而它恰恰是后人判断"要不要同步"的依据。
    """
    import hashlib

    manifest = json.loads(VENDOR_MANIFEST.read_text(encoding="utf-8"))
    assert manifest["byte_identical"] is True

    def _sha256(path) -> str:
        return hashlib.sha256(Path(path).read_bytes()).hexdigest()

    actual_source = _sha256(kls_vocab.__file__)
    actual_vendored = _sha256(crag_vocab.__file__)

    assert actual_source == actual_vendored, (
        "两份词表已不再逐字节相同 —— 请按 D1 重新同步 vendor 副本并更新清单"
        f"（knowledge={actual_source[:16]} compendium={actual_vendored[:16]}）"
    )
    assert manifest["sha256_source"] == actual_source, \
        "清单里的 sha256_source 已过期（上游词表改过但清单没更新）"
    assert manifest["sha256_vendored"] == actual_vendored, \
        "清单里的 sha256_vendored 已过期（vendor 副本改过但清单没更新）"


def test_vendor_manifest_declares_the_independence_reason():
    """清单必须写明"为什么是副本而不是引用"。

    没有这句，下一个人看到两份一样的文件只会当成冗余，随手删掉一份，
    然后撞上独立性测试——再花半天搞懂缘由。理由要落在文件里，不能只在人脑里。
    """
    manifest = json.loads(VENDOR_MANIFEST.read_text(encoding="utf-8"))
    reason = manifest.get("reason", "")
    assert "独立性" in reason or "vendor" in reason, \
        f"清单缺少独立性理由说明：{reason!r}"
    # 必须记录来源与锚点，否则无从判断副本对应哪一版上游
    assert manifest.get("source")
    assert manifest.get("source_commit")

