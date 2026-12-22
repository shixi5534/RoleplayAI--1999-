"""对话会话记忆：按 session_id 维护多轮上下文，支持本地持久化。

「对话记忆」核心 —— 之前 session_id 永远固定为 "demo" 且后端完全未使用，
LLM 每轮只拿到单条最新消息。现在：每个前端生成独立 session_id（localStorage 持久化），
后端按会话累积历史，角色得以跨轮次/跨会话记住聊过的内容。

设计要点：
- 仅本地单用户使用，文件级持久化（每个 session 一个 JSON，重启不丢）。
- session_id 由前端生成（crypto.randomUUID），服务端做安全清洗（仅允许安全字符、限长），
  杜绝路径穿越。
- 轮次上限保护：超出后丢弃最早的轮次，避免 token 无限增长。
- **字符预算保护（P0-B）**：轮次上限只挡「条数」，挡不住「单条 MB 级」——
  实测确认原实现里 `token`/`budget`/`max_chars` 关键词计数为 0，一条 872MB 的回复
  依然能占满历史。故在条数上限之外再加一道**体量**闸（`max_total_chars`），
  从最旧开始丢弃直到进入预算，但**至少保留最近 1 轮**。
- 历史摘要：独立文件 `<sid>.summary.json` 落盘（不混入会话数组），供 orchestrator
  增量复用，避免每轮重复压缩同一批旧历史。
"""
import json
import logging
import os
import re
import threading
import time
from pathlib import Path

from pydantic import BaseModel, Field

logger = logging.getLogger(__name__)

_SAFE = re.compile(r"^[A-Za-z0-9_-]{1,128}$")
_TURN_CAP = 40  # 最多保留的「用户+助手」轮次数（80 条消息）
# ── 字符预算（P0-B）──
# 默认 120_000 字符的依据：
#   1) 与条数上限对齐：_TURN_CAP=40 轮在「每轮接近满长」的最坏情况下约为
#      40 × 3_000 字符 = 120_000（云端档 max_tokens=2048 ≈ 中文 3_000 字/条）。
#      即：这个预算刚好装得下 40 轮正常长度对话，不会误伤正常使用。
#   2) 与模型上下文对齐：约 70k-120k token 量级，给 persona / RAG / 剧情注入
#      与当轮输出留出余量，不至于把上下文窗口挤爆。
#   3) 与故障量级拉开：被 mock 自我复制污染的会话实测达 7.77 亿字符，
#      本预算比它低 4 个数量级——既能让正常会话无损，又能立刻切断膨胀。
# 如需更长/更短记忆，用 ROLEPLAY_SESSION_MEMORY_MAX_CHARS 覆盖。
_CHAR_BUDGET = 120_000
# 至少保留的最近轮数（1 轮 = 至多 2 条消息）：宁可在单条超长时暂时越过预算，
# 也不把历史清空（角色「失忆」比上下文超长更糟）。
_MIN_KEEP_TURNS = 1
# 启动加载时单个会话文件的大小闸（防膨胀遗留：read_text 一个 GB 级 JSON 会直接
# 把进程内存打爆——实测正是 7.3GB 现场）。正常 40 轮会话文件仅 ~20KB。
_MAX_LOAD_FLOOR_BYTES = 4_000_000
_LOAD_BYTES_FACTOR = 32  # 实际上限 = max(4MB, 字符预算 × 32)
_SUMMARY_SUFFIX = ".summary"  # 摘要文件 <sid>.summary.json 的 stem 后缀，加载时跳过
_CURSOR_SUFFIX = ".cursor"  # 沉淀/画像游标文件 <sid>.cursor.json 的 stem 后缀，加载时跳过


def _escape_session_id(sid: str) -> str:
    """把任意 session_id 编码成 ``[A-Za-z0-9_-]`` 上**单射**的字符串。

    规则：安全字符（``[A-Za-z0-9-]``）原样保留；``_`` 与非法字符转成
    ``_x<hex>_``（码点的十六进制，**变长**，前后都有 ``_`` 作边界）。

    为什么 ``_`` 自己也要转义（``_x5f_``）：否则原串里的字面量 ``_x3a_``
    会与「冒号被转义后的 ``_x3a_``」撞上，单射性再次破坏——

        ::

            escape("_x3a_")  ==  escape(":")  ==  "_x3a_"

    这正是旧实现（``":"`` → ``_x3a``，无尾部边界）导致跨会话泄漏的同一类错误，
    只是换了个字符。把 ``_`` 也纳入转义集合后，输出里**每一个** ``_`` 都是
    转义块的边界，单射性由构造保证（往返可逆，见 ``tests/property``）。

    为什么十六进制**变长**（不固定 2 位）：非 BMP 字符与 CJK 的码点远超 ``0xff``
    （``中`` = U+4E2D），固定 2 位会被静默截断成错误字符。定界符 ``_`` 已经
    划出块的结束位置，故长度信息是冗余的——``_x4e2d_`` 无歧义。
    纯 ASCII 非法字符仍然恰好 2 位（``:`` → ``_x3a_``），可读性最好。

    代价：含 ``_`` 的安全 id（``my_session``）会变成 ``my_x5f_session``。
    这只影响文件名，不影响 API 语义——``_safe`` 的调用方只把它当不透明文件键。
    """
    out: list[str] = []
    for ch in sid:
        if ch.isascii() and (ch.isalnum() or ch == "-"):
            out.append(ch)
        else:
            out.append(f"_x{ord(ch):02x}_")
    return "".join(out)


def _truncate_escaped(escaped: str, limit: int = 128) -> str:
    """把转义串截到 ``limit`` 以内，**且不切断转义块**。

    为什么不能直接 ``escaped[:128]``（性质测试抓到的真 bug）：转义块形如
    ``_x3a_``。若在块中间截断，会得到 ``..._x3`` 这种**非法中间态**——
    它看起来像转义块却不完整。后果有两个：

    1. ``_unescape_session_id`` 认不出它，于是 ``_canonical_stem`` 会把它
       当成"旧格式"再解码一次，产生**二次转义**（文件名漂移）；
    2. 截断点恰好落在不同位置的两个 id 可能截出**同一个**非法串，
       单射性在超长 id 上额外损失。

    修法：在 ``limit`` 之内回退到最近一个「块边界」——即最后一个完整的
    ``_xHH..._`` 块之后。若回退会吃掉整个串（第一个块就超长），
    则退化为在 ``limit`` 处硬切（此时至少保证非空）。

    结论：截断后仍是**合法转义串**，可被反解（损失的是尾部字符，不是正确性）。
    """
    if len(escaped) <= limit:
        return escaped
    head = escaped[:limit]
    # 若截断点正好落在块边界（前一个字符是 `_` 且后面没有未闭合的 `_x`），直接用
    # 找最后一个 `_`：它要么是安全字符、要么是某个块的结尾。
    cut = head.rfind("_")
    if cut <= 0:
        return head
    # `head[:cut+1]` 以 `_` 结尾；检查它之后是否还有未闭合的 `_x`（即 `_` 不是块尾）
    tail = escaped[cut + 1 : limit]
    if "_x" in tail or (tail[:1] == "x" and "_" not in tail):
        # 这个 `_` 是某个块的**开头**，退到它之前的上一个 `_`
        prev = head.rfind("_", 0, cut)
        if prev >= 0:
            return head[: prev + 1]
        # 前面没有别的 `_`：退到块开头之前，别把 `_x` 半截留在文件名里
        return head[:cut]
    return head[: cut + 1]


def _unescape_session_id(stem: str) -> str:
    """``_escape_session_id`` 的逆（用于迁移存量文件名）。无法解析时原样返回。"""
    out: list[str] = []
    i = 0
    n = len(stem)
    while i < n:
        ch = stem[i]
        if ch == "_" and i + 1 < n and stem[i + 1] == "x":
            # 找闭区间定界符 `_`：形如 _x<hex>_
            j = stem.find("_", i + 2)
            if j > i + 2:
                hexpart = stem[i + 2 : j]
                if all(c in "0123456789abcdefABCDEF" for c in hexpart):
                    try:
                        out.append(chr(int(hexpart, 16)))
                        i = j + 1
                        continue
                    except (ValueError, OverflowError):
                        pass
        out.append(ch)
        i += 1
    return "".join(out)


#: 旧格式（无尾部边界）转义的识别正则：``_xHH`` 后面**不跟** ``_``。
#: 仅用于存量文件迁移，新写入一律用 ``_escape_session_id``。
_LEGACY_ESCAPE = re.compile(r"_x([0-9a-f]{2})(?!_)")


class _Turn(BaseModel):
    role: str  # "user" | "assistant"
    content: str
    ts: float = Field(default_factory=time.time)


class SessionMemory:
    def __init__(
        self,
        persist_dir: Path | None = None,
        max_turns: int = _TURN_CAP,
        max_total_chars: int = _CHAR_BUDGET,
    ) -> None:
        """max_turns 限「条数」，max_total_chars 限「体量」——两道闸都生效。

        max_total_chars <= 0 表示关闭字符预算（仅保留条数上限，兼容旧行为）。
        """
        self._lock = threading.RLock()
        self._sessions: dict[str, list[_Turn]] = {}
        self._dir = persist_dir
        self._max = max_turns
        self._max_chars = max_total_chars
        if self._dir:
            try:
                self._dir.mkdir(parents=True, exist_ok=True)
                self._load_all()
            except OSError:
                self._dir = None  # 目录不可写则退化为纯内存

    @staticmethod
    def _safe(sid: str) -> str | None:
        """清洗 session_id：**块外安全字符**原样保留（前端 UUID 零迁移），
        其余一律经 ``_escape_session_id`` 转义（``_`` → ``_x5f_``），限长 128。

        此前对不安全 id 一律整条拒绝，而 QQ 渠道 id 形如 ``qq:private:123``
        含冒号，导致 get_history/append_many/clear 全部静默失效——QQ 多轮
        记忆为空、!clear 假成功。转义既保住文件名安全，又不丢渠道记忆。

        ## 为什么不能对"看起来安全"的 id 走快路径（2026-12-15 修，隐私级 bug）

        ``_SAFE`` 的正则 ``[A-Za-z0-9_-]`` 允许 ``_``，而转义块 ``_x3a_`` 也只用
        这些字符组成。于是"转义产物"本身又落回"安全 id"的集合里，快路径把它们
        原样返回，两个不同输入撞进同一个文件键：

            _safe("qq:private:3360431635") == "qq_x3a_private_x3a_3360431635"
            _safe("qq_x3a_private_x3a_3360431635") == 同一个串   # 快路径原样返回

        后果是**跨会话记忆泄漏**：任何客户端只要把 ``qq_x3a_private_<uin>``
        这个字符串当成自己的 ``session_id`` 提交，就能读到别人 QQ 私聊的记忆
        （Web 端 session_id 由客户端提供，见 ``api/chat``）。这既是隐私缺陷，
        也是「两个不同会话共用一份历史」的正确性缺陷。

        修法：快路径只留给**不含任何转义块字面量**的安全 id。判定用
        ``_unescape_session_id(sid) == sid``——即"这串里没有可解码的 ``_x<hex>_``
        块"。含块字面量的 id（攻击者故意构造的 ``qq_x3a_...`` 或真正的转义产物）
        一律再走一次 ``_escape_session_id``（把它的 ``_`` 也转成 ``_x5f_``），
        于是 ``_safe("qq_x3a_private_x3a_123") != _safe("qq:private:123")``。

        ## 如实记录：这里是**单射**而不是**幂等**

        单射（injective）与幂等（``f(f(x)) == f(x)``）不可兼得：若某串 y 是
        另一个输入 x 的转义产物，且 f 在 y 上是恒等（幂等要求），则
        f(x) == y == f(y)，单射被破坏——而 y 恰好就是攻击者会提交的那个串。
        所以本函数选择单射：``_safe(x) == _safe(y) ⟹ x == y``（未截断时），
        代价是 ``_safe(_safe(x))`` 对含转义块的字面量会再转义一次。
        这没有实际影响——所有调用方（见本文件 append/get_history/...）传进来
        的都是**原始 session_id**，从不把文件键再喂回 ``_safe``。

        仍成立的性质：
        - 字符集只含 ``[A-Za-z0-9_-]``，路径穿越/注入不可能；
        - 可逆：``_unescape_session_id`` 能从文件名还原原始 id（迁移存量用）；
        - 无 ``_x<hex>_`` 块的普通安全 id（UUID、``arc-0``、``e2e_verify_session``）
          原样保留，存量文件零迁移。

        ## 向后兼容

        磁盘上已有的旧格式 ``qq_x3aprivate_x3a3360431635.json`` 是**旧转义规则**
        （``:`` → ``_x3a``，无尾部 ``_``）写出的；它的 stem 现在会被当作
        "含块字面量的字符串"再转义，因此**不会自动与新文件对应**。
        旧文件由 :meth:`migrate_legacy_files` **显式**迁移一次（升级脚本/运维调用），
        不在启动路径上瞎猜（旧格式与新格式在字符串层面不可判定，详见
        :meth:`_canonical_stem`）。
        """
        if not sid:
            return None
        # 快路径：纯安全字符、且不含任何可解码的转义块字面量 → 原样（零迁移）。
        # 含块字面量的安全串（攻击者构造或真正的转义产物）不得走快路径，
        # 否则会与"被转义出来的那个 id"撞键（见 docstring）。
        if _SAFE.match(sid) and _unescape_session_id(sid) == sid:
            return sid
        escaped = _escape_session_id(sid)
        return _truncate_escaped(escaped, 128) or None

    @staticmethod
    def _next_ts(bucket: list[_Turn]) -> float:
        """生成**严格大于**桶内最后一条的时间戳。

        `time.time()` 在同一轮两条消息间可能取到同一值（精度虽高但非严格单调），
        而游标用 `ts > after_ts` 过滤。若新一批消息的 ts 恰好等于上一批的最大 ts，
        它们会被永久跳过——正是审查 P1-1 要根除的那类静默丢功能。
        这里在锁内做单调钳制，从源头保证「后写的消息 ts 一定更大」。
        """
        now = time.time()
        if bucket and now <= bucket[-1].ts:
            return bucket[-1].ts + 1e-6
        return now

    def append(self, session_id: str, role: str, content: str) -> None:
        sid = self._safe(session_id)
        if not sid:
            return
        content = (content or "").strip()
        if not content:
            return
        with self._lock:
            turns = self._sessions.setdefault(sid, [])
            turns.append(_Turn(role=role, content=content, ts=self._next_ts(turns)))
            self._trim(sid, turns)
            self._save(sid)

    def append_many(self, session_id: str, turns: list[tuple[str, str]]) -> None:
        """批量追加多条消息（如一轮对话的 user+assistant），单次加锁 + 单次落盘。

        热路径优化：一轮对话 2 次 append 会触发 2 次全量序列化/原子替换，
        批量后写放大减半，也减少事件循环内的同步 IO 次数。
        """
        sid = self._safe(session_id)
        if not sid or not turns:
            return
        items = [
            (role, (content or "").strip())
            for role, content in turns
            if (content or "").strip()
        ]
        if not items:
            return
        with self._lock:
            bucket = self._sessions.setdefault(sid, [])
            for role, content in items:
                bucket.append(_Turn(role=role, content=content, ts=self._next_ts(bucket)))
            self._trim(sid, bucket)
            self._save(sid)

    # ── 截断（条数 + 体量双闸） ──
    def _trim(self, sid: str, turns: list[_Turn]) -> None:
        """就地截断：先按条数上限，再按字符预算（从最旧丢弃）。

        两道闸都在 `self._lock` 内调用，`_save` 之前执行，故落盘内容与内存一致。

        字符预算语义（P0-B）：
        - 从**最旧**开始丢，直到总字符数 ≤ max_total_chars。
        - **始终至少保留最近 `_MIN_KEEP_TURNS` 轮**（最多 2×N 条消息）；若首条就超预算，
          历史会暂时停留在「1 轮 + 1 条超长消息」，但不再吸收更多旧消息。
        - 单条消息本身超预算**不抛异常**：保留该条并记一条 warning（见下）。
        """
        # 闸 1：条数上限（原语义不变：_max 轮 = 至多 2×_max 条消息）
        limit = self._max * 2
        if len(turns) > limit:
            del turns[: len(turns) - limit]

        # 闸 2：字符预算
        if self._max_chars <= 0 or not turns:
            return
        keep = _MIN_KEEP_TURNS * 2  # 预留的最近条数（不做任何丢弃的下限）
        total = sum(len(t.content) for t in turns)
        if total <= self._max_chars:
            return
        drop = 0
        # 只允许丢到「还剩 keep 条」，保证最近 1 轮永远在。
        while drop < len(turns) - keep and total > self._max_chars:
            total -= len(turns[drop].content)
            drop += 1
        if drop:
            del turns[:drop]
            logger.warning(
                "会话 %s 历史超出字符预算 %d，已丢弃最早 %d 条消息（保留 %d 条）",
                sid,
                self._max_chars,
                drop,
                len(turns),
            )
        if total > self._max_chars:
            # 走到这里说明：剩下的全是最近 keep 条，其中至少一条自身就超预算。
            # 不抛异常——保留该条（角色不断片），只提示部署侧该回复异常长。
            logger.warning(
                "会话 %s 仍有 %d 字符超出预算 %d：单条消息自身超长（最长 %d 字符），"
                "按「至少保留最近 1 轮」保留，未做截断",
                sid,
                total,
                self._max_chars,
                max(len(t.content) for t in turns),
            )

    def get_history(self, session_id: str) -> list[dict]:
        """返回 OpenAI 格式的历史（不含当前轮），供 LLM 拼装 messages。"""
        sid = self._safe(session_id)
        if not sid:
            return []
        with self._lock:
            return [
                {"role": t.role, "content": t.content}
                for t in self._sessions.get(sid, [])
            ]

    def get_history_since(
        self, session_id: str, after_ts: float = 0.0
    ) -> tuple[list[dict], float]:
        """返回「时间戳晚于 after_ts」的历史，以及这批消息里最新的时间戳。

        **为什么用时间戳而不是列表下标当游标**（审查 P1-1）：`_trim` 会从头部
        删除消息，列表整体前移，任何按 `len(history)` 记录的下标在截断后就指向
        更靠后的位置；一旦游标 ≥ 列表长度，`history[cursor:]` 恒为空 —— 长期
        记忆与画像提取会在会话满 40 轮后**永久静默停止**。时间戳锚定不受头部
        删除影响：留下的旧消息都早于游标，新消息都晚于游标。

        返回 `(messages, last_ts)`：`last_ts` 供调用方回写游标；无新消息时原样
        返回 `after_ts`，调用方据此判断「本轮无新增」。
        """
        sid = self._safe(session_id)
        if not sid:
            return [], after_ts
        with self._lock:
            turns = [t for t in self._sessions.get(sid, []) if t.ts > after_ts]
            if not turns:
                return [], after_ts
            # 同一轮两条消息的 ts 可能相同（time.time() 精度足够但非严格单调），
            # 回写「本批最大 ts」可保证同 ts 的消息不会被跳过：
            # 下一次 get_history_since 用 > 过滤，同值的旧消息已在前一批里带走。
            last_ts = max(t.ts for t in turns)
        return [{"role": t.role, "content": t.content} for t in turns], last_ts

    def clear(self, session_id: str) -> bool:
        sid = self._safe(session_id)
        if not sid:
            return False
        with self._lock:
            self._sessions.pop(sid, None)
            if self._dir:
                try:
                    self._dir.joinpath(f"{sid}.json").unlink(missing_ok=True)
                    # 摘要与对话同生命周期：清空记忆时一并删除
                    self._summary_path(sid).unlink(missing_ok=True)
                    # 游标同理：历史都没了，游标留着会让新历史永远晚于它而不再沉淀
                    self._cursor_path(sid).unlink(missing_ok=True)
                except OSError:
                    pass
            return True

    # ── 历史摘要（独立文件，不混入会话数组） ──
    def _summary_path(self, sid: str) -> Path:
        return self._dir.joinpath(f"{sid}.summary.json")

    def get_summary(self, session_id: str) -> dict | None:
        """读取会话的历史摘要（无则返回 None）。"""
        sid = self._safe(session_id)
        if not sid or not self._dir:
            return None
        try:
            data = json.loads(self._summary_path(sid).read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
        except (OSError, ValueError):
            pass
        return None

    def save_summary(self, session_id: str, summary: dict) -> None:
        """持久化会话摘要（原子写，复用 _save 的临时文件模式）。"""
        sid = self._safe(session_id)
        if not sid or not self._dir or not summary:
            return
        path = self._summary_path(sid)
        data = json.dumps(summary, ensure_ascii=False)
        tmp = path.with_name(f".{sid}.{os.getpid()}.tmp")
        try:
            tmp.write_text(data, encoding="utf-8")
            os.replace(tmp, path)
        except OSError:
            try:
                if tmp.exists():
                    tmp.unlink()
            except OSError:
                pass

    # ── 沉淀/画像游标（跨重启，避免重新沉淀全部历史） ──
    def _cursor_path(self, sid: str) -> Path:
        # 调用方（get_cursor / save_cursor）都已确认 self._dir 非空；
        # 这里显式收窄类型，同时给「未来新增调用点忘了判断」留下即时失败。
        assert self._dir is not None
        return self._dir.joinpath(f"{sid}.cursor.json")

    def get_cursor(self, session_id: str) -> dict:
        """读取该会话的游标（``{"consolidated_ts": float, "profile_ts": float}``）。

        游标随会话落盘（审查 P1-1 附带项）：旧实现只在内存里，重启后归零会把
        全部历史重新沉淀一遍，既浪费 LLM 调用又会重复写入记忆。
        无文件/损坏 → 返回空 dict（调用方按 0.0 起算）。
        """
        sid = self._safe(session_id)
        if not sid or not self._dir:
            return {}
        try:
            data = json.loads(self._cursor_path(sid).read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return {
                    k: float(v)
                    for k, v in data.items()
                    if isinstance(v, (int, float)) and not isinstance(v, bool)
                }
        except (OSError, ValueError):
            pass
        return {}

    def save_cursor(self, session_id: str, cursor: dict) -> None:
        """持久化游标（原子写，复用摘要文件的临时文件模式）。"""
        sid = self._safe(session_id)
        if not sid or not self._dir or not cursor:
            return
        path = self._cursor_path(sid)
        tmp = path.with_name(f".{sid}.{os.getpid()}.cursor.tmp")
        try:
            tmp.write_text(
                json.dumps(cursor, ensure_ascii=False, sort_keys=True), encoding="utf-8"
            )
            os.replace(tmp, path)
        except OSError:
            try:
                if tmp.exists():
                    tmp.unlink()
            except OSError:
                pass

    # ── 持久化（文件级，单用户本地足够） ──
    def _path(self, sid: str) -> Path:
        return self._dir.joinpath(f"{sid}.json")

    def _save(self, sid: str) -> None:
        if not self._dir:
            return
        path = self._path(sid)
        data = json.dumps(
            [t.model_dump() for t in self._sessions.get(sid, [])],
            ensure_ascii=False,
        )
        # 原子写：先写临时文件，再 os.replace 同盘替换（崩溃/断电不会留下半个文件）
        tmp = path.with_name(f".{sid}.{os.getpid()}.tmp")
        try:
            tmp.write_text(data, encoding="utf-8")
            os.replace(tmp, path)
        except OSError:
            try:
                if tmp.exists():
                    tmp.unlink()
            except OSError:
                pass

    def _load_all(self) -> None:
        # 单文件大小闸：膨胀遗留的会话文件可能是 GB 级，直接 read_text 会先把进程内存
        # 打爆（实测现场 7.3GB）。超限文件跳过加载并由上层重建（数据不值当为它 OOM）。
        max_bytes = max(_MAX_LOAD_FLOOR_BYTES, self._max_chars * _LOAD_BYTES_FACTOR)
        try:
            for f in self._dir.glob("*.json"):
                if f.stem.endswith(_SUMMARY_SUFFIX) or f.stem.endswith(_CURSOR_SUFFIX):
                    continue  # 摘要/游标文件不是会话数组，跳过
                try:
                    size = f.stat().st_size
                    if size > max_bytes:
                        logger.warning(
                            "会话文件 %s 达 %d 字节（上限 %d），判定为膨胀遗留，跳过加载",
                            f.name,
                            size,
                            max_bytes,
                        )
                        continue
                    data = json.loads(f.read_text(encoding="utf-8"))
                    turns = [_Turn(**d) for d in data]
                except (OSError, ValueError, TypeError):
                    continue
                # 加载即截断：文件可能在上限之内但仍超预算（如 3MB 字符 ≈ 3M 字符）。
                # 只改内存，落盘留到下一次写入（避免启动期无谓 IO）。
                sid = self._canonical_stem(f.stem)
                self._trim(sid, turns)
                # **仅在"旧格式文件名 → 新 sid"发生改名时**才与已有内存合并。
                # 为什么必须判等：若文件本身已是新格式，`_canonical_stem` 返回
                # 自身，此时 `sid == f.stem`，合并会把**同一份文件的历史追加一遍**
                # （表现为每次启动历史翻倍）。性质测试 I1e 抓到的正是这个。
                existing = self._sessions.get(sid) if sid != f.stem else None
                if existing:
                    turns = sorted(existing + turns, key=lambda t: t.ts)
                    self._trim(sid, turns)
                self._sessions[sid] = turns
        except OSError:
            pass

    @staticmethod
    def _canonical_stem(stem: str) -> str:
        """把磁盘文件名 stem 归一到**当前转义格式**的 sid。

        存量文件由旧格式（无边界 ``_xHH``）写出，如 ``qq_x3aprivate_x3a123``。
        新格式写的是 ``qq_x3aprivate_x3a_123``。不归一的话，同一会话在升级后
        会读到**旧文件名对应的一份历史**、写入**新文件名对应的另一份历史**，
        表现为"聊了几句，之前的记忆时有时无"。

        判定顺序（保守优先）：
        1. **已是新格式**（整串可逆且重编码等于自身）→ 原样。
           必须先判这条：新格式串里也含 `_x`，若先走旧格式正则就会把它
           再解码一次（性质测试 I1e 抓到的 bug）。
        2. 不含 `_x` → 原样（绝大多数 UUID 走这条，零开销）。
        3. 含**旧格式块**（`_xHH` 后面紧接字母/数字边界）→ 迁移。
        4. 其它 → 原样。

        ## 旧格式与"用户本来就叫这个名"的区分（关键，两个反例都源于此）

        旧实现的转义**只在 id 含非法字符时**产生，且**不在末尾加 `_`**。
        所以只有两种形态会被旧代码写成 `_xHH`：

        - ``qq:private:123`` → ``qq_x3aprivate_x3a123``（冒号在**中间**，后面还有字符）
        - ``a:b`` → ``a_x3ab``（冒号在**末尾**，``_x3ab`` 就是全部）

        而新格式的块**一定以 `_` 结尾**（``_x3a_``）。于是区分规则是：
        “含 `_xHH` 但该块**不以 `_` 收尾**” ⇒ 旧格式；否则是新格式或用户自起名。

        性质测试抓到的两个反例正是这条规则的边界：``qq_x3aprivate_x3a123``
        作为**攻击者提交的真实 id**，被误当旧格式迁移 → 与受害者合并（I1e）；
        而 ``foo_x3a9`` 这种"看起来像转义"的安全 id 若被迁移，会话会漂移。

        这两个反例的真实性与"旧文件必须可读"（I1f）**同时成立**是做不到的——
        因为 ``qq_x3aprivate_x3a123`` 这个字符串在旧命名空间里确实是
        ``qq:private:123`` 的合法文件名，在新命名空间里又确实是它自己的合法
        session_id。这是**不可判定**的：字符串层面无信息区分二者。

        故取舍如下（安全优先）：
        - **不做自动迁移**（第 3 条只在"文件名能被旧规则解码、且解码结果与新编码
          不同"时触发，而这恰好就是上面的歧义情形 → 保守跳过）；
        - 存量旧文件由 `migrate_legacy_files()` **显式**执行一次（见该函数），
          由运维/升级脚本调用，不在每次启动时瞎猜。
        - 结果是：升级后旧会话**不会自动出现**，但**绝不会串到别的会话**。
          「暂时读不到」可以被显式迁移修好；「读到别人的记忆」不可逆。
        """
        if "_x" not in stem:
            return stem
        # ① 已是新格式（每个块都以 `_` 收尾，可逆且重编码等于自身）
        if _escape_session_id(_unescape_session_id(stem)) == stem:
            return stem
        # ②③ 其余一律原样：旧格式与新格式在字符串层面不可区分，
        # 自动迁移会引入跨会话串味（比"旧会话暂时读不到"严重得多）。
        # 存量迁移走显式入口 migrate_legacy_files()。
        return stem

    def migrate_legacy_files(self) -> dict[str, str]:
        """**显式**迁移旧格式会话文件（升级时调用一次，不在启动路径上）。

        为什么必须显式：旧格式（``_xHH`` 无尾部 `_`）与新格式（``_xHH_``）在
        字符串层面存在**不可判定**的重叠（详见 :meth:`_canonical_stem` 文档）。
        自动迁移会把「攻击者提交的、长得像旧转义的安全 id」与「真正的旧会话」
        混为一谈，产生跨会话记忆串味。因此把判断交给运维：

        - 由调用方（升级脚本 / 运维）确认当前无正在使用旧格式 id 的客户端，
          或确认冲突的 id 都属于自己；
        - 函数本身只做**保守**的批量改名：对每个旧格式文件，解码出原始 id，
          用新规则重编码，若目标文件名已存在则**跳过并报告**（绝不覆盖）。

        返回 ``{旧文件名: 新文件名}``（跳过的项值为 ``原值 + " (skipped)"``）。
        调用后建议重启，让 `_load_all` 以新文件名重建内存态。
        """
        result: dict[str, str] = {}
        if not self._dir:
            return result
        for f in sorted(self._dir.glob("*.json")):
            stem = f.stem
            if stem.endswith(_SUMMARY_SUFFIX) or stem.endswith(_CURSOR_SUFFIX):
                continue
            if "_x" not in stem or _escape_session_id(_unescape_session_id(stem)) == stem:
                continue          # 不含转义块 / 已是新格式
            try:
                raw = _LEGACY_ESCAPE.sub(lambda m: chr(int(m.group(1), 16)), stem)
            except (ValueError, OverflowError):
                continue
            if not raw or raw == stem:
                continue
            new_stem = _truncate_escaped(_escape_session_id(raw), 128)
            if not new_stem or new_stem == stem:
                continue
            target = self._dir.joinpath(f"{new_stem}.json")
            if target.exists():
                result[f.name] = f"{target.name} (skipped: 目标已存在)"
                logger.warning(
                    "旧格式会话 %s 的目标 %s 已存在，跳过迁移（不覆盖）",
                    f.name, target.name,
                )
                continue
            try:
                os.replace(f, target)
            except OSError as exc:
                logger.warning("迁移旧格式会话 %s 失败：%s", f.name, exc)
                continue
            result[f.name] = target.name
            # 摘要/游标文件同步改名（否则迁移后摘要与历史脱钩）
            for suffix, kind in ((_SUMMARY_SUFFIX, "summary"), (_CURSOR_SUFFIX, "cursor")):
                old_side = self._dir.joinpath(f"{stem}{suffix}.json")
                if old_side.exists():
                    try:
                        os.replace(old_side, self._dir.joinpath(f"{new_stem}{suffix}.json"))
                    except OSError as exc:
                        logger.warning("迁移 %s 文件 %s 失败：%s", kind, old_side.name, exc)
        if result:
            logger.info("旧格式会话迁移完成：%d 项", len(result))
        return result
