# 涉及面补充审计（第二轮）

## A. models 层越界细节

- `roleplay\models\character.py`:13　`from ..core.character_normalizer import normalize_character_text`
- `roleplay\models\chat.py`:11　`from ..config import get_settings`

## B. 配置字段归属分布（共定义 223，被读 208）

- **只有 1 个模块读**：169 个 → 可下放为模块私有配置
- **≥4 个模块读**：8 个 → 真正的全局配置
- **无人读**：15 个 → 死配置嫌疑

### B1 真·全局（≥6 个模块读）

| 字段 | 读者数 |
|---|---|
| `llm_api_key` | 8 |
| `debug` | 8 |
| `llm_provider` | 7 |
| `llm_base_url` | 6 |

### B2 单一模块独占（下放候选，按模块聚合）

- `roleplay.core.knowledge.factory`：79 个 → compendium_dir, compendium_graph_max_edges, compendium_rerank_pool, compendium_role_weight, graph_dir, graph_edge_min_confidence, graph_entity_link_threshold, graph_include_weak …
- `roleplay.api.deps`：31 个 → character_card_path, compendium_context_max_chars, enable_dynamic_followups, enable_emotion, enable_history_summary, enable_live2d, enable_session_memory, enable_web …
- `roleplay.channels.qq_onebot`：7 个 → qq_admin_uin, qq_allow_from, qq_bot_uin, qq_character_id, qq_command_prefix, qq_group_at_only, qq_ws_token
- `roleplay.config`：7 个 → cloud_llm_repetition_penalty, cloud_llm_temperature, cloud_llm_top_p, cloud_max_tokens_per_reply, llm_repetition_penalty, llm_top_p, max_tokens_per_reply
- `roleplay.core.voice.engine`：6 个 → voice_audio8_api_key, voice_audio8_health_path, voice_audio8_queue_timeout, voice_audio8_ref_mode, voice_audio8_supported_params, voice_audio8_timeout
- `roleplay.main`：5 个 → app_name, cors_origins, qq_enabled, static_no_cache, voice_audio8_autostart
- `roleplay.core.voice.voice_reply`：5 个 → qq_voice_cooldown_sec, qq_voice_emotion_threshold, qq_voice_enabled, qq_voice_lang, qq_voice_max_sec
- `roleplay.core.emotion.detector`：4 个 → emotion_classifier_backend, emotion_confidence_threshold, emotion_detector, emotion_llm_timeout
- `roleplay.core.voice.service`：4 个 → qq_voice_tts_voice_en, voice_cache_max_bytes, voice_language, voice_plan
- `roleplay.api.knowledge`：3 个 → allowed_ingest_hosts, enable_url_ingest, ingest_allowed_roots
- `roleplay.core.knowledge.web_search`：2 个 → tavily_api_key, web_provider
- `roleplay.core.rag.factory`：2 个 → chroma_persist_dir, rag_impl
- `roleplay.core.voice.stt`：2 个 → whisper_model, whisper_model_path
- `roleplay.core.voice.audio8_process`：2 个 → voice_audio8_command, voice_audio8_workdir

### B3 无人读（疑似死配置）

`emotion_jina_model`, `graph_cache_dir`, `graph_extract_batch`, `graph_extract_max_tokens`, `graph_extract_timeout`, `plot_cache_dir`, `plot_extract_concurrency`, `plot_extract_max_tokens`, `plot_extract_timeout`, `plot_semantic_rerank_enabled`, `plot_semantic_rerank_min`, `plot_semantic_rerank_top`, `plot_semantic_zh_enabled`, `tts_default_format`, `voice_request_timeout`

## C. scripts/ 对源码的依赖（441 个脚本，332 个可直接运行）

| 被脚本 import 的模块 | 脚本数 |
|---|---|
| `compendium_rag.config` | 98 |
| `compendium_rag` | 92 |
| `roleplay.config` | 72 |
| `roleplay.core.knowledge.factory` | 41 |
| `compendium_rag.retriever` | 24 |
| `compendium_rag.graph_store` | 18 |
| `roleplay.core.knowledge.plot_graph` | 17 |
| `compendium_rag.extract` | 17 |
| `roleplay.core.knowledge.graph_store` | 11 |
| `compendium_rag.corpus` | 8 |
| `roleplay.core.knowledge.embedder` | 7 |
| `roleplay.core.knowledge` | 7 |
| `roleplay.core.knowledge.plot_corpus` | 7 |
| `roleplay.core.llm.factory` | 5 |
| `compendium_rag.embedder` | 5 |
| `roleplay.core.knowledge.relation_vocab` | 5 |
| `roleplay.core.knowledge.plot_rerank` | 4 |
| `compendium_rag.pipeline` | 3 |
| `roleplay.core.knowledge.vector_store` | 3 |
| `compendium_rag.relation_norm` | 3 |

合计：185 个脚本 import 了源码（其余是独立分析脚本）

## D. 测试覆盖映射（63 个测试文件）

- 被测试文件 import 的源码模块：70 / 98
- **零直接测试的模块：28 个**

| 零测试模块 | 行数 |
|---|---|
| `compendium_rag.cli` | 335 |
| `compendium_rag.pipeline` | 412 |
| `compendium_rag.relation_vocab` | 525 |
| `roleplay` | 9 |
| `roleplay.api` | 1 |
| `roleplay.api.characters` | 105 |
| `roleplay.api.chat` | 96 |
| `roleplay.api.desktop_pet` | 116 |
| `roleplay.api.knowledge` | 544 |
| `roleplay.api.sessions` | 25 |
| `roleplay.api.voice` | 167 |
| `roleplay.api.voice_center` | 668 |
| `roleplay.channels` | 8 |
| `roleplay.core.character_repo` | 41 |
| `roleplay.core.emotion` | 22 |
| `roleplay.core.knowledge.document_ingest` | 384 |
| `roleplay.core.knowledge.event_extractor` | 283 |
| `roleplay.core.knowledge.memory_tier` | 172 |
| `roleplay.core.knowledge.plot_entity_expand` | 227 |
| `roleplay.core.knowledge.plot_rerank` | 236 |
| `roleplay.core.knowledge.relation_vocab` | 525 |
| `roleplay.core.llm` | 7 |
| `roleplay.core.rag` | 11 |
| `roleplay.core.rag.factory` | 24 |
| `roleplay.core.voice` | 40 |
| `roleplay.core.voice.audio_probe` | 118 |
| `roleplay.middleware` | 77 |
| `roleplay.models` | 11 |

未 import 任何源码的测试文件：5 个

## E. 进程级状态（app.state / 单例 / lru_cache）

- `compendium_rag\config.py`:12　`from functools import lru_cache`
- `compendium_rag\config.py`:226　`@lru_cache(maxsize=1)`
- `compendium_rag\relation_norm.py`:23　`from functools import lru_cache`
- `compendium_rag\relation_norm.py`:113　`@lru_cache(maxsize=1)`
- `roleplay\api\deps.py`:3　`装配发生在应用 lifespan（见 main.py），产物存入 app.state，供路由通过 Depends 注入。`
- `roleplay\api\deps.py`:4　`- app.state.orchestrator：对话编排器（含知识库/角色仓库/联网/长期记忆）`
- `roleplay\api\deps.py`:5　`- app.state.services：知识层服务单例（角色仓库、知识库、联网检索、长期记忆）`
- `roleplay\api\deps.py`:120　`"""FastAPI 依赖入口：优先取 lifespan 注入的 app.state，缺失则回退构建。`
- `roleplay\api\deps.py`:122　`回退结果缓存到 app.state，否则每次请求都新建 LLM 客户端（连接池无人 aclose）`
- `roleplay\api\deps.py`:128　`orch = getattr(request.app.state, "orchestrator", None)`
- `roleplay\api\deps.py`:131　`request.app.state.orchestrator = orch  # 缓存，避免每请求重建`
- `roleplay\api\deps.py`:136　`svc = getattr(request.app.state, "services", None)`
- `roleplay\api\deps.py`:139　`request.app.state.services = svc  # 缓存，避免每请求重建 + 与 orchestrator 回退实例分离`
- `roleplay\api\deps.py`:164　`必须缓存到 app.state：Audio8 的 asyncio 信号量（串行闸）与磁盘缓存索引都在`
- `roleplay\api\deps.py`:174　`表现为"配置改了但行为没变"。生产环境 get_settings() 是 lru_cache 单例，`
- `roleplay\api\deps.py`:177　`cached = getattr(request.app.state, "voice_service", None)`
- `roleplay\api\deps.py`:178　`cached_for = getattr(request.app.state, "voice_service_settings", None)`
- `roleplay\api\deps.py`:181　`request.app.state.voice_service = cached`
- `roleplay\api\deps.py`:182　`request.app.state.voice_service_settings = settings`
- `roleplay\api\llm_config.py`:411　`from ..core.llm.factory import _GLOBAL_LLM_CACHE, build_llm`
- `roleplay\api\llm_config.py`:444　`_GLOBAL_LLM_CACHE.clear()`
- `roleplay\api\llm_config.py`:467　`_GLOBAL_LLM_CACHE[provider] = client`
- `roleplay\channels\qq_onebot.py`:391　`global _ACTION_ID`
- `roleplay\channels\qq_onebot.py`:488　`orch = getattr(app.state, "orchestrator", None)`
- `roleplay\channels\qq_onebot.py`:490　`logger.warning("QQ 渠道启动失败：未找到 app.state.orchestrator")`
- `roleplay\config.py`:11　`from functools import lru_cache`
- `roleplay\config.py`:640　`@lru_cache(maxsize=1)`
- `roleplay\core\character_repo.py`:7　`from functools import lru_cache`
- `roleplay\core\character_repo.py`:39　`@lru_cache(maxsize=1)`
- `roleplay\core\llm\factory.py`:29　`_GLOBAL_LLM_CACHE: dict[str, LLMPort] = {}`
- `roleplay\core\llm\factory.py`:37　`cached = _GLOBAL_LLM_CACHE.get(s.llm_provider)`
- `roleplay\core\llm\factory.py`:56　`_GLOBAL_LLM_CACHE[s.llm_provider] = client`
- `roleplay\core\llm\factory.py`:65　`for client in _GLOBAL_LLM_CACHE.values():`
- `roleplay\core\llm\factory.py`:71　`_GLOBAL_LLM_CACHE.clear()`
- `roleplay\core\llm\factory.py`:76　`_GLOBAL_LLM_CACHE.clear()`
- `roleplay\core\voice\service.py`:204　`"""声音中心业务入口（单实例，挂在 app.state 上）。"""`
- `roleplay\core\voice\stt.py`:99　`global _whisper_model, _whisper_model_name  # noqa: PLW0603`
- `roleplay\core\voice\tts.py`:41　`global _edge_tts  # noqa: PLW0603`
- `roleplay\core\voice\tts.py`:323　`global _tts_cache_bytes  # noqa: PLW0603`
- `roleplay\main.py`:86　`# 装配重型依赖并存入 app.state，供路由通过 Depends 注入`
- `roleplay\main.py`:88　`app.state.services = services`
- `roleplay\main.py`:89　`app.state.orchestrator = build_orchestrator(settings, services=services)`
- `roleplay\main.py`:99　`app.state.voice_service = voice_service`
- `roleplay\main.py`:100　`app.state.voice_service_settings = settings`
- `roleplay\main.py`:113　`app.state.qq_task = asyncio.create_task(`
- `roleplay\main.py`:119　`orch = getattr(app.state, "orchestrator", None)`
- `roleplay\main.py`:134　`services = getattr(app.state, "services", None)`
- `roleplay\main.py`:144　`qq_task = getattr(app.state, "qq_task", None)`

## F. 字节级重复文件

- `cffa569d947c`: `compendium_rag\relation_vocab.py`, `roleplay\core\knowledge\relation_vocab.py`

## G. 同名模块（跨包职责重叠）

- `__init__.py`：`compendium_rag\__init__.py`, `roleplay\__init__.py`, `roleplay\api\__init__.py`, `roleplay\channels\__init__.py`, `roleplay\core\__init__.py`, `roleplay\core\emotion\__init__.py`, `roleplay\core\knowledge\__init__.py`, `roleplay\core\llm\__init__.py`, `roleplay\core\rag\__init__.py`, `roleplay\core\voice\__init__.py`, `roleplay\errors\__init__.py`, `roleplay\models\__init__.py`
- `base.py`：`roleplay\core\llm\base.py`, `roleplay\core\rag\base.py`
- `chat.py`：`roleplay\api\chat.py`, `roleplay\models\chat.py`
- `config.py`：`compendium_rag\config.py`, `roleplay\config.py`
- `embedder.py`：`compendium_rag\embedder.py`, `roleplay\core\knowledge\embedder.py`
- `factory.py`：`roleplay\core\knowledge\factory.py`, `roleplay\core\llm\factory.py`, `roleplay\core\rag\factory.py`
- `graph_store.py`：`compendium_rag\graph_store.py`, `roleplay\core\knowledge\graph_store.py`
- `relation_vocab.py`：`compendium_rag\relation_vocab.py`, `roleplay\core\knowledge\relation_vocab.py`