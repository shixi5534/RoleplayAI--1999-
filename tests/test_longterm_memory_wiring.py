"""长期记忆的**端到端可用性**——回归测试。

## 为什么要这个文件

2026-12-08 实机网页对话暴露：**长期记忆功能"看起来完整、实际完全不可用"**。
连聊 6 轮明确告知"我叫阿澈""我养了一只叫团子的猫""我妈住在杭州"，再开新会话问，
角色回答「名字我这儿是空的」「这个我说不清」。

排查出**五个叠加缺陷**，每一个都足以单独让功能失效：

============================  ==========================================================
缺陷                            后果
============================  ==========================================================
1. 事件提取只用 system 提示词    该网关不读 system → LLM 层 0 条产出，只剩正则层几条噪声
2. 规则层把 assistant 闲聊当 fact  「我不太记得自己有没有最喜欢的颜色」被存成用户事实
3. 规则层把提问当事实            「你喜欢什么」被存成 fact，且 BM25 score=1.0 排第一
4. `consolidate_entries` 无去重   同一句存 2 份，top_k=3 被重复项挤满
5. **`stream()` 不走 `_prepare_full`**  记忆只注入 `run()`；HTTP `/chat/stream` 完全失效
============================  ==========================================================

缺陷 5 最隐蔽：`orch.run()` 直调 **4/4 正确**，但网页（`/chat/stream`）**0/4**。
因为 `stream()` 为了"情感事件先于检索发出"，自己内联了检索与 prompt 拼装，
**不经过** `_prepare_full`。

本文件把上述每一条都钉成断言，防止"修好又退回去"。
"""
from __future__ import annotations

import asyncio

import pytest

from roleplay.core.knowledge.event_extractor import (
    LLMEventExtractor,
    RuleEventExtractor,
)


# ── 缺陷 1：事件提取的格式约束必须同时出现在 system 与 user ──

def test_event_extractor_dual_prompt():
    """缺陷 1：`_USER_TEMPLATE` 必须含格式约束与占位符。

    实测依据：约束只在 system 时该网关返回剧情续写（0 条），
    挪到 user 后返回 4 条正确事实。
    """
    tmpl = LLMEventExtractor._USER_TEMPLATE
    assert "{dialog}" in tmpl, "缺 {dialog} 占位符，对话无法注入"
    assert "JSON" in tmpl, "缺 JSON 格式要求"
    assert "content" in tmpl and "importance" in tmpl, "缺必需字段名"
    assert "对话：" in tmpl, "缺对话分隔标记"


# ── 缺陷 2/3：规则层不得把闲聊与提问存成事实 ──

def test_rule_extractor_ignores_assistant_turns():
    """缺陷 2：assistant 的话不该被当成用户事实。

    旧实现把「我不太记得自己有没有最喜欢的颜色」存成 `subject=user` 的 fact
    （因为它含关键词"喜欢"）。而这句话是**角色**说的，且内容是"我不记得"，
    存进长期记忆等于把噪声当用户画像。
    """
    r = RuleEventExtractor()
    turns = [
        {"role": "assistant", "content": "我不太记得自己有没有最喜欢的颜色"},
        {"role": "assistant", "content": "我最喜欢的颜色是深蓝色"},
    ]
    assert r.extract(turns) == [], "assistant 的话被存成了事实"


def test_rule_extractor_ignores_questions():
    """缺陷 3：提问不是事实。

    旧实现把「你喜欢什么」存成 fact，后果最严重：这条 5 字短串在 BM25 上对
    「你还记得我叫什么名字吗」拿到 **score=1.0 排第一**，把真记忆
    （「阿澈养了一只叫团子的猫」0.844）挤出 top-3。
    """
    r = RuleEventExtractor()
    for q in ("你喜欢什么", "我喜欢什么颜色？", "你记得我吗", "他是谁呢",
              "我们约定了什么吗"):
        got = r.extract([{"role": "user", "content": q}])
        assert got == [], f"提问被当事实存了：{q!r} -> {got}"


def test_rule_extractor_ignores_empty_claims():
    """缺陷 3 同族：空泛否认句（"不记得/说不上"）没有信息量。"""
    r = RuleEventExtractor()
    for t in ("我不记得了", "这个我说不上喜欢", "不知道约定是什么"):
        assert r.extract([{"role": "user", "content": t}]) == [], f"空泛句被存：{t!r}"


def test_rule_extractor_keeps_real_facts():
    """反向约束：**真的用户事实必须保留**（防止"全拦"式实现通过上面几条）。

    这是关键的对称断言——只测"该拦的拦了"，一个"什么都不提取"的实现也能全绿。
    """
    r = RuleEventExtractor()
    turns = [{"role": "user", "content": "我最喜欢的颜色是深蓝色"}]
    got = r.extract(turns)
    assert len(got) == 1, f"真事实被误杀：{got}"
    assert got[0]["content"] == "我最喜欢的颜色是深蓝色"
    assert got[0]["subject"] == "user"


def test_rule_extractor_occurred_round_is_turn_not_message_index():
    """缺陷 2 附带：`occurred_round` 必须是**对话轮次**，不是消息下标。

    旧实现填 `enumerate(turns)` 的 `i`，而一轮含 user+assistant 两条
    → 第 6 轮记成 round=10（实测）。这会让排查时"这条记忆说是第 10 轮但会话只有 7 轮"。
    """
    r = RuleEventExtractor()
    turns = [
        {"role": "user", "content": "我最喜欢深蓝色"},        # round 1
        {"role": "assistant", "content": "嗯"},
        {"role": "user", "content": "我讨厌下雨天"},          # round 2
        {"role": "assistant", "content": "嗯"},
        {"role": "user", "content": "我约定了要记住你"},      # round 3
        {"role": "assistant", "content": "嗯"},
    ]
    got = r.extract(turns)
    rounds = [e["occurred_round"] for e in got]
    assert rounds == [1, 2, 3], f"轮次算错：{rounds}（应为 [1,2,3]，不是消息下标）"


# ── 缺陷 4：长期记忆写入必须去重 ──

def test_consolidate_entries_deduplicates():
    """缺陷 4：同一事实重复沉淀时只能存一份。

    实测后果：同一句存 2 份，而长期记忆检索是 top_k=3 的稀缺资源
    ——三份重复就能把三条**不同**的真记忆全挤掉。
    """
    from roleplay.core.knowledge.factory import build_knowledge_base
    from roleplay.core.knowledge.memory_tier import LongTermMemory
    from roleplay.config import get_settings

    s = get_settings()
    kb = build_knowledge_base(s)          # 内存态即可，不写盘
    ltm = LongTermMemory(kb, decay_lambda=0.05, retention_days=60)
    ns = ltm._ns_for("dedup_probe")
    before = len(kb._data.get(ns, []))

    entries = [
        {"type": "fact", "content": "去重探针-用户是一名夜班护士",
         "subject": "user", "importance": 0.9, "occurred_round": 1},
    ]

    async def go():
        n1 = await ltm.consolidate_entries("s1", entries, character_id="dedup_probe")
        n2 = await ltm.consolidate_entries("s1", entries, character_id="dedup_probe")
        n3 = await ltm.consolidate_entries("s2", entries, character_id="dedup_probe")
        return n1, n2, n3

    n1, n2, n3 = asyncio.run(go())
    assert n1 == 1, f"首次应写入 1 条，实际 {n1}"
    assert n2 == 0, f"同会话重复应跳过，实际写入 {n2}"
    assert n3 == 0, f"跨会话同事实也应跳过（长期记忆的定义），实际写入 {n3}"

    after = len(kb._data.get(ns, []))
    assert after - before == 1, f"命名空间里应只多 1 条，实际多 {after - before}"


# ── 缺陷 5：stream() 路径必须也注入记忆（本文件最重要的一条）──

def test_memory_turns_built_for_character():
    """缺陷 5 前置：`_memory_turns` 能把 events 块转成历史对话形态。

    该网关只认「用户自己说过」的形态；system 里陈述"用户最喜欢深蓝色"它一律
    回"我不知道"（中英文都试过）。转成 user/assistant 历史后立刻正确。
    """
    from roleplay.core.orchestrator import ChatOrchestrator

    class _Chunk:
        def __init__(self, text, ns, subj="user"):
            self.text = text
            self.metadata = {"namespace": ns, "subject": subj}

    orch = ChatOrchestrator(
        llm=None, emotion=None, rag=None,
    ) if False else object.__new__(ChatOrchestrator)
    chunks = [
        _Chunk("我最喜欢的颜色是深蓝色", "events:wu_ming_zhe"),
        _Chunk("我养了一只叫团子的猫", "events:wu_ming_zhe"),
        _Chunk("角色自己的话", "events:wu_ming_zhe", subj="assistant"),
        _Chunk("无关资料", "lore_wu_ming_zhe"),
    ]
    turns = ChatOrchestrator._memory_turns(orch, chunks)
    # 2 条 user 事实 -> 各配一句 assistant 确认 -> 4 条 message
    assert len(turns) == 4, f"应为 4 条（2 事实 x 2），实际 {len(turns)}"
    users = [t["content"] for t in turns if t["role"] == "user"]
    assert users == ["我最喜欢的颜色是深蓝色", "我养了一只叫团子的猫"]
    # assistant 自述与非 events 块都不得进入
    assert all("角色自己的话" not in t["content"] for t in turns)
    assert all("无关资料" not in t["content"] for t in turns)


def test_stream_path_sets_memory_turns():
    """**缺陷 5 的核心回归**：`stream()` 也必须把长期记忆注入 history。

    `stream()` 为了"情感事件先于检索发出"而内联了检索与 prompt 拼装，
    **不调用 `_prepare_full`**。若只在 `_prepare_full` 里算 memory_turns，则：
    `orch.run()` 正确（4/4），但 HTTP `/chat/stream` 完全失效（0/4）——
    也就是**网页里角色永远想不起用户说过的事**，而单元测试全绿。

    （2026-12-15：memory_turns 不再是 `_last_memory_turns` 实例字段——那是
    并发串味的根因；现在是 `_prepare_full` 的返回值 / `stream()` 的局部变量。
    本测试断言的行为不变：`stream()` 传给 LLM 的 history 里必须有那条记忆。）

    本测试直接驱动 `stream()` 并断言行为。用一个假 LLM 与假检索，
    避免依赖真实网关。
    """
    from roleplay.core.orchestrator import ChatOrchestrator
    from roleplay.models.chat import ChatRequest

    calls = {"stream_args": None}

    class _LLM:
        async def generate_stream(self, **kw):
            calls["stream_args"] = kw
            yield "嗯。"

        async def generate(self, **kw):
            return "嗯。"

        async def aclose(self):
            return None

    class _Emotion:
        async def detect(self, text):
            from roleplay.models.chat import EmotionInfo

            return EmotionInfo()

    class _Store:
        pass

    orch = ChatOrchestrator(
        llm=_LLM(), emotion=_Emotion(), rag=_Store(), top_k=3,
        enable_emotion=True, enable_web=False, enable_longterm=False,
        enable_history_summary=False, enable_dynamic_followups=False,
        repetition_guard_enabled=False, refine_enabled=False,
        enable_event_extract=False,
    )
    # 注入一条"已检索到的长期记忆"，模拟检索命中的状态
    orch._memory_turns = lambda chunks: [
        {"role": "user", "content": "我最喜欢的颜色是深蓝色"},
        {"role": "assistant", "content": "记住了。"},
    ]

    async def fake_gather(req, card_obj, character_id):
        return ([type("C", (), {"text": "x", "metadata": {"namespace": "events:wu_ming_zhe"},
                                "score": 1.0})()], [], [], [], [])

    orch._gather_context = fake_gather

    async def go():
        req = ChatRequest(message="我最喜欢什么颜色？", session_id="stream-mem-test")
        async for _ in orch.stream(req):
            pass
        return calls["stream_args"]

    args = asyncio.run(go())
    assert args is not None, "generate_stream 未被调用"
    hist = args.get("history") or []
    texts = [str(h.get("content", "")) for h in hist]
    assert "我最喜欢的颜色是深蓝色" in texts, (
        f"stream() 路径未把长期记忆注入 history —— 这正是网页端记忆失效的根因。"
        f"实际 history={texts}"
    )
