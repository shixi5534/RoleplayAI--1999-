"""情感检测：策略模式（EmotionPort 抽象 + 关键词/LLM/责任链实现）。

统一 15 类情绪（原 7 类 + 新增 8 类细分）。

实现（架构师 ADR-1/2/4/5）：
- ``EmotionPort``：抽象 async 接口。
- ``KeywordEmotionDetector``：关键词正则 15 类，永不失败（责任链末层）。
- ``LLMEmotionDetector``：复用全局 LLMPort，单行 JSON 输出 + 三级解析兜底。
- ``FallbackChainDetector``：责任链 [LLM, classifier, keyword]，逐级降级，
  任何异常只 logger.warning 并继续下一级。
- ``build_emotion_detector``：按配置组装（keyword / classifier / llm / auto）。
"""
import asyncio
import json
import logging
import re
from abc import ABC, abstractmethod

from ...config import Settings, get_settings
from ...models.chat import EmotionInfo, EmotionLabel
from ..llm.base import LLMPort
from ..llm.factory import build_llm

logger = logging.getLogger(__name__)

# 15 类关键词表：原 7 类正则保留 + 新增 8 类（PRD 示例句驱动的细分情绪）。
# weight 为每次命中的分数增量；多关键词命中可叠加，最终封顶 1.0。
EMOTION_PATTERNS: dict[str, dict] = {
    "happy": {"patterns": [r"太[好棒开心]", r"喜[欢悦]", r"开心", r"哈哈", r"真不错", r"满意", r"太好了", r"棒极了"], "weight": 0.3},
    "sad": {"patterns": [r"难过", r"伤心", r"失[落望]", r"沮[丧]", r"不开心", r"难受", r"哭", r"悲痛"], "weight": 0.4},
    "angry": {"patterns": [r"生气", r"愤怒", r"烦", r"讨厌", r"垃圾", r"差劲", r"不满", r"火大"], "weight": 0.5},
    "anxious": {"patterns": [r"焦虑", r"担心", r"害怕", r"紧张", r"不安", r"着急", r"来不及", r"慌张"], "weight": 0.4},
    "surprise": {"patterns": [r"天哪", r"不敢相信", r"居然", r"竟然", r"震惊", r"没想到", r"我的天"], "weight": 0.45},
    "fear": {"patterns": [r"恐惧", r"怕死", r"吓人", r"恐怖", r"毛骨悚然", r"危险"], "weight": 0.5},
    "neutral": {"patterns": [], "weight": 0.0},
    # —— 新增 8 类（细分情绪；父类见 models/chat.EMOTION_PARENT）——
    "love": {"patterns": [r"我爱你", r"喜欢你", r"好喜欢你", r"好爱你", r"心动", r"想念", r"爱死"], "weight": 0.45},
    "grateful": {"patterns": [r"谢谢", r"感谢", r"感激", r"感恩", r"多谢", r"太感谢"], "weight": 0.4},
    "excited": {"patterns": [r"兴奋", r"激动", r"好激动", r"太激动", r"超级开心", r"耶"], "weight": 0.4},
    "disappointed": {"patterns": [r"失望", r"失落", r"沮丧", r"灰心", r"没劲", r"唉声叹气"], "weight": 0.5},
    "lonely": {"patterns": [r"孤独", r"寂寞", r"孤单", r"没人陪", r"一个人好"], "weight": 0.45},
    "embarrassed": {"patterns": [r"尴尬", r"不好意思", r"害羞", r"丢人", r"难为情", r"脸红"], "weight": 0.4},
    "confused": {"patterns": [r"搞不懂", r"不明白", r"迷惑", r"困惑", r"糊涂", r"想不通", r"怎么回事"], "weight": 0.4},
    "sleepy": {"patterns": [r"困了", r"好困", r"想睡", r"犯困", r"打哈欠", r"好累", r"累死"], "weight": 0.4},
}

# 标签别名表：LLM 输出/外部标签 → 15 类之一（normalize_emotion_label 用）。
# 键为「小写 + 去空格/下划线/连字符」后的形态。
_EMOTION_ALIASES: dict[str, str] = {
    "happy": "happy", "joy": "happy", "glad": "happy", "delighted": "happy", "cheerful": "happy",
    "sad": "sad", "unhappy": "sad", "upset": "sad", "sorrow": "sad", "grief": "sad",
    "angry": "angry", "mad": "angry", "furious": "angry", "irritated": "angry",
    "anxious": "anxious", "worried": "anxious", "nervous": "anxious", "uneasy": "anxious",
    "surprise": "surprise", "surprised": "surprise", "shocked": "surprise", "amazed": "surprise",
    "fear": "fear", "afraid": "fear", "scared": "fear", "terrified": "fear", "frightened": "fear",
    "neutral": "neutral", "calm": "neutral",
    "love": "love", "loving": "love",
    "grateful": "grateful", "thankful": "grateful", "appreciative": "grateful",
    "excited": "excited", "thrilled": "excited", "eager": "excited",
    "disappointed": "disappointed", "letdown": "disappointed", "frustrated": "disappointed",
    "lonely": "lonely", "isolated": "lonely", "solitary": "lonely",
    "embarrassed": "embarrassed", "shy": "embarrassed", "ashamed": "embarrassed", "awkward": "embarrassed",
    "confused": "confused", "puzzled": "confused", "bewildered": "confused",
    "sleepy": "sleepy", "tired": "sleepy", "drowsy": "sleepy", "fatigued": "sleepy",
}


def normalize_emotion_label(raw: object) -> EmotionLabel:
    """把任意来源的标签归一化为 15 类之一；非法/空 → neutral。

    处理流程：小写化 → strip → 去空格/下划线/连字符 → 别名表映射 → 非法回 neutral。
    """
    if raw is None:
        return "neutral"
    s = str(raw).strip().lower()
    s = re.sub(r"[\s_\-]+", "", s)
    return _EMOTION_ALIASES.get(s, "neutral")


class EmotionPort(ABC):
    """情感检测抽象端口（异步）。"""

    @abstractmethod
    async def detect(self, text: str) -> EmotionInfo:
        """返回检测到的情绪与置信度（及来源 source，仅日志用）。"""


class KeywordEmotionDetector(EmotionPort):
    """关键词正则检测器（永不失败，责任链末层）。"""

    def __init__(self, enabled: bool = True) -> None:
        self.enabled = enabled

    async def detect(self, text: str) -> EmotionInfo:
        if not self.enabled:
            return EmotionInfo(emotion="neutral", score=0.0, source="keyword")
        scores: dict[str, float] = {}
        for emotion, cfg in EMOTION_PATTERNS.items():
            score = 0.0
            for pat in cfg["patterns"]:
                for m in re.finditer(pat, text):
                    start = max(0, m.start() - 2)
                    prefix = text[start : m.start()]
                    if re.search(r"[不没别]", prefix):  # 否定词前缀：避免"不生气"误判
                        continue
                    score += cfg["weight"]
            if score > 0:
                scores[emotion] = score
        if not scores:
            return EmotionInfo(emotion="neutral", score=0.0, source="keyword")
        best = max(scores, key=scores.get)
        # 分数封顶 1.0，保持 [0,1] 契约直觉（多关键词命中时可能 >1）
        return EmotionInfo(
            emotion=best, score=min(1.0, round(scores[best], 2)), source="keyword"
        )


class LLMEmotionDetector(EmotionPort):
    """LLM 辅助情绪检测（复用全局 LLMPort，JSON 输出 + 三级解析兜底）。

    - 提示词要求单行 JSON ``{"emotion": "<15类之一>", "score": 0-1, "reason": "..."}``，
      温度固定 0.0（确定性优先）。
    - 解析三级兜底：``json.loads`` → 正则抽 ``"emotion":"..."`` → neutral（记 parse_fail）。
    - 超时/异常只 logger.warning 不抛出；低置信结果下沉（返回 neutral，由责任链继续）。
    - 注：LLMPort 接口不透传 max_tokens，故 max_tokens=64 仅以提示词约束（不新建客户端）。

    ## 自愈熔断（2026-12-08，实机对话暴露）

    **问题**：有些 OpenAI 兼容网关**完全无视 system 提示词**。实测本机网关的
    ``cn:deepseek-v4.1-flash`` 对一个明确要求「只输出单行 JSON」的系统提示词，
    连续 3/3 次返回身份介绍或安慰话术（``'你好！我是 Claude，由 Anthropic 开发的…'``）。
    于是每一轮对话都白烧一次 LLM 往返（实测约 1.9 秒），且**每次都必失败**——
    因为模型根本不按格式说话，重试也没用。

    **为什么不直接删掉 LLM 层**：换一个遵循指令的模型（或换 provider）后它是有价值的
    （能识别关键词表覆盖不到的细微情绪）。所以不能一刀切。

    **做法**：连续 ``_MAX_CONSECUTIVE_PARSE_FAIL`` 次解析失败 → 自动置
    ``self._enabled = False``，此后本进程内不再发请求，直接返回 neutral 让责任链
    下沉到关键词层。**一次成功即清零计数**（网关临时抽风不该永久降级）。

    这是**自愈**而非**永久关闭**：重启进程或显式重置即重新尝试。
    代价是"如果模型中途变好，本进程内不会自动恢复"——但这远比"每轮白烧 2 秒"可接受，
    且运维可观测（``parse_fail`` 与禁用日志都可见）。

    ## 双保险：格式约束同时放 system 和 user（2026-12-08）

    熔断只是**止损**（不白烧了），但情绪检测本身仍然失效——LLM 层从此不被使用。
    真正的修法是**让它听话**。

    **实测依据**（`实测脚本（一次性，已归档）`，每组 3 条文本）：

    ========================================  ========  ==================================
    摆法                                        合规率     典型返回
    ========================================  ========  ==================================
    A. 约束在 system，user 只放原文（**原状**）    **0/3**   ``'难过的时候不想做事，是很正常的…'``
    B. 约束+原文都在 user（无 system）            **3/3**   ``'{"emotion": "sad", "score": 0.93}'``
    C. 约束同时放 system 和 user                  **3/3**   ``'{"emotion": "sad", "score": 0.95}'``
    D. user 里极简约束（只要 emotion/score）       **3/3**   ``'{"emotion":"悲伤","score":0.95}'``
    ========================================  ========  ==================================

    **关键发现：这个网关读 user 但不读 system**。同一句话，只要把格式要求从
    system 挪到 user 里（哪怕 system 留着不动），合规率立刻从 0/3 变 3/3。

    因此采用 **C 方案（双保险）**：
    - ``_SYSTEM_PROMPT`` 保持原样（对**遵循** system 的正常模型仍是有效约束）；
    - ``_USER_TEMPLATE`` 把同一套约束再写进 user（覆盖不读 system 的网关）。

    两者同时存在时，正常模型看到的是"system 与 user 都要求 JSON"（更强），
    缺陷网关至少能看到 user 里那份（够用）。**代价是每轮多约 120 token**，
    远低于一次白烧往返的 1.9 秒。

    > 注意 D 方案（极简约束）虽然也 3/3，但它让模型返回**中文标签**
    > （``"悲伤"``/``"joy"``）而非 15 类之一，需靠 ``normalize_emotion_label``
    > 的别名表兜（``悲伤`` 不在别名表里 → 会归一成 neutral！）。
    > 所以**必须**把 15 类清单与占位符格式一起给足，不能图省 token。
    """

    #: 连续几次解析失败就熔断。取 3 而不是 1：单次失败可能是网络截断/网关抽风，
    #: 3 次连续失败足以判定"这个模型不遵循这个提示词"。
    _MAX_CONSECUTIVE_PARSE_FAIL = 3

    _SYSTEM_PROMPT = (
        "你是情绪识别助手。只输出单行 JSON，不要任何其他文字："
        '{"emotion": "<15类之一>", "score": 0.0-1.0, "reason": "<一句话，可选>"}。'
        "15 类：happy,sad,angry,anxious,surprise,fear,neutral,"
        "love,grateful,excited,disappointed,lonely,embarrassed,confused,sleepy。"
    )

    #: **user 侧的格式约束模板**（2026-12-08 实测后新增，见类 docstring「双保险」）。
    #: 占位符 `{text}` 会被替换成待分析的原文。
    #: ⚠️ 用 `.replace("{text}", ...)` 而不是 `.format()`：模板里含 JSON 花括号，
    #: 走 format 会需要二次转义 `{{ }}`，可读性差且极易写错（我第一版就踩了
    #: `KeyError: '"emotion"'`）。
    _USER_TEMPLATE = (
        "任务：判断下面这句话的情绪。\n"
        "只输出一行 JSON，不要任何解释、不要 markdown、不要开场白。格式：\n"
        '{"emotion": "<15类之一>", "score": <0到1的小数>, "reason": "<可选，短句>"}\n'
        "15 类：happy,sad,angry,anxious,surprise,fear,neutral,"
        "love,grateful,excited,disappointed,lonely,embarrassed,confused,sleepy。\n"
        "待分析文本：{text}"
    )

    def __init__(
        self,
        *,
        llm: LLMPort | None = None,
        timeout: float = 8.0,
        confidence: float = 0.4,
        enabled: bool = True,
        settings: Settings | None = None,
    ) -> None:
        self._llm = llm
        self._timeout = timeout
        self._confidence = confidence
        self._enabled = enabled
        self._parse_fail = 0
        # 连续解析失败计数（自愈熔断用，见类 docstring）。与 `_parse_fail`（累计）分开：
        # 前者判"这个模型压根不按格式说话"，后者是观测用的总量。
        self._consecutive_fail = 0
        # 未注入 llm 时尝试按 settings 构建全局 LLMPort（复用连接池/重试/脱敏）
        if self._llm is None and settings is not None:
            try:
                self._llm = build_llm(settings)
            except Exception as exc:  # noqa: BLE001
                logger.warning("LLM 情绪检测器构建失败，该层禁用：%s", exc)
                self._llm = None
        if self._llm is None:
            self._enabled = False

    @property
    def enabled(self) -> bool:
        return self._enabled

    async def detect(self, text: str) -> EmotionInfo:
        if not self._enabled or self._llm is None:
            return EmotionInfo(emotion="neutral", score=0.0, source="none")
        try:
            raw = await asyncio.wait_for(
                self._llm.generate(
                    system=self._SYSTEM_PROMPT,
                    # 双保险：格式约束**同时**放 system 与 user。
                    # 见类 docstring「双保险」——实测有些网关只读 user。
                    user=self._USER_TEMPLATE.replace("{text}", text or ""),
                    temperature=0.0,
                ),
                timeout=self._timeout,
            )
        except TimeoutError:
            logger.warning("LLM 情绪检测超时（%.1fs）", self._timeout)
            return EmotionInfo(emotion="neutral", score=0.0, source="none")
        except Exception as exc:  # noqa: BLE001
            logger.warning("LLM 情绪检测失败：%s", exc)
            return EmotionInfo(emotion="neutral", score=0.0, source="none")
        info = self._parse_json(raw or "")
        # 低置信 → 中性（责任链下沉下一级；中性本身也继续下沉）
        if info.emotion != "neutral" and info.score < self._confidence:
            return EmotionInfo(emotion="neutral", score=0.0, source="llm")
        return info

    def _note_parse_outcome(self, ok: bool) -> None:
        """记录一次解析结果并维护自愈熔断计数（见类 docstring）。

        `ok=True` → 清零连续失败计数（网关恢复正常时解除熔断）；
        `ok=False` → 累加；达到阈值就禁用本层，之后不再发请求。
        """
        if ok:
            self._consecutive_fail = 0
            return
        self._consecutive_fail += 1
        if self._consecutive_fail >= self._MAX_CONSECUTIVE_PARSE_FAIL and self._enabled:
            self._enabled = False
            logger.warning(
                "LLM 情绪检测连续 %d 次解析失败，已熔断本层（改用关键词层）。"
                "常见原因：该网关不遵循 system 提示词的 JSON 格式约束。"
                "总解析失败次数=%d。重启进程或换用遵循指令的模型即恢复。",
                self._consecutive_fail, self._parse_fail,
            )

    def reset_circuit_breaker(self) -> None:
        """手动解除熔断（测试 / 运维在换了模型后调用）。"""
        self._consecutive_fail = 0
        if self._llm is not None:
            self._enabled = True

    def _parse_json(self, raw: str) -> EmotionInfo:
        """三级解析：json.loads → 正则抽 emotion → neutral 兜底（记 parse_fail）。

        **每条失败分支都要调 `_note_parse_outcome(False)`**：这是自愈熔断的计数来源。
        曾经漏掉分支会让"某个特定失败形态"永远不触发熔断——比如模型空返回时
        走第 240 行、返回纯文本时走第 252 行，两条都必须计。
        """
        text = raw.strip()
        if not text:
            self._parse_fail += 1
            self._note_parse_outcome(False)
            return EmotionInfo(emotion="neutral", score=0.0, source="llm")
        # 容忍 ```json 代码块包裹
        if text.startswith("```"):
            text = re.sub(r"^```(?:json)?\s*", "", text).strip()
            text = re.sub(r"\s*```$", "", text).strip()
        try:
            obj = json.loads(text)
        except (json.JSONDecodeError, TypeError, ValueError):
            m = re.search(r'"emotion"\s*:\s*"([^"]+)"', text)
            if m:
                self._note_parse_outcome(True)
                return self._build(m.group(1), text)
            self._parse_fail += 1
            self._note_parse_outcome(False)
            logger.warning("LLM 情绪输出解析失败：%r", raw[:120])
            return EmotionInfo(emotion="neutral", score=0.0, source="llm")
        if not isinstance(obj, dict):
            self._parse_fail += 1
            self._note_parse_outcome(False)
            return EmotionInfo(emotion="neutral", score=0.0, source="llm")
        emotion = normalize_emotion_label(obj.get("emotion", ""))
        try:
            score = float(obj.get("score", 0.0))
        except (TypeError, ValueError):
            score = 0.0
        score = max(0.0, min(1.0, score))
        self._note_parse_outcome(True)
        return EmotionInfo(emotion=emotion, score=score, source="llm")

    def _build(self, emotion_raw: str, text: str) -> EmotionInfo:
        """正则兜底：从原始文本重建 EmotionInfo（score 尽力抽取，缺省 0.0）。"""
        emotion = normalize_emotion_label(emotion_raw)
        m = re.search(r'"score"\s*:\s*([0-9.]+)', text)
        score = max(0.0, min(1.0, float(m.group(1)))) if m else 0.0
        return EmotionInfo(emotion=emotion, score=score, source="llm")


class FallbackChainDetector(EmotionPort):
    """责任链：按序尝试注入的检测器，逐级降级。

    - 每级：``try: r = await det.detect(text); if r.emotion != "neutral" and r.score > 0: return r``，
      任何异常只 logger.warning 并继续下一级。
    - 关键词层永不失败（不抛异常），故链必有兜底。
    - 全部下沉 → neutral/0/none。
    """

    def __init__(self, chain: list[EmotionPort] | None = None) -> None:
        self.chain = list(chain or [])

    async def detect(self, text: str) -> EmotionInfo:
        for det in self.chain:
            try:
                r = await det.detect(text)
            except Exception as exc:  # noqa: BLE001
                logger.warning(
                    "情绪检测器 %s 异常，降级下一级：%s", type(det).__name__, exc
                )
                continue
            # 采纳条件（ADR-4 语义：上层只在中性/低置信时下沉）：
            # 非 neutral 且 score>0 才采纳；neutral 一律继续下一级（分类器/关键词更敏感）。
            if r.emotion != "neutral" and r.score > 0:
                return r
        return EmotionInfo(emotion="neutral", score=0.0, source="none")


def _llm_layer_available(s: Settings) -> bool:
    """LLM 层是否可用：非 mock，且（有 api_key 或本地 provider）。

    原实现要求 ``api_key`` 非空，导致 **Ollama 部署下 LLM 层静默降级**：
    Ollama 是本地推理、本就不需要 key（factory.py:43 在空 key 时会兜底填 "ollama"），
    于是情感检测退回关键词层，质量无声下降且无任何日志。
    隐私约束的本意是"不私自外发到云端"，本地 provider 不存在外发，故豁免。
    """
    if s.llm_provider == "mock":
        return False
    return bool(s.llm_api_key) or s.llm_provider == "ollama"


def build_emotion_detector(
    *, enabled: bool = True, settings: Settings | None = None
) -> EmotionPort:
    """按配置组装检测器（签名保持向后兼容：``build_emotion_detector(enabled=...)``）。

    组装逻辑（ADR-5）：
    - enabled=False → 恒 neutral 的关键词层（原有行为）。
    - emotion_detector=keyword → 仅关键词。
    - classifier → 分类器 + 关键词（分类器不可用时仅关键词）。
    - llm → LLM + 分类器 + 关键词（LLM 不可用则降级 classifier→keyword）。
    - auto → LLM 可用时同 llm；否则同 classifier；分类器也不可用时仅关键词。
    """
    s = settings or get_settings()
    kw = KeywordEmotionDetector(enabled=enabled)
    if not enabled:
        return kw

    # 延迟导入避免循环（classifier 顶部 import EmotionPort from .detector）
    from .classifier import LocalClassifierDetector

    cls_det = LocalClassifierDetector(
        enabled=True,
        backend=s.emotion_classifier_backend,
        confidence=s.emotion_confidence_threshold,
    )

    mode = s.emotion_detector
    use_llm = mode in ("llm", "auto") and _llm_layer_available(s)
    use_cls = mode in ("classifier", "llm", "auto") and cls_det.available

    if not use_llm and not use_cls:
        return kw

    parts: list[EmotionPort] = []
    if use_llm:
        llm_det = LLMEmotionDetector(
            llm=build_llm(s),
            timeout=s.emotion_llm_timeout,
            confidence=s.emotion_confidence_threshold,
        )
        if llm_det.enabled:
            parts.append(llm_det)
    if use_cls:
        parts.append(cls_det)
    parts.append(kw)
    if len(parts) == 1:
        return kw
    return FallbackChainDetector(chain=parts)
