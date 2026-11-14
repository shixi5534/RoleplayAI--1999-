# 耦合审计报告（AST 实算）

源文件：98　内部依赖边：241　环：0

## 1. Fan-in Top 25（被依赖最多 = 改动影响面最大）

| 被依赖 | 次数 | 行数 | 字节 |
|---|---|---|---|
| `roleplay.config` | 25 | 643 | 46567 |
| `roleplay.core.rag.base` | 12 | 37 | 1168 |
| `roleplay.models.chat` | 11 | 119 | 5009 |
| `roleplay.api.deps` | 8 | 187 | 8124 |
| `roleplay.core.llm.base` | 8 | 67 | 2565 |
| `roleplay.core.llm.factory` | 7 | 183 | 8659 |
| `roleplay.core.knowledge.vector_store` | 7 | 609 | 24632 |
| `roleplay.models.character` | 6 | 331 | 14878 |
| `roleplay.api.ratelimit` | 5 | 54 | 2236 |
| `roleplay.core` | 5 | 8 | 302 |
| `roleplay.errors` | 5 | 57 | 1541 |
| `compendium_rag.config` | 4 | 228 | 10103 |
| `compendium_rag.corpus` | 4 | 439 | 17114 |
| `compendium_rag.chunker` | 4 | 226 | 7818 |
| `roleplay.core.knowledge` | 4 | 131 | 3635 |
| `roleplay.core.knowledge.web_search` | 4 | 242 | 9460 |
| `compendium_rag.graph_store` | 3 | 510 | 22177 |
| `compendium_rag.llm` | 3 | 551 | 22881 |
| `roleplay.core.orchestrator` | 3 | 1220 | 58665 |
| `roleplay.errors.handlers` | 3 | 136 | 5861 |
| `roleplay.core.knowledge.memory_tier` | 3 | 172 | 6937 |
| `roleplay.core.character_repo` | 3 | 41 | 1330 |
| `roleplay.core.voice.service` | 3 | 980 | 42189 |
| `roleplay.core.session_memory` | 3 | 296 | 13126 |
| `roleplay.core.voice` | 3 | 40 | 1233 |

## 2. Fan-out Top 20（依赖别人最多 = 最脆）

| 模块 | 出边 | 行数 |
|---|---|---|
| `roleplay.core.orchestrator` | 25 | 1220 |
| `roleplay.main` | 16 | 217 |
| `roleplay.api.deps` | 12 | 187 |
| `roleplay.core.knowledge.factory` | 12 | 301 |
| `roleplay.api.llm_config` | 9 | 475 |
| `compendium_rag.pipeline` | 8 | 412 |
| `compendium_rag.cli` | 7 | 335 |
| `roleplay.core.llm.factory` | 7 | 183 |
| `roleplay.api.voice_center` | 7 | 668 |
| `roleplay.core.knowledge.plot_graph` | 7 | 2419 |
| `roleplay.api.knowledge` | 7 | 544 |
| `roleplay.api.voice` | 6 | 167 |
| `roleplay.core.persona_prompt` | 5 | 940 |
| `roleplay.core.voice.service` | 5 | 980 |
| `roleplay.api.chat` | 5 | 96 |
| `roleplay.core.knowledge.character_store` | 5 | 330 |
| `roleplay.core.rag.factory` | 5 | 24 |
| `roleplay.core.emotion.detector` | 5 | 311 |
| `compendium_rag.extract` | 4 | 467 |
| `roleplay.core.knowledge.ingest` | 4 | 205 |

## 3. 循环依赖

未发现（节点级）


## 4. 分层违规

- `roleplay.core.knowledge.character_store` (knowledge) → `roleplay.core.rag.base` ({'rag'})　【knowledge→rag（域依赖基础设施）】
- `roleplay.core.knowledge.compendium_adapter` (knowledge) → `roleplay.core.rag.base` ({'rag'})　【knowledge→rag（域依赖基础设施）】
- `roleplay.core.knowledge.graph_search` (knowledge) → `roleplay.core.rag.base` ({'rag'})　【knowledge→rag（域依赖基础设施）】
- `roleplay.core.knowledge.memory_tier` (knowledge) → `roleplay.core.rag.base` ({'rag'})　【knowledge→rag（域依赖基础设施）】
- `roleplay.core.knowledge.plot_graph` (knowledge) → `roleplay.core.rag.base` ({'rag'})　【knowledge→rag（域依赖基础设施）】
- `roleplay.core.knowledge.profile` (knowledge) → `roleplay.core.rag.base` ({'rag'})　【knowledge→rag（域依赖基础设施）】
- `roleplay.core.knowledge.vector_store` (knowledge) → `roleplay.core.rag.base` ({'rag'})　【knowledge→rag（域依赖基础设施）】
- `roleplay.core.rag.chroma_store` (rag) → `roleplay.core.knowledge.vector_store` ({'knowledge'})　【rag→knowledge（基础设施反向依赖域）】
- `roleplay.models.character` (models) → `roleplay.core.character_normalizer` ({'core', 'knowledge', 'api', 'voice'})　【models 依赖上层】

## 5. 配置字段消费面（谁读了哪些 settings 字段）

| 模块 | 直接读 | getattr 读 |
|---|---|---|
| `roleplay.core.knowledge.factory` | 17 | 74 |
| `roleplay.api.deps` | 42 | 0 |
| `roleplay.core.voice.engine` | 1 | 17 |
| `roleplay.core.voice.service` | 1 | 15 |
| `roleplay.api.llm_config` | 10 | 0 |
| `roleplay.config` | 10 | 0 |
| `roleplay.channels.qq_onebot` | 9 | 0 |
| `roleplay.main` | 8 | 0 |
| `roleplay.api.knowledge` | 6 | 2 |
| `compendium_rag.pipeline` | 7 | 0 |
| `roleplay.core.llm.factory` | 7 | 0 |
| `roleplay.core.emotion.detector` | 6 | 0 |
| `roleplay.core.voice.voice_reply` | 0 | 6 |
| `roleplay.core.voice.profiles` | 0 | 5 |
| `roleplay.core.knowledge.embedder` | 5 | 0 |
| `roleplay.core.voice.stt` | 3 | 1 |
| `compendium_rag.cli` | 3 | 0 |
| `roleplay.core.voice.audio8_process` | 0 | 3 |
| `roleplay.core.knowledge.extractors` | 3 | 0 |
| `compendium_rag.llm` | 3 | 0 |
| `roleplay.core.voice.tts` | 3 | 0 |
| `roleplay.core.knowledge.web_search` | 2 | 0 |
| `roleplay.core.voice.clip_store` | 1 | 1 |
| `roleplay.core.rag.factory` | 2 | 0 |
| `roleplay.api.voice` | 2 | 0 |

合计被读字段（去重）：208 / 定义 223

## 6. 大函数（≥60 行）

| 模块 | 函数 | 起始行 | 行数 |
|---|---|---|---|
| `roleplay.core.knowledge.plot_graph` | `retrieve` | 1387 | 389 |
| `roleplay.core.knowledge.plot_graph` | `__init__` | 555 | 172 |
| `roleplay.core.orchestrator` | `run` | 942 | 170 |
| `roleplay.core.orchestrator` | `__init__` | 81 | 165 |
| `roleplay.core.persona_prompt` | `_compose_prompt_parts` | 653 | 162 |
| `roleplay.core.voice.service` | `resolve_params` | 349 | 159 |
| `roleplay.core.knowledge.plot_graph` | `_mention_channel` | 1107 | 145 |
| `roleplay.core.voice.stt` | `transcribe_audio` | 406 | 141 |
| `compendium_rag.corpus` | `parse_chapter` | 185 | 137 |
| `roleplay.core.voice.tts` | `synthesize_speech` | 218 | 123 |
| `roleplay.core.knowledge.plot_graph` | `__init__` | 2008 | 119 |
| `compendium_rag.retriever` | `retrieve` | 642 | 118 |
| `roleplay.core.llm.openai_like` | `generate_stream` | 242 | 118 |
| `compendium_rag.graph_store` | `build_from_extractions` | 181 | 116 |
| `roleplay.core.knowledge.plot_graph` | `link_detailed` | 790 | 114 |
| `roleplay.core.knowledge.plot_graph` | `build_plot_graph` | 2299 | 112 |
| `compendium_rag.extract` | `normalize` | 252 | 105 |
| `roleplay.core.llm.factory` | `build_llm_from_config` | 79 | 105 |
| `roleplay.core.voice.service` | `synthesize` | 510 | 104 |
| `roleplay.core.knowledge.plot_graph` | `get` | 2136 | 97 |
| `roleplay.core.llm.openai_like` | `generate` | 144 | 97 |
| `roleplay.core.knowledge.compendium_adapter` | `retrieve` | 254 | 96 |
| `roleplay.core.orchestrator` | `_gather_context` | 380 | 94 |
| `roleplay.core.orchestrator` | `stream` | 1113 | 93 |
| `compendium_rag.pipeline` | `extract_all` | 94 | 92 |

## 7. 大类（≥300 行 或 ≥30 方法）

| 模块 | 类 | 起始行 | 行数 | 方法数 |
|---|---|---|---|---|
| `roleplay.core.knowledge.plot_graph` | `PlotGraphRetriever` | 552 | 1425 | 22 |
| `roleplay.core.orchestrator` | `ChatOrchestrator` | 80 | 1141 | 24 |
| `roleplay.core.voice.service` | `VoiceService` | 203 | 778 | 29 |
| `roleplay.core.knowledge.graph_store` | `GraphStore` | 115 | 608 | 28 |
| `roleplay.config` | `Settings` | 51 | 587 | 3 |
| `roleplay.core.knowledge.vector_store` | `KnowledgeBase` | 163 | 447 | 24 |
| `roleplay.channels.qq_onebot` | `QQChannel` | 64 | 420 | 13 |
| `compendium_rag.retriever` | `GraphRetriever` | 486 | 356 | 10 |
| `roleplay.core.knowledge.profile` | `UserProfile` | 40 | 347 | 20 |
| `compendium_rag.graph_store` | `GraphStore` | 168 | 323 | 13 |
| `roleplay.core.knowledge.plot_corpus` | `PlotCorpus` | 313 | 319 | 18 |
| `roleplay.core.voice.profiles` | `VoiceProfileStore` | 183 | 303 | 14 |

## 8. 模块级大写全局（可变状态嫌疑）

- `compendium_rag.compose` : ANSWER_SYSTEM_PROMPT @ 32
- `compendium_rag.compose` : CONTEXT_EMPTY_NOTICE @ 50
- `compendium_rag.config` : ROOT @ 16
- `compendium_rag.config` : DEFAULT_SOURCE @ 19
- `compendium_rag.config` : DEFAULT_READABLE @ 20
- `compendium_rag.config` : DEFAULT_DATA_DIR @ 23
- `compendium_rag.corpus` : RE_H1 @ 26
- `compendium_rag.corpus` : RE_H2 @ 27
- `compendium_rag.corpus` : RE_H3 @ 28
- `compendium_rag.corpus` : RE_DIALOGUE @ 30
- `compendium_rag.corpus` : RE_ANCHOR @ 32
- `compendium_rag.corpus` : RE_NAV_MARK @ 33
- `compendium_rag.corpus` : RE_TOC_HEAD @ 34
- `compendium_rag.corpus` : RE_HR @ 35
- `compendium_rag.corpus` : RE_QUOTE @ 36
- `compendium_rag.corpus` : RE_TITLE_CARD @ 37
- `compendium_rag.corpus` : RE_SCRIPT_SUFFIX @ 38
- `compendium_rag.corpus` : RE_COMMENT @ 39
- `compendium_rag.corpus` : RE_PROD_NOTE @ 56
- `compendium_rag.corpus` : RE_NOTE_BARE @ 60
- `compendium_rag.corpus` : RE_NOTE_END @ 62
- `compendium_rag.corpus` : RE_NOTE_COMMA @ 65
- `compendium_rag.corpus` : RE_NOTE_VARIANT @ 67
- `compendium_rag.corpus` : RE_NOTE_TAIL @ 70
- `compendium_rag.corpus` : RE_PROD_NOTE2 @ 71
- `compendium_rag.corpus` : RE_CUE @ 76
- `compendium_rag.corpus` : GENERIC_SPEAKER @ 108
- `compendium_rag.extract` : ENTITY_TYPES @ 27
- `compendium_rag.extract` : SYSTEM_PROMPT @ 29
- `compendium_rag.extract` : RE_WS @ 143
- `compendium_rag.extract` : RE_DESC_PREFIX @ 147
- `compendium_rag.extract` : RE_DESC_SUFFIX @ 150
- `compendium_rag.extract` : GENERIC_PERSON_NOUNS @ 154
- `compendium_rag.extract` : RE_SENTENCE_LIKE @ 161
- `compendium_rag.extract` : RE_SENTENCE_PARTICLE @ 163
- `compendium_rag.extract` : ACTION_VERBS @ 169
- `compendium_rag.extract` : RE_ACTION @ 177
- `compendium_rag.extract` : MAX_NAME_CHARS @ 179
- `compendium_rag.extract` : NORMALIZER_VERSION @ 366
- `compendium_rag.extract` : PROMPT_VERSION @ 379
- `compendium_rag.graph_store` : SCHEMA_VERSION @ 19
- `compendium_rag.graph_store` : RE_FULLNAME_SEP @ 89
- `compendium_rag.graph_store` : GENERIC_ROLE_SUFFIX @ 98
- `compendium_rag.graph_store` : RE_MEMBER_INDEX @ 109
- `compendium_rag.llm` : RE_FENCE @ 29
- `compendium_rag.llm` : QUOTA_MARKERS @ 61
- `compendium_rag.llm` : GATEWAY_DOWN_MARKERS @ 67
- `compendium_rag.pipeline` : FATAL_MARKERS_RE @ 30
- `compendium_rag.relation_norm` : DROP_REASONS @ 30
- `compendium_rag.relation_norm` : DATA_DIR @ 32
- `compendium_rag.relation_norm` : OVERRIDES_PATH @ 33
- `compendium_rag.relation_norm` : INVERSE_MAP_PATH @ 34
- `compendium_rag.relation_norm` : DIRECTION_POLICY_PATH @ 35
- `compendium_rag.relation_vocab` : RELATION_GROUPS @ 26
- `compendium_rag.relation_vocab` : CANONICAL_RELATIONS @ 46
- `compendium_rag.relation_vocab` : CANONICAL_SET @ 49
- `compendium_rag.relation_vocab` : SYNONYM_MAP @ 53
- `compendium_rag.relation_vocab` : SYNONYM_MAP_EXT @ 211
- `compendium_rag.relation_vocab` : MAX_RELATION_LEN @ 345
- `compendium_rag.relation_vocab` : JUNK_BLACKLIST @ 361
- `compendium_rag.relation_vocab` : REASON_CANONICAL @ 383
- `compendium_rag.relation_vocab` : REASON_SYNONYM @ 384
- `compendium_rag.relation_vocab` : REASON_RULE @ 385
- `compendium_rag.relation_vocab` : REASON_DROP_EMPTY @ 386
- `compendium_rag.relation_vocab` : REASON_DROP_JUNK @ 387
- `compendium_rag.relation_vocab` : REASON_DROP_NEGATION @ 388
- `compendium_rag.relation_vocab` : REASON_DROP_PUNCT @ 389
- `compendium_rag.relation_vocab` : REASON_DROP_LATIN @ 390
- `compendium_rag.relation_vocab` : REASON_DROP_LONG @ 391
- `compendium_rag.relation_vocab` : REASON_REVIEW @ 392
- `compendium_rag.relation_vocab` : REVIEW_SENTINEL @ 396
- `compendium_rag.relation_vocab` : RELATION_RULES_PROMPT @ 517
- `compendium_rag.retriever` : RE_ASCII_WORD @ 252
- `compendium_rag.retriever` : CONTEXT_ALLOCATOR @ 441
- `compendium_rag.retriever` : CONTEXT_ALLOCATOR_LEGACY @ 442
- `compendium_rag.retriever` : FALLBACK_MARK @ 445
- `roleplay.api.desktop_pet` : REPO_ROOT @ 21
- `roleplay.api.desktop_pet` : DESKTOP_DIR @ 22
- `roleplay.api.desktop_pet` : CONTROL_PORTS @ 23
- `roleplay.api.llm_config` : CLOUD_PRESETS @ 44
- `roleplay.api.llm_config` : OLLAMA_DEFAULT_URL @ 58
- `roleplay.api.llm_config` : OLLAMA_TAGS_URL @ 60
- `roleplay.core.behavior_rules` : CONDITION_TYPES @ 23
- `roleplay.core.behavior_rules` : CONDITION_FIELDS @ 24
- `roleplay.core.behavior_rules` : MAX_RULES @ 25
- `roleplay.core.character_card` : DEFAULT_SYSTEM_PROMPT @ 14
- `roleplay.core.character_normalizer` : LIST_FIELDS @ 50
- `roleplay.core.character_normalizer` : LIGHT_FIELDS @ 55
- `roleplay.core.character_repo` : DEFAULT_CARD_PATH @ 12
- `roleplay.core.emotion.classifier` : CLASSES @ 33
- `roleplay.core.emotion.classifier` : CLASS_INDEX @ 37
- `roleplay.core.emotion.detector` : EMOTION_PATTERNS @ 28
- `roleplay.core.knowledge.compendium_adapter` : GATE_ENTITY_TYPES @ 55
- `roleplay.core.knowledge.compendium_adapter` : GATE_OTHER_TYPES @ 64
- `roleplay.core.knowledge.compendium_adapter` : GATE_OTHER_MIN_MENTIONS @ 65
- `roleplay.core.knowledge.compendium_adapter` : TOPICAL_CAP @ 69
- `roleplay.core.knowledge.compendium_adapter` : PPR_MAX_ITER @ 76
- `roleplay.core.knowledge.compendium_adapter` : SCORE_BASE @ 81
- `roleplay.core.knowledge.compendium_adapter` : SCORE_SPAN @ 82
- `roleplay.core.knowledge.document_ingest` : SUPPORTED_SUFFIXES @ 38
- `roleplay.core.knowledge.event_extractor` : EVENT_ALLOWED_TYPES @ 29
- `roleplay.core.knowledge.graph_extract` : EXTRACT_SYSTEM_PROMPT @ 38
- `roleplay.core.knowledge.graph_ppr` : WEAK_EVIDENCE_MIN @ 12
- `roleplay.core.knowledge.graph_store` : GRAPH_SCHEMA_VERSION @ 29
- `roleplay.core.knowledge.graph_store` : GRAPH_FILE_KEYS @ 33
- `roleplay.core.knowledge.plot_corpus` : TRANSCRIPT_FILE_RE @ 32
- `roleplay.core.knowledge.plot_corpus` : HEADER_MARKERS @ 34
- `roleplay.core.knowledge.plot_corpus` : TRANSCRIPT_DIRNAME @ 36
- `roleplay.core.knowledge.plot_corpus` : CANON_DIRNAME @ 42
- `roleplay.core.knowledge.plot_corpus` : RE_VERSION @ 53
- `roleplay.core.knowledge.plot_corpus` : RE_ARC @ 58
- `roleplay.core.knowledge.plot_corpus` : RE_CHAPTER @ 59
- `roleplay.core.knowledge.plot_corpus` : RE_META_UP @ 60
- `roleplay.core.knowledge.plot_corpus` : RE_META_PUB @ 61
- `roleplay.core.knowledge.plot_corpus` : RE_META_DUR @ 62
- `roleplay.core.knowledge.plot_corpus` : RE_META_METHOD @ 63
- `roleplay.core.knowledge.plot_corpus` : SOURCE_KIND_CANON @ 71
- `roleplay.core.knowledge.plot_corpus` : SOURCE_KIND_ANALYSIS @ 72
- `roleplay.core.knowledge.plot_corpus` : SOURCE_KIND_OFFICIAL @ 73
- `roleplay.core.knowledge.plot_corpus` : SOURCE_KIND_CANON_ZH @ 76
- `roleplay.core.knowledge.plot_corpus` : SOURCE_KINDS @ 77
- `roleplay.core.knowledge.plot_corpus` : CANON_UPLOADERS @ 82
- `roleplay.core.knowledge.plot_corpus` : OFFICIAL_UPLOADERS @ 84
- `roleplay.core.knowledge.plot_corpus` : ANALYSIS_UPLOADERS @ 86
- `roleplay.core.knowledge.plot_corpus` : ANALYSIS_TITLE_KEYWORDS @ 98
- `roleplay.core.knowledge.plot_corpus` : CJK_RE @ 103
- `roleplay.core.knowledge.plot_corpus` : CJK_RUN_RE @ 105
- `roleplay.core.knowledge.plot_corpus` : LATIN_RE @ 106
- `roleplay.core.knowledge.plot_corpus` : EN_STOPWORDS @ 109
- `roleplay.core.knowledge.plot_corpus` : RE_CANON_SRC @ 718
- `roleplay.core.knowledge.plot_corpus` : RE_CANON_VER @ 719
- `roleplay.core.knowledge.plot_corpus` : RE_CANON_FETCHED @ 720
- `roleplay.core.knowledge.plot_corpus` : RE_CANON_DOCID @ 724
- `roleplay.core.knowledge.plot_entity_expand` : CONF_FLOAT @ 37
- `roleplay.core.knowledge.plot_graph` : PLOT_GRAPH_SCHEMA @ 63
- `roleplay.core.knowledge.plot_graph` : IMPORTANCE_TRANSCRIPT @ 66
- `roleplay.core.knowledge.plot_graph` : FUSE_MIN_SCORE @ 73
- `roleplay.core.knowledge.plot_graph` : FUSE_MAX_SCORE @ 74
- `roleplay.core.knowledge.plot_graph` : FUSE_PATH_PRIORITY @ 76
- `roleplay.core.knowledge.plot_graph` : EXTRACT_PROMPT_ZH @ 91
- `roleplay.core.knowledge.plot_graph` : EXTRACT_PROMPT_EN @ 104
- `roleplay.core.knowledge.plot_graph` : GENERIC_SEED_NAMES @ 176
- `roleplay.core.knowledge.plot_graph` : RE_CANDIDATE @ 530
- `roleplay.core.knowledge.plot_semantic` : INDEX_SCHEMA @ 32
- `roleplay.core.knowledge.profile_models` : PROFILE_TYPE_LABELS @ 24
- `roleplay.core.knowledge.profile_models` : SYNONYM_CHECK_MIN_CONFIDENCE @ 33
- `roleplay.core.knowledge.relation_vocab` : RELATION_GROUPS @ 26
- `roleplay.core.knowledge.relation_vocab` : CANONICAL_RELATIONS @ 46
- `roleplay.core.knowledge.relation_vocab` : CANONICAL_SET @ 49
- `roleplay.core.knowledge.relation_vocab` : SYNONYM_MAP @ 53
- `roleplay.core.knowledge.relation_vocab` : SYNONYM_MAP_EXT @ 211
- `roleplay.core.knowledge.relation_vocab` : MAX_RELATION_LEN @ 345
- `roleplay.core.knowledge.relation_vocab` : JUNK_BLACKLIST @ 361
- `roleplay.core.knowledge.relation_vocab` : REASON_CANONICAL @ 383
- `roleplay.core.knowledge.relation_vocab` : REASON_SYNONYM @ 384
- `roleplay.core.knowledge.relation_vocab` : REASON_RULE @ 385
- `roleplay.core.knowledge.relation_vocab` : REASON_DROP_EMPTY @ 386
- `roleplay.core.knowledge.relation_vocab` : REASON_DROP_JUNK @ 387
- `roleplay.core.knowledge.relation_vocab` : REASON_DROP_NEGATION @ 388
- `roleplay.core.knowledge.relation_vocab` : REASON_DROP_PUNCT @ 389
- `roleplay.core.knowledge.relation_vocab` : REASON_DROP_LATIN @ 390
- `roleplay.core.knowledge.relation_vocab` : REASON_DROP_LONG @ 391
- `roleplay.core.knowledge.relation_vocab` : REASON_REVIEW @ 392
- `roleplay.core.knowledge.relation_vocab` : REVIEW_SENTINEL @ 396
- `roleplay.core.knowledge.relation_vocab` : RELATION_RULES_PROMPT @ 517
- `roleplay.core.knowledge.retrieval_trace` : TRACE_SCHEMA @ 35
- `roleplay.core.knowledge.retrieval_trace` : ABLATION_SCHEMA @ 36
- `roleplay.core.knowledge.retrieval_trace` : CHANNEL_ORDER @ 40
- `roleplay.core.knowledge.retrieval_trace` : PATH_TO_CHANNEL @ 44
- `roleplay.core.knowledge.retrieval_trace` : SKIP_REASONS @ 69
- `roleplay.core.knowledge.security_utils` : BLOCKED_IP_NETS @ 20
- `roleplay.core.knowledge.vector_store` : DEFAULT_NAMESPACES @ 30
- `roleplay.core.knowledge.vector_store` : NAMESPACE_WEIGHTS @ 31
- `roleplay.core.knowledge.vector_store` : DEFAULT_HYBRID_ALPHA @ 57
- `roleplay.core.knowledge.vector_store` : DEFAULT_HYBRID_CANDIDATES @ 58
- `roleplay.core.llm.endpoint_guard` : ALLOWED_PRIVATE_NETWORKS @ 37
- `roleplay.core.llm.endpoint_guard` : ALLOWED_CLOUD_HOSTS @ 47
- `roleplay.core.orchestrator` : DEFAULT_FOLLOW_UPS @ 71
- `roleplay.core.persona_prompt` : DEFAULT_RETRIEVAL_NAMESPACES @ 27
- `roleplay.core.persona_prompt` : MIN_CONTEXT_SCORE @ 33
- `roleplay.core.persona_prompt` : RELATIVE_SCORE_GATE @ 39
- `roleplay.core.persona_prompt` : BUDGETED_SCORE_GROUPS @ 47
- `roleplay.core.persona_prompt` : TRUST_TURN_THRESHOLD @ 533
- `roleplay.core.voice.engine` : ENGINE_EDGE @ 37
- `roleplay.core.voice.engine` : ENGINE_AUDIO8 @ 38
- `roleplay.core.voice.engine` : PARAM_LABELS @ 161
- `roleplay.core.voice.service` : VOICE_PLANS @ 111
- `roleplay.core.voice.voice_reply` : EMOTION_TO_SLOT @ 35
- `roleplay.middleware` : SECURITY_HEADERS @ 13
- `roleplay.models.chat` : EMOTION_PARENT @ 24
- `roleplay.models.prompt_config` : CARD_FIELDS @ 13
- `roleplay.models.prompt_config` : BLOCK_FIELDS @ 25
- `roleplay.models.prompt_config` : ALL_FIELDS @ 27
- `roleplay.models.prompt_config` : DEFAULT_ORDER @ 30
- `roleplay.models.prompt_config` : DEFAULT_CONFIG @ 122

## 9. data/ 路径字面量（数据契约散布点）

- `roleplay.config`: ./data/characters, ./data/chroma, ./data/compendium_rag, ./data/knowledge, ./data/knowledge/graph_cache, ./data/knowledge/plot_cache
- `roleplay.core.knowledge.compendium_adapter`: ./data/compendium_rag
- `roleplay.core.knowledge.factory`: ./data/knowledge

## 10. 外部依赖（第三方包，按模块计）

- `__future__`: 57 个模块
- `logging`: 54 个模块
- `pathlib`: 39 个模块
- `re`: 39 个模块
- `json`: 36 个模块
- `typing`: 33 个模块
- `asyncio`: 29 个模块
- `dataclasses`: 22 个模块
- `time`: 16 个模块
- `hashlib`: 14 个模块
- `fastapi`: 12 个模块
- `math`: 9 个模块
- `pydantic`: 9 个模块
- `httpx`: 8 个模块
- `threading`: 8 个模块
- `urllib`: 7 个模块
- `os`: 6 个模块
- `numpy`: 5 个模块
- `abc`: 5 个模块
- `collections`: 4 个模块
- `functools`: 4 个模块
- `subprocess`: 3 个模块
- `tempfile`: 3 个模块
- `io`: 3 个模块
- `random`: 2 个模块
- `base64`: 2 个模块
- `unicodedata`: 2 个模块
- `concurrent`: 2 个模块
- `datetime`: 2 个模块
- `ipaddress`: 2 个模块