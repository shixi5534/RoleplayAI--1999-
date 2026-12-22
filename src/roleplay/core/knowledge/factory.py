"""知识层装配工厂。

build_knowledge_base  : 嵌入器 + 落盘向量库。
build_services        : 一次性装配「知识库 + 角色仓库 + 联网检索 + 长期记忆
                        +（可选）剧情图谱注册表 + **知识通道路由注册表**」，
                        并把人设同步进知识库，供 lifespan / 依赖注入复用。

剧情图谱（plot 层）与 lore 向量 RAG 相互独立：仅在 plot_graph_enabled 打开时
装配注册表，且注册表只读自己的两个文件（plot_corpus_<cid>.json /
plot_graph_<cid>.json），不触碰 KnowledgeBase。

本模块是**知识库组合根**（列在 scripts/check_layers.py 的 EXEMPT 表中）：
它是全项目唯一允许同时 new 出所有检索通道的地方。各通道的具体实现散在
vector_store / plot_graph / graph_search / compendium_adapter / web_search，
由这里的 `build_channel_registry` 包成适配器并注入 `ChannelRegistry`——
于是编排器只需要认注册表，不必认五种实现。
"""
from __future__ import annotations

import logging

logger = logging.getLogger(__name__)
from dataclasses import dataclass
from pathlib import Path

from ...config import Settings, get_settings
from .channels.compendium import CompendiumChannel
from .channels.lore_graph import LoreGraphChannel
from .channels.lore_vector import LoreVectorChannel
from .channels.plot_graph import PlotGraphChannel
from .channels.web import WebChannel
from .character_store import CharacterStore
from .compendium_adapter import CompendiumRegistry
from .embedder import build_embedder
from .graph_ppr import parse_exempt_sources
from .graph_search import GraphSearchRegistry
from .memory_tier import LongTermMemory
from .plot_graph import PlotGraphRegistry
from .profile import UserProfile
from .registry import ChannelRegistry
from .vector_store import KnowledgeBase
from .web_search import build_web_search


@dataclass
class KnowledgeServices:
    knowledge_base: KnowledgeBase
    character_store: CharacterStore
    web_search: object
    long_term_memory: LongTermMemory
    user_profile: UserProfile | None = None
    plot_graph: PlotGraphRegistry | None = None
    graph_registry: GraphSearchRegistry | None = None
    compendium: CompendiumRegistry | None = None
    #: 知识通道路由注册表（5 条通道的启用集合 + 并行调度 + 热切换持久化）。
    #: 追加在末尾并给默认值 None：41 个脚本 import 本模块，位置参数顺序不能动。
    channels: ChannelRegistry | None = None

    async def aclose(self) -> None:
        """释放嵌入器等长生命周期资源（应用 shutdown 时调用）。"""
        await self.knowledge_base.aclose()


def build_knowledge_base(settings: Settings | None = None) -> KnowledgeBase:
    s = settings or get_settings()
    emb = build_embedder(s)
    return KnowledgeBase(embedder=emb, persist_dir=s.knowledge_dir)


def build_services(settings: Settings | None = None) -> KnowledgeServices:
    s = settings or get_settings()
    kb = build_knowledge_base(s)
    character_store = CharacterStore(settings=s)
    # 人设同步到知识库（检索时可召回相关人设，维持角色一致性）
    # 同步方法可能触发 Chroma/落盘同步 IO：API 层（characters.py）已用
    # asyncio.to_thread 卸载到线程池；应用启动/测试路径在事件循环之外，
    # 无阻塞并发风险。因此这里保持同步调用，由调用方决定执行上下文。
    try:
        character_store.sync_persona_to_kb(kb)
    except Exception as exc:  # noqa: BLE001
        # 某些极简嵌入器未实现 namespace 参数时也尽量兼容
        logger_sync(exc)
    web_search = build_web_search(s)
    ltm = LongTermMemory(
        kb,
        decay_lambda=s.memory_decay_lambda,
        retention_days=s.memory_retention_days,
    )
    profile = UserProfile(
        kb,
        namespace=s.profile_namespace,
        decay_lambda=s.memory_decay_lambda,
        synonym_threshold=s.profile_synonym_threshold,
        reminder_days=s.profile_reminder_days,
        max_items=s.profile_max_items,
        top_k=s.profile_top_k,
    )
    plot_graph: PlotGraphRegistry | None = None
    if getattr(s, "plot_graph_enabled", False):
        try:
            plot_graph = build_plot_registry(s)
        except Exception as exc:  # noqa: BLE001 —— 剧情层永不拖垮主链路
            logging.getLogger(__name__).warning("剧情图谱注册表装配失败：%s", exc)
    graph_registry: GraphSearchRegistry | None = None
    compendium: CompendiumRegistry | None = None
    if getattr(s, "graph_enabled", False):
        try:
            graph_registry = build_graph_registry(s, kb)
        except Exception as exc:  # noqa: BLE001 —— 图谱层永不拖垮主链路
            logging.getLogger(__name__).warning("lore 图谱注册表装配失败：%s", exc)
    # 图 RAG（compendium_rag 剧本原文层）：只在 compendium_enabled 打开时装配。
    # 注册表本身**懒加载**（首次 get() 才读 11.5MB 图谱 + 3,695 块 + 两个 npz），
    # 因此这里构造失败几乎只可能来自参数错误；真正的 IO 失败在 get() 内吞掉。
    if getattr(s, "compendium_enabled", False):
        try:
            compendium = CompendiumRegistry(
                s.compendium_dir,
                max_chunks=s.compendium_max_chunks,
                role_weight=s.compendium_role_weight,
                graph_max_edges=s.compendium_graph_max_edges,
                rerank_pool=s.compendium_rerank_pool,
                # 向量通道的 qvec 用共享嵌入器（与 lore/plot 同一实例：TTL 缓存 +
                # 单飞已跨通道复用）。None → 向量路自动关闭。
                embedder=getattr(kb, "_emb", None),
            )
        except Exception as exc:  # noqa: BLE001 —— 图 RAG 层永不拖垮主链路
            logging.getLogger(__name__).warning("图 RAG 注册表装配失败：%s", exc)
    channels = build_channel_registry(
        s, kb=kb, web_search=web_search, memory_tier=ltm,
        plot_graph=plot_graph, graph_registry=graph_registry, compendium=compendium,
    )
    return KnowledgeServices(
        knowledge_base=kb,
        character_store=character_store,
        web_search=web_search,
        long_term_memory=ltm,
        user_profile=profile,
        plot_graph=plot_graph,
        graph_registry=graph_registry,
        compendium=compendium,
        channels=channels,
    )


#: 默认启用的通道集合（**只在从未写过 channels.json 时**作为种子，见 registry 注释）。
#: 为什么是这四条不含 web：
#:   · lore_vector 是主链路，关掉等于知识库整体失效；
#:   · plot / lore_graph / compendium 只有在 .env 显式打开且数据构建过时才 available，
#:     预勾选它们不会产生副作用（不可用即跳过），但能让用户一眼看到"我这台机器上有哪些层"；
#:   · web **不预勾**：它是每轮都发真实网络请求、还会往知识库写数据的那条，
#:     且原编排器由请求体 `use_web` 单轮控制。默认勾上等于把"每轮联网"变成默认行为，
#:     这既是性能问题也是隐私边界问题，必须由用户显式打开。
DEFAULT_ENABLED_CHANNELS: tuple[str, ...] = (
    "lore_vector", "plot_graph", "lore_graph", "compendium",
)


#: 首次启动**永不**自动勾选的通道。目前只有 web：它每轮发真实网络请求且会写库。
_NEVER_AUTOSEED: frozenset[str] = frozenset({"web"})


def _seed_enabled(reg: ChannelRegistry) -> list[str]:
    """首次启动的种子勾选：只勾**当前真的可用**的通道。

    为什么不能直接用 DEFAULT_ENABLED_CHANNELS 常量：
        那个常量是"这台机器上可能存在哪些层"的全集，而 `available` 取决于
        .env 开关 + 离线构建产物是否就位。实测踩到过：`ROLEPLAY_PLOT_GRAPH_ENABLED=false`
        时 plot_graph 未装配（available=False），但默认种子仍把它列进 enabled，
        面板于是显示"已勾选但不可用"——用户看到的是自相矛盾的状态，
        既不知道该改 .env 还是该跑构建脚本。

        正确语义：勾选 = 用户的意图，可用 = 事实。首次启动时没有用户意图，
        就按事实来（只勾可用的）；用户之后显式勾了不可用的通道，则保留其意图
        并在面板标注"需要先构建"（这是 set_enabled 的职责，不在这里覆盖）。

    为什么 web 永不预勾：它是每轮都发真实网络请求、还会往知识库写数据的那条。
        原编排器由请求体 `use_web` 单轮控制，默认关。自动勾上等于把"每轮联网"
        变成默认行为——既是性能问题（联网 1-3s）也是隐私边界问题。
        "可用"不等于"应该默认开"，这条通道必须由用户显式打开。

    lore_vector 永远可用，即便它因故不可用也会被保留——否则首次启动会出现
    "一条都没勾"的空面板，比"勾了但不可用"更难理解。
    """
    usable = [d.name for d in reg.list_channels() if d.available and d.name not in _NEVER_AUTOSEED]
    if "lore_vector" not in usable:
        usable.insert(0, "lore_vector")
    return usable


def build_channel_registry(
    settings: Settings | None = None,
    *,
    kb: KnowledgeBase | None = None,
    web_search=None,
    memory_tier=None,
    plot_graph: PlotGraphRegistry | None = None,
    graph_registry: GraphSearchRegistry | None = None,
    compendium: CompendiumRegistry | None = None,
) -> ChannelRegistry:
    """装配通道路由注册表（知识库的组合根，与 build_services 同处一个豁免文件）。

    为什么把"装配"和"检索"分开到这里：
        通道适配器需要一个 `RetrievalSettings` 视图（而不是裸 Settings），
        因为适配器的职责是"从自己的域配置取自己的参数"。这里做 `s.retrieval`
        的切片，适配器就永远看不到 `settings.llm_xxx` 之类的无关字段。
        这条边界让「加第 5 条通道」不必再碰 config.py 或编排器。
    """
    s = settings or get_settings()
    # 域视图切片：适配器只看见检索域字段。Settings 字段名/env 名一个字没改，
    # 这是纯读取（core/settings 的视图是纯切片，语义与 settings.xxx 等价）。
    retrieval = s.retrieval

    config_path = Path(s.knowledge_dir) / "channels.json"
    reg = ChannelRegistry(
        config_path=config_path,
        default_enabled=list(DEFAULT_ENABLED_CHANNELS),
    )
    # 注册顺序 = 前端下拉顺序 = trace 顺序。刻意把 lore_vector 放第一位：
    # 它是唯一"永远可用"的通道，其它三条依赖离线构建产物。
    # 统一超时预算来自配置（默认 12s）。原先硬编码在各通道基类里 10.0s，
    # 实测 compendium 冷启动 3.16s 在弱机上会逼近 10s 而被误判超时。
    t = float(getattr(s, "kb_channel_timeout", 12.0))
    reg.register(LoreVectorChannel(kb, retrieval=retrieval, timeout=t))
    reg.register(PlotGraphChannel(plot_graph, retrieval=retrieval, timeout=t))
    reg.register(LoreGraphChannel(graph_registry, retrieval=retrieval, timeout=t))
    reg.register(CompendiumChannel(compendium, retrieval=retrieval, timeout=t))
    reg.register(WebChannel(kb, web_search, retrieval=retrieval, timeout=t))
    # 种子必须在**全部通道注册完之后**算：_seed_enabled 要看 available()，
    # 而 available() 依赖适配器持有的 registry 是否装配成功。
    reg.apply_default_if_unset(_seed_enabled(reg))
    if getattr(s, "kb_compendium_warmup", True):
        _warmup_compendium(compendium)
    return reg


def _warmup_compendium(compendium) -> None:
    """启动期预热 compendium 通道（读 11.5MB 图 + 两个 npz）。

    为什么值得做：实测冷启动 3.16s（热后 0.00s）。不预热的话这 3 秒会落在
    **用户第一句话**上——首轮对话因剧情块缺失而质量下降，用户还会感到明显卡顿，
    而且表现为「有时候慢有时候不慢」，极难归因。

    为什么放在这里而不是 lifespan：本函数在 build_services 内被调，而 build_services
    由 lifespan 调用——等价于启动期，且改动面最小（不用动 main.py）。

    为什么失败只告警：预热是优化不是功能。compendium 数据缺失/损坏时，
    通道本身的 available()/降级路径会正确处理，预热不该让应用起不来。

    **为什么不并行**（2026-12-08 实测后保留串行）：曾评估把预热丢到后台线程/
    ``asyncio.to_thread``，让 ``/health`` 与静态资源先可用。放弃的理由是：
    预热产物是 ``CompendiumRegistry`` 内部的**单例缓存**，后台预热与首个真实
    检索会**同时**触发加载同一个 11.5MB 图（两次 JSON 解析 + 两次建 LexicalIndex），
    总 CPU 成本翻倍且可能两套实例并存（写入互相不可见，是本项目踩过的坑）。
    正确做法是加锁单飞，而单飞只是把"等待"从启动期挪到首轮——对**总时间**零收益，
    只对"启动后立刻有人访问"这一窄场景有感知收益，却引入了并发正确性面。
    结论：保留串行预热。它的成本已经在别处被吃掉（见下条）。
    """
    if compendium is None:
        return
    import time

    t0 = time.perf_counter()
    try:
        # get() 是懒加载入口；触发一次即完成加载。
        # 传空角色 id 只做「数据文件加载」这部分，不跑检索。
        getter = getattr(compendium, "get", None)
        if callable(getter):
            searcher = getter()
            # 2026-12-22：词面通道（lex）的索引是 `retriever.lex_index` 的**首次访问
            # 才构建**的 property（5,280 块实测 2.2s）。预热不摸它，这 2.2s 就会落在
            # 第一句用户消息的检索里。这里先摸一次，把它挪回启动期。
            retr = getattr(searcher, "retriever", None)
            if retr is not None:
                try:
                    _ = retr.lex_index  # noqa: F841 —— 触发构建（缓存到 retriever 上）
                except Exception as exc:  # noqa: BLE001 —— 词面索引缺失不该阻断启动
                    logger.warning("compendium 词面索引预热跳过：%s", exc)
        logger.info("compendium 通道预热完成：%.2fs", time.perf_counter() - t0)
    except Exception as exc:  # noqa: BLE001 —— 预热永不阻断启动
        logger.warning("compendium 预热失败（不影响功能，首轮会懒加载）：%s", exc)


def _build_plot_embedder(s: Settings):
    """剧情层嵌入器：``plot_embed_model`` 非空时用它，否则跟随全局 ``embed_model``。

    为什么必须能分开（M8 实测教训）：全局 ``embed_model`` 同时被 lore 向量库使用，
    而 lore 库的向量是按 nomic-embed-text（768 维）建的。为了让剧情语义层用上
    真正跨语言的 bge-m3（1024 维）而把全局一改，lore 检索会因维度失配整体失效。
    分开配置后各用各的，互不影响。
    """
    model = str(getattr(s, "plot_embed_model", "") or "").strip()
    if not model or model == getattr(s, "embed_model", ""):
        return build_embedder(s)
    # 复制一份设置、只换模型名：其余嵌入参数（base_url / timeout）保持一致
    try:
        clone = s.model_copy(update={"embed_model": model})
    except AttributeError:  # pragma: no cover - pydantic v1 兜底
        clone = s.copy(update={"embed_model": model})
    return build_embedder(clone)


def _build_entity_expander(s):
    """按配置构造「查询侧实体扩展器」。

    未启用 / 配置不完整 / 构造异常 ⇒ 一律返回 **None**（等价于功能关闭，零回归）。
    识别后端必须**懂该作品设定**：本地 qwen2.5:7b 实测只有 15.0% 命中率，强模型 62.7%。
    """
    if not bool(getattr(s, "plot_entity_expand_enabled", False)):
        return None
    try:
        from roleplay.core.knowledge.plot_entity_expand import (
            EntityExpander,
            LLMEntityIdentifier,
            NullIdentifier,
            StaticMapIdentifier,
        )

        backend = str(getattr(s, "plot_entity_expand_backend", "static") or "static")
        top_k = int(getattr(s, "plot_entity_expand_top", 3))
        if backend == "static":
            path = str(getattr(s, "plot_entity_expand_static_path", "") or "")
            if not path:
                logging.getLogger(__name__).warning(
                    "实体扩展启用了 static 后端但未配置 plot_entity_expand_static_path，"
                    "本次不扩展")
                return None
            ident = StaticMapIdentifier(path)
        elif backend == "llm":
            base = str(getattr(s, "plot_entity_expand_llm_base_url", "")
                       or getattr(s, "llm_base_url", ""))
            key = str(getattr(s, "plot_entity_expand_llm_api_key", "")
                      or getattr(s, "llm_api_key", ""))
            model = str(getattr(s, "plot_entity_expand_llm_model", "")
                        or getattr(s, "llm_model", ""))
            if not (base and model):
                logging.getLogger(__name__).warning(
                    "实体扩展启用了 llm 后端但缺少 base_url/model，本次不扩展")
                return None
            ident = LLMEntityIdentifier(base_url=base, api_key=key, model=model,
                                        top_k=top_k)
        else:
            ident = NullIdentifier()

        exp = EntityExpander(
            identifier=ident,
            top_k=top_k,
            min_conf=float(getattr(s, "plot_entity_expand_min_conf", 0.0)),
            max_append=int(getattr(s, "plot_entity_expand_max_append", 4)),
            enforce_whitelist=bool(getattr(s, "plot_entity_expand_whitelist", True)),
        )
        logging.getLogger(__name__).info(
            "查询侧实体扩展已启用：backend=%s top_k=%d min_conf=%.2f whitelist=%s",
            backend, top_k, exp.min_conf, exp.enforce_whitelist)
        return exp
    except Exception as exc:  # noqa: BLE001 —— 剧情层永不拖垮主链路
        logging.getLogger(__name__).warning("实体扩展器构造失败：%s", exc)
        return None


def build_plot_registry(settings: Settings | None = None) -> PlotGraphRegistry:
    """剧情图谱注册表（独立于 KnowledgeBase / 嵌入器）。"""
    s = settings or get_settings()
    return PlotGraphRegistry(
        corpus_dir=Path(s.plot_corpus_dir),
        graph_dir=Path(s.plot_graph_dir),
        alias_dir=Path(s.plot_lore_dir),
        min_confidence=float(getattr(s, "plot_edge_min_confidence", 0.6)),
        # 默认与 Settings.plot_include_weak 一致（True）：真实语料里 99.7% 的边
        # 只有 1 条证据，若为 False 图谱检索几乎无边可用。
        include_weak=bool(getattr(s, "plot_include_weak", True)),
        max_edges=int(getattr(s, "plot_max_edges", 10)),
        max_hops=int(getattr(s, "plot_max_hops", 2)),
        damping=float(getattr(s, "plot_ppr_damping", 0.85)),
        link_threshold=float(getattr(s, "plot_link_threshold", 0.5)),
        # P2 三通道 RRF 融合参数（默认值与 Settings 一致，避免直接构造注册表时行为漂移）
        fuse_k=int(getattr(s, "plot_fuse_k", 3)),
        weight_edge=float(getattr(s, "plot_weight_edge", 1.0)),
        weight_mention=float(getattr(s, "plot_weight_mention", 1.0)),
        weight_lexical=float(getattr(s, "plot_weight_lexical", 0.6)),
        diversity_per_doc=int(getattr(s, "plot_diversity_per_doc", 1)),
        mention_cache_size=int(getattr(s, "plot_mention_cache_size", 512)),
        # P3 种子门控
        require_anchored_token_seeds=bool(
            getattr(s, "plot_require_anchored_token_seeds", True)
        ),
        filter_generic_seeds=bool(getattr(s, "plot_filter_generic_seeds", True)),
        mention_scoring=str(getattr(s, "plot_mention_scoring", "count")),
        cooccurrence_bonus=bool(getattr(s, "plot_cooccurrence_bonus", True)),
        mention_group_by_entity=bool(getattr(s, "plot_mention_group_by_entity", True)),
        alias_trust_ratio=float(getattr(s, "plot_alias_trust_ratio", 0.25)),
        untrusted_extra_per_entity=int(
            getattr(s, "plot_untrusted_extra_per_entity", 1)
        ),
        weight_mention_entity=float(getattr(s, "plot_weight_mention_entity", 1.0)),
        entity_query_max_len=int(getattr(s, "plot_entity_query_max_len", 14)),
        alias_trust_chained_min_df=int(
            getattr(s, "plot_alias_trust_chained_min_df", 3)
        ),
        name_salience=bool(getattr(s, "plot_name_salience", False)),
        ppr_max_iter=int(getattr(s, "plot_ppr_max_iter", 20)),
        # M7 篇章路由
        chapter_routing=bool(getattr(s, "plot_chapter_routing", True)),
        chapter_top=int(getattr(s, "plot_chapter_top", 3)),
        chapter_max_names=int(getattr(s, "plot_chapter_max_names", 2)),
        weight_chapter=float(getattr(s, "plot_weight_chapter", 1.0)),
        lexical_topup=bool(getattr(s, "plot_lexical_topup", False)),
        lexical_always=bool(getattr(s, "plot_lexical_always", False)),
        mention_per_entity=int(getattr(s, "plot_mention_per_entity", 3)),
        mention_total_cap=int(getattr(s, "plot_mention_total_cap", 6)),
        # M8 语义通道：嵌入器在此构建一次，索引加载由注册表按 mtime 懒加载 + 指纹校验。
        # 剧情层可单独指定模型（plot_embed_model）——全局 embed_model 同时被 lore 向量库
        # 使用，而 lore 向量是按旧模型维度建的，一改就整体失配。
        embedder=_build_plot_embedder(s),
        semantic_enabled=bool(getattr(s, "plot_semantic_enabled", True)),
        semantic_top=int(getattr(s, "plot_semantic_top", 5)),
        weight_semantic=float(getattr(s, "plot_weight_semantic", 1.0)),
        semantic_link_min=float(getattr(s, "plot_semantic_link_min", 0.0)),
        semantic_link_top=int(getattr(s, "plot_semantic_link_top", 3)),
        semantic_langs=str(getattr(s, "plot_semantic_langs", "") or ""),
        semantic_min_score=float(getattr(s, "plot_semantic_min_score", 0.0)),
        # P1-4 召回率修复：融合层保底保留名额（语义/篇章两通道各自至少入选 N 块）
        min_semantic_kept=int(getattr(s, "plot_min_semantic_kept", 0)),
        min_chapter_kept=int(getattr(s, "plot_min_chapter_kept", 0)),
        # 60 题 never_candidate 专项：融合后语义补位重排（默认关 = 现状逐位一致）
        rerank_topup_enabled=bool(getattr(s, "plot_rerank_topup_enabled", False)),
        rerank_topup_keep=int(getattr(s, "plot_rerank_topup_keep", 3)),
        # P0-1 / P0-4：弱证豁免来源集合（逗号分隔 -> frozenset）+ node specificity 开关
        exempt_sources=parse_exempt_sources(
            getattr(s, "plot_weak_exempt_sources", "manual")
        ),
        node_specificity=bool(getattr(s, "plot_ppr_node_specificity", False)),
        trace_enabled=bool(getattr(s, "plot_trace_enabled", False)),
        # 查询侧实体扩展（默认关；构造失败返回 None ⇒ 零回归）
        entity_expander=_build_entity_expander(s),
        trace_dir=Path(getattr(s, "plot_corpus_dir", "./data/knowledge")),
        # P4 人工别名表权威性（仅剧情层；lore 层保持 GraphStore 默认 skip 语义）
        alias_authoritative=bool(getattr(s, "plot_alias_authoritative", True)),
    )


def logger_sync(exc: Exception) -> None:  # pragma: no cover - 防御性日志
    import logging

    logging.getLogger(__name__).warning("人设同步到知识库时异常：%s", exc)


def build_graph_registry(
    settings: Settings | None = None, kb: KnowledgeBase | None = None
) -> GraphSearchRegistry:
    """lore 图谱检索注册表（复用 KnowledgeBase 做证据回查 + 实体名向量链接）。"""
    s = settings or get_settings()
    if kb is None:
        kb = build_knowledge_base(s)
    embedder = getattr(kb, "_emb", None)
    return GraphSearchRegistry(
        directory=s.graph_dir,
        kb=kb,
        embedder=embedder,
        min_confidence=float(getattr(s, "graph_edge_min_confidence", 0.55)),
        include_weak=bool(getattr(s, "graph_include_weak", False)),
        link_threshold=float(getattr(s, "graph_entity_link_threshold", 0.82)),
        damping=float(getattr(s, "graph_ppr_damping", 0.85)),
        max_iter=int(getattr(s, "graph_ppr_max_iter", 50)),
        max_hops=int(getattr(s, "graph_max_hops", 2)),
        max_edges=int(getattr(s, "graph_max_edges", 12)),
        top_chunks=int(getattr(s, "graph_max_chunks", 3)),
    )
