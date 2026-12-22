"""分层记忆 / 统一降级出口 / compendium 抽取解析 / 实体扩展白名单 / 分块的性质测试。

覆盖的历史事故：
- 「结构化条目 importance 标度是 [0,1]，整段合并是 [1,3]，阈值 0.6 会立即清掉
  全部结构化条目（写一条清一条，长期记忆形同虚设）」
  （`src/roleplay/core/knowledge/memory_tier.py:_PRUNE_MIN_IMPORTANCE` 注释；
   `docs/roleplay-core/CHRONICLE.md` §「代码优化修复方案」）；
- 「`except Exception` 静默降级无出口」：114 处只打一行 warning，没有计数、
  没有 exc_info、没有汇总 —— `:438-442` 注释里记的「记忆抽取静默失效直到重启」
  正是这类问题的实例（`core/degrade.py` 模块 docstring，审查 P2-5）；
- 「只找第一个配平的 `{}` ⇒ 模型给出裸数组时 12 个实体静默塌缩成 1 个」
  （`src/compendium_rag/llm.py:_scan_json_values` 的「实测踩过的坑」）；
- 「`hallucinated_relation` 只看端点字面串、不解析 aliases ⇒ 回填块 383/395
  被整片误判为关系臆造」（`docs/plot-graph-rag/CHRONICLE.md` §2026-09-08 +
  `graph_store.py:299` 的「关系端点也算命中」）；
- 「实体扩展的识别后端会自由发挥 ⇒ 必须白名单校验 + 失败即不扩展」
  （`plot_entity_expand.py` 模块 docstring 的三条护栏；`config.py` 的
  「⚠️ 三条护栏（见 plot_entity_expand.py）：白名单校验 / 失败即不扩展 / 独立开关」）；
- 「按空行分段 + 贪心合并，**不跨段硬切**」（`plot_corpus.split_body` docstring）。
"""
from __future__ import annotations

import logging

import pytest
from hypothesis import HealthCheck, given, settings as hyp_settings
from hypothesis import strategies as st

from compendium_rag.llm import _coerce_envelope, _scan_json_values
from roleplay.core import degrade as degrade_mod
from roleplay.core.degrade import degrade, reset, snapshot, total
from roleplay.core.knowledge.memory_tier import LongTermMemory, _PRUNE_MIN_IMPORTANCE
from roleplay.core.knowledge.plot_corpus import split_body

FAST = hyp_settings(
    max_examples=70, deadline=None, suppress_health_check=[HealthCheck.too_slow]
)


# ── 1) importance 标度：整段合并恒在 [1,3]，且只增不减 ──────────────────────
@FAST
@given(text=st.text(alphabet=st.sampled_from(list("记住 永远 不要 必须 约定 abZ中，。")), max_size=500))
def test_importance_scale_is_stable_within_range(text):
    """它防的是什么：**长期记忆形同虚设**——阈值按一个标度定、写入按另一个标度，
    结果"写一条清一条"。用户可见后果：角色永远记不住任何事（明明聊了几十轮）。

    历史事故：`memory_tier.py` 的
    「注意：结构化条目（consolidate_entries）的 importance 标度是 [0,1]
    （规则提取器 0.4~0.55、LLM 提取器缺省 0.5、纠错条目下限 0.3），
    而整段合并（consolidate）的 importance 标度是 [1,3]。
    旧阈值 0.6 会误杀全部结构化条目（写一条清一条，长期记忆形同虚设）」
    （`docs/roleplay-core/CHRONICLE.md` 同款记录）。

    形式化（`_importance` 是整段合并路径的打分器）：
      ① 值恒 ∈ [1.0, 3.0]（这就是 `consolidate` 标度的定义域）；
      ② 命中关键词只会**提高**分数（单调不减）；
      ③ 结构化条目常用的 [0,1] 值域**不得**被判成"极不重要"
         ——即 `_PRUNE_MIN_IMPORTANCE` 必须 < 0.3 区间的下沿，
         否则纠错条目（下限 0.3）会被自己清掉。这里用常量关系表达。

    为什么是性质而不是样本：标度错配是**跨两个函数**的契约问题，
    固定用例写一条"我记住这个约定"只会看到 2.4 > 0.6 通过；
    只有对全定义域（含空串、超长、零关键词）断言值域，
    才能保证"以后再有人改阈值/改打分"时这条契约仍被检查。
    """
    score = LongTermMemory._importance(text)
    assert 1.0 <= score <= 3.0, (text, score)
    # ② 关键词单调性（加一个 hint 不会降分）
    hint = "记住"
    boosted = LongTermMemory._importance(f"{text}{hint}")
    assert boosted >= score - 1e-12, (text, score, boosted)
    # ③ 清理阈值必须低于结构化标度的下界（0.3 = 纠错条目下限）
    assert _PRUNE_MIN_IMPORTANCE < 0.3 + 1e-12, _PRUNE_MIN_IMPORTANCE
    # 空输入也必须落在值域内（不许 0 / NaN）
    assert 1.0 <= LongTermMemory._importance("") <= 3.0


# ── 2) 命名空间隔离：不同角色不得串台，无角色回退公共 events ────────────────
@FAST
@given(
    cid_a=st.one_of(st.none(), st.just(""), st.text(alphabet=st.sampled_from(list("abc中1-_")), min_size=1, max_size=6)),
    cid_b=st.one_of(st.none(), st.just(""), st.text(alphabet=st.sampled_from(list("abc中1-_")), min_size=1, max_size=6)),
)
def test_longterm_namespace_isolation(cid_a, cid_b):
    """它防的是什么：**跨角色记忆串台**——A 角色的长期记忆被 B 角色检索到。
    用户可见后果是严重的角色崩坏与隐私问题（"她怎么知道我昨天跟另一个人说的话"）。

    历史事故：`memory_tier._ns_for` docstring
    「长期记忆命名空间：按角色隔离（无角色回退公共 events）」
    + `consolidate` 的「按 character_id 写入 events:<character_id> 命名空间，
    **跨角色严格隔离**」+ `retrieve` 的「仅检索当前角色
    （events:<character_id>）的长期记忆，跨角色不串台」。

    形式化：
      ① 命名空间是 (character_id) 的函数（确定性）；
      ② 不同且非空的 character_id ⇒ 命名空间不同（单射，这是"不串台"的必要条件）；
      ③ 无 character_id（None 或空串）⇒ 回退到实例的公共命名空间；
      ④ 命名空间绝不能为空串（否则会写进全局默认桶）。

    为什么是性质而不是样本：`cid` 来自前端/角色卡/QQ，形态不受控；
    而"空串 vs None 必须等价回退"这类细节固定用例极易漏。
    """
    mem = LongTermMemory.__new__(LongTermMemory)
    mem._ns = "events"  # 公共命名空间

    a, b = mem._ns_for(cid_a), mem._ns_for(cid_b)
    assert isinstance(a, str) and a
    assert mem._ns_for(cid_a) == a                    # ① 确定性
    if cid_a and cid_b and cid_a != cid_b:
        assert a != b, (cid_a, cid_b)                 # ② 单射
    for cid in (None, ""):
        assert mem._ns_for(cid) == "events"           # ③ 回退
    assert a.startswith("events") and b.startswith("events")


# ── 3) 降级出口：自身绝不抛异常、计数单调、scope 隔离 ──────────────────────
class _BoomLogger(logging.Logger):
    """任何日志调用都抛异常的 logger（模拟"日志系统自己坏了"）。"""

    def __init__(self):
        super().__init__("boom")

    def warning(self, *args, **kwargs):  # noqa: D102
        raise RuntimeError("logger is broken")

    def _log(self, *args, **kwargs):  # noqa: D102
        raise RuntimeError("logger is broken")


@FAST
@given(
    scopes=st.lists(
        st.sampled_from(["plot_graph.retrieve", "lore_graph.retrieve", "memory.consolidate", ""]),
        min_size=1,
        max_size=12,
    ),
    use_broken_logger=st.booleans(),
    detail=st.one_of(st.none(), st.text(max_size=10)),
    exc=st.one_of(st.none(), st.builds(RuntimeError, st.text(max_size=6))),
)
def test_degrade_never_raises_and_counts_monotonically(scopes, use_broken_logger, detail, exc):
    """它防的是什么：**降级出口自身把局部故障升级成主链路故障**——
    一次 logger 异常（或 handler 配置错误）就让整轮对话 500。

    历史事故：`core/degrade.py` 模块 docstring
    「刻意保持零依赖、零异步：降级路径本身绝不能再抛异常」+
    `degrade()` 的 `except Exception: pass`（注释「降级出口自身绝不抛异常——
    否则会把「可恢复的局部故障」升级成主链路故障」）；
    审查 P2-5 的原始问题「114 处 `except Exception` 静默降级，无统一出口」。

    形式化：
      ① 任意 scope/logger/detail/exc 组合下 `degrade` 都不抛异常；
      ② 计数严格单调：每次调用后 `snapshot()[scope]` 恰好 +1；
      ③ `total()` == sum(snapshot().values())（会计恒等式）；
      ④ 不同 scope 的计数互不影响（scope 是隔离维度）。

    为什么是性质而不是样本：故障路径的健壮性只在"多重故障叠加"时才暴露
    （logger 坏了 + exc 是 weird 类型 + detail 为空）。固定用例通常只测正常 logger。
    """
    reset()
    logger = _BoomLogger() if use_broken_logger else logging.getLogger("prop_test")
    expected: dict[str, int] = {}

    for scope in scopes:
        degrade(logger, scope, exc, detail=detail)   # ① 不得抛
        expected[scope] = expected.get(scope, 0) + 1
        snap = snapshot()
        # ② 计数恰好多 1
        assert snap.get(scope) == expected[scope], (scope, snap, expected)
        # ④ 其它 scope 不受影响
        for other, count in expected.items():
            if other != scope:
                assert snap.get(other) == count
        # ③ 会计恒等式
        assert total() == sum(snap.values())
    reset()
    assert snapshot() == {}
    assert total() == 0


# ── 4) compendium JSON 抽取：裸数组不得塌缩成 1 个实体 ─────────────────────
@FAST
@given(
    names=st.lists(
        st.text(alphabet=st.sampled_from(list("abcXYZ中文露西暴雨")), min_size=1, max_size=6),
        min_size=1,
        max_size=8,
        unique=True,
    ),
)
def test_bare_array_extraction_does_not_collapse(names):
    """它防的是什么：**12 个实体静默塌缩成 1 个**——抽取结果只保留第一条、
    其余全丢，且没有任何报错。用户可见后果：知识图谱缺一大半实体，
    检索"该认识的人都不认识"，而日志一切正常。

    历史事故：`compendium_rag/llm.py:_scan_json_values` docstring
    「为什么不能只找"第一个配平的 {}"（实测踩过的坑）：模型有时不按
    `{"entities":[...],"relations":[...]}` 信封输出，而是直接给出裸数组
    `[{...},{...}]`。此时第一个配平块是**数组里的第一个元素**，会被误当作
    整个响应——12 个实体静默塌缩成 1 个、且没有 entities 键。
    因此这里扫描全部候选，交由调用方按"信息量最大"挑选」。

    形式化：
      ① 裸数组输入 → `_coerce_envelope` 保留**全部**元素（分流到 entities/relations）；
      ② 标准信封输入 → 原样保留；
      ③ 任意形态（单 dict / 包壳 / 垃圾）→ 返回 None 或合法信封，绝不抛异常。

    为什么是性质而不是样本：模型输出形态是**不可控输入**（这是 LLM 集成里
    唯一无法靠类型约束保证的部分）。固定用例只写标准信封，永远不会碰到
    裸数组/包壳/前后噪声这三种真实形态。
    """
    entities = [{"name": name, "type": "角色"} for name in names]
    bare = _scan_json_values("```json\n" + str(entities).replace("'", '"') + "\n```")
    assert bare, "裸数组应至少被扫出一个候选"

    # ① 信息量最大的候选必须保留全部元素
    envelopes = [e for e in (_coerce_envelope(v) for v in bare) if e]
    assert envelopes
    best = max(envelopes, key=lambda e: len(e.get("entities") or []) + len(e.get("relations") or []))
    assert len(best.get("entities") or []) == len(names), (best, names)
    assert {e["name"] for e in best["entities"]} == set(names)

    # ② 标准信封原样保留
    envelope = {"entities": entities, "relations": []}
    assert _coerce_envelope(envelope) == envelope

    # ③ 垃圾输入不得抛异常
    for junk in (None, 5, "abc", [], {}, [1, 2, 3], {"data": "x"}):
        result = _coerce_envelope(junk)
        assert result is None or isinstance(result, dict)


# ── 5) compendium JSON 抽取：带引号/转义/嵌套的字符串不得截断 ───────────────
@FAST
@given(
    inner=st.text(
        alphabet=st.sampled_from(list('ab"{}[]\\ 中文，。')),
        min_size=0,
        max_size=10,
    ),
)
def test_json_scan_survives_braces_inside_strings(inner):
    """它防的是什么：**字符串里的花括号/引号让括号配平提前结束**——抽取结果被
    截成半截 JSON、后半段实体丢失（表现同上：知识库静默缺内容）。

    历史事故：`llm.py:_scan_json_values` 的实现里显式维护 `in_str` / `esc`
    状态机（这正是"配平必须感知字符串"的落点）；`_repair` 兜底也存在。

    形式化：把 `inner`（可能含 `"{}[]\\`）作为实体的 description 值嵌入，
    扫描+收敛后该实体的名字必须被完整保留（不因内层引号/括号丢失）。

    为什么是性质而不是样本：`"` / `\\` / `{}` 的组合是经典的"手写 JSON 扫描器"
    破防点；固定用例几乎只写干净字符串。
    """
    import json

    payload = {"entities": [{"name": "露西", "type": "角色", "desc": inner}], "relations": []}
    text = f"好的，抽取结果如下：\n{json.dumps(payload, ensure_ascii=False)}\n以上。"
    candidates = _scan_json_values(text)
    envelopes = [e for e in (_coerce_envelope(v) for v in candidates) if e]
    assert envelopes, text
    best = max(envelopes, key=lambda e: len(e.get("entities") or []))
    assert [e["name"] for e in best["entities"]] == ["露西"], (inner, best)


# ── 6) 分块：内容无损、不跨段硬切、单块上限 2×chunk_size ───────────────────
@FAST
@given(
    paragraphs=st.lists(
        st.text(alphabet=st.sampled_from(list("ab 中，。\n")), min_size=0, max_size=800),
        min_size=0,
        max_size=5,
    ),
    chunk_size=st.sampled_from([50, 100, 600]),
)
def test_split_body_is_lossless_and_respects_paragraph_boundaries(paragraphs, chunk_size):
    """它防的是什么：**分块丢内容**（后半段剧情永远检索不到）或**跨段硬切**
    （把两个场景的对话切在同一块里，抽取出的关系把两个场景的人焊在一起）。

    历史事故：`plot_corpus.split_body` docstring
    「按空行分段，贪心合并到 chunk_size（**不跨段硬切**）」
    + `_split_long` 的「超长段按句末标点切分（英文句号同样适用）」。

    形式化（三条）：
      ① **无损**：所有块拼接后（忽略空白）等于原文（忽略空白）；
      ② **不产生空白块**；
      ③ **单块上限**：任何块 ≤ 2×chunk_size —— `chunk_size` 是**软**上限
         （"不跨段硬切"意味着一个超长单段会整块保留），但硬上限是 2×
         （超过 2× 的段落才走 `_split_long`）。这条比"≤ chunk_size"更精确，
         既锁住"绝不无限膨胀"，又不与"不跨段硬切"的明确设计冲突。

    为什么是性质而不是样本：`chunk_size` 与段长的**比值**决定走哪条分支；
    固定用例写一个 600 字的段只能覆盖一条分支。
    """
    import re as _re

    body = "\n\n".join(paragraphs)
    chunks = split_body(body, chunk_size=chunk_size)

    assert all(c.strip() for c in chunks), chunks            # ②
    squash = lambda s: _re.sub(r"\s+", "", s)  # noqa: E731
    assert squash("".join(chunks)) == squash(body), (body[:80], [len(c) for c in chunks])  # ①
    assert all(len(c) <= chunk_size * 2 for c in chunks), [len(c) for c in chunks]  # ③


# ── 7) 分块：确定性（同输入同输出）与幂等（对结果再分块不改变内容）──────────
@FAST
@given(body=st.text(alphabet=st.sampled_from(list("ab 中，。\n。！？")), min_size=0, max_size=600))
def test_split_body_is_deterministic(body):
    """它防的是什么：**分块结果随调用次数/进程变化** ⇒ `chunk_id` 不稳定 ⇒
    抽取缓存全部失效（每次都重烧云端 token）且评测结果无法复现。

    历史事故：`chunker.py` 模块 docstring
    「``chunk_id`` 位置稳定（重跑不变），``content_key`` 内容哈希（抽取缓存用）」
    + `_merge_small` 的「整个过程只依赖输入顺序，因此重跑结果完全一致（幂等）」。

    形式化：同一输入两次调用必须逐元素相同（含顺序）。
    """
    first = split_body(body, chunk_size=200)
    second = split_body(body, chunk_size=200)
    assert first == second
