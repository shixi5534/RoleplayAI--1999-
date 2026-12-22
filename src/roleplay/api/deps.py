"""API 层依赖注入：把配置 + 端口适配器装配成 Orchestrator 与知识层服务。

装配发生在应用 lifespan（见 main.py），产物存入 app.state，供路由通过 Depends 注入。
- app.state.orchestrator：对话编排器（含知识库/角色仓库/联网/长期记忆）
- app.state.services：知识层服务单例（角色仓库、知识库、联网检索、长期记忆）

测试可用 FastAPI 的 dependency_overrides 替换为 Mock 实现。
"""
from pathlib import Path

from fastapi import Depends, Request

from ..config import Settings, get_settings
from ..core.character_repo import CharacterRepo
from ..core.emotion.detector import build_emotion_detector
from ..core.emotion.mapping import Live2DEmotionMapper
from ..core.knowledge import (
    CharacterStore,
    KnowledgeBase,
    KnowledgeServices,
    build_services,
)
from ..core.knowledge.memory_tier import LongTermMemory
from ..core.llm.factory import build_llm
from ..core.orchestrator import ChatOrchestrator
from ..core.rag.factory import build_vector_store
from ..core.session_memory import SessionMemory
from ..core.voice import build_voice_service
from ..core.voice.service import VoiceService


def build_orchestrator(
    settings: Settings | None = None,
    services: KnowledgeServices | None = None,
) -> ChatOrchestrator:
    """构建编排器（重型依赖）。services 为空时自行装配知识层。"""
    s = settings or get_settings()
    if services is None:
        services = build_services(s)
    mapper = (
        Live2DEmotionMapper(s.live2d_model_path or None)
        if s.enable_live2d
        else None
    )
    character_repo = CharacterRepo(
        Path(s.character_card_path) if s.character_card_path else None
    )
    session_memory = (
        SessionMemory(
            Path(s.session_memory_dir),
            # 字符预算闸：mock/长对话下防历史指数膨胀（QA 2026-09-29 修复 P0-2）。
            # 类默认值与配置默认值同为 120_000；这里显式接线，使 .env 覆盖真正生效。
            max_total_chars=s.session_memory_max_chars,
        )
        if s.enable_session_memory
        else None
    )
    return ChatOrchestrator(
        llm=build_llm(s),
        # 审查 P1-2：同时注入「取用函数」，让 /api/llm/switch 的热重载到达
        # QQ 渠道与不带 override 的 /chat（它们都走全局实例）。
        # build_llm 内部有按 provider 的单例缓存，每轮调用零成本；
        # switch 会清该缓存，于是下一轮自然拿到新配置构建的实例。
        llm_factory=lambda: build_llm(get_settings()),
        emotion=build_emotion_detector(enabled=s.enable_emotion, settings=s),
        rag=build_vector_store(s),
        knowledge_base=services.knowledge_base,
        character_store=services.character_store,
        web_search=services.web_search,
        memory_tier=services.long_term_memory,
        mapper=mapper,
        top_k=s.top_k,
        # 本地/非本地分流：本地端点用本地温度，非本地用 cloud_llm_temperature
        temperature=s.llm_profile().temperature,
        enable_emotion=s.enable_emotion,
        enable_web=s.enable_web,
        enable_longterm=True,
        web_max_results=s.web_max_results,
        web_fetch_content=s.web_fetch_content,
        chunk_size=s.chunk_size,
        consolidate_every=s.longterm_consolidate_every,
        rag_hybrid=s.rag_hybrid,
        rag_hybrid_alpha=s.rag_hybrid_alpha,
        rag_hybrid_candidates=s.rag_hybrid_candidates,
        enable_dynamic_followups=s.enable_dynamic_followups,
        enable_history_summary=s.enable_history_summary,
        history_summary_threshold=s.history_summary_threshold,
        user_profile=services.user_profile,
        enable_profile=s.profile_enabled,
        profile_extract_every=s.profile_extract_every,
        profile_top_k=s.profile_top_k,
        enable_event_extract=s.event_extract_enabled,
        repetition_guard_enabled=s.repetition_guard_enabled,
        repetition_guard_window=s.repetition_guard_window,
        repetition_guard_max_phrases=s.repetition_guard_max_phrases,
        repetition_guard_max_retries=s.repetition_guard_max_retries,
        refine_enabled=s.refine_enabled,
        refine_temperature=s.refine_temperature,
        # 剧情图谱（独立于 lore 向量 RAG；默认关闭）
        plot_graph=services.plot_graph,
        plot_graph_enabled=s.plot_graph_enabled,
        plot_max_chunks=s.plot_max_chunks,
        plot_lexical_fallback=s.plot_lexical_fallback,
        plot_context_max_chars=s.plot_context_max_chars,
        # lore 知识图谱（第三路检索；默认关闭）
        graph_registry=services.graph_registry,
        graph_enabled=s.graph_enabled,
        graph_max_chunks=s.graph_max_chunks,
        graph_context_max_chars=s.graph_context_max_chars,
        # 图 RAG（compendium_rag 剧本原文；第四路检索；默认关闭）
        compendium=services.compendium,
        compendium_enabled=s.compendium_enabled,
        compendium_max_chunks=s.compendium_max_chunks,
        compendium_context_max_chars=s.compendium_context_max_chars,
        # 群飞粒子指令（默认关闭；开启后提示词多一段输出契约）
        murmur_enabled=s.murmur_enabled,
        # 知识通道路由注册表（波次 3）：传**同一个引用**，面板热切换的启用集合
        # 才能立刻作用于下一轮对话 —— 若这里现场新建一个 registry，用户改的是
        # app.state 那份、编排器查的是另一份，表现为"点了开关没反应"。
        # services.channels 为空时（外部手工建的 KnowledgeServices）传 None，
        # 编排器退回改造前的四路硬编码检索（零回归），不静默少上下文。
        channels=services.channels,
        model_id=s.live2d_default_model_id or None,
        character_repo=character_repo,
        session_memory=session_memory,
    )


def get_orchestrator_dep(request: Request) -> ChatOrchestrator:
    """FastAPI 依赖入口：优先取 lifespan 注入的 app.state，缺失则回退构建。

    回退结果缓存到 app.state，否则每次请求都新建 LLM 客户端（连接池无人 aclose）
    + 新建 SessionMemory（内存泄漏）；且与 get_services_dep 回退建的是两套实例，
    chat 与 characters/knowledge 接口操作不同角色仓库，写入互相不可见。
    注意：本函数是同步 def，FastAPI 会在线程池中执行，因此内部同步构建
    （人设入库 / Chroma 连接等阻塞 IO）不会阻塞事件循环。
    """
    orch = getattr(request.app.state, "orchestrator", None)
    if orch is None:
        orch = build_orchestrator()
        request.app.state.orchestrator = orch  # 缓存，避免每请求重建
    return orch


def get_services_dep(request: Request) -> KnowledgeServices:
    svc = getattr(request.app.state, "services", None)
    if svc is None:
        svc = build_services()
        request.app.state.services = svc  # 缓存，避免每请求重建 + 与 orchestrator 回退实例分离
    return svc


def get_plot_graph_dep(request: Request):
    """剧情图谱注册表单例（/plot-graph/* 路由用）。

    为什么必须从 services 拿而不是每次 build：`build_plot_registry` 会新建注册表，
    而注册表内部缓存着 9.7MB 图谱与词法索引。路由里现场 build 等于**每次请求
    重读一遍图**——实测约 1.2s，且多个面板轮询时会把 CPU 打满。
    """
    return get_services_dep(request).plot_graph


def get_graph_registry_dep(request: Request):
    """lore 知识图谱注册表单例（/graph/* 路由用）。

    同上：`build_graph_registry` 会读 graph_<cid>.json，不能每请求重建。
    """
    return get_services_dep(request).graph_registry


def get_character_store_dep(request: Request) -> CharacterStore:
    return get_services_dep(request).character_store


def get_knowledge_base_dep(request: Request) -> KnowledgeBase:
    return get_services_dep(request).knowledge_base


def get_web_search_dep(request: Request):
    return get_services_dep(request).web_search


def get_long_term_memory_dep(request: Request) -> LongTermMemory:
    return get_services_dep(request).long_term_memory


def get_channel_registry_dep(request: Request):
    """知识通道路由注册表（`/api/knowledge/channels` 的用例入口）。

    为什么这个函数必须放在 deps.py 而不是 knowledge.py：
        `scripts/check_layers.py` 的 `api-no-deep-internals` 规则要求「API 路由应经
        deps 取用例」，deps.py 是**唯一豁免的组合根**。在路由文件里 import
        `core.knowledge.factory` 会新增违规（实测已有 6 处在 knowledge.py，
        基线只准降），而这里的 +3 行零违规——规则指向的写法恰好也更对：
        注册表的构建属于装配，不属于 HTTP 层。

    回退语义与 `get_services_dep` 一致：app.state 未注入时用 `build_services()`
    缓存进 app.state，避免每次请求重建 5 条通道（compendium 首次会读 11.5MB 图）。
    """
    svc = get_services_dep(request)
    channels = getattr(svc, "channels", None)
    if channels is not None:
        return channels
    # 极端情况：services 是外部手工构造的（`KnowledgeServices` 的 channels 有默认值
    # None，41 个脚本建它时不一定给）。此时用**已经装好的那批 store** 现场装配一个
    # 并缓存 —— 不要重新 build_services()，那会再建一套向量库/嵌入器并造成两套实例
    # （写入互相不可见，是 deps.py 早就踩过的坑，见 get_orchestrator_dep 注释）。
    from ..core.knowledge.factory import build_channel_registry

    cached = getattr(request.app.state, "knowledge_channels", None)
    if cached is None:
        cached = build_channel_registry(
            get_settings(),
            kb=svc.knowledge_base,
            web_search=svc.web_search,
            memory_tier=svc.long_term_memory,
            plot_graph=svc.plot_graph,
            graph_registry=svc.graph_registry,
            compendium=svc.compendium,
        )
        request.app.state.knowledge_channels = cached
    return cached


def get_voice_service_dep(
    request: Request, settings: Settings = Depends(get_settings)
) -> VoiceService:
    """声音中心服务单例。

    必须缓存到 app.state：Audio8 的 asyncio 信号量（串行闸）与磁盘缓存索引都在
    实例上，每请求重建会让"单卡串行"失效（并发直接打爆 6GB 显存），
    也会让缓存索引反复重扫目录。

    settings 走 Depends 注入（而不是直接调 get_settings()）：测试里通过
    `app.dependency_overrides[get_settings]` 改配置时必须能生效，否则本服务会用
    真实 .env 建实例，测试与线上行为不一致。

    缓存同时记住"是按哪份 settings 建的"：同一进程内换配置（测试覆盖、或多套
    配置实例）时必须重建，否则会拿着旧开关的引擎判定去合成，
    表现为"配置改了但行为没变"。生产环境 get_settings() 是 lru_cache 单例，
    同一 ff 对象，永远不会触发重建。
    """
    cached = getattr(request.app.state, "voice_service", None)
    cached_for = getattr(request.app.state, "voice_service_settings", None)
    if cached is None or cached_for is not settings:
        cached = build_voice_service(settings)
        request.app.state.voice_service = cached
        request.app.state.voice_service_settings = settings
    return cached


def get_settings_dep(request: Request) -> Settings:
    return get_settings()
