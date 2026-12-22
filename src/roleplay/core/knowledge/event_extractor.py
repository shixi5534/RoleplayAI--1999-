"""长期记忆事件提取器（升级方案 C）：把对话轮次提取为事实/事件级条目。

设计（与用户画像提取器 extractors.py 同构，复用其健壮范式）：
- ``RuleEventExtractor``：同步规则层——按重要性关键词切句，永不失败（降级兜底）。
- ``LLMEventExtractor``：复用全局 LLMPort，输出
  ``[{type: fact|event, content, subject, predicate, object, importance}]``，
  ``asyncio.wait_for(timeout)`` + 异常只 logger.warning + JSON 三级解析兜底。
- ``extract_event_entries``：组合策略——LLM 可用时 LLM + 规则合并（LLM 优先、
  规则补漏）；否则仅规则（mock 零外发，与画像提取一致的隐私语义）。

条目由 memory_tier 逐条写入 events:<cid> 命名空间（text=单句事实，
meta 承载 type/subject/predicate/object/importance/occurred_round）。
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
from typing import Sequence

from ...config import Settings, get_settings
from ..llm.base import LLMPort
from ..llm.factory import build_llm

logger = logging.getLogger(__name__)

# 事件条目类型（LLM 输出与入库校验共用）
EVENT_ALLOWED_TYPES = ("fact", "event")

# 重要性提示词：命中这些关键词的句子视为更值得沉淀（与 memory_tier 共享语义）
_IMPORTANCE_HINTS = [
    "记住", "永远", "不要", "必须", "约定", "决定", "重要", "喜欢", "讨厌",
    "remember", "never", "always", "must", "promise", "decide", "important",
]

# 句子切分：中文/英文标点 + 换行。
# ⚠️ `？`/`?` **也在这里**，所以切出来的片段不再带问号 —— 判"是不是疑问句"
# 不能只看片段（见 `_sentence_contexts`）。
_SENT_SPLIT = re.compile(r"[。！？!?；;\n]+")

#: 片段内残留的疑问标记（切分后通常已无，兜一层）。
_HAS_QUESTION = re.compile(r"[?？]")

#: 疑问句的**尾部特征词**（不含问号，因为问号已被切分吃掉）。
_QUESTION_TAIL = re.compile(r"(?:什么|谁|哪|吗|呢|么|多少|如何|怎么|为什么)\s*$")

#: 空泛到没有信息量的句子（单独存在时不构成记忆）。
#: 例如 assistant 的「我不太记得自己有没有最喜欢的颜色」——它含关键词
#: "喜欢"、且是完整句，但内容是"我不记得"，属噪声。
_EMPTY_CLAIM = re.compile(r"(?:不记得|不知道|说不上|想不起|不清楚|忘了)")


def _sentence_contexts(text: str) -> list[tuple[str, bool]]:
    """把一段文本切成 ``(句子, 该句是否为疑问)`` 列表。

    为什么需要这个而不是直接 ``_SENT_SPLIT.split()``：分隔符包含 ``？``，
    切完就丢失了"这句原本是问句"的信息——而 ``_QUESTION_TAIL`` 的"以问号结尾"
    判据因此永远命不中（这是修复过程中真实踩到的坑：``"我喜欢什么颜色？"``
    被切成 ``"我喜欢什么颜色"`` 后不再以问号结尾，于是被当成了事实）。

    这里在切分时按分隔符类型同步记下标志。
    """
    out: list[tuple[str, bool]] = []
    buf: list[str] = []
    for ch in text:
        if ch in "。！？!?；;\n":
            seg = "".join(buf).strip()
            if seg:
                out.append((seg, ch in "？?"))
            buf = []
        else:
            buf.append(ch)
    seg = "".join(buf).strip()
    if seg:
        out.append((seg, False))
    return out



class RuleEventExtractor:
    """规则事件提取器：按重要性关键词切句 → 单句事实（永不失败）。"""

    def extract(self, turns: Sequence[dict]) -> list[dict]:
        """从对话轮次提取事实/事件条目（同步、永不失败）。

        turns: [{"role": "user"|"assistant", "content": "..."}]
        仅处理含重要性关键词的句子；条目为 dict（text/meta 由 memory_tier 组装）。

        ## 三条准入护栏（2026-12-08 实机实测后补，见各常量注释）

        1. **只采 user 的句子**（`role == "user"`）。长期记忆的语义是"记住**用户**
           说过的事实"；assistant 的话是角色的即兴发挥，不该被当成世界事实沉淀。
           旧实现把 assistant 的「我不太记得自己有没有最喜欢的颜色」也存成 fact。
        2. **排除疑问句**（`_QUESTION_TAIL`）：提问不是事实。
           旧实现把「你喜欢什么」存成 fact，并以 score=1.0 挤掉真记忆。
        3. **排除空泛否认句**（`_EMPTY_CLAIM`）："我不记得/说不上" 没有信息量。

        这三条都是**保守收窄**：宁可少存，也不要存进会污染检索的噪声——
        因为长期记忆是 top-k 稀缺资源（默认只取 3 条），一条噪声就能挤掉一条真记忆。
        """
        entries: list[dict] = []
        try:
            for i, turn in enumerate(turns):
                if not isinstance(turn, dict):
                    continue
                # 护栏 1：只记用户说的事实（见 docstring）
                if str(turn.get("role", "")) != "user":
                    continue
                text = str(turn.get("content") or "").strip()
                if not text:
                    continue
                for sent, is_question in _sentence_contexts(text):
                    if not sent or len(sent) < 4:
                        continue
                    # 护栏 2：疑问句不是事实。
                    # `is_question` 来自切分时对分隔符的记录（问号已在切分中丢弃，
                    # 只看片段会漏判）。再叠一层"以疑问词收尾"覆盖无问号的疑问句。
                    if is_question or _HAS_QUESTION.search(sent) or _QUESTION_TAIL.search(sent):
                        continue
                    # 护栏 3：空泛否认句没有信息量
                    if _EMPTY_CLAIM.search(sent):
                        continue
                    if self._has_hint(sent):
                        entries.append(
                            {
                                "type": "fact",
                                "content": sent,
                                "subject": turn.get("role", "user"),
                                "predicate": "",
                                "object": "",
                                "importance": min(
                                    1.0, 0.4 + 0.15 * self._hint_count(sent)
                                ),
                                "confidence": 0.3,
                                # `occurred_round` 的语义是**对话轮次**，不是消息下标。
                                # 旧实现直接填 `i`（消息在 turns 里的下标），而一轮对话含
                                # user + assistant 两条 → 第 6 轮会记成 round=10（实测）。
                                # 轮次 = i // 2 + 1（从 1 起），与用户视角的"第几轮"一致。
                                # 该字段只用于 meta 溯源（不参与排序/过滤），但填错会让人
                                # 排查"为什么这条记忆说是第 10 轮但会话只有 7 轮"。
                                "occurred_round": i // 2 + 1,
                            }
                        )
        except Exception as exc:  # noqa: BLE001
            logger.warning("规则事件提取失败（降级为空）：%s", exc)
        return entries

    @staticmethod
    def _has_hint(text: str) -> bool:
        t = (text or "").lower()
        return any(h in t for h in _IMPORTANCE_HINTS)

    @staticmethod
    def _hint_count(text: str) -> int:
        t = (text or "").lower()
        return sum(1 for h in _IMPORTANCE_HINTS if h in t)


class LLMEventExtractor:
    """LLM 事件提取器：JSON 数组输出 + 三级解析兜底（永不抛出）。

    ## 双保险：格式约束同时放 system 和 user（2026-12-08，实机对话暴露）

    **问题**：本机网关 ``cn:deepseek-v4.1-flash`` **只读 user、不读 system**。
    实测（`实测脚本（一次性，已归档）`）：

    - 约束只在 system（原状）：**0 条**，模型回了一段剧情对话
      （``'团子这名字听着就圆乎。上夜班白天补觉…'``）——它把这当成"继续角色扮演"；
    - 约束同时放 user：**4 条**，全部正确
      （``用户的名字是阿澈`` / ``阿澈是一名夜班护士`` / ``阿澈养了一只叫团子的猫``
      / ``阿澈的母亲住在杭州``）。

    后果（修复前）：长期记忆几乎不生成。实测连聊 7 轮（含"我叫阿澈""我养了一只叫团子的猫"
    "我妈住在杭州"这些高度可记忆的事实），长期记忆只落库 **2 条**，且都不是这些关键事实——
    因为 LLM 层完全没产出，只有 `RuleEventExtractor`（正则规则层）抓到零星几条。
    表现为"角色永远记不住你是谁"。

    **做法**：``_SYSTEM_PROMPT`` 保持不动（对正常模型仍是有效约束），
    再把同一套约束写进 ``_USER_TEMPLATE``。与 `emotion/detector.py` 的同名修法同源同因。

    > 注意：这里**不能**沿用"只靠 user"的做法。system 侧对遵循指令的模型更有效
    > （约束位置越靠前越权威），user 侧覆盖不读 system 的网关。两边都放 = 都覆盖。
    """

    _SYSTEM_PROMPT = (
        "你是对话记忆提取助手。从对话中提取「值得长期记住的事实与事件」，"
        "只输出单行 JSON 数组，不要任何其他文字："
        '[{"type": "fact|event", "content": "<一句简洁事实>", '
        '"subject": "<主语>", "predicate": "<谓语/关系>", "object": "<宾语>", '
        '"importance": 0.0-1.0}]。'
        "规则："
        "- fact 是稳定事实（喜好/约定/身份/关系等），event 是发生过的重要事件；"
        "- content 必须是完整单句，可脱离上下文理解；"
        '- subject 只写 "user" 或 "assistant"（用户相关的事实一律写 user）；'
        "- 只提取用户与角色之间值得长期记住的内容，不要天气、寒暄等闲聊；"
        "- importance：约定/承诺/喜好等稳定信息给高分，一般事件给低分；"
        "- 没有可提取内容时输出 []。"
    )

    #: **user 侧**的同一套约束（覆盖不读 system 的网关）。
    #: `{dialog}` 会被替换成"role: content"逐行的对话文本。
    #: 用 `.replace` 而非 `.format`（模板含 JSON 花括号，format 需二次转义）。
    _USER_TEMPLATE = (
        "任务：从下面的对话中提取「值得长期记住的事实与事件」。\n"
        "只输出一行 JSON 数组，不要任何解释、不要 markdown、不要开场白、不要续写剧情。格式：\n"
        '[{"type": "fact|event", "content": "<一句完整事实>", "subject": "<主语>", '
        '"predicate": "<谓语/关系>", "object": "<宾语>", "importance": <0到1的小数>}]\n'
        "规则：\n"
        "- fact 是稳定事实（身份/喜好/关系/约定等），event 是发生过的重要事件；\n"
        "- content 必须是**完整单句**，可脱离上下文理解（如「阿澈是一名夜班护士」）；\n"
        '- subject 只写 "user" 或 "assistant"（用户相关的事实一律写 user）；\n'
        "- 只提取用户与角色之间值得长期记住的内容，不要天气、寒暄、闲聊；\n"
        "- 身份/喜好/约定等稳定信息 importance 给 0.7 以上，一般事件给低分；\n"
        "- 没有可提取内容时输出 []。\n"
        "对话：\n{dialog}"
    )

    def __init__(
        self,
        *,
        llm: LLMPort | None = None,
        timeout: float = 10.0,
        settings: Settings | None = None,
    ) -> None:
        self._llm = llm
        self._llm_getter = None
        self._timeout = timeout
        self._parse_fail = 0
        if self._llm is None and settings is not None:
            try:
                self._llm = build_llm(settings)
            except Exception as exc:  # noqa: BLE001
                logger.warning("LLM 事件提取器构建失败，该层禁用：%s", exc)
                self._llm = None

    def bind_llm_getter(self, getter) -> None:
        """绑定「取当前 LLM」的函数，让 /api/llm/switch 的热重载到达本提取器。

        审查 P1-2 附带项：本类启动时捕获了 `build_llm()` 的实例引用。
        生产路径由 orchestrator 绑定 `self._current_llm`；传入 None 解绑。
        """
        self._llm_getter = getter

    @property
    def available(self) -> bool:
        return self._live_llm() is not None

    def _live_llm(self) -> LLMPort | None:
        """优先取最新实例；取不到就退回启动实例。"""
        if self._llm_getter is not None:
            try:
                fresh = self._llm_getter()
                if fresh is not None:
                    return fresh
            except Exception as exc:  # noqa: BLE001
                logger.warning("事件提取器取最新 LLM 失败，回退启动实例：%s", exc)
        return self._llm

    async def extract(self, turns: Sequence[dict]) -> list[dict]:
        llm = self._live_llm()
        if llm is None:
            return []
        blob = "\n".join(
            f"{t.get('role', '?')}: {t.get('content', '')}"
            for t in turns
            if isinstance(t, dict)
        )
        if not blob.strip():
            return []
        try:
            raw = await asyncio.wait_for(
                llm.generate(
                    system=self._SYSTEM_PROMPT,
                    # 双保险：格式约束同时放 system 与 user（见类 docstring）。
                    user=self._USER_TEMPLATE.replace("{dialog}", blob),
                    temperature=0.0,
                ),
                timeout=self._timeout,
            )
        except TimeoutError:
            logger.warning("LLM 事件提取超时（%.1fs）", self._timeout)
            return []
        except Exception as exc:  # noqa: BLE001
            logger.warning("LLM 事件提取失败：%s", exc)
            return []
        return self._parse_json(raw or "")

    def _parse_json(self, raw: str) -> list[dict]:
        """三级解析：json.loads → 正则抽 JSON 数组 → [] 兜底。"""
        text = raw.strip()
        if not text:
            return []
        if text.startswith("```"):
            text = re.sub(r"^```(?:json)?\s*", "", text).strip()
            text = re.sub(r"\s*```$", "", text).strip()
        try:
            obj = json.loads(text)
        except (json.JSONDecodeError, TypeError, ValueError):
            obj = self._regex_extract(text)
            if not obj:
                self._parse_fail += 1
                logger.warning("LLM 事件输出解析失败：%r", raw[:160])
        if not isinstance(obj, list):
            self._parse_fail += 1
            logger.warning("LLM 事件输出解析失败：%r", raw[:160])
            return []
        entries: list[dict] = []
        for item in obj:
            if not isinstance(item, dict):
                continue
            entry = self._coerce(item)
            if entry is not None:
                entries.append(entry)
        return entries

    def _regex_extract(self, text: str) -> list[dict]:
        found: list[dict] = []
        for m in re.finditer(r"\{[^{}]*\}", text):
            try:
                obj = json.loads(m.group(0))
            except (json.JSONDecodeError, TypeError, ValueError):
                continue
            if isinstance(obj, dict):
                found.append(obj)
        return found

    @staticmethod
    def _coerce(item: dict) -> dict | None:
        raw_type = str(item.get("type", "")).strip().lower()
        if raw_type not in EVENT_ALLOWED_TYPES:
            return None
        content = str(item.get("content", "")).strip()
        if not content:
            return None
        try:
            importance = float(item.get("importance", 0.5))
        except (TypeError, ValueError):
            importance = 0.5
        importance = max(0.0, min(1.0, importance))
        return {
            "type": raw_type,
            "content": content,
            "subject": normalize_subject(item.get("subject", "")),
            "predicate": str(item.get("predicate", "") or "").strip(),
            "object": str(item.get("object", "") or "").strip(),
            "importance": importance,
            "confidence": 0.6,
            "occurred_round": 0,
        }


#: subject 的规范取值只有两个（下游 ``orchestrator._memory_turns`` 只把
#: 「用户的」记忆注入 history）。LLM 提取层用**中文**提示词，模型常把 subject
#: 写成「用户」「我」；规则层写 ``user``。2026-12-15：实测
#: ``data/knowledge/events%3Awu_ming_zhe.json`` 12 条里 6 条 subject="用户"，
#: 而旧判断只认严格 ``"user"`` → **那 6 条真记忆永远进不了 history**。
#: 故在写入侧先归一，读取侧（orchestrator）也做一次兜底归一（存量数据已在盘上）。
_SUBJECT_USER_ALIASES = frozenset({"user", "用户", "我", "本人", "自己", "使用者"})
_SUBJECT_ASSISTANT_ALIASES = frozenset(
    {"assistant", "角色", "助手", "ai", "bot", "模型", "对方"}
)


def normalize_subject(raw: object) -> str:
    """把 subject 归一到 ``"user"`` / ``"assistant"`` / 原样小写串。

    未知值保留（小写去空白），不静默改成 user——把角色自述误标成用户事实，
    比漏掉一条记忆更糟。
    """
    s = str(raw or "").strip().lower()
    if s in _SUBJECT_USER_ALIASES:
        return "user"
    if s in _SUBJECT_ASSISTANT_ALIASES:
        return "assistant"
    return s


def _llm_layer_available(s: Settings) -> bool:
    """LLM 提取是否可用：非 mock，且（有 api_key 或本地 provider）。

    原实现要求 ``api_key`` 非空，导致 **Ollama 部署下事件 LLM 层静默降级**
    （Ollama 本地推理不需要 key，见 factory.py:43 的 "ollama" 兜底）。
    "不外发"的隐私约束对本地 provider 不适用，故豁免。
    """
    if s.llm_provider == "mock":
        return False
    return bool(s.llm_api_key) or s.llm_provider == "ollama"


def build_event_extractors(
    settings: Settings | None = None,
    llm: LLMPort | None = None,
) -> tuple[RuleEventExtractor, LLMEventExtractor | None]:
    """按配置构建事件提取器组合：规则层恒有；LLM 层仅在可用时构建。"""
    s = settings or get_settings()
    rule = RuleEventExtractor()
    llm_ext = None
    if _llm_layer_available(s):
        llm_ext = LLMEventExtractor(llm=llm, timeout=10.0, settings=s)
        if llm_ext.available is False:
            llm_ext = None
    return rule, llm_ext


async def extract_event_entries(
    turns: Sequence[dict],
    rule: RuleEventExtractor | None = None,
    llm: LLMEventExtractor | None = None,
    llm_available: bool = False,
) -> list[dict]:
    """组合提取：LLM 可用 → LLM + 规则合并；否则仅规则。任何异常绝不向上抛。

    - 合并去重：content 完全一致去重，LLM 条目优先。
    - 返回 [{"type","content","subject","predicate","object","importance",
      "confidence","occurred_round"}]，由 memory_tier 逐条写入。
    """
    rule_ext = rule or RuleEventExtractor()
    try:
        rule_entries = rule_ext.extract(turns)
    except Exception as exc:  # noqa: BLE001
        logger.warning("规则事件提取异常（降级为空）：%s", exc)
        rule_entries = []
    if not llm_available or llm is None:
        return rule_entries
    try:
        llm_entries = await llm.extract(turns)
    except Exception as exc:  # noqa: BLE001
        logger.warning("LLM 事件提取异常（回退规则）：%s", exc)
        llm_entries = []
    merged: list[dict] = []
    seen: set[str] = set()
    for e in llm_entries:
        key = e["content"].strip().lower()
        if key not in seen:
            seen.add(key)
            merged.append(e)
    for e in rule_entries:
        key = e["content"].strip().lower()
        if key not in seen:
            seen.add(key)
            merged.append(e)
    return merged
