"""应用层用例：一次对话的编排（ChatOrchestrator）。

依赖倒置：构造函数注入 LLMPort / EmotionPort / VectorStore，均依赖抽象。
流程：解析人设 → 检测情感 → 知识库/记忆检索 → 拼装 → LLM 生成 →（可选）Live2D 映射。

增强（持久化知识库 + 分层记忆 + 联网）：
- knowledge_base：多命名空间持久化向量库（人设/长期记忆/联网/情节），优先于 rag 用于检索。
- character_store：多角色人设；请求可指定 character_id，否则用当前激活角色作为默认人设。
- web_search + use_web：本轮实时联网检索并入库（联网 RAG）。
- memory_tier：每隔若干轮把近期对话合并为长期记忆，并按衰减/保留策略清理。
"""
import asyncio
import functools
import logging
import time
from collections.abc import Callable
from dataclasses import dataclass

from ..config import get_settings
from ..models.character import CharacterCard
from ..models.chat import ChatRequest, ChatResponse, EmotionInfo
from .character_repo import CharacterRepo
from .degrade import degrade
from .emotion.detector import EmotionPort
from .emotion.mapping import Live2DEmotionMapper
from .knowledge.character_store import CharacterStore
from .knowledge.event_extractor import (
    LLMEventExtractor,
    RuleEventExtractor,
    build_event_extractors,
    extract_event_entries,
)
from .knowledge.extractors import (
    LLMProfileExtractor,
    RuleProfileExtractor,
    build_profile_extractors,
    extract_profile_entries,
)
from .knowledge.graph_search import GraphSearchRegistry
from .knowledge.ingest import ingest_web
from .knowledge.memory_tier import LongTermMemory
from .knowledge.plot_graph import PlotGraphRegistry
from .knowledge.profile import UserProfile
from .knowledge.registry import ChannelRegistry
from .knowledge.vector_store import KnowledgeBase
from .knowledge.web_search import WebSearchPort
from .llm.base import LLMPort
from .llm.factory import build_llm_from_config
from .persona_prompt import (
    PromptLayers,
    build_roleplay_messages,
    build_roleplay_prompt,
    resolve_knowledge_namespaces,
    resolve_prompt_config,
)
from .quality_guard import (
    find_quality_violations,
    quality_retry_hint,
    refine_instruction,
)
from .rag.base import RetrievedChunk, VectorStore
from .repetition_guard import (
    build_repetition_block,
    extract_recent_phrases,
    find_violations,
    retry_hint,
)
from .session_memory import SessionMemory
from .types import RetrievalContext

logger = logging.getLogger(__name__)

# 静态兜底追问（未开 enable_dynamic_followups 时使用）。
# 注意语义：这些文案会被前端渲染成「建议按钮」，点击后作为**用户**的下一句话发出，
# 因此要写成用户会说的话，而不是角色的台词；同时避开「你今天还好吗？」这类客服腔。
DEFAULT_FOLLOW_UPS = ["然后呢？", "再多说一点", "换个话题聊聊"]


def _dedupe_by_text(chunks: list) -> list:
    """按 ``text.strip()`` 去重，**保留首次出现（= 分数最高者，因上游已降序）**。

    为什么去重键是文本而不是 metadata["id"]：
        联网块从两条路进来——`web` 通道自己查命名空间、`lore_vector` 通道的命名空间
        列表也含 `web`——但两条路经过的检索路径相同，块 id 也相同；真正会重复的是
        "同一段联网资料被渲染两遍"，而提示词层去重（persona_prompt）按块文本判断，
        这里与它同口径，避免两处用不同键造成"这里去了那里又冒出来"。
    为什么保留首次而不是最高分：输入已按分数降序（注册表在通道内保留原检索器次序），
        保留首次 = 保留最高分，且不重排、不改分，尽量少动字节。
    """
    seen: set[str] = set()
    out: list = []
    for c in chunks:
        text = str(getattr(c, "text", "") or "").strip()
        if text and text in seen:
            continue
        seen.add(text)
        out.append(c)
    return out


@dataclass
class OrchestratorResult:
    response: ChatResponse
    live2d: dict | None = None  # 情绪→表情映射（启用 Live2D 时非空）


class ChatOrchestrator:
    def __init__(
        self,
        *,
        llm: LLMPort,
        emotion: EmotionPort,
        rag: VectorStore,
        mapper: Live2DEmotionMapper | None = None,
        top_k: int = 3,
        temperature: float = 0.8,
        enable_emotion: bool = True,
        model_id: str | None = None,
        character_repo: CharacterRepo | None = None,
        session_memory: SessionMemory | None = None,
        # —— 新增：知识层（均为可选，便于测试以最小依赖构造） ——
        knowledge_base: KnowledgeBase | None = None,
        character_store: CharacterStore | None = None,
        web_search: WebSearchPort | None = None,
        memory_tier: LongTermMemory | None = None,
        enable_web: bool = False,
        enable_longterm: bool = True,
        web_max_results: int = 5,
        web_fetch_content: bool = True,
        chunk_size: int = 600,
        consolidate_every: int = 6,
        # —— 混合检索（稠密 + BM25 稀疏重排） ——
        rag_hybrid: bool = True,
        rag_hybrid_alpha: float = 0.3,
        rag_hybrid_candidates: int = 12,
        # —— 体验优化（可配置，默认保守）——
        enable_dynamic_followups: bool = False,
        enable_history_summary: bool = True,
        history_summary_threshold: int = 40,
        # —— 用户画像（UserProfile） ——
        user_profile: UserProfile | None = None,
        enable_profile: bool = True,
        profile_extract_every: int = 10,
        profile_top_k: int = 5,
        # —— 结构化事件提取（升级方案 C） ——
        enable_event_extract: bool = True,
        # —— 复读抑制（repetition guard：负向提示 + 生成后校验） ——
        repetition_guard_enabled: bool = True,
        repetition_guard_window: int = 8,
        repetition_guard_max_phrases: int = 8,
        repetition_guard_max_retries: int = 1,
        # —— 生成后角色一致性自检（P1-4，纯规则、无 LLM） ——
        # 命中「自称 AI / 客服腔 / 写了对方动作」时追加重写指令重试。
        # 与复读抑制共用同一轮回复，自检独立计次（上限 quality_guard_max_retries）。
        quality_guard_enabled: bool = True,
        quality_guard_max_retries: int = 2,
        # —— 两阶段生成（P2-3，draft + refine） ——
        # 规则校验仍有残留（重试耗尽 / 未启用重试）时，用更低的温度按
        # SELF-CHECK 指令自检重写一次；精炼稿通过全部校验才采纳，否则保留
        # 原回复。默认关闭（零回归）。
        refine_enabled: bool = False,
        refine_temperature: float = 0.3,
        # —— 剧情图谱（PlotGraph，独立于 lore 向量 RAG；默认关闭，零回归）——
        plot_graph: PlotGraphRegistry | None = None,
        plot_graph_enabled: bool = False,
        plot_max_chunks: int = 6,
        plot_lexical_fallback: int = 2,
        plot_context_max_chars: int = 2400,
        # —— lore 知识图谱（GraphRAG 第三路检索；默认关闭，零回归）——
        graph_registry: GraphSearchRegistry | None = None,
        graph_enabled: bool = False,
        graph_max_chunks: int = 3,
        graph_context_max_chars: int = 1200,
        # —— 图 RAG（compendium_rag 剧本原文第四路；默认关闭，零回归）——
        compendium: object | None = None,
        compendium_enabled: bool = False,
        compendium_max_chunks: int = 3,
        compendium_context_max_chars: int = 2800,
        # —— 群飞粒子指令（murmuration；默认关闭，零回归）——
        # 开启后会在置底块里多一段「可插入 ```murmur JSON 块」的输出契约。
        # 真正是否播放由前端 murmur-bridge 按频率/时长策略决定，与本参数无关：
        # 这里只控制「模型知不知道有这个通道」。
        murmur_enabled: bool = False,
        # —— 知识通道路由（波次 3：面板热切换真正生效的落点）——
        # None = 未注入（脚本/既有测试以最小依赖构造编排器）→ 走改造前的四路硬编码检索。
        # 非 None = 启用集合由注册表持有，**面板改了就下一轮生效**，不必重建编排器
        # （注册表是 app.state 上的同一引用，set_enabled 直接改内存态）。
        channels: "ChannelRegistry | None" = None,
        # —— 全局 LLM 的「取用函数」（审查 P1-2：让 /switch 热重载真正到达聊天链路）——
        # 旧实现只在启动时 `self._llm = build_llm(s)` 拿一次**实例引用**，
        # 而 `/api/llm/switch` 只清 settings 缓存和全局缓存，改不到这个引用：
        # QQ 渠道与不带 override 的 `/chat` 会一直用启动时的模型和 key，
        # 接口却返回「已切换并热重载（QQ 渠道同步生效）」。
        # 注入取值函数后，每轮按最新配置取实例（工厂内部有单例缓存，取用零成本）。
        # 缺省 None = 保持旧行为（直接用注入的 llm 实例），既有脚本与测试零迁移。
        llm_factory: Callable[[], LLMPort] | None = None,
    ) -> None:
        self._llm = llm
        self._llm_factory = llm_factory
        self._emotion = emotion
        self._rag = rag
        self._mapper = mapper
        self._top_k = top_k
        self._temperature = temperature
        self._enable_emotion = enable_emotion
        self._model_id = model_id
        self._character_repo = character_repo
        self._session_memory = session_memory
        # 知识层
        self._kb = knowledge_base
        self._character_store = character_store
        self._web_search = web_search
        self._memory_tier = memory_tier
        self._enable_web = enable_web
        self._enable_longterm = enable_longterm
        self._web_max_results = web_max_results
        self._web_fetch_content = web_fetch_content
        self._chunk_size = chunk_size
        self._consolidate_every = max(1, consolidate_every)
        # 混合检索配置
        self._rag_hybrid = rag_hybrid
        self._rag_hybrid_alpha = rag_hybrid_alpha
        self._rag_hybrid_candidates = rag_hybrid_candidates
        # 体验优化配置
        self._enable_dynamic_followups = enable_dynamic_followups
        self._enable_history_summary = enable_history_summary
        self._history_summary_threshold = history_summary_threshold
        # 用户画像配置
        self._user_profile = user_profile
        self._enable_profile = enable_profile
        self._profile_extract_every = max(1, profile_extract_every)
        self._profile_top_k = max(1, profile_top_k)
        # 全局提示词拼装配置（升级方案 D）：角色卡内嵌 prompt_config 优先，
        # 否则用全局 prompt_config_path 文件（留空=默认，零回归）
        self._global_prompt_config = self._load_global_prompt_config()
        # 画像提取器：规则层恒有；LLM 层按配置（非 mock 且 api_key）构建
        self._rule_extractor = RuleProfileExtractor()
        self._profile_llm: LLMProfileExtractor | None = None
        if self._user_profile is not None and self._enable_profile:
            self._rule_extractor, self._profile_llm = build_profile_extractors(
                get_settings(), self._llm
            )
        # 事件提取器（升级方案 C）：规则层恒有；LLM 层按配置构建；
        # 开关关闭时回退整段合并（consolidate 原路径）
        self._enable_event_extract = enable_event_extract
        self._event_rule = RuleEventExtractor()
        self._event_llm: LLMEventExtractor | None = None
        if enable_event_extract and self._memory_tier is not None:
            self._event_rule, self._event_llm = build_event_extractors(
                get_settings(), self._llm
            )
        # 提取器跟随热重载（审查 P1-2 附带项）：两个 LLM 提取器在启动时捕获了
        # 实例引用，`/api/llm/switch` 后仍打旧 provider/key。绑定取用函数后每轮
        # 按最新配置取；仅注入了 llm_factory 时才绑定，直接注入实例的测试不受影响。
        if self._llm_factory is not None:
            for extractor in (self._profile_llm, self._event_llm):
                if extractor is not None:
                    extractor.bind_llm_getter(self._current_llm)
        # 复读抑制配置
        self._repetition_guard_enabled = repetition_guard_enabled
        self._repetition_guard_window = max(1, repetition_guard_window)
        self._repetition_guard_max_phrases = max(1, repetition_guard_max_phrases)
        self._repetition_guard_max_retries = max(0, repetition_guard_max_retries)
        self._quality_guard_enabled = quality_guard_enabled
        self._quality_guard_max_retries = max(0, quality_guard_max_retries)
        # 两阶段生成（P2-3）：默认关闭（零回归）；精炼温度钳制在 [0.05, 1]。
        self._refine_enabled = refine_enabled
        self._refine_temperature = min(1.0, max(0.05, refine_temperature))
        # 剧情图谱（独立链路：开关关闭时完全不参与检索与提示词拼装）
        self._plot_graph = plot_graph
        self._plot_enabled = bool(plot_graph_enabled and plot_graph is not None)
        self._plot_max_chunks = max(0, int(plot_max_chunks))
        self._plot_lexical_fallback = max(0, int(plot_lexical_fallback))
        self._plot_context_max_chars = max(0, int(plot_context_max_chars))
        # lore 知识图谱（第三路检索；独立预算与来源标签，不挤占向量 top_k）
        self._graph_registry = graph_registry
        self._graph_enabled = bool(graph_enabled and graph_registry is not None)
        self._graph_max_chunks = max(0, int(graph_max_chunks))
        self._graph_context_max_chars = max(0, int(graph_context_max_chars))
        # 图 RAG（compendium_rag 剧本原文；第四路检索；独立块头与预算）
        self._compendium = compendium
        self._compendium_enabled = bool(compendium_enabled and compendium is not None)
        self._compendium_max_chunks = max(0, int(compendium_max_chunks))
        self._compendium_context_max_chars = max(0, int(compendium_context_max_chars))
        # 群飞粒子指令提示（默认关闭）：只影响置底块是否多一段输出契约
        self._murmur_enabled = bool(murmur_enabled)
        # 知识通道注册表（None = 走遗留四路硬编码路径，见 _gather_context）
        self._channels = channels
        self._turn_counts: dict[str, int] = {}
        # 长期记忆沉淀游标：记录每个会话已沉淀到的**消息时间戳**（不再是列表下标）。
        # 审查 P1-1：下标游标在 `SessionMemory._trim` 从头部删消息后会越界，
        # 会话满 40 轮后 `history[cursor:]` 恒为空，长期记忆与画像提取永久静默停止。
        # 时间戳锚定对头部删除免疫：留下的旧消息都早于游标，新消息都晚于游标。
        self._consolidated_cursor: dict[str, float] = {}
        # 用户画像提取游标：同上，记录已提取画像到的消息时间戳（独立推进，ADR-8）
        self._profile_cursor: dict[str, float] = {}
        # 会话级异步锁：保证同一会话的「读历史→生成→落盘」串行，避免并发交错轮次
        self._session_locks: dict[str, asyncio.Lock] = {}
        # 记忆抽取后台任务（审查 P2-4）：按会话持一个在途任务，既是强引用
        # （防 GC 中途取消）也是同会话串行的链头。
        self._memory_tasks: dict[str, "asyncio.Task"] = {}
        # 会话「清理代次」：clear_session 时 +1。在途记忆任务带着调度时的代次，
        # 醒来发现代次变了就自己退出——否则 clear 之后旧任务把刚删的历史
        # 又沉淀回长期记忆（用户点「清空记忆」，下轮角色仍然记得）。
        self._session_generations: dict[str, int] = {}
        # ⚠️ 2026-12-15：原先这里还有 `_last_memory_turns` / `_last_layers` 两个
        # "本轮"实例字段（_prepare_full 写、run/stream 读）。它们在本进程单例上
        # 被**并发请求互相覆盖**（_prepare_full 在会话锁之外执行）：A 请求会拿到
        # B 的长期记忆（串味）， layers 诊断快照串轮。现已改为 _prepare_full 的
        # 返回值 / stream() 的局部变量，self 上不再保存任何「本轮」状态。

    def _resolve_default_card(self, req: ChatRequest) -> str | None:
        """确定默认人设 JSON：优先请求指定角色 → 激活角色 → 内置默认角色卡。"""
        if self._character_store is not None:
            target_id = req.character_id or self._character_store.get_active_id()
            if target_id:
                card = self._character_store.get(target_id)
                if card is not None:
                    return card.model_dump_json()
        if self._character_repo is not None:
            return self._character_repo.card_json
        return None

    @staticmethod
    def _load_global_prompt_config():
        """加载全局提示词拼装配置（config.py prompt_config_path）。

        文件缺失/非法 → 默认配置（输出与改造前一致），不抛异常。
        """
        from pathlib import Path

        from ..models.prompt_config import PromptConfig

        s = get_settings()
        if not s.prompt_config_path:
            return PromptConfig()
        try:
            raw = Path(s.prompt_config_path).read_text(encoding="utf-8")
            return PromptConfig.from_any(raw)
        except OSError as exc:
            logger.warning("全局提示词配置加载失败，使用默认：%s", exc)
            return PromptConfig()

    def _resolve_character_id(self, req: ChatRequest) -> str | None:
        if self._character_store is None:
            return None
        return req.character_id or self._character_store.get_active_id()

    def _resolve_context(self, req: ChatRequest) -> tuple[str | None, str | None, object | None]:
        """人设解析：默认角色卡 + 角色 id + 角色卡对象（同步、廉价）。"""
        default_card = self._resolve_default_card(req)
        character_id = self._resolve_character_id(req)
        card_obj = (
            self._character_store.get(character_id)
            if (self._character_store is not None and character_id)
            else None
        )
        return default_card, character_id, card_obj

    async def _detect_emotion(self, req: ChatRequest) -> EmotionInfo:
        """情感检测（独立异步，供 stream() 提前拿到 emotion 事件）。"""
        if not self._enable_emotion:
            return EmotionInfo()
        try:
            return await self._emotion.detect(req.message)
        except Exception as exc:  # noqa: BLE001
            degrade(logger, "emotion.detect", exc)
            return EmotionInfo()

    async def _plot_retrieve(self, query: str, character_id: str | None) -> list:
        """剧情图谱检索（第四路，独立于 lore 向量 RAG）。

        纯 CPU（实体链接 + PPR + 词法），丢线程池不阻塞事件循环；
        任何异常只告警并返回空——永不影响 lore 检索与对话主链路。
        """
        if not self._plot_enabled or self._plot_graph is None:
            return []
        try:
            retriever = self._plot_graph.get(character_id)
        except Exception as exc:  # noqa: BLE001
            degrade(logger, "plot_graph.load", exc)
            return []
        if retriever is None:
            return []
        try:
            return await asyncio.to_thread(
                retriever.retrieve,
                query,
                top_chunks=self._plot_max_chunks,
                lexical_fallback=self._plot_lexical_fallback,
            )
        except Exception as exc:  # noqa: BLE001
            degrade(logger, "plot_graph.retrieve", exc)
            return []

    async def _graph_retrieve(self, query: str, character_id: str | None) -> list:
        """lore 知识图谱检索（第三路，独立于向量 RAG 与剧情层）。

        实体链接 + PPR + 证据回查均为 CPU 工作，丢线程池不阻塞事件循环；
        任何异常只告警并返回空——图谱层永不拖垮主链路（降级=纯向量路径）。
        """
        if not self._graph_enabled or self._graph_registry is None:
            return []
        try:
            searcher = self._graph_registry.get(character_id)
        except Exception as exc:  # noqa: BLE001
            degrade(logger, "lore_graph.load", exc)
            return []
        if searcher is None:
            return []
        try:
            return await asyncio.to_thread(searcher.retrieve, query)
        except Exception as exc:  # noqa: BLE001
            degrade(logger, "lore_graph.retrieve", exc)
            return []

    async def _compendium_retrieve(
        self, query: str, card_obj: object | None
    ) -> list:
        """图 RAG 检索（剧本原文片段；独立于 lore 向量 / 剧情 / 关系图谱）。

        链路全在 :mod:`roleplay.core.knowledge.compendium_adapter` 内：
        实体链接 → 门控 → 双种子 PPR → RRF → 在场重排 → 分数重映射。
        纯 CPU（PPR + 融合），丢线程池不阻塞事件循环；任何异常只告警返回空，
        图 RAG 层永不拖垮主链路（降级 = 提示词里没有这一块）。
        """
        if not self._compendium_enabled or self._compendium is None:
            return []
        try:
            searcher = self._compendium.get()
        except Exception as exc:  # noqa: BLE001
            degrade(logger, "compendium.load", exc)
            return []
        if searcher is None:
            return []
        try:
            from .knowledge.compendium_adapter import role_names_from_card

            role_names = role_names_from_card(card_obj)
            return await asyncio.to_thread(searcher.retrieve, query, role_names)
        except Exception as exc:  # noqa: BLE001
            degrade(logger, "compendium.retrieve", exc)
            return []

    #: 通道名 → 事件桶名（`_gather_context` 五元组的语义键）。
    #:
    #: 为什么通道名与桶名必须分开维护：
    #:   桶是**提示词渲染口径 + token 预算的载体**（persona_prompt 里 plot 2400 /
    #:   graph 1200 / cmprag 2800 字符，各块头也不同），它由提示词层锁定，
    #:   不能随通道集合漂移；通道是**实现**，允许改名、加第 6 条。
    #:   把两者压成同一个标识（例如直接用通道名当桶名）后，加通道就必然改提示词层，
    #:   而改提示词层的代价是**会话字节变化 → 角色说话方式变化**，功能测试看不出来。
    #:
    #: web 归 lore 桶是刻意的：联网块原本就由 `_retrieve_task` 入库后并入 lore 检索结果，
    #: 渲染时靠 metadata.namespace="web" 显示成「联网资料」。若单开一个桶，
    #: 提示词里会多出一个改造前不存在的块头，属于字节级回归。
    _CHANNEL_BUCKETS: dict[str, str] = {
        "lore_vector": "lore",
        "web": "lore",
        "plot_graph": "plot",
        "lore_graph": "graph",
        "compendium": "cmprag",
    }

    def _channel_names_for_turn(
        self, registry: "ChannelRegistry", req: ChatRequest
    ) -> list[str]:
        """本轮实际参与的通道名（注册表启用集合 + 联网单轮开关）。

        web 的双闸语义（与 `channels/web.py` 的 docstring 一致）：
          · 面板勾选 = 「这条通道能参与」（持久化在 channels.json）；
          · `req.use_web` = 「这一轮要不要联网」（请求体单轮开关，原实现的落点）。
        两者**取并集**：面板勾了就每轮跑（否则面板显示"已开启"却从不检索——正是本项目
        反复踩的"假生效"），请求体开了就本轮跑（原有单轮语义不丢）。
        默认两者都关，所以默认零行为变化；而"联网每轮发真实请求 + 写知识库"这一副作用，
        仍由两道闸都不点时不会发生。
        """
        registered = set(registry.names())
        enabled = [n for n in registry.get_enabled() if n in registered]
        if req.use_web and "web" in registered and "web" not in enabled:
            enabled.append("web")
        return enabled

    async def _gather_context(
        self,
        req: ChatRequest,
        card_obj: object | None,
        character_id: str | None,
    ) -> tuple[list, list, list, list, list]:
        """联网 + 知识库/记忆检索 + 用户画像 + 剧情图谱 + lore 图谱 + 图 RAG（并行，只读）。

        返回 ``(chunks, profile_chunks, plot_chunks, graph_chunks, cmprag_chunks)``；
        剧情块 / 图谱块 / 图 RAG 块各自单独一路返回，与 lore 块在提示词里分块渲染、
        独立预算，互不挤占。与情感检测相互独立，可并行启动；stream() 先等情感、再等本结果。

        供数路径有两条，按"是否注入了通道注册表"选择（桶语义两条完全一致）：

        ① **注册表路径**（生产：`deps.build_orchestrator` 传入 `services.channels`）：
           启用集合由 `ChannelRegistry` 持有，用户在面板热切换后**下一轮立即生效**。
           每条通道的产出按通道名分回**原来的桶**——绝不能把注册表合并后的扁平
           chunks 列表整体塞进 lore 桶：那会把剧情块、关系图谱块、剧本原文块与 lore
           资料混排，`persona_prompt` 的分桶渲染与独立字符预算当场失效
           （plot 2400 / graph 1200 / cmprag 2800），提示词字节随之变化，角色的说话
           方式也跟着变。这也是本函数坚持"逐通道取 chunks"而不是"取合并结果再分类"
           的原因：合并结果已被注册表按分数全局重排，通道身份不可恢复，只能靠
           metadata 猜（`via` / `namespace` 约定），而猜错的表现是"某块悄悄渲染进错桶"。

        ② **遗留路径**（registry 未注入：脚本与既有测试以最小依赖构造编排器）：
           维持改造前的四路硬编码检索，零回归。两条路径并存而不是直接替换，
           是因为 41 个脚本会 `ChatOrchestrator(...)` 直接构造，它们没有注册表；
           若让缺失注册表变成"什么都不检索"，这些脚本会静默少上下文。

        降级纪律（两条路径一致）：任何单条通道/单路检索失败 → **该桶为空**，
        其余桶照常，异常绝不冒到调用方。检索失败必须表现为"少一块上下文"，
        不能是 500，也不能是"跳过检索但仍渲染旧内容"（那会让用户以为切换生效了）。

        一个刻意的参数来源差异（不是 bug，写下来免得后人当成回归去"修"）：
            注册表路径下各通道的检索参数（top_k / plot_max_chunks / graph_max_chunks /
            compendium_max_chunks / rag_hybrid_* …）由**通道适配器**从
            `RetrievalSettings` 域视图自取（波次 2 的分层决定），不再读编排器构造参数。
            生产装配里两边同源（`deps.build_orchestrator` 的每个参数都来自同一个
            `Settings`，实测 12 个字段逐一相等），所以对话行为不变；只有在"扫描脚本
            直接把 top_k 传成非默认值"这种构造方式下，两条路径才会取到不同取值。
            要改这一点必须动 `core/knowledge/channels/**`（越界），所以这里只如实记录：
            注册表路径 = 以域配置为准。
        """
        # 联网检索（可选，本轮实时）：检索 → 切块 → 入库，随后并入知识库检索
        async def _retrieve_task() -> list:
            if (
                req.use_web
                and self._enable_web
                and self._web_search is not None
                and self._kb is not None
            ):
                try:
                    await ingest_web(
                        self._kb,
                        self._web_search,
                        req.message,
                        max_results=self._web_max_results,
                        fetch_content=self._web_fetch_content,
                        chunk_size=self._chunk_size,
                    )
                except Exception as exc:  # noqa: BLE001
                    degrade(logger, "web.ingest", exc)

            # 知识库 / 记忆检索：检索范围由角色卡 knowledge_scope 决定
            #    （角色专属资料 lore_<cid> + 长期记忆 + 联网 + 情节片段）。
            # 注：persona（人设）命名空间不注入上下文——当前角色人设已在 system_prompt 中，
            #     重复注入既冗余，多角色并存时还可能造成角色串味；人设仍存于知识库供管理与调试。
            store = self._kb if self._kb is not None else self._rag
            if store is None:
                return []
            return await self._retrieve(store, req, card_obj, character_id)

        # 用户画像检索（第三路并行，独立于 RAG chunks，不混排）+ 重要日期提醒（ADR-5/6）
        async def _profile_task() -> list:
            if not self._enable_profile or self._user_profile is None:
                return []
            try:
                profile_chunks = await self._user_profile.retrieve(
                    req.message, top_k=self._profile_top_k
                )
                reminders = self._user_profile.check_reminders()
                if reminders:
                    for line in reminders:
                        profile_chunks.insert(
                            0,
                            RetrievedChunk(
                                text=line,
                                score=1.0,
                                metadata={
                                    "namespace": self._user_profile.namespace,
                                    "type": "reminder",
                                },
                            ),
                        )
                return profile_chunks
            except Exception as exc:  # noqa: BLE001
                degrade(logger, "profile.retrieve", exc)
                return []

        # 剧情图谱检索（第四路并行；未启用时为零成本空列表）
        async def _plot_task() -> list:
            return await self._plot_retrieve(req.message, character_id)

        # lore 知识图谱检索（第五路并行；未启用/无图谱文件时为空列表）
        async def _graph_task() -> list:
            return await self._graph_retrieve(req.message, character_id)

        # 图 RAG 检索（第六路并行；未启用/门控关门/零命中时为空列表）
        async def _compendium_task() -> list:
            return await self._compendium_retrieve(req.message, card_obj)

        registry = self._channels
        if registry is None:
            # ── 遗留路径：无注册表（脚本 / 既有测试以最小依赖构造编排器）──
            (
                rag_chunks,
                profile_chunks,
                plot_chunks,
                graph_chunks,
                cmprag_chunks,
            ) = await asyncio.gather(
                _retrieve_task(),
                _profile_task(),
                _plot_task(),
                _graph_task(),
                _compendium_task(),
            )
            return rag_chunks, profile_chunks, plot_chunks, graph_chunks, cmprag_chunks

        # ── 注册表路径 ──
        # 逐通道调用 `registry.retrieve(enabled_channels=(name,))`，而不是"调一次拿合并结果
        # 再按 metadata 猜归属"：合并结果已被注册表按分数全局重排，通道身份不可恢复。
        # 用 `enabled_channels` 单元素元组等于借注册表的**第 1 层优先级**（请求显式指定）
        # 表达"只跑这一条"，护栏（适配器异常/超时/取消上抛）与降级汇总全部仍在注册表里，
        # 编排器不自建一套调度。
        #
        # 并行性：这些调用一起进 asyncio.gather，与改造前"五路并行"等价——每条一次
        # `registry.retrieve` 只是包了一层单通道选择，不会退化成串行。
        async def _channel_task(name: str):
            ctx = RetrievalContext(
                query=req.message,
                character_id=character_id,
                enabled_channels=(name,),
                max_chunks=self._top_k,
                character_card=card_obj,
            )
            return name, await registry.retrieve(ctx)

        async def _channels_task() -> dict[str, list]:
            buckets: dict[str, list] = {
                "lore": [], "plot": [], "graph": [], "cmprag": [],
            }
            # 整个供数过程包一层：注册表是外部对象，它的任何意外（启用集合读失败、
            # 结果类型不对、调度层异常）都不能冒到调用方——检索失败=少一块上下文，
            # 不是 500，更不能是"本轮对话失败"。
            try:
                names = self._channel_names_for_turn(registry, req)
                if not names:
                    # 用户显式全关（或从未配置）：五桶全空的**显式**状态，照常完成对话。
                    return buckets

                results = await asyncio.gather(
                    *(_channel_task(n) for n in names), return_exceptions=True
                )
                contributed: list[str] = []
                web_contributed = False
                trace_parts: list[str] = []
                for item in results:
                    if isinstance(item, BaseException):
                        # 注册表内部已兜住通道异常；这里是"注册表自身炸了"的护栏的护栏。
                        degrade(
                            logger, "channels.dispatch", None, detail=str(item)
                        )
                        trace_parts.append("dispatch_error")
                        continue
                    name, res = item
                    # 2026-12-21：登记通道自报的 trace（candidates/kept/elapsed_ms/
                    # skip_reason）。此前这里只读 res.chunks、把 trace 整个丢掉，线上
                    # 无从知道某通道"跑了没货"还是"根本没跑到"（retrieval_trace.py
                    # 的三条硬纪律之一）。只记一行 INFO，不新增实例字段、不改返回契约。
                    for entry in (getattr(res, "trace", None) or []):
                        trace_parts.append(
                            "%s ok=%s cand=%s kept=%s %sms%s"
                            % (
                                getattr(entry, "channel", name),
                                getattr(entry, "ok", ""),
                                getattr(entry, "candidates", 0),
                                getattr(entry, "kept", 0),
                                getattr(entry, "elapsed_ms", 0),
                                (
                                    " skip=" + str(entry.skip_reason)
                                    if getattr(entry, "skip_reason", "")
                                    else ""
                                ),
                            )
                        )
                    bucket = self._CHANNEL_BUCKETS.get(name)
                    if bucket is None:
                        # 未映射的新通道：不猜归属（猜错=混排进别人的桶），只留告警。
                        logger.warning("通道 %s 未映射到事件桶，本轮忽略其块", name)
                        continue
                    chunks = list(getattr(res, "chunks", None) or [])
                    if not chunks:
                        continue
                    buckets[bucket].extend(chunks)
                    contributed.append(name)
                    if name == "web":
                        web_contributed = True
                if web_contributed:
                    # 联网块可能同时出现在 lore_vector（其命名空间含 web）与 web 通道的
                    # 产出里，表现为提示词里同一段资料渲染两遍。仅在 web 参与时按文本去重，
                    # 默认 4 通道场景一点不碰 —— 与改造前逐字节一致。
                    buckets["lore"] = _dedupe_by_text(buckets["lore"])
                if contributed:
                    logger.info("知识通道本轮供数：%s", ", ".join(contributed))
                if trace_parts:
                    logger.info("知识通道 trace：%s", " | ".join(trace_parts))
            except Exception as exc:  # noqa: BLE001
                degrade(logger, "channels.supply", exc)
                return {"lore": [], "plot": [], "graph": [], "cmprag": []}
            return buckets

        buckets, profile_chunks = await asyncio.gather(
            _channels_task(), _profile_task()
        )
        # 桶名 → 五元组位置的映射写死在这里（桶顺序本身就是下游契约，见模块注释）。
        return (
            buckets["lore"],
            profile_chunks,
            buckets["plot"],
            buckets["graph"],
            buckets["cmprag"],
        )

    def _build_prompt(
        self,
        req: ChatRequest,
        default_card: str | None,
        card_obj: object | None,
        chunks: list,
        profile_chunks: list,
        emotion: str,
        plot_chunks: list | None = None,
        graph_chunks: list | None = None,
        cmprag_chunks: list | None = None,
    ) -> tuple[str, "PromptLayers | None"]:
        """拼装本轮提示词。返回 ``(system_prompt, layers)``。

        - system_prompt：单 system 模式（默认）下的完整提示词，与改造前逐字节一致；
        - layers：P1-1 分层模式下非空，承载 system_blocks / user_prefix；
          此时 system_prompt 退化为「核心人设」主串（作为端点不支持多 system 时的兜底）。

        分层开关（``message_layering``）在角色卡内嵌 prompt_config 或全局配置里；
        turn_count 传给 P1-3 情感节奏做信任层判据。
        """
        turn_count = self._turn_counts.get(req.session_id, 0)
        cfg = resolve_prompt_config(
            card_json=req.character_card,
            default_card=default_card,
            card=card_obj,
            prompt_config=self._global_prompt_config,
        )
        if getattr(cfg, "message_layering", False):
            layers = build_roleplay_messages(
                card_json=req.character_card,
                fallback_prompt=req.system_prompt,
                default_card=default_card,
                message=req.message,
                chunks=chunks,
                card=card_obj,
                profile_chunks=profile_chunks,
                plot_chunks=plot_chunks,
                plot_max_chars=self._plot_context_max_chars,
                cmprag_chunks=cmprag_chunks,
                cmprag_max_chars=self._compendium_context_max_chars,
                graph_chunks=graph_chunks,
                graph_max_chars=self._graph_context_max_chars,
                emotion=emotion,
                prompt_config=self._global_prompt_config,
                turn_count=turn_count,
                murmur_enabled=self._murmur_enabled,
            )
            return (layers.system_blocks[0] if layers.system_blocks else ""), layers
        return (
            build_roleplay_prompt(
                card_json=req.character_card,
                fallback_prompt=req.system_prompt,
                default_card=default_card,
                message=req.message,
                chunks=chunks,
                card=card_obj,
                profile_chunks=profile_chunks,
                plot_chunks=plot_chunks,
                plot_max_chars=self._plot_context_max_chars,
                cmprag_chunks=cmprag_chunks,
                cmprag_max_chars=self._compendium_context_max_chars,
                graph_chunks=graph_chunks,
                graph_max_chars=self._graph_context_max_chars,
                emotion=emotion,
                prompt_config=self._global_prompt_config,
                turn_count=turn_count,
                murmur_enabled=self._murmur_enabled,
            ),
            None,
        )

    def _repetition_guard(
        self,
        history: list[dict] | None,
        card_obj: object | None,
        request_card_json: str | None = None,
    ) -> tuple[str | None, list[str]]:
        """构建复读抑制素材：返回 (负向提示块, 禁用短语列表)。

        - 禁用短语 = 最近 N 条 assistant 消息的句子 + 角色卡示例句
          （mes_example / first_mes，防止首轮照抄示例原句）；
        - 示例句来源与 build_roleplay_prompt 的 source_card 优先级一致：
          请求携带的 character_card 优先，其次 store 激活卡；
        - 未启用 / 无素材 → (None, [])：提示词输出与改造前一致（零回归）。
        """
        if not self._repetition_guard_enabled:
            return None, []
        source = card_obj
        if request_card_json:
            parsed = CharacterCard.parse_raw_card(request_card_json)
            if parsed is not None:
                source = parsed
        extra: list[str] = []
        if source is not None:
            for field in ("mes_example", "first_mes"):
                value = getattr(source, field, "") or ""
                if value.strip():
                    extra.append(value)
        phrases = extract_recent_phrases(
            history,
            window=self._repetition_guard_window,
            max_phrases=self._repetition_guard_max_phrases,
            extra_phrases=extra,
        )
        return build_repetition_block(phrases), phrases

    def _memory_turns(self, chunks: list) -> list[dict]:
        """把**长期记忆块**转成「历史对话」形态的 messages。

        ## 为什么需要这一步（2026-12-08 实机实测，本节是本项目最容易踩的坑之一）

        长期记忆原本以「（长期记忆）我最喜欢的颜色是深蓝色」的形式放进 **system** 提示词。
        检索完全正确、块也确实在 prompt 里，但模型**一律无视**。实测证据链：

        ================================================================  ==================
        输入形态                                                            模型回答
        ================================================================  ==================
        system: 「（长期记忆）我最喜欢的颜色是深蓝色」                           「灰的，或者旧墨水那种颜色」（编造）
        system: 「已知用户的生日是1990年3月5日。必须据此回答。」+ 问生日        「我不知道你的生日是哪天」
        system: 「资料：用户的猫叫团子。」+ 问猫名                              「我不知道——你还没有告诉过我」
        system: 「The user name is Alice. Answer accordingly.」+ 问名字        「I don't know—you haven't told me your name.」
        **user/assistant 历史**：user「我最喜欢的颜色是深蓝色」→ 问颜色          「**你最喜欢的颜色是深蓝色**」✅
        ================================================================  ==================

        **结论**：该网关（`cn:deepseek-v4.1-flash`）对「system 里陈述用户事实 → 转述成
        第二人称」这件事有**系统性缺陷**，中英文都一样。加约束词（"必须据此回答"）
        只会让它更谨慎地说"我不知道"。但把同一事实以**历史对话**形态给出时，它完全认。

        这不是本项目代码的 bug，是模型能力边界；但**产品行为**要求"角色记得用户说过的事"，
        所以适配它：长期记忆额外以历史对话形态注入一份。

        ## 为什么是"额外"而不是"取代"

        - system 侧那份对**正常模型**更有效（system 权威性更高），不能删；
        - 历史侧这份对**该缺陷网关**有效；
        - 两边都给 = 两种模型都覆盖。代价是若干 token，
          远小于"角色彻底记不住用户"这个产品级失败。

        ## 形态与顺序

        每条形如 ``user: 我最喜欢的颜色是深蓝色`` / ``assistant: 记住了。``
        成对给出，紧接在真实历史**之前**。追问一句「记住了。」是为了让对话结构完整
        （只有 user 没有 assistant 的孤立发言会让部分模型把它当"当前轮"重复回答）。

        只转 **subject=user** 的记忆：assistant 的自述不该被当成用户事实。
        """
        turns: list[dict] = []
        for c in chunks:
            ns = str(getattr(c, "metadata", {}).get("namespace") or "")
            if not (ns == "events" or ns.startswith("events:")):
                continue
            text = str(getattr(c, "text", "") or "").strip()
            if not text:
                continue
            subj = str(getattr(c, "metadata", {}).get("subject") or "user").strip().lower()
            # 2026-12-15 修：LLM 提取器（中文提示词）常把 subject 写成「用户」，
            # 规则层写 "user"——同一份 events 文件里两种混着（data/knowledge/
            # events%3Awu_ming_zhe.json 12 条里 6 条是「用户」）。旧判断只认严格
            # "user"，于是那 6 条真记忆一条都进不了 history（长期记忆静默减半）。
            # 写入侧已归一（event_extractor.normalize_subject），这里再兜一层存量数据。
            if subj not in ("user", "用户", "我", "本人", "自己", "使用者"):
                continue
            turns.append({"role": "user", "content": text})
            turns.append({"role": "assistant", "content": "记住了。"})
        return turns

    async def _prepare_full(
        self, req: ChatRequest
    ) -> tuple[str, EmotionInfo, str | None, PromptLayers | None, list[dict]]:
        """前置阶段（步骤 1–4）：人设 + 情感 + 联网 + 知识检索，拼装提示词。

        返回 (system_prompt, emotion_info, character_id, layers, memory_turns)。
        layers 仅 P1-1 分层模式下非空（见 _build_prompt）。
        memory_turns 是长期记忆的「历史对话形态」副本（见 ``_memory_turns``）。

        ⚠️ **memory_turns 必须是返回值，不能存在 self 上**（2026-12-15 修，审查
        P1-1）：旧实现写在 ``self._last_memory_turns`` 里，而 ChatOrchestrator 是
        进程内单例、``_prepare_full`` 在会话锁**之外**执行——两个并发请求会互相
        覆盖该字段：A 请求拿到 B 的长期记忆（串味），B 拿到 A 的。同为实例字段的
        ``_last_layers`` 有同样问题（诊断快照串轮）。两者都改为返回，``self``
        上不再保留任何「本轮」状态。

        该阶段只读、可并发，不触碰会话历史，故置于会话锁之外。

        并行化（ADR-6）：情感检测与联网/知识检索用 asyncio.gather 并行；
        emotion 先于 chunk 的时序由 stream() 首推 emotion 事件保证（契约不变）。
        """
        default_card, character_id, card_obj = self._resolve_context(req)
        emotion_task = asyncio.ensure_future(self._detect_emotion(req))
        ctx_task = asyncio.ensure_future(
            self._gather_context(req, card_obj, character_id)
        )
        emotion_info = await emotion_task
        (
            chunks,
            profile_chunks,
            plot_chunks,
            graph_chunks,
            cmprag_chunks,
        ) = await ctx_task
        system_prompt, layers = self._build_prompt(
            req,
            default_card,
            card_obj,
            chunks,
            profile_chunks,
            emotion_info.emotion,
            plot_chunks,
            graph_chunks,
            cmprag_chunks,
        )
        # 长期记忆以「历史对话」形态再注入一份（见 _memory_turns 的实测证据链）。
        memory_turns = self._memory_turns(chunks)
        return system_prompt, emotion_info, character_id, layers, memory_turns

    async def _prepare(self, req: ChatRequest) -> tuple[str, EmotionInfo, str | None]:
        """向后兼容的 3 元组入口：丢弃 layers / memory_turns（测试与旧调用方使用）。

        内部主路径（run/stream）走 _prepare_full 以拿到 P1-1 分层结构。
        """
        prompt, emotion, character_id, _layers, _memory = await self._prepare_full(req)
        return prompt, emotion, character_id

    def _llm_extra(
        self, layers: PromptLayers | None, repetition_block: str | None
    ) -> dict:
        """P1-1 分层参数：仅分层模式下返回 system_blocks / user_prefix。

        未启用时返回**空 dict**——调用方用 ``**extra`` 展开，因而不传这两个
        关键字参数，行为与改造前逐字节一致（零回归，且兼容不认识这两个参数的
        第三方 LLMPort 实现与测试替身）。

        复读抑制块在分层模式下并入 user_prefix（而非 system 串）：
        它同样属于「紧贴生成点」的动态指令。
        """
        if layers is None:
            return {}
        prefix = layers.user_prefix
        if repetition_block:
            prefix = f"{prefix}\n\n{repetition_block}" if prefix else repetition_block
        extra: dict = {"system_blocks": list(layers.system_blocks)}
        if prefix:
            extra["user_prefix"] = prefix
        return extra

    def _session_lock(self, session_id: str) -> asyncio.Lock:
        """取（或创建）该会话的异步锁。

        容量守卫：会话条目只增不减（仅在 clear_session 时删除），
        长期运行可能缓慢泄漏。超过上限时仅清理「空闲且无等待者」的最旧条目：
        若把持锁/等待中的会话锁直接弹出，同一 session 的后续请求会拿到新锁对象，
        从而与在途请求并发进入临界区（旧锁仍被旧请求持有，但新请求已不可见）。
        """
        lock = self._session_locks.get(session_id)
        if lock is None:
            lock = asyncio.Lock()
            self._session_locks[session_id] = lock
            if len(self._session_locks) > 500:
                # 清理最旧一半中的空闲锁（dict 保持插入序）
                for old_sid in list(self._session_locks)[: len(self._session_locks) // 2]:
                    old_lock = self._session_locks.get(old_sid)
                    if (
                        old_lock is not None
                        and not old_lock.locked()
                        and not getattr(old_lock, "_waiters", None)
                    ):
                        self._session_locks.pop(old_sid, None)
        return lock

    async def _retrieve(self, store, req: ChatRequest, card_obj, character_id: str | None = None) -> list:
        """知识检索（异步、不阻塞事件循环）。

        - KnowledgeBase 提供 asearch：在事件循环内 await 调用（含真正的异步嵌入）。
        - 其它 VectorStore（如测试用 InMemoryVectorStore）无 asearch：丢到线程池跑同步 search。
        - 长期记忆（events）按 character_id 隔离检索，跨角色不串台；
          且经 LongTermMemory.retrieve 做 相似度×时间衰减×重要性 综合排序（若有 memory_tier）。
        """
        ns = resolve_knowledge_namespaces(card_obj, character_id)
        has_asearch = hasattr(store, "asearch")

        # 长期记忆命名空间（events / events:<cid>）单独走衰减检索；其余命名空间常规检索
        event_ns = f"events:{character_id}" if character_id else "events"
        if event_ns in ns and self._memory_tier is not None:
            other_ns = [n for n in ns if n != event_ns]
            chunks: list = []
            if other_ns:
                if has_asearch:
                    chunks += await store.asearch(
                        req.message,
                        top_k=self._top_k,
                        namespaces=other_ns,
                        hybrid=self._rag_hybrid,
                        hybrid_alpha=self._rag_hybrid_alpha,
                        candidate_mult=self._rag_hybrid_candidates,
                    )
                else:
                    chunks += await asyncio.to_thread(
                        store.search,
                        req.message,
                        top_k=self._top_k,
                        namespaces=other_ns,
                        hybrid=self._rag_hybrid,
                        hybrid_alpha=self._rag_hybrid_alpha,
                        candidate_mult=self._rag_hybrid_candidates,
                    )
            mem = await self._memory_tier.retrieve(
                req.message, top_k=self._top_k, character_id=character_id
            )
            return chunks + mem

        if has_asearch:
            return await store.asearch(
                req.message,
                top_k=self._top_k,
                namespaces=ns,
                hybrid=self._rag_hybrid,
                hybrid_alpha=self._rag_hybrid_alpha,
                candidate_mult=self._rag_hybrid_candidates,
            )
        return await asyncio.to_thread(
            store.search,
            req.message,
            top_k=self._top_k,
            namespaces=ns,
            hybrid=self._rag_hybrid,
            hybrid_alpha=self._rag_hybrid_alpha,
            candidate_mult=self._rag_hybrid_candidates,
        )

    async def _make_follow_ups(self, system_prompt: str, reply: str, llm: LLMPort | None = None) -> list[str]:
        """生成后续追问。默认返回静态兜底；开启 enable_dynamic_followups 时由 LLM 动态生成。

        llm 参数：请求级 override 客户端（如有），缺省用当前全局实例（见 _current_llm）。
        """
        if not self._enable_dynamic_followups:
            return list(DEFAULT_FOLLOW_UPS)
        gen = llm or self._current_llm()
        if gen is None:
            return list(DEFAULT_FOLLOW_UPS)
        try:
            text = await gen.generate(
                system=(
                    "你是角色扮演AI的提问生成器。根据角色刚刚的回复，生成至多 3 个自然的后续追问，"
                    "每句不超过 18 字，用换行分隔，不要编号、不要引号、不要解释。"
                ),
                user=f"角色回复：{reply}",
            )
            items = [
                ln.strip("0123456789.、.）) ").strip()
                for ln in (text or "").splitlines()
                if ln.strip()
            ]
            items = [it for it in items if it][:3]
            return items or list(DEFAULT_FOLLOW_UPS)
        except Exception as exc:  # noqa: BLE001
            degrade(logger, "follow_ups.generate", exc)
            return list(DEFAULT_FOLLOW_UPS)

    async def _summarize_history(
        self,
        history: list[dict] | None,
        llm: LLMPort | None = None,
        session_id: str | None = None,
    ) -> list[dict] | None:
        """对话历史过长时，把较旧的一半压缩为一段摘要，保留最近若干轮，避免上下文溢出。

        仅在 enable_history_summary 且长度超过阈值时触发；失败则原样返回。
        llm 参数：请求级 override 客户端（如有），缺省用当前全局实例（见 _current_llm）。
        session_id：用于摘要落盘复用——已覆盖的旧片段直接复用上次摘要，
        只对新片段做增量压缩，避免每轮重复烧 token。
        """
        if not self._enable_history_summary or not history:
            return history
        if len(history) <= self._history_summary_threshold:
            return history
        keep = max(self._history_summary_threshold // 2, 2)
        old, recent = history[:-keep], history[-keep:]
        gen = llm or self._current_llm()
        if gen is None:
            return history

        # 增量复用：读取上次摘要，跳过已覆盖的旧片段
        saved = (
            self._session_memory.get_summary(session_id)
            if self._session_memory and session_id
            else None
        )
        old_summary = (saved or {}).get("summary_text", "")
        covered = max(0, int((saved or {}).get("covered_turns", 0)))
        new_segment = old[covered:]
        # 已覆盖全部旧片段 → 直接复用旧摘要，零 LLM 调用
        if old_summary and not new_segment:
            return [{"role": "user", "content": "【历史摘要】" + old_summary}] + recent

        try:
            blob = "\n".join(f"{t.get('role', '?')}: {t.get('content', '')}" for t in new_segment)
            if old_summary:
                # 增量模式：旧摘要作为上下文，让 LLM 输出合并后的完整摘要（长度稳定）
                blob = f"已有摘要：{old_summary}\n\n新增对话：\n{blob}"
            summary = await gen.generate(
                system=(
                    "把以下对话压缩成一段简洁的要点摘要（中文，不超过 120 字），"
                    "保留关键人设、约定与重要事件。"
                ),
                user=blob,
            )
            if summary and summary.strip():
                merged = summary.strip()
                if self._session_memory and session_id:
                    self._session_memory.save_summary(
                        session_id,
                        {
                            "summary_text": merged,
                            "covered_turns": len(old),
                            "updated_at": time.time(),
                            "model": getattr(gen, "model_name", ""),
                        },
                    )
                return [
                    {"role": "user", "content": "【历史摘要】" + merged}
                ] + recent
        except Exception as exc:  # noqa: BLE001
            degrade(logger, "history.summarize", exc)
        # 增量失败回退旧摘要（若有）；否则原历史
        if old_summary:
            return [{"role": "user", "content": "【历史摘要】" + old_summary}] + recent
        return history

    async def _persist(self, req: ChatRequest, reply: str, character_id: str | None) -> None:
        """在会话锁内调用：写历史 + 轮次计数，然后把记忆抽取排到**锁外**后台执行。

        审查 P2-4：原实现在会话锁内、`return` 之前同步做事件抽取与画像提取
        （两者都可能调 LLM，超时 10s）。命中周期的那一轮，`/chat` 与 QQ 回复要等
        抽取完成才返回，流式接口的 `done` 同样被拖住，期间同会话下一轮请求排队。
        现在只把「历史落盘 + 轮次计数」留在锁内，抽取改为锁外后台任务（按会话串行）。
        """
        if self._session_memory:
            # 批量写盘：一轮对话一次落盘（写放大减半，减少事件循环内同步 IO）
            self._session_memory.append_many(
                req.session_id,
                [("user", req.message), ("assistant", reply)],
            )
        # 轮次计数（长期记忆与画像提取共用；仅在启用任一时有意义）
        sid = req.session_id
        self._turn_counts[sid] = self._turn_counts.get(sid, 0) + 1
        if len(self._turn_counts) > 500:
            for old_sid in list(self._turn_counts)[: len(self._turn_counts) // 2]:
                self._turn_counts.pop(old_sid, None)
                self._consolidated_cursor.pop(old_sid, None)
                self._profile_cursor.pop(old_sid, None)
        # 锁外后台：命中周期才排任务（判断本身是纯计算，留在锁内无 IO）
        due = self._memory_work_due(sid)
        if any(due):
            self._schedule_memory_work(sid, character_id, due)

    def _memory_work_due(self, sid: str) -> tuple[bool, bool]:
        """本轮该做哪类长期记忆工作：(consolidate?, profile_extract?)。

        ⚠️ 2026-12-15 修（审查 P2-1）：返回**调度时刻**的判定结果，而不是一个
        bool 让后台任务醒来时再查 `_turn_counts`。旧实现是在 ``_run_memory_work``
        里重新用 ``count % every == 0`` 判定——而任务被 `await prev` 排队期间计数
        已经又涨了几轮，``count % 6`` 不再为 0 → **本轮该跑的沉淀被跳过**，
        而且游标不推进，要等下一个 6 的倍数才补。表现为「长期记忆时灵时不灵」，
        没有任何报错。把 due 快照传下去即根除。
        """
        count = self._turn_counts.get(sid, 0)
        if not self._session_memory:
            return (False, False)
        do_consolidate = bool(
            self._enable_longterm
            and self._memory_tier is not None
            and count % self._consolidate_every == 0
        )
        do_profile = bool(
            self._enable_profile
            and self._user_profile is not None
            and count % self._profile_extract_every == 0
        )
        return (do_consolidate, do_profile)

    def _schedule_memory_work(
        self,
        sid: str,
        character_id: str | None,
        due: tuple[bool, bool] = (True, True),
    ) -> None:
        """把记忆抽取排到后台，并保证**同一会话**串行（审查 P2-4）。

        任务必须持强引用（下面的 dict 即是）：asyncio 只持弱引用，
        不保存的话任务可能被 GC 中途取消，记忆就静默丢了。

        ``gen`` 是该会话的「清理代次」：`clear_session` 会 +1，使在途任务在
        写完任何东西之前自己退出（否则清空后旧任务把刚删的历史又沉淀回去，
        「点了清空记忆，下轮角色还记得」）。
        """
        prev = self._memory_tasks.get(sid)
        gen = self._session_generations.get(sid, 0)
        task = asyncio.create_task(
            self._drain_memory_work(prev, sid, character_id, due, gen),
            name=f"memory-work:{sid}",
        )
        self._memory_tasks[sid] = task
        task.add_done_callback(functools.partial(self._forget_memory_task, sid))

    def _forget_memory_task(self, sid: str, task: "asyncio.Task") -> None:
        """任务结束即摘掉引用（若它仍是该会话的链头）。"""
        if self._memory_tasks.get(sid) is task:
            self._memory_tasks.pop(sid, None)

    async def _drain_memory_work(
        self,
        prev: "asyncio.Task | None",
        sid: str,
        character_id: str | None,
        due: tuple[bool, bool] = (True, True),
        gen: int = 0,
    ) -> None:
        """先等上一个同会话任务结束（保证顺序），再执行抽取。"""
        if prev is not None and not prev.done():
            try:
                await prev
            except (asyncio.CancelledError, Exception):  # noqa: BLE001
                pass
        await self._run_memory_work(sid, character_id, due, gen)

    async def drain_memory_work(self) -> None:
        """等待所有在途记忆任务结束（关闭期调用，避免 LLM 客户端先被关掉）。"""
        pending = [t for t in list(self._memory_tasks.values()) if not t.done()]
        for task in pending:
            try:
                await task
            except (asyncio.CancelledError, Exception):  # noqa: BLE001
                pass

    async def _run_memory_work(
        self,
        sid: str,
        character_id: str | None,
        due: tuple[bool, bool] | None = None,
        gen: int = 0,
    ) -> None:
        """锁外执行长期记忆合并（第 6 步）与用户画像提取（第 7 步）。

        ``due`` 是调度时刻的快照（见 `_memory_work_due`）；None 时退回按当前
        计数判定（兼容旧调用/测试直接调本方法）。
        """
        if due is None:
            due = self._memory_work_due(sid)
        do_consolidate, do_profile = due

        def _stale() -> bool:
            """clear_session 之后在途任务必须自己放弃（否则把清掉的历史又写回）。"""
            return self._session_generations.get(sid, 0) != gen

        # 6) 长期记忆合并 + 衰减清理
        if (
            do_consolidate
            and not _stale()
            and self._enable_longterm
            and self._memory_tier is not None
            and self._session_memory
        ):
            try:
                cursor = self._cursor_value(sid, "consolidated_ts")
                # 只沉淀「游标之后」的新轮次，避免整段重复写入（旧实现每次都写最近8条，冗余膨胀）
                turns, last_ts = self._session_memory.get_history_since(sid, cursor)
                if turns:
                    if self._enable_event_extract:
                        # 结构化提取（升级方案 C）：事实/事件逐条写入
                        entries = await extract_event_entries(
                            turns,
                            rule=self._event_rule,
                            llm=self._event_llm,
                            llm_available=self._event_llm is not None,
                        )
                        if entries and not _stale():
                            await self._memory_tier.consolidate_entries(
                                sid, entries, character_id=character_id
                            )
                        elif not entries and not _stale():
                            # 提取为空（如无重要性内容）：回退整段合并保底
                            await self._memory_tier.consolidate(
                                sid, turns, character_id=character_id
                            )
                    elif not _stale():
                        await self._memory_tier.consolidate(
                            sid, turns, character_id=character_id
                        )
                    if not _stale():
                        self._set_cursor(sid, "consolidated_ts", last_ts)
                if not _stale():
                    self._memory_tier.prune(character_id=character_id)
            except Exception as exc:  # noqa: BLE001
                degrade(logger, "memory.consolidate", exc)
        # 7) 用户画像提取（独立调度：每 profile_extract_every 轮一次；异常不影响主流程）
        if (
            do_profile
            and not _stale()
            and self._enable_profile
            and self._user_profile is not None
            and self._session_memory
        ):
            try:
                cursor = self._cursor_value(sid, "profile_ts")
                # 只提取「游标之后」的新轮次（复用 consolidate 的时间戳语义，独立推进）
                turns, last_ts = self._session_memory.get_history_since(sid, cursor)
                if turns:
                    entries = await extract_profile_entries(
                        turns,
                        rule=self._rule_extractor,
                        llm=self._profile_llm,
                        llm_available=self._profile_llm is not None,
                    )
                    if entries and not _stale():
                        # source_round 用累计轮次（历史可能被截断，len(history) 会倒退）
                        await self._user_profile.upsert(
                            entries, source_round=self._turn_counts.get(sid, 0)
                        )
                    if not _stale():
                        self._set_cursor(sid, "profile_ts", last_ts)
            except Exception as exc:  # noqa: BLE001
                degrade(logger, "memory.profile", exc)

    # ── 沉淀游标（时间戳锚定，随会话持久化） ──
    _CURSOR_KEYS = ("consolidated_ts", "profile_ts")

    def _load_cursors(self, sid: str) -> None:
        """首次访问某会话的**任一**游标时，把两个游标一起从盘上装进内存缓存。

        为什么必须一起装（2026-12-15 修，审查 P0-2）：两个游标存在**同一文件**
        （``<sid>.cursor.json``），而 ``_set_cursor`` 会把两个缓存合并后整文件
        覆盖写回。旧实现只装"被读的那个 key"到它自己的 cache，另一个 cache
        仍是空 → 合并写回时把**另一个游标写成 0.0**：

            _cursor_value(sid, "consolidated_ts") -> 100.0（只装了 consolid_ts）
            _set_cursor(sid, "profile_ts", 300)  -> 写 {consolidated_ts: 0.0, profile_ts: 300}

        后果是另一条沉淀链每轮把游标归零 → 整段历史被**重复沉淀**（LLM 调用
        白费、长期记忆重复膨胀）。一次装两个即根除。
        """
        if sid in self._consolidated_cursor and sid in self._profile_cursor:
            return
        persisted = (
            self._session_memory.get_cursor(sid) if self._session_memory else {}
        )
        persisted = persisted if isinstance(persisted, dict) else {}
        self._consolidated_cursor.setdefault(
            sid, float(persisted.get("consolidated_ts", 0.0) or 0.0)
        )
        self._profile_cursor.setdefault(
            sid, float(persisted.get("profile_ts", 0.0) or 0.0)
        )

    def _cursor_value(self, sid: str, key: str) -> float:
        """读取某会话某类游标；首次访问时从会话目录加载（跨重启不重复沉淀）。"""
        self._load_cursors(sid)
        cache = (
            self._consolidated_cursor if key == "consolidated_ts" else self._profile_cursor
        )
        return float(cache.get(sid, 0.0) or 0.0)

    def _set_cursor(self, sid: str, key: str, value: float) -> None:
        """推进游标并落盘（两个游标合并写同一文件，避免互相覆盖）。"""
        self._load_cursors(sid)  # 先补齐**另一个**游标，否则会把对方写回 0.0
        cache = (
            self._consolidated_cursor if key == "consolidated_ts" else self._profile_cursor
        )
        cache[sid] = float(value)
        if self._session_memory:
            # 两个游标各从**自己的**缓存取（cache 按 sid 为键，不是按 cursor key）。
            # 旧代码写的是 `cache.get(k, 0.0)`（k 是 cursor key）→ 永远取不到 →
            # 落盘的 cursor 恒为 {0.0, 0.0}（重启后全部历史重新沉淀）。2026-12-15 修。
            self._session_memory.save_cursor(
                sid,
                {
                    "consolidated_ts": float(
                        self._consolidated_cursor.get(sid, 0.0) or 0.0
                    ),
                    "profile_ts": float(self._profile_cursor.get(sid, 0.0) or 0.0),
                },
            )

    def _current_llm(self) -> LLMPort | None:
        """取当前全局 LLM 实例（审查 P1-2）。

        优先走 ``llm_factory``（每轮按最新配置取，工厂内部有单例缓存）；
        未注入工厂时退回启动时注入的 ``self._llm``（旧行为，脚本/测试不变）。
        工厂抛错时兜底回旧实例，不让一次配置异常打死整轮对话。
        """
        if self._llm_factory is None:
            return self._llm
        try:
            return self._llm_factory()
        except Exception as exc:  # noqa: BLE001
            degrade(logger, "llm.current", exc)
            return self._llm

    def _resolve_llm(self, req: ChatRequest) -> tuple[LLMPort, bool]:
        """决定本轮生成用哪个 LLM 客户端：请求级 override 优先，其次当前全局实例。

        语义：

        - ``req.llm`` 有字段（前端「模型切换」）→ 交由 ``build_llm_from_config``
          重建；needs_aclose=True 表示一次性客户端（可能含请求级 api_key），
          调用方**必须**在 finally 中 aclose，否则泄漏 httpx 连接池。
        - ``req.llm`` 为 None 或全字段缺省 → 用 ``_current_llm()`` 取当前全局实例。
          注入了 ``llm_factory`` 时取到的是**按最新配置**构建的实例，因此
          `/api/llm/switch` 的热重载对 QQ 渠道与不带 override 的 `/chat` 一并生效
          （审查 P1-2）；未注入工厂时等价于旧的 ``self._llm``。工厂返回的是
          长生命周期单例，needs_aclose=False，调用方不得 aclose。
        """
        override = req.llm
        has_override = override is not None and any(
            v is not None
            for v in (
                override.provider,
                override.model,
                override.base_url,
                override.api_key,
                override.timeout,
            )
        )
        if has_override:
            return build_llm_from_config(get_settings(), override)
        current = self._current_llm()
        if current is None:
            # 少数脚本以 llm=None 且未注入工厂构造：回退工厂建一个，保持旧行为。
            return build_llm_from_config(get_settings(), None)
        return current, False

    async def run(self, req: ChatRequest) -> OrchestratorResult:
        """非流式入口（POST /chat 与 QQ 通道主路径）。

        与 stream() 的差别：生成后做复读抑制校验 + P1-4 角色一致性自检——
        命中时追加「重写指令」重试（流式 token 已发出无法撤回，故仅此路径重试）。
        """
        system_prompt, emotion_info, character_id, layers, memory_turns = (
            await self._prepare_full(req)
        )
        # 复读抑制需要角色卡示例句：轻量同步重取（_prepare 未返回 card_obj）
        _, _, card_obj = self._resolve_context(req)
        # 请求级 LLM override：前端模型切换；无 override 时用 DI 注入的 self._llm
        llm, needs_aclose = self._resolve_llm(req)
        try:
            async with self._session_lock(req.session_id):
                history = (
                    self._session_memory.get_history(req.session_id)
                    if self._session_memory
                    else None
                )
                history = await self._summarize_history(history, llm, req.session_id)
                # 长期记忆以历史对话形态前置（见 _memory_turns 的实测证据链）：
                # 该网关只认"用户自己说过"的形态，system 里的陈述一律被无视。
                # 放在真实历史**之前**，保证真实近因对话仍占最强位置。
                # 用本轮的 memory_turns（_prepare_full 的返回值），不读实例字段——
                # 否则并发请求会互相读到对方那轮的长期记忆。
                if memory_turns:
                    history = list(memory_turns) + list(history or [])
                # 复读抑制（负向提示）：历史/角色卡示例 → 禁用短语 → 注入提示词末尾。
                # 直接追加在 _prepare 产出的 system_prompt 末尾（与 build_roleplay_prompt
                # 的追加位置一致，均位于最末位、紧贴生成点）；无禁用短语时零变化。
                block, guard_phrases = self._repetition_guard(
                    history, card_obj, request_card_json=req.character_card
                )
                # P1-1：分层模式下 system 保持「核心人设」主串，复读抑制块并入
                # user_prefix；未分层时沿用原语义——追加在 system_prompt 末尾。
                extra = self._llm_extra(layers, block)
                prompt = (
                    system_prompt
                    if layers is not None
                    else (f"{system_prompt}\n\n{block}" if block else system_prompt)
                )
                temp = (
                    req.temperature
                    if req.temperature is not None
                    else self._temperature
                )

                async def _gen(
                    hint: str = "", temperature: float | None = None
                ) -> str:
                    """发起一次生成；hint 非空时按当前模式追加到对应位置。

                    分层模式 → 追加到 user_prefix 末尾（近因效应最强处）；
                    单 system 模式 → 追加到 system 串末尾（改造前语义）。
                    temperature 非空时覆盖本轮温度（P2-3 精炼段用低温度）。
                    """
                    t = temperature if temperature is not None else temp
                    if layers is not None:
                        ex = dict(extra)
                        if hint:
                            base = ex.get("user_prefix", "")
                            ex["user_prefix"] = (
                                f"{base}\n\n{hint}" if base else hint
                            )
                        return await llm.generate(
                            system=prompt,
                            user=req.message,
                            history=history,
                            temperature=t,
                            **ex,
                        )
                    return await llm.generate(
                        system=f"{prompt}\n\n{hint}" if hint else prompt,
                        user=req.message,
                        history=history,
                        temperature=t,
                    )

                reply = await _gen()
                # 生成后校验 1/2：复读抑制。命中禁用短语 → 追加重写指令重试（有上限）。
                # exclude_in=req.message：用户本轮引用了角色原话时（如「你上次说的
                # X 是什么意思」），模型解释性回复中的复述不算违规（引用回环误伤）。
                if guard_phrases:
                    for _ in range(self._repetition_guard_max_retries):
                        violations = find_violations(
                            reply, guard_phrases, exclude_in=req.message
                        )
                        if not violations:
                            break
                        logger.info(
                            "复读抑制：回复命中禁用短语 %s，重写重试",
                            violations,
                        )
                        reply = await _gen(retry_hint(violations))
                    else:
                        left = find_violations(
                            reply, guard_phrases, exclude_in=req.message
                        )
                        if left:
                            logger.warning(
                                "复读抑制：重试后仍命中禁用短语，接受当前回复：%s",
                                left,
                            )
                # 生成后校验 2/2（P1-4）：角色一致性自检（纯规则、零 LLM 开销）。
                # 命中「自称 AI / 客服腔 / 写了对方动作」→ 追加重写指令重试，
                # 与复读抑制独立计次；重试耗尽仍出戏则接受当前回复（不无限重试）。
                if self._quality_guard_enabled and self._quality_guard_max_retries:
                    for _ in range(self._quality_guard_max_retries):
                        issues = find_quality_violations(reply)
                        if not issues:
                            break
                        logger.info(
                            "角色一致性自检：命中 %s，重写重试",
                            [v.kind for v in issues],
                        )
                        reply = await _gen(quality_retry_hint(issues))
                    else:
                        left = find_quality_violations(reply)
                        if left:
                            logger.warning(
                                "角色一致性自检：重试后仍命中 %s，接受当前回复",
                                [v.kind for v in left],
                            )
                # 两阶段生成（P2-3）：draft 的规则校验仍有残留（重试耗尽或未启用
                # 重试）时，低温度按 SELF-CHECK 指令自检重写一次；精炼稿通过全部
                # 校验才采纳，否则保留原回复（宁缺毋滥，不引入新回归）。
                left_rep = (
                    find_violations(reply, guard_phrases, exclude_in=req.message)
                    if guard_phrases
                    else []
                )
                left_quality = find_quality_violations(reply)
                if self._refine_enabled and (left_rep or left_quality):
                    logger.info(
                        "P2-3 精炼段：校验残留 %s，低温度自检重写",
                        [v.kind for v in left_quality] or ["repetition"],
                    )
                    refined = await _gen(
                        refine_instruction(left_quality),
                        temperature=self._refine_temperature,
                    )
                    still_rep = (
                        find_violations(refined, guard_phrases, exclude_in=req.message)
                        if guard_phrases
                        else []
                    )
                    still_quality = find_quality_violations(refined)
                    if not still_rep and not still_quality:
                        reply = refined
                    else:
                        logger.warning(
                            "P2-3 精炼段未通过自检（%s），保留原回复",
                            [v.kind for v in still_quality] or ["repetition"],
                        )
                await self._persist(req, reply, character_id)
            live2d = (
                self._mapper.resolve(
                    emotion_info.emotion,
                    score=emotion_info.score,
                    model_id=self._model_id,
                )
                if self._mapper is not None
                else None
            )
            return OrchestratorResult(
                response=ChatResponse(
                    reply=reply,
                    emotion=emotion_info,
                    # 与 stream() 一致：follow-up 生成也看到注入后的 prompt
                    follow_ups=await self._make_follow_ups(prompt, reply, llm),
                ),
                live2d=live2d,
            )
        finally:
            if needs_aclose and hasattr(llm, "aclose"):
                await llm.aclose()

    async def stream(self, req: ChatRequest):
        """流式入口：异步生成器，逐事件 yield 字典。

        事件契约：
        - {"type": "emotion", "emotion": str, "score": float}  先发（驱动 Live2D 表情）
        - {"type": "chunk", "text": str}                       每个 token 一片
        - {"type": "done", "follow_ups": [...], "live2d": ...} 末发

        时序优化（B3）：情感检测与联网/知识检索**并行启动**，emotion 一就绪立即发出，
        不再等 _prepare 全部完成（use_web 联网抓取可达数十秒，此前客户端长时间零数据，
        易被误判为挂起）。检索结果在情感事件之后继续 await，不影响 chunk 时序契约。
        """
        default_card, character_id, card_obj = self._resolve_context(req)
        emotion_task = asyncio.ensure_future(self._detect_emotion(req))
        ctx_task = asyncio.ensure_future(
            self._gather_context(req, card_obj, character_id)
        )
        # 先发情感事件：用户一发送即可见表情切换，消除「思考中」空窗
        emotion_info = await emotion_task
        yield {
            "type": "emotion",
            "emotion": emotion_info.emotion,
            "score": emotion_info.score,
        }
        # 继续等待检索（与情感检测并行中），随后拼装 prompt
        (
            chunks,
            profile_chunks,
            plot_chunks,
            graph_chunks,
            cmprag_chunks,
        ) = await ctx_task
        system_prompt, layers = self._build_prompt(
            req,
            default_card,
            card_obj,
            chunks,
            profile_chunks,
            emotion_info.emotion,
            plot_chunks,
            graph_chunks,
            cmprag_chunks,
        )
        # 长期记忆以「历史对话」形态注入（见 _memory_turns 的实测证据链）。
        # ⚠️ 必须在这里**再算一次**：`stream()` 为了"情感事件先于检索结果发出"，
        # 自己内联执行了检索 + `_build_prompt`，**并不调用 `_prepare_full`**。
        # 修掉「只在 _prepare_full 里算 → 网页端 0/4 召回」的那次缺陷时，它是写到
        # `self._last_memory_turns` 的；2026-12-15 再修：该实例字段在并发请求间
        # 互相覆盖（_prepare_full 在会话锁外执行），故改为**本轮局部变量**。
        memory_turns = self._memory_turns(chunks)
        # 请求级 LLM override：前端模型切换；无 override 时用 DI 注入的 self._llm
        llm, needs_aclose = self._resolve_llm(req)
        try:
            async with self._session_lock(req.session_id):
                history = (
                    self._session_memory.get_history(req.session_id)
                    if self._session_memory
                    else None
                )
                history = await self._summarize_history(history, llm, req.session_id)
                # 长期记忆以历史对话形态前置（见 _memory_turns 的实测证据链）：
                # 该网关只认"用户自己说过"的形态，system 里的陈述一律被无视。
                # 放在真实历史**之前**，保证真实近因对话仍占最强位置。
                if memory_turns:
                    history = list(memory_turns) + list(history or [])
                # 复读抑制（负向提示）：预防注入；流式 token 已发出无法撤回，
                # 故不做生成后重试（重试仅在非流式 run() 路径）。
                block, _ = self._repetition_guard(
                    history, card_obj, request_card_json=req.character_card
                )
                # P1-1：分层模式下复读抑制块并入 user_prefix；否则追加到 system 串。
                # 流式路径不做生成后重试（token 已发出不可撤回），故只做预防注入。
                extra = self._llm_extra(layers, block)
                if layers is None and block:
                    system_prompt = f"{system_prompt}\n\n{block}"
                reply_parts: list[str] = []
                async for token in llm.generate_stream(
                    system=system_prompt,
                    user=req.message,
                    history=history,
                    temperature=req.temperature if req.temperature is not None else self._temperature,
                    **extra,
                ):
                    reply_parts.append(token)
                    yield {"type": "chunk", "text": token}
                reply = "".join(reply_parts)
                await self._persist(req, reply, character_id)
            live2d = (
                self._mapper.resolve(
                    emotion_info.emotion,
                    score=emotion_info.score,
                    model_id=self._model_id,
                )
                if self._mapper is not None
                else None
            )
            follow_ups = await self._make_follow_ups(system_prompt, reply, llm)
            yield {
                "type": "done",
                "follow_ups": follow_ups,
                "live2d": live2d,
            }
        finally:
            if needs_aclose and hasattr(llm, "aclose"):
                await llm.aclose()

    def clear_session(self, session_id: str) -> bool:
        """清空某会话的记忆（前端「清空记忆」按钮调用）。

        同时回收该会话的轮次计数与异步锁，避免长期运行下的内存泄漏。

        ⚠️ 2026-12-15 修（审查 P2-1）：**在途记忆任务必须作废**。旧实现只
        ``pop`` 掉 `_memory_tasks` 的引用——任务本身还在跑，等它醒来会把
        ``clear()` 刚删掉的历史重新沉淀进长期记忆/画像，并写回游标。
        用户看到的是「点了清空记忆，下一轮角色还是记得刚才的事」。
        这里做两件事：① 代次 +1（任务在每次写盘前检查，见 `_run_memory_work`
        的 `_stale()`）；② `cancel()` 让它尽早停在 await 点（不依赖它恰好
        在检查点）。cancel 是**协作式**的：若任务正卡在某个被 shield 的
        executor 调用里，代次检查仍然兜住写回。
        """
        cleared = self._session_memory.clear(session_id) if self._session_memory else False
        self._turn_counts.pop(session_id, None)
        self._consolidated_cursor.pop(session_id, None)
        self._profile_cursor.pop(session_id, None)
        task = self._memory_tasks.pop(session_id, None)
        if task is not None and not task.done():
            try:
                task.cancel()
            except RuntimeError:
                # 事件循环已关闭（脚本收尾/测试清理）：cancel 无处投递，
                # 代次检查仍保证它不会再写回任何东西。
                pass
        # 代次 +1：作废所有带着旧代次在途的任务（含排队中的 prev 链）
        self._session_generations[session_id] = (
            self._session_generations.get(session_id, 0) + 1
        )
        # 若有请求仍持有/等待该会话锁，保留锁对象，避免新请求拿到新锁后与在途请求并发。
        lock = self._session_locks.get(session_id)
        if lock is not None and not lock.locked() and not getattr(lock, "_waiters", None):
            self._session_locks.pop(session_id, None)
        return cleared
