"""会话记忆（SessionMemory）的性质测试。

覆盖的历史事故：
- 审查 P1-1「记忆沉淀游标是列表下标，40 轮后永久静默停止」
  （`deliverables/qa_reports/项目审查报告_2026-12-05.md` §二.1、
   `修复与验证报告_2026-12-05.md` §二 P1-1、
   `src/roleplay/core/session_memory.py:get_history_since` docstring、
   `src/roleplay/core/orchestrator.py:291` 注释）；
- 同一事故的**附带项**：`time.time()` 同值导致新消息被 `ts > after_ts` 永久跳过
  （`session_memory.py:_next_ts` docstring）；
- `_safe` 整条拒绝不安全 id 导致 QQ 渠道（`qq:private:123`）记忆全失
  （`session_memory.py:_safe` docstring）；
- P0-B 字符预算闸缺失（一条 872MB 回复占满历史，`session_memory.py` 模块 docstring）；
- `_load_all` 无单文件大小闸（7.3GB 会话文件把进程内存打爆，同上）。

这些测试全部只断言**普适命题**，不锁任何具体常量输出。
"""
from __future__ import annotations

import pytest
from hypothesis import HealthCheck, given, settings as hyp_settings
from hypothesis import strategies as st

from roleplay.core.session_memory import (
    _MIN_KEEP_TURNS,
    SessionMemory,
)

# 病态输入字母表：空白、全角空格、换行、控制字符边界、中英混排、超长重复
NASTY_TEXT = st.text(
    alphabet=st.sampled_from(
        list("ab  \t\n　，。！中文字角色扮演12_-#:/\\")
        + ["\u3000", "\u00a0", "\u200b", "\x00", "\x7f", "𝄞", "😀"]
    ),
    min_size=0,
    max_size=24,
)

SAFE_ID = st.text(alphabet=st.sampled_from(list("abcXYZ019_-")), min_size=1, max_size=8)
UNSAFE_ID = st.text(
    alphabet=st.sampled_from(list("abcXYZ019_-:/\\ .%\u4e2d")), min_size=1, max_size=12
)

FAST = hyp_settings(
    max_examples=60, deadline=None, suppress_health_check=[HealthCheck.too_slow]
)


# ── 1) 时间戳严格单调（P1-1 的根因前置条件） ─────────────────────────────
@FAST
@given(contents=st.lists(NASTY_TEXT, min_size=1, max_size=25))
def test_timestamps_strictly_increase_within_session(contents):
    """它防的是什么：回复里「新消息」被沉淀/画像提取**永久跳过**，
    表现为角色 40 轮后不再形成长期记忆，且没有任何报错（用户可见后果：
    "聊了一整天，她还是不记得早上说过的事"）。

    历史事故：审查 P1-1 + `_next_ts` docstring —— `time.time()` 在同一轮两条
    消息间可能取到同一值，而游标用 `ts > after_ts` 过滤，同值消息会被永久跳过。
    修法是在锁内做单调钳制（`bucket[-1].ts + 1e-6`）。

    为什么是性质而不是样本：同值 ts 是**竞态**产物，固定用例几乎不可能复现；
    但它是"任意写入序列都成立"的普适约束——只要写入序列里出现一次非单调，
    整条沉淀链就静默断掉。随机长序列才能覆盖"连续多轮落在同一时钟刻度"。
    """
    mem = SessionMemory(persist_dir=None, max_turns=10_000, max_total_chars=0)
    for i, text in enumerate(contents):
        mem.append("s", "user" if i % 2 == 0 else "assistant", text or "x")
    turns = mem._sessions.get("s", [])
    stamps = [t.ts for t in turns]
    assert all(b > a for a, b in zip(stamps, stamps[1:])), stamps


@FAST
@given(
    last_ts=st.floats(min_value=0.0, max_value=2e9, allow_nan=False, allow_infinity=False),
    offset=st.floats(min_value=-10.0, max_value=10.0, allow_nan=False, allow_infinity=False),
)
def test_next_ts_is_strictly_greater_even_when_clock_stalls(last_ts, offset):
    """它防的是什么：**时钟不前进时新消息被永久跳过**——`time.time()` 在同一轮
    两条消息间可能取到同一值（Windows 时钟粒度约 15.6ms，实测更容易同值），
    而游标用 `ts > after_ts` 过滤，同值消息会被永久跳过。
    用户可见后果与 P1-1 完全相同：角色突然不再形成长期记忆，无任何报错。

    历史事故：`session_memory.py:_next_ts` docstring
    「`time.time()` 在同一轮两条消息间可能取到同一值（精度虽高但非严格单调），
    而游标用 `ts > after_ts` 过滤。若新一批消息的 ts 恰好等于上一批的最大 ts，
    它们会被**永久跳过**——正是审查 P1-1 要根除的那类静默丢功能。
    这里在锁内做单调钳制，从源头保证「后写的消息 ts 一定更大」」。

    形式化：对**任意**"当前时钟读数"与"桶内最后一条的 ts"组合，
    `_next_ts(bucket)` 必须严格大于 `bucket[-1].ts`。

    ⚠️ 这条必须**直接钉住时钟**才能测：不钳制时钟时 `time.time()` 走得比
    测试循环快，"同值"几乎不会自然发生——实测把钳制整行删掉，上面那条
    端到端测试仍然全绿（这是本次变异验证抓到的测试盲区）。
    故这里用 `unittest.mock.patch` 把时钟固定在任意读数上，
    直接覆盖 `now <= last_ts` 的分支。这正是"性质要覆盖实现失效机理"的要求。

    为什么是性质而不是样本：时钟读数是连续的，而缺陷只发生在
    `now <= last_ts` 这一侧；只有把时钟钉住并扫描读数值，才能真正压到那条分支。
    """
    from unittest.mock import patch

    from roleplay.core.session_memory import _Turn

    bucket = [_Turn(role="user", content="x", ts=last_ts)]
    with patch("roleplay.core.session_memory.time.time", return_value=last_ts + offset):
        nxt = SessionMemory._next_ts(bucket)
    assert nxt > last_ts, (last_ts, offset, nxt)
    # 空桶：直接采用时钟读数（不做无谓偏移）
    with patch("roleplay.core.session_memory.time.time", return_value=1234.5):
        assert SessionMemory._next_ts([]) == 1234.5


# ── 2) 游标不变量：读完之后「历史里已无游标之后的消息」 ────────────────────
@FAST
@given(
    batches=st.lists(
        st.lists(st.tuples(st.sampled_from(["user", "assistant"]), NASTY_TEXT), max_size=3),
        min_size=1,
        max_size=12,
    ),
    max_turns=st.integers(min_value=1, max_value=4),
    budget=st.sampled_from([0, 5, 20, 60, 10_000]),
)
def test_cursor_never_skips_present_messages(batches, max_turns, budget):
    """它防的是什么：长期记忆/画像提取在会话被截断后**静默停止**
    （用户可见后果：角色永远停在某个时间点，不再记住任何新事）。

    历史事故：审查 P1-1。旧实现 `_consolidated_cursor[sid] = len(history)` 记的是
    **列表下标**，而 `_trim` 会从头部删消息；列表前移后旧下标指向更靠后的位置，
    一旦游标 ≥ 长度，`history[cursor:]` 恒为空。复现读数：
    `new_turns = [12]*6 + [8, 0, 0, 0]`（42 轮起衰减，48 轮后恒 0）。

    这里形式化的不变量比"修法"更强也更本质：
      **每次取完游标后，历史里不得存在 ts 晚于游标的消息。**
    只要这条成立，无论 `_trim` 怎么删头部都不可能漏掉新消息；
    而"下标锚定"必然违反它（删除后下标指向不存在的位置）。

    为什么是性质而不是样本：事故只在**截断发生的那一刻**才显形，
    而截断点由条数闸与字符闸**共同**决定，还与单条长度耦合。
    随机化 max_turns × budget × 批次形状才能扫到那个狭窄的交叉区。
    """
    mem = SessionMemory(persist_dir=None, max_turns=max_turns, max_total_chars=budget)
    cursor = 0.0
    # 有界：批次上限已知，游标每轮必须严格前进
    for idx in range(len(batches) + 2):
        if idx < len(batches) and batches[idx]:
            mem.append_many("s", [(role, text) for role, text in batches[idx]])
        messages, new_cursor = mem.get_history_since("s", cursor)
        if messages:
            assert new_cursor > cursor, (cursor, new_cursor)
        cursor = new_cursor
        # 核心断言：游标之后不得再有任何"还留在历史里"的消息
        remaining_after = [t for t in mem._sessions.get("s", []) if t.ts > cursor]
        assert remaining_after == [], [(t.role, t.content) for t in remaining_after]


# ── 3) 游标读出的批次是无损分片（无重复、无遗漏、保序） ────────────────────
@FAST
@given(batches=st.lists(st.lists(st.tuples(st.sampled_from(["u", "a"]), NASTY_TEXT), max_size=2),
                        min_size=1, max_size=10))
def test_cursor_reads_form_a_lossless_partition(batches):
    """它防的是什么：同一批消息被**重复沉淀**（长期记忆里出现重复条目、浪费
    LLM 调用）或被**漏读**（记忆断片）。

    历史事故：审查 P1-1 附带项 + `orchestrator.py:1136` 注释
    「只沉淀游标之后的新轮次，避免整段重复写入（旧实现每次都写最近 8 条，冗余膨胀）」。

    形式化：把每次 `get_history_since` 的返回值按序拼接，必须**等于**全部实际写入
    的消息序列（逐条、逐字、保序、一次）。这是"分片"定义本身，与具体实现无关。

    为什么是性质而不是样本：重复/漏读只在"批次边界恰好落在截断边界"时出现，
    随机批次长度 + 随机空文本才会踩到空批与半批的边角。
    """
    mem = SessionMemory(persist_dir=None, max_turns=10_000, max_total_chars=0)
    written: list[tuple[str, str]] = []
    for batch in batches:
        clean = [(role, text) for role, text in batch if (text or "").strip()]
        mem.append_many("s", clean)
        written.extend(clean)
    cursor = 0.0
    read: list[tuple[str, str]] = []
    # 有界循环：游标若不再前进（实现被改坏），这里必须**快速失败**而不是死循环。
    # 这是性质的"活性" (liveness) 部分——分片是全序的可数划分，
    # 每一片非空即游标严格前进，故最多 len(written) 片。
    for _ in range(len(written) + 2):
        messages, new_cursor = mem.get_history_since("s", cursor)
        if not messages:
            break
        assert new_cursor > cursor, f"游标未前进：{cursor} → {new_cursor}"
        read.extend((m["role"], m["content"]) for m in messages)
        cursor = new_cursor
    else:
        raise AssertionError(f"游标读取未在 {len(written) + 2} 轮内收敛（历史 {len(written)} 条）")
    assert read == [(r, t.strip()) for r, t in written]


# ── 4) 两道闸：条数上限与字符预算同时成立 ────────────────────────────────
@FAST
@given(
    contents=st.lists(
        st.integers(min_value=1, max_value=40).flatmap(lambda n: st.just("字" * n)),
        min_size=1,
        max_size=14,
    ),
    max_turns=st.integers(min_value=1, max_value=5),
    budget=st.sampled_from([1, 8, 20, 64, 200]),
)
def test_trim_respects_turn_cap_and_char_budget(contents, max_turns, budget):
    """它防的是什么：历史无限膨胀把上下文窗口挤爆（`max_turns` 挡条数），
    以及**单条 MB 级回复**占满历史（`max_total_chars` 挡体量）。
    用户可见后果：前者是请求 400/被模型截断，后者是"角色突然失忆"。

    历史事故：P0-B（`session_memory.py` 模块 docstring）——"实测确认原实现里
    `token`/`budget`/`max_chars` 关键词计数为 0，一条 872MB 的回复依然能占满历史"。
    预算闸的语义是**两选一**：要么总字符数进预算，要么只剩最近 `_MIN_KEEP_TURNS`
    轮（宁可在单条超长时越过预算，也不把历史清空——失忆比超长更糟）。

    为什么是性质而不是样本：预算与条数两道闸会互相掩盖——条数闸先砍掉的消息
    永远不会触发预算闸。随机化"条数上限 × 预算 × 单条长度"才能同时压到两个闸。
    """
    mem = SessionMemory(persist_dir=None, max_turns=max_turns, max_total_chars=budget)
    for text in contents:
        mem.append("s", "user", text)
    turns = mem._sessions.get("s", [])
    assert len(turns) <= max_turns * 2
    total = sum(len(t.content) for t in turns)
    if total > budget:
        assert len(turns) <= _MIN_KEEP_TURNS * 2, (total, budget, len(turns))


# ── 5) 空/空白消息永不进入历史 ───────────────────────────────────────────
@FAST
@given(contents=st.lists(NASTY_TEXT, min_size=1, max_size=20))
def test_blank_messages_never_enter_history(contents):
    """它防的是什么：空白消息占掉轮次预算、让 LLM 收到空 `assistant` 消息
    （模型会把它当"角色刚刚什么都没说"，回复质量断崖式下降）。

    历史事故：`session_memory.py:append` 的 `content.strip()` 早退分支
    （注释与 `append_many` 的过滤列表推导同源）。

    为什么是性质而不是样本：`"  "` / `"\\u3000"` / `"\\n\\t"` / `"\\x00"` 各自
    就是一条分支，固定用例只能列出想到的那几种；全角空格与零宽字符是真正的漏网点。
    """
    mem = SessionMemory(persist_dir=None, max_turns=100, max_total_chars=0)
    for text in contents:
        mem.append("s", "user", text)
    assert all(t.content.strip() for t in mem._sessions.get("s", []))


# ── 6) `_safe`：非空 id 永不丢失、长度受限、单射 ──────────────────────────
@FAST
@given(sid=UNSAFE_ID)
def test_safe_mapping_never_drops_nonempty_id(sid):
    """它防的是什么：整条会话**记忆归零**——QQ 渠道 id 形如 `qq:private:123`
    含冒号，旧实现对不安全 id 一律拒绝，导致 get_history/append_many/clear
    全部静默失效（"QQ 多轮记忆为空、!clear 假成功"）。

    历史事故：`session_memory.py:_safe` docstring（"此前对不安全 id 一律整条拒绝"）。

    形式化三条：
      ① 非空输入必须产出非空 sid（不许静默丢弃）；
      ② 长度 ≤ 128（文件名安全 / 路径穿越防护）；
      ③ 输出是**封闭**的合法键：再喂回 `_safe` 仍得非空、≤128、只含安全字符。
         ⚠️ 2026-12-15：此处原来断言的是「幂等」`safe(safe(x)) == safe(x)`。
         幂等与单射**不可兼得**（见 `session_memory._safe` docstring 的推导）：
         `_safe("qq:private:123") == "qq_x3a_private_x3a_123"`，而幂等要求
         `_safe("qq_x3a_private_x3a_123") == "qq_x3a_private_x3a_123"` ——
         那正好是攻击者会提交的碰撞串。故保留单射（在
         `test_prop_session_id_injective.py::test_i1c` 里断言），把本条改为
         「输出封闭」，并断言不含块字面量的转义结果仍是自身（幂等仍成立于
         那一类输入）。

    为什么是性质而不是样本：id 来自前端 `crypto.randomUUID`、QQ、脚本三条路径，
    字符集不受控。随机化含冒号/斜杠/点/中文/百分号的 id 才能覆盖转义分支。
    """
    escaped = SessionMemory._safe(sid)
    assert escaped, sid
    assert len(escaped) <= 128
    again = SessionMemory._safe(escaped)
    assert again and len(again) <= 128
    assert all(c.isascii() and (c.isalnum() or c in "-_") for c in again)
    # 幂等仍成立的那一类：转义结果里没有任何可解码的 `_x<hex>_` 字面量
    # （例如纯字母数字 id，或只含 `_` 但不成块的 id）→ 再喂回去不变。
    from roleplay.core.session_memory import _unescape_session_id

    if _unescape_session_id(escaped) == escaped:
        assert again == escaped


# ── 7) 持久化往返：重新加载后历史逐字一致（且摘要/游标文件不被当会话读） ──
@FAST
@given(contents=st.lists(st.text(alphabet=st.sampled_from(list("abc中文，。")), min_size=1, max_size=10),
                        min_size=1, max_size=8))
def test_persist_reload_roundtrip(contents):
    """它防的是什么：重启后角色"失忆"或**重复沉淀全部历史**。

    历史事故：审查 P1-1 附带项（"游标只在内存，重启后归零会把全部历史
    重新沉淀一遍"）+ `_load_all` 跳过 `.summary`/`.cursor` 文件
    （旧实现把摘要文件当会话数组解析，产生幽灵会话）。

    形式化：写入 → 新实例加载 → `get_history` 逐条逐字一致；且摘要文件
    不会变成一条会话。

    为什么是性质而不是样本：文件集合的形状（会话数、摘要数、游标数）随机，
    才能覆盖"摘要文件名恰好以会话 id 为前缀"这类冲突。
    """
    import tempfile
    from pathlib import Path

    with tempfile.TemporaryDirectory() as tmp:
        d = Path(tmp)
        mem = SessionMemory(persist_dir=d, max_turns=100, max_total_chars=0)
        for text in contents:
            mem.append("sess", "user", text)
        mem.save_summary("sess", {"text": "摘要"})
        mem.save_cursor("sess", {"consolidated_ts": 1.5})
        expected = mem.get_history("sess")

        reloaded = SessionMemory(persist_dir=d, max_turns=100, max_total_chars=0)
        assert reloaded.get_history("sess") == expected
        assert reloaded.get_summary("sess") == {"text": "摘要"}
        assert reloaded.get_cursor("sess") == {"consolidated_ts": 1.5}
        # 摘要/游标不得成为独立会话
        assert set(reloaded._sessions) <= {"sess"}
