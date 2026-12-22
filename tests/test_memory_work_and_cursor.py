"""2026-12-15 审查修复的回归锁定：游标 / 后台记忆任务 / 长期记忆注入。

每条对应一个**静默**缺陷（不抛异常、只是功能悄悄失效）：

=  =============================================================  ==================
#  缺陷                                                          用户可见后果
=  =============================================================  ==================
P0  `_set_cursor` 合并写盘时把另一个游标写成 0.0                 每轮重新沉淀全部历史
P1  `_last_memory_turns` 是实例字段 → 并发请求互相覆盖             A 读到 B 的长期记忆
P1  `_memory_turns` 只认 subject=="user"（LLM 写「用户」）        一半真记忆进不了 history
P2  `_run_memory_work` 醒来时再看 `count % every`（计数已涨）     该跑的沉淀被跳过
P2  `clear_session` 只在途任务的引用 pop，不取消/不作废           清空记忆后旧任务把历史写回
=  =============================================================  ==================
"""
from __future__ import annotations

import asyncio
import tempfile
from pathlib import Path

import pytest

from roleplay.core.emotion.detector import KeywordEmotionDetector
from roleplay.core.knowledge.embedder import HashingEmbedder
from roleplay.core.knowledge.vector_store import KnowledgeBase
from roleplay.core.llm.mock import MockLLMProvider
from roleplay.core.orchestrator import ChatOrchestrator
from roleplay.core.rag.memory import InMemoryVectorStore
from roleplay.core.session_memory import SessionMemory


def _orch(tmp_path, **kw):
    kb = KnowledgeBase(HashingEmbedder(dim=64), persist_dir=Path(tmp_path) / "kb")
    sm = SessionMemory(persist_dir=Path(tmp_path) / "sessions")
    orch = ChatOrchestrator(
        llm=MockLLMProvider(),
        emotion=KeywordEmotionDetector(enabled=False),
        rag=InMemoryVectorStore(),
        enable_emotion=False,
        session_memory=sm,
        knowledge_base=kb,
        enable_longterm=False,
        enable_profile=False,
        **kw,
    )
    return orch, sm


# ── P0：两个游标合并写同一文件，不能互相清零 ────────────────────────────────
def test_set_cursor_does_not_zero_the_sibling_cursor(tmp_path):
    """旧实现：`_cursor_value(sid,'consolidated_ts')` 只装它自己的 cache，
    `_set_cursor(sid,'profile_ts',300)` 合并两个 cache 写盘 → consolidated_ts=0.0。
    读回后两条沉淀链互相把对方游标归零 → 整段历史被**重复沉淀**。
    """
    orch, sm = _orch(tmp_path)
    sm.save_cursor("s", {"consolidated_ts": 100.0, "profile_ts": 50.0})
    # 先读一个（旧实现只装这一个）
    assert orch._cursor_value("s", "consolidated_ts") == 100.0
    # 再写另一个
    orch._set_cursor("s", "profile_ts", 300.0)
    assert sm.get_cursor("s") == {"consolidated_ts": 100.0, "profile_ts": 300.0}
    # 新实例（模拟重启）能读到两个真值，不是 0
    orch2, _ = _orch(tmp_path)
    assert orch2._cursor_value("s", "consolidated_ts") == 100.0
    assert orch2._cursor_value("s", "profile_ts") == 300.0


def test_set_cursor_writes_the_real_values_not_zeros(tmp_path):
    """旧代码 `cache.get(k, 0.0)` 里 k 是 cursor key 而 cache 以 sid 为键 →
    永远取不到 → 落盘恒为 {0.0, 0.0}（重启后全部历史重新沉淀）。"""
    orch, sm = _orch(tmp_path)
    orch._set_cursor("s", "consolidated_ts", 123.5)
    assert sm.get_cursor("s")["consolidated_ts"] == 123.5

    orch._set_cursor("s", "profile_ts", 77.0)
    cur = sm.get_cursor("s")
    assert cur["consolidated_ts"] == 123.5
    assert cur["profile_ts"] == 77.0


# ── P1：并发请求不得共享"本轮"状态 ────────────────────────────────────────
def test_prepare_full_returns_memory_turns_instead_of_stashing_on_self():
    """`_last_memory_turns` 曾是实例字段：`_prepare_full` 在会话锁**之外**执行，
    两个并发请求会互相覆盖 → A 请求拿到 B 的长期记忆（串味）。
    现在 memory_turns 是返回值，self 上不再有这两个字段。
    """
    from roleplay.models.chat import ChatRequest

    orch = ChatOrchestrator(
        llm=MockLLMProvider(),
        emotion=KeywordEmotionDetector(enabled=False),
        rag=InMemoryVectorStore(),
        enable_emotion=False,
        enable_longterm=False,
        enable_profile=False,
    )
    assert not hasattr(orch, "_last_memory_turns")
    assert not hasattr(orch, "_last_layers")

    async def go():
        return await orch._prepare_full(ChatRequest(session_id="s", message="你好"))

    out = asyncio.run(go())
    assert len(out) == 5, f"_prepare_full 应返回 5 元组，实际 {len(out)}"
    assert isinstance(out[4], list)


def test_memory_turns_accepts_chinese_subject():
    """LLM 提取器（中文提示词）把 subject 写成「用户」，规则层写 "user"。
    旧判断 `subj != "user"` 让那 6/12 条真记忆永远进不了 history。
    """
    from roleplay.core.orchestrator import ChatOrchestrator

    class _C:
        def __init__(self, text, subj):
            self.text = text
            self.metadata = {"namespace": "events:wu_ming_zhe", "subject": subj}

    orch = object.__new__(ChatOrchestrator)
    chunks = [
        _C("用户是一名图书管理员", "用户"),
        _C("用户养了一只猫", "user"),
        _C("角色自己的话", "assistant"),
    ]
    turns = ChatOrchestrator._memory_turns(orch, chunks)
    users = [t["content"] for t in turns if t["role"] == "user"]
    assert users == ["用户是一名图书管理员", "用户养了一只猫"]


def test_event_coerce_normalizes_subject():
    from roleplay.core.knowledge.event_extractor import LLMEventExtractor

    e = LLMEventExtractor._coerce(
        {"type": "fact", "content": "用户是图书管理员", "subject": "用户", "importance": 0.9}
    )
    assert e is not None and e["subject"] == "user"
    e2 = LLMEventExtractor._coerce(
        {"type": "fact", "content": "角色的爱好", "subject": "角色", "importance": 0.5}
    )
    assert e2 is not None and e2["subject"] == "assistant"


# ── P2：调度时刻的快照（due）必须传进后台任务 ───────────────────────────────
async def test_memory_work_uses_schedule_time_due_snapshot():
    """旧实现 `_run_memory_work` 醒来时再看 `_turn_counts % every == 0`——
    任务 await prev 期间计数又涨了，本轮该跑的沉淀被**跳过**（游标也不推进）。
    """
    with tempfile.TemporaryDirectory() as td:
        orch = ChatOrchestrator(
            llm=MockLLMProvider(),
            emotion=KeywordEmotionDetector(enabled=False),
            rag=InMemoryVectorStore(),
            enable_emotion=False,
            enable_longterm=False,
            enable_profile=False,
        )
        orch._session_memory = SessionMemory(persist_dir=None)
        orch._consolidate_every = 6
        orch._turn_counts["s"] = 3  # 不是 6 的倍数（计数已被后续轮次推高）

        async def _noop(*a, **kw):
            return []

        called = {"n": 0}

        class _Tier:
            async def consolidate(self, *a, **kw):
                called["n"] += 1

            async def consolidate_entries(self, *a, **kw):
                called["n"] += 1

            def prune(self, **kw):
                pass

        orch._enable_longterm = True
        orch._memory_tier = _Tier()
        orch._enable_event_extract = False
        orch._session_memory.append("s", "user", "我喜欢咖啡")
        # 调度时刻判定为"该沉淀"→ 即使现在计数不是倍数也必须执行
        await orch._run_memory_work("s", None, due=(True, False), gen=0)
        assert called["n"] == 1
        # 反之：调度时判定"不该沉淀"→ 即使计数恰好是倍数也不该跑
        orch._turn_counts["s"] = 6
        await orch._run_memory_work("s", None, due=(False, False), gen=0)
        assert called["n"] == 1


async def test_clear_session_invalidates_in_flight_memory_task():
    """clear 后旧任务醒来会把刚删的历史又沉淀回去 → 用户点「清空记忆」没用。"""
    with tempfile.TemporaryDirectory() as td:
        orch = ChatOrchestrator(
            llm=MockLLMProvider(),
            emotion=KeywordEmotionDetector(enabled=False),
            rag=InMemoryVectorStore(),
            enable_emotion=False,
            enable_longterm=False,
            enable_profile=False,
        )
        orch._session_memory = SessionMemory(persist_dir=None)
        orch._consolidate_every = 1
        orch._turn_counts["s"] = 1

        started = asyncio.Event()
        release = asyncio.Event()
        wrote = {"n": 0}

        class _Tier:
            async def consolidate(self, *a, **kw):
                started.set()
                await release.wait()
                wrote["n"] += 1

            async def consolidate_entries(self, *a, **kw):
                started.set()
                await release.wait()
                wrote["n"] += 1

            def prune(self, **kw):
                pass

        orch._enable_longterm = True
        orch._enable_event_extract = False
        orch._memory_tier = _Tier()
        orch._session_memory.append("s", "user", "秘密")
        orch._schedule_memory_work("s", None, (True, False))
        await asyncio.wait_for(started.wait(), timeout=5)
        assert orch.clear_session("s")
        release.set()
        await orch.drain_memory_work()
        assert wrote["n"] == 0, "clear 之后在途任务仍把历史沉淀回长期记忆"
        assert "s" not in orch._turn_counts
        assert "s" not in orch._profile_cursor
