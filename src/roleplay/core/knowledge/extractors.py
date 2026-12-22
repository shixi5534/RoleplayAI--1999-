"""用户画像提取器：规则层 + LLM 层 + 组合降级。

设计（架构师 ADR-3/7）：
- ``RuleProfileExtractor``：同步正则模板，confidence=0.3，永不失败（降级兜底）。
  模板覆盖 PRD 4 类（preference / habit / important_date / fact）+ correction 否定识别。
- ``LLMProfileExtractor``：复用全局 LLMPort（参考 LLMEmotionDetector 健壮模式）：
  ``asyncio.wait_for(timeout)`` + 异常只 logger.warning + JSON 三级解析兜底；
  提示词限定只提取用户稳定属性，不提取角色内容；type 枚举校验。
- ``extract_profile_entries``：组合策略——LLM 可用（非 mock 且 api_key 非空）时
  规则 + LLM 结果合并（LLM 优先、规则补漏）；否则仅规则（隐私：mock 零外发）。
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
from .profile_models import ProfileEntry, ProfileType

logger = logging.getLogger(__name__)

# LLM 提取只在非 mock 且有 api_key 时启用（与 emotion 的 _llm_layer_available 语义一致）
_LLM_ALLOWED_TYPES = ("preference", "habit", "important_date", "fact", "correction")

# 规则提取通用辅助：从中文句子中抽「话题词」——取第一个「喜欢/讨厌/…」后的相邻片段
_TOKEN_SPLIT = re.compile(r"[，。！？、,.!?\s]+")


def _add(out: list, entry: object) -> None:
    """把 `_entry` 的返回值加入列表；`None` 表示"该条无实义 key，拒绝落地"。

    存在的理由（2026-12-10）：`_entry` 在 key 为空时返回 `None`（因为
    `ProfileEntry.key` 有 `min_length=1`）。若直接 `out.append(None)`，
    后面 filter 又会因 `None.key` 抛 `AttributeError`；若不过滤，
    `None` 会流进 profile 并炸在更远的地方。用一个小函数把"跳过 None"
    这件事写死一次，6 个模板分支不必各自重复判断。
    """
    if entry is not None:
        out.append(entry)

#: 「量词残片」：(可选数字/几) + 单字量词 + 可选语气助词，**整段**才匹配。
#:
#: 用途：`_FACT` 的量词剥除表只列了 `个/只/位/名/条/间/套/辆/份`，
#: 而 `年`/`岁`/`次`/`天`/`门`/`张` 等常见量词不在表里，会留在 value 开头，
#: 抽出 `了` / `岁` 这种断头 key（2026-12-10 由属性测试发现）。
#: 这里在 key 抽取阶段再兜一层：**只剔除"纯残片"**，含实义词的片段一律保留。
#: 例：`「个猫」→ 剔除；「32岁」→ 保留（数字本身是信息）；「岁」→ 剔除`。
#: 纯量词残片：**不含数字**的"量词 + 语气助词"（`岁` / `了` / `的` / `个`）。
#:
#: ⚠️ **必须排除含数字的片段**（`32岁` 要保留）：数字是实义信息。
#: 历史 bug 是 `我今年32岁` 被抽成 key=`岁`（数字被量词剥除吃掉）；
#: 但 `32岁` 本身**是**正确的 key —— 所以判据必须是"有没有数字"，而不是"像不像量词"。
#: 我第一版把这个正则写成"可选数字 + 量词"，结果 `32岁` 也被拒收，
#: 把用户年龄整条丢掉（由 `test_a16_plain_statements_still_extract` 抓到）。
_MEASURE_FRAGMENT = re.compile(
    r"(?:个|只|位|名|条|间|套|辆|份|岁|年|次|天|门|张|台|部|本|支|把|双|对|群|批|段|篇)"
    r"[了吧啊呀呢的]*"
)

#: 纯语气/结构助词残片：整段只剩这些字时也没有任何实体信息。
#:
#: 来源：`_FACT` 把 `我今年32岁了` 的 `32岁` 当"数字+量词"剥掉后，value 只剩 `了`；
#: `我有的` 只剩 `的`。这类 key 既不可检索也无法展示，属于同一族的断头碎片。
#: 用 `fullmatch`（整段完全相等才算残片），不做子串匹配 —— 否则会误伤
#: `的确` / `了解` 这类**含实义**的词。
_PARTICLE_FRAGMENT = re.compile(r"[了吧啊呀呢的哦嘛哈]")

#: 疑问句尾部特征词（不含问号，因为问号可能已在切分中丢失）。
_QUESTION_TAIL = re.compile(r"(?:什么|谁|哪|吗|呢|么|多少|如何|怎么|为什么)\s*$")


class RuleProfileExtractor:
    """规则提取器：正则模板 → ProfileEntry（confidence=0.3，永不失败）。"""

    # 类型中文标签（与 profile_models 一致，供 text 可读句）
    _TYPE_LABELS = {
        "preference": "偏好",
        "habit": "习惯",
        "important_date": "重要日期",
        "fact": "事实",
        "correction": "更正",
    }

    # 模板：(正则, type, key, value提取)
    # 动词捕获：value 拼成可读画像句（「喜欢咖啡」「习惯早起」…）
    #
    # ⚠️ **量词必须吸收在动词侧**（与 `_FACT` 同一条规则，2026-12-10 补齐）：
    # 旧实现只在 `_FACT` 上做了量词剥除，`_PREFERENCE` / `_HABIT` 漏了，
    # 于是 `我喜欢个猫` → key=`个猫`、`我习惯个早起` → key=`个早起`。
    # 属性测试把「key 不得以量词开头」当不变量扫描时才发现这三个模板的下标集不一致。
    _QUANT = r"(?:(?:一|两|二|三|四|五|几|很多|些)?(?:个|只|位|名|条|间|套|辆|份|种|类|门|张|台|部|本|支|把|双|对))?\s*"
    _PREFERENCE = re.compile(
        r"我(?:特别|真的|超级|非常|最)?(?P<verb>喜欢|爱吃|最爱|爱喝|最爱吃|好喜欢|想喝|想吃)\s*"
        + _QUANT +
        r"(?P<value>[^，。！？,.!?\s]+(?:[^，。！？,.!?]*)?)"
    )
    _PREFERENCE_NEG = re.compile(
        r"我(?:特别|真的|超级|非常|最)?(?P<verb>讨厌|不喜欢|最烦|吃不惯|喝不惯|受不了|不爱)\s*"
        + _QUANT +
        r"(?P<value>[^，。！？,.!?\s]+(?:[^，。！？,.!?]*)?)"
    )
    _HABIT = re.compile(
        r"我(?P<verb>每天|每周|习惯|总是|经常|日常|睡前|起床后|平时)\s*"
        + _QUANT +
        r"(?P<value>[^，。！？,.!?\s]+(?:[^，。！？,.!?]*)?)"
    )
    _DATE = re.compile(
        r"(?:我)?(?:生日|纪念日|每年的|我的生日|生日是|生日在|纪念日是|纪念日)\s*(?:是|在|为)?\s*(?P<value>\d{1,2}月\d{1,2}日|\d{4}-\d{1,2}-\d{1,2})"
    )
    #: 事实模板。
    #:
    #: ⚠️ **量词必须吸收在动词侧，不能留在 value 开头**（2026-12-08 实测）：
    #: `我有个女儿上小学` 会被 `有` 命中，若量词 `个` 落在 value 里，
    #: 抽出的 key 就是 `个女儿上小学`（断头碎片）。实测 7 条画像里 3 条是这类碎片
    #: （`个女儿上小学` / `一名图书管理员` / `谁吗`）。
    #:
    #: 修法：把 `(?:个|只|位|名|条|间|套|辆|份)?` 放进**动词组内部**
    #: （`有(?:个|只|…)` 作为一个整体备选），于是 value 从实词开始。
    #:
    #: 另外 `|` 是**最左优先**，长词必须排前：`家里有` 在 `有` 之前、
    #: `养了` 在 `养` 之前——否则 `我家里有一只猫` 会先被 `有` 匹配。
    _FACT = re.compile(
        r"我(?:(?:住在|养了|家里有|今年|从事|来自|毕业)"
        r"|(?:有|是|在))\s*"
        # 量词剥除：**但必须留住数字**（`我今年32岁` 的数字是核心信息，
        # 旧写法把 `32` 当量词前缀吞掉，只剩 `岁`）。
        # 故只在「量词后面还有实词」时才剥，用 `(?!\s*$)` 之外的顺序保证：
        # 先尝试 `数词+量词`，若无实词跟上则整体退回由 value 捕获。
        r"(?:(?P<num>\d+)\s*(?:个|只|位|名|条|间|套|辆|份|岁)"
        r"|(?:一|两|二|三|四|五|几)(?:个|只|位|名|条|间|套|辆|份)"
        r"|(?:个|只|位|名|条|间|套|辆|份))?"
        r"(?P<value>[^，。！？,.!?\s](?:[^，。！？,.!?]*)?)"
    )
    _CORRECTION = re.compile(
        r"(?:其实|现在|已经|不过|但是)?(?:我)?(?:不再|不|现在不|改成|别|不要|其实我?不)\s*(?P<verb>喜欢|需要|想要|讨厌|爱|吃|喝|用)\s*(?P<value>[^，。！？,.!?\s]+(?:[^，。！？,.!?]*)?)"
    )

    def extract(self, turns: Sequence[dict]) -> list[ProfileEntry]:
        """从对话轮次提取画像条目（同步、永不失败）。

        turns: [{"role": "user"|"assistant", "content": "..."}]
        仅处理 user 轮（画像只从用户话语提取）；异常整轮吞掉。
        """
        entries: list[ProfileEntry] = []
        try:
            for i, turn in enumerate(turns):
                if not isinstance(turn, dict):
                    continue
                if turn.get("role") != "user":
                    continue
                text = str(turn.get("content") or "").strip()
                if not text:
                    continue
                entries.extend(self._extract_one(text, source_round=i))
        except Exception as exc:  # noqa: BLE001
            logger.warning("规则画像提取失败（降级为空）：%s", exc)
        return entries

    def _extract_one(self, text: str, source_round: int) -> list[ProfileEntry]:
        out: list[ProfileEntry] = []
        # 疑问句不是画像（2026-12-08 实测：旧实现把「你还记得我是谁吗」
        # 抽成 key=`谁吗` 的 fact，作为用户属性存进 profile 命名空间）。
        # 判据同时看"原句含问号"与"疑问词收尾"——`_TOKEN_SPLIT` 切分后
        # 片段可能已不带问号。
        if "?" in text or "？" in text or _QUESTION_TAIL.search(text):
            return out
        # 否定/改口 → correction（优先：同一句若同时命中普通模板，以 correction 覆盖语义）
        m = self._CORRECTION.search(text)
        if m:
            value = m.group("value").strip()
            if value:
                verb = m.group("verb") or ""
                _add(out, self._entry(
                    "correction",
                    self._key_from_value(value),
                    f"不再{verb}{value}",
                    source_round,
                ))
                return [e for e in out if e.key]
        # 喜好（正）
        m = self._PREFERENCE.search(text)
        if m:
            value = m.group("value").strip()
            if value:
                verb = m.group("verb") or "喜欢"
                _add(out, self._entry(
                    "preference",
                    self._key_from_value(value),
                    f"{verb}{value}",
                    source_round,
                ))
        else:
            m = self._PREFERENCE_NEG.search(text)
            if m:
                value = m.group("value").strip()
                if value:
                    verb = m.group("verb") or "不喜欢"
                    _add(out, self._entry(
                        "preference",
                        self._key_from_value(value),
                        f"{verb}{value}",
                        source_round,
                    ))
        # 习惯
        m = self._HABIT.search(text)
        if m:
            value = m.group("value").strip()
            if value:
                verb = m.group("verb") or "习惯"
                _add(out, self._entry(
                    "habit", self._key_from_value(value), f"{verb}{value}", source_round
                ))
        # 重要日期
        m = self._DATE.search(text)
        if m:
            value = m.group("value").strip()
            if value:
                _add(out, self._entry(
                    "important_date",
                    # 用**匹配到的关键词**决定 key，而不是看 value（见 _date_key）
                    self._date_key(m.group(0)),
                    value,
                    source_round,
                ))
        # 事实（独立于上面的类，同一句可同时产出 preference + fact）
        m = self._FACT.search(text)
        if m:
            value = m.group("value").strip()
            if value:
                _add(out, self._entry(
                    "fact", self._key_from_value(value), value, source_round
                ))
        # 统一不变式：**key 为空的条目不落地**（见 _key_from_value / _entry）。
        # 放在出口一次过滤，而不是在每个分支里重复 if ——这样将来新增模板
        # 不会因为漏写守卫而把脏 key 放进 profile。
        return [e for e in out if e.key]

    @staticmethod
    def _key_from_value(value: str) -> str:
        """从值片段抽 key：取第一个有意义的词（去标点后的首个词）。

        **剔除"纯量词残片"**（2026-12-10 修复）：`_FACT` 的量词剥除表只列了
        `个/只/位/名/条/间/套/辆/份`，`年`/`岁`/`次`/`天` 等不在表里，
        于是 `我今年32岁了` → value 只剩 `了`、`我有岁` → value=`岁`，
        抽出的 key 是断头碎片（`了` / `岁`），与历史 bug `个女儿上小学` 同族。

        修法两层：
        1. **纯残片 ⇒ 拒收**（返回空串）。只由"量词/助词/语气词"组成、或整体是
           `<数字><量词>` 的片段不含任何实体信息，宁可这条不抽，也不要存一个
           无意义 key（`profile` 检索是按 key 命中的，脏 key 会白占 top-3 名额）。
        2. **实义片段照原样保留**：`一只猫` 这种含名词的片段不动它。
           （句子中间的量词由各模板的 `_QUANT` 在正则层吸收，不靠这里兜。）

        注意**不能**简单地在所有情况里都"保留数字"：`32岁` 单独作为 value 时
        它是全部信息，但作为 `我今年32岁了` 的残余它已经丢了主语；
        这里的判据是"片段里还有没有量词/助词之外的字"。
        """
        parts = [p for p in _TOKEN_SPLIT.split(value) if p.strip()]
        if not parts:
            return ""
        first = parts[0]
        # 整段只是"数字+量词+助词"，或整段只是虚词 ⇒ 无实义，拒收
        if _MEASURE_FRAGMENT.fullmatch(first) or _PARTICLE_FRAGMENT.fullmatch(first):
            return ""
        return first

    @staticmethod
    def _date_key(matched: str) -> str:
        """按**匹配到的关键词**区分「生日」与「纪念日」。

        ⚠️ 旧实现是 `"生日" if "生日" in value or re.match(r"^\\d", value) else "纪念日"`，
        而这个 `value` 来自 `_DATE` 的捕获组 —— 它**只可能是**
        `\\d{1,2}月\\d{1,2}日` 或 `\\d{4}-\\d{1,2}-\\d{1,2}`，
        永远以数字开头、永远不含「生日」二字。于是那条 `else` 分支**是死代码**，
        所有 important_date 都被存成 key=`生日`。

        后果是**静默覆盖**（2026-12-10 由属性测试发现）：
        `纪念日是10月1日` 与 `我生日是5月1日` 共用去重键 `important_date:生日`，
        `UserProfile._find_exact` 会把前者改写成后者；`check_reminders` 还会在
        纪念日当天提示「今天是用户的生日」。

        修法：把匹配到的**关键词**传进来判断，而不是猜 value 的形态。
        """
        return "纪念日" if "纪念日" in matched else "生日"

    def _entry(self, type_: ProfileType, key: str, value: str, source_round: int) -> ProfileEntry | None:
        """构造条目；**key 为空则返回 None**（拒绝落地）。

        `ProfileEntry.key` 有 `min_length=1` 校验，所以"空 key"不能靠事后过滤——
        必须在这里挡住，否则会抛 `ValidationError` 并被外层
        `except Exception` 吞成"整轮降级为空"，把同批其它**正常**条目一起丢掉
        （2026-12-10 实测：`我今年32岁了` 与 `我有的` 各触发一次整轮丢弃）。

        空 key 的来源见 `_key_from_value`：value 只剩量词/助词残片时无实义可抽。
        这类输入的正确行为是**这条不抽**，不是把整轮抽取消掉。
        """
        if not key:
            return None
        return ProfileEntry(
            type=type_,
            key=key,
            value=value,
            importance=0.5 if type_ == "important_date" else 0.4,
            confidence=0.3,
            source_round=source_round,
        )


class LLMProfileExtractor:
    """LLM 提取器：复用全局 LLMPort，JSON 数组输出 + 三级解析兜底（永不抛出）。"""

    _SYSTEM_PROMPT = (
        "你是用户画像提取助手。从用户的发言中提取「用户自己的稳定属性」，"
        "只输出单行 JSON 数组，不要任何其他文字："
        '[{"type": "preference|habit|important_date|fact|correction", '
        '"key": "<简短属性名>", "value": "<属性值/描述>", "importance": 0.0-1.0}]。'
        "规则："
        "- 只提取与用户本人相关的属性（喜好/习惯/重要日期/事实/改口），不要提取角色、天气、闲聊内容；"
        "- type 只能是 preference/habit/important_date/fact/correction 之一；"
        "- correction 表示用户否定或改口（如「其实我不喜欢咖啡」）；"
        "- 没有可提取内容时输出 []。"
    )

    #: **user 侧**的同一套约束（2026-12-08）。
    #:
    #: 与 `event_extractor.LLMEventExtractor._USER_TEMPLATE` 同源同因：
    #: 本机网关 `cn:deepseek-v4.1-flash` **只读 user、不读 system**，
    #: 只在 system 里写"只输出单行 JSON 数组"时它会返回自然语言，
    #: 于是 LLM 画像层 0 条产出，只剩规则层（正则）抓的碎片。
    #: 实测证据见 `tests/test_profile_extractor_dual_prompt.py`。
    _USER_TEMPLATE = (
        "任务：从下面用户的发言中提取「用户自己的稳定属性」。\n"
        "只输出一行 JSON 数组，不要任何解释、不要 markdown、不要开场白。格式：\n"
        '[{"type": "preference|habit|important_date|fact|correction", '
        '"key": "<简短属性名>", "value": "<属性值/描述>", "importance": <0到1的小数>}]\n'
        "规则：\n"
        "- 只提取与**用户本人**相关的属性（喜好/习惯/重要日期/事实/改口）；\n"
        "- 不要提取角色自己的、天气、寒暄等闲聊内容；\n"
        "- 用户提问（带问号或疑问词）不是属性，不要提取；\n"
        "- key 要简短且语义完整（如「职业」「居住城市」「女儿」「宠物」），"
        "**不要从句子中间截断**（如把「我有个女儿上小学」截成「个女儿上小学」）；\n"
        "- value 是属性的取值/描述，句子要完整；\n"
        "- correction 表示用户否定或改口（如「其实我不喜欢咖啡」）；\n"
        "- 没有可提取内容时输出 []。\n"
        "用户发言：\n{dialog}"
    )

    def __init__(
        self,
        *,
        llm: LLMPort | None = None,
        timeout: float = 8.0,
        settings: Settings | None = None,
    ) -> None:
        self._llm = llm
        self._llm_getter = None
        self._timeout = timeout
        self._parse_fail = 0
        # 未注入 llm 时尝试按 settings 构建全局 LLMPort（复用连接池）
        if self._llm is None and settings is not None:
            try:
                self._llm = build_llm(settings)
            except Exception as exc:  # noqa: BLE001
                logger.warning("LLM 画像提取器构建失败，该层禁用：%s", exc)
                self._llm = None

    def bind_llm_getter(self, getter) -> None:
        """绑定「取当前 LLM」的函数，使 /api/llm/switch 的热重载也能到达本提取器。

        审查 P1-2 附带项：本类在启动时捕获了 `build_llm()` 的实例引用，
        切换到新 provider/模型后仍打旧配置。生产路径由 orchestrator 绑定
        `self._current_llm`；传入 None 解绑。仅直接构造本类的测试/脚本不绑定，
        行为与改造前一致。
        """
        self._llm_getter = getter

    @property
    def available(self) -> bool:
        """LLM 提取层是否可用（有 llm 实例才算可用）。"""
        return self._live_llm() is not None

    def _live_llm(self) -> LLMPort | None:
        """优先取最新实例；取不到就退回启动实例。"""
        if self._llm_getter is not None:
            try:
                fresh = self._llm_getter()
                if fresh is not None:
                    return fresh
            except Exception as exc:  # noqa: BLE001
                logger.warning("画像提取器取最新 LLM 失败，回退启动实例：%s", exc)
        return self._llm

    async def extract(self, turns: Sequence[dict]) -> list[ProfileEntry]:
        """异步提取：超时/异常/解析失败 → 返回 []（由组合层回退规则）。"""
        llm = self._live_llm()
        if llm is None:
            return []
        blob = "\n".join(
            f"{t.get('role', '?')}: {t.get('content', '')}"
            for t in turns
            if isinstance(t, dict) and t.get("role") == "user"
        )
        if not blob.strip():
            return []
        try:
            raw = await asyncio.wait_for(
                llm.generate(
                    system=self._SYSTEM_PROMPT,
                    # 双保险：约束同时放 system 与 user（该网关只读 user）
                    user=self._USER_TEMPLATE.replace("{dialog}", blob),
                    temperature=0.0,
                ),
                timeout=self._timeout,
            )
        except TimeoutError:
            logger.warning("LLM 画像提取超时（%.1fs）", self._timeout)
            return []
        except Exception as exc:  # noqa: BLE001
            logger.warning("LLM 画像提取失败：%s", exc)
            return []
        return self._parse_json(raw or "")

    def _parse_json(self, raw: str) -> list[ProfileEntry]:
        """三级解析：json.loads → 正则抽 JSON 数组 → [] 兜底（记 parse_fail）。"""
        text = raw.strip()
        if not text:
            self._parse_fail += 1
            return []
        # 容忍 ```json 代码块包裹
        if text.startswith("```"):
            text = re.sub(r"^```(?:json)?\s*", "", text).strip()
            text = re.sub(r"\s*```$", "", text).strip()
        try:
            obj = json.loads(text)
        except (json.JSONDecodeError, TypeError, ValueError):
            obj = self._regex_extract(text)
            # 正则兜底也拿不到对象 → 解析失败（计数 + 日志）
            if not obj:
                self._parse_fail += 1
                logger.warning("LLM 画像输出解析失败：%r", raw[:160])
        if not isinstance(obj, list):
            self._parse_fail += 1
            logger.warning("LLM 画像输出解析失败：%r", raw[:160])
            return []
        entries: list[ProfileEntry] = []
        for item in obj:
            if not isinstance(item, dict):
                continue
            try:
                entry = self._coerce(item)
            except Exception:  # noqa: BLE001
                continue
            if entry is not None:
                entries.append(entry)
        return entries

    def _regex_extract(self, text: str) -> list[dict]:
        """正则兜底：抽 ``{...}`` 对象片段拼成数组。"""
        found: list[dict] = []
        for m in re.finditer(r"\{[^{}]*\}", text):
            try:
                obj = json.loads(m.group(0))
            except (json.JSONDecodeError, TypeError, ValueError):
                continue
            if isinstance(obj, dict):
                found.append(obj)
        return found

    def _coerce(self, item: dict) -> ProfileEntry | None:
        """单条 LLM 输出 → ProfileEntry（type 枚举校验，非法丢弃）。"""
        raw_type = str(item.get("type", "")).strip().lower()
        if raw_type not in _LLM_ALLOWED_TYPES:
            return None
        key = str(item.get("key", "")).strip()
        value = str(item.get("value", "")).strip()
        if not key or not value:
            return None
        try:
            importance = float(item.get("importance", 0.5))
        except (TypeError, ValueError):
            importance = 0.5
        importance = max(0.0, min(1.0, importance))
        return ProfileEntry(
            type=raw_type,  # type: ignore[arg-type]
            key=key,
            value=value,
            importance=importance,
            confidence=0.6,
            source_round=0,
        )


def _llm_layer_available(s: Settings) -> bool:
    """LLM 提取是否可用：非 mock，且（有 api_key 或本地 provider）。

    原实现要求 ``api_key`` 非空，导致 **Ollama 部署下画像 LLM 层静默降级**
    （Ollama 本地推理不需要 key，见 factory.py:43 的 "ollama" 兜底）。
    "不外发"的隐私约束对本地 provider 不适用，故豁免。
    """
    if s.llm_provider == "mock":
        return False
    return bool(s.llm_api_key) or s.llm_provider == "ollama"


def build_profile_extractors(
    settings: Settings | None = None,
    llm: LLMPort | None = None,
) -> tuple[RuleProfileExtractor, LLMProfileExtractor | None]:
    """按配置构建提取器组合：规则层恒有；LLM 层仅在可用时构建。"""
    s = settings or get_settings()
    rule = RuleProfileExtractor()
    llm_ext = None
    if _llm_layer_available(s):
        llm_ext = LLMProfileExtractor(
            llm=llm, timeout=s.profile_llm_timeout, settings=s
        )
        if llm_ext.available is False:
            llm_ext = None
    return rule, llm_ext


async def extract_profile_entries(
    turns: Sequence[dict],
    rule: RuleProfileExtractor | None = None,
    llm: LLMProfileExtractor | None = None,
    llm_available: bool = False,
) -> list[ProfileEntry]:
    """组合提取：LLM 可用 → 规则 + LLM 合并（LLM 优先、规则补漏）；否则仅规则。

    - 合并按去重键（{type}:{norm_key}）去重：LLM 条目优先，规则条目补漏。
    - 任何异常只 logger.warning，绝不向上抛（P0-5 降级）。
    - 异步：LLM 提取为 async（await），由调用方在事件循环内调用。
    """
    rule_ext = rule or RuleProfileExtractor()
    try:
        rule_entries = rule_ext.extract(turns)
    except Exception as exc:  # noqa: BLE001
        logger.warning("规则画像提取异常（降级为空）：%s", exc)
        rule_entries = []
    if not llm_available or llm is None:
        return rule_entries
    try:
        llm_entries = await llm.extract(turns)
    except Exception as exc:  # noqa: BLE001
        logger.warning("LLM 画像提取异常（回退规则）：%s", exc)
        llm_entries = []
    merged: dict[str, ProfileEntry] = {}
    for e in llm_entries:
        merged[e.dedup_key] = e
    for e in rule_entries:
        merged.setdefault(e.dedup_key, e)
    return list(merged.values())


