# PROJECT_MAP · 项目文件索引

> 用途：**查找入口**。想知道「东西在哪 / 哪套是哪个版本 / 哪个文件能改哪个行为」时先看这张表，不要靠 `ls` 乱翻。
> 生成于 2026-10-21，基于工作区实测（非 git 历史推断）。改动结构后请顺手更新本文件。

---

## 0. 一句话定性

本项目有 **两套独立 RAG**，都在同一个仓库里，互不复用代码、互不影响数据：

| | 剧情 RAG（plot RAG） | 正典 RAG（compendium RAG） |
|---|---|---|
| 代码 | `src/roleplay/core/knowledge/plot_*.py` | `src/compendium_rag/` |
| 数据源 | B 站**英配 ASR 转写** + 灰机中文正典 | 别人开源的 `VioletWilde/Reverse1999-Story-Compendium`（中英双语剧情文本） |
| 语料语言 | **以英语为主**（9021 块里 7964 块英文） | 中英双语，按 vendor 来源入库 |
| 数据目录 | `data/knowledge/`、`data/lore/` | `data/compendium_rag/` |
| 文档 | `docs/plot-graph-rag/`、`docs/roleplay-core/` | `docs/compendium-rag/` |
| 状态 | 已 push 到 GitHub `origin/plotrag/M0`（旧发布线） | **已 push**：`origin/refactor/baseline` @ `ca67f37`（2026-12-22） |

**关键事实（2026-12-22 复核）**：`origin/main` 只有 1 个 commit（`d1de5b8` 初始骨架）；
`origin/plotrag/M0` @ `102b1da`（旧发布线，已冻结）；**主线在 `origin/refactor/baseline` @ `ca67f37`**，
含 `src/compendium_rag/` 与全部 RAG 改动。**旧的「本地领先远端 143 个 commit / 未推送」说法已作废**
（2026-12-22 已把工作区全部推上远端：11 个 commit，`dd77190 → ca67f37`）。

---

## 1. 顶层目录地图

排除 `.venv` / `.git` / `node_modules` / `.agent_tmp` 后：**42,116 个文件 / 10,574 MB**（**2026-12-22 实测**；
2026-10-21 基线是 104,819 / 8,280 —— 净减是因为 10-21 的 `.agent_tmp` 1.2 万文件 + 12-22 删了 431 脚本/289 文件，
净增是因为 `backups/`+`models/` 变大）。

| 路径 | 文件数 | 体积 | 是什么 | 要不要动 |
|---|---|---|---|---|
| `src/` | 313 | 4.8 MB | **源码**（`roleplay/` 主应用 + `compendium_rag/` 独立 RAG 库） | ✅ 核心 |
| `tests/` | 234 | 7.6 MB | 测试，镜像 src 结构（`tests/compendium_rag/` 14 + `tests/property/` 16） | ✅ 核心 |
| `docs/` | 31 | 0.66 MB | **全部设计/审计/交接文档**（见 §4）；2026-12-17 清理的 56 份在 `backups/docs-20261217-pre-compress/`，台账 `docs/CLEANUP_20261217.md`；12-21/22 新增 `refactor-2026/` 三篇 | ✅ 必读 |
| `scripts/` | 156 | 2.8 MB | 一次性脚本/评测台/修复工具（见 §5）。**12-22 删了 431 个**，现 28 个 .py（顶层）+ shell/js | ⚠️ 按名找 |
| `data/` | 27,582 | 997.3 MB | **全部数据产物**（见 §3） | ✅ 数据 |
| `vendor/` | 853 | 104.7 MB | 别人开源的剧情库 clone（见 §3） | 🔒 只读 |
| `models/` | 55 | **8,529 MB** | 本地 reranker 模型（`bge-reranker-*` 3 套 + `audio8/`） | 🔒 大，勿删 |
| `frontend-v3/` | 1,048 | 247.7 MB | **默认前端「Lunaria · 夜航手记」**（Vite + React 18 + TS）：`src/` 为源码，`dist/` 是构建产物，`scripts/qa-*.mjs` 为 Playwright QA；详见 `frontend-v3/README.md` + `docs/frontend/07..11` | ✅ |
| `frontend-v4/` | 48 | 0.8 MB | **审美原型「浮窗手记」**（液态玻璃），挂 `/v4/`，不改默认前端；`node_modules/`+`dist/` 已 ignore | 🎨 原型 |
| `frontend/` | 359 | 47.2 MB | 旧 Web 前端（Live2D / 聊天页，现挂 `/legacy/`；`/assets/` `/js/` 仍被 v3 复用） | ⚠️ 兼容保留 |
| `frontend-v2/` | 69 | 1.7 MB | 上一代 React 前端，现挂 `/v2/` | ⚠️ 兼容保留 |
| `desktop/` | 759 | 87.4 MB | Electron 桌面宠物壳（node_modules 已 ignore？见 `.gitignore:89`） | ✅ |
| `deliverables/` | 142 | 34.9 MB | QA 报告、交付物（`qa_reports/00-SUMMARY.md` 是总入口） | 📄 读 |
| `logs/` | 73 | 1.4 MB | 运行日志 | 🗑 可清 |
| `backups/` | 1,967 | 366.3 MB | **本机备份归档**（docs 压缩前 56 份、graph 快照、语音源）——已 gitignore，**本地保留** | 🔒 归档（勿删，勿入库） |
| `tmp_upstream/` | 172 | 37.5 MB | 12-21 增量抽取的脚本与中间产物（`.py` 10 个已入库，其余 ignore） | ⚠️ 一次性 |
| `tmp_agent_extract/` | 5 | 19.4 MB | 一次性 agent 抽取探针（已 gitignore） | 🗑 可删 |
| `graphify-out/` | 7,396 | 33.9 MB | Graphify 知识图谱产物（可重建，gitignore） | 🗑 可删 |
| `tmp_pytest_cmp/` | 45 | 47.0 MB | pytest 临时目录（gitignore） | 🗑 可删 |
| `.venv/` | 40,317 | 1,255.8 MB | Python 虚拟环境 | 🔒 勿动 |

> **已消失的目录**（10-21 行文时还有，现不存在）：`_archive/`、`.agent_tmp/`、`scratch_r12/`
> —— 文中其他还在提它们的段落已逐处加注（§8 已改）。

---

## 2. 源码地图

### 2.1 `src/roleplay/` — 主应用（角色扮演 AI 本体）

| 路径 | 职责 |
|---|---|
| `main.py` / `config.py` / `middleware.py` | FastAPI 入口、配置（**所有魔法数字与阈值都在 `config.py`，含大量带实测数据的注释**）、安全中间件 |
| `api/` | HTTP 边界：`chat` `characters` `knowledge` `llm_config` `voice` `sessions` `desktop_pet` `ratelimit` |
| `channels/qq_onebot.py` | QQ 渠道（OneBot v11 / NapCat） |
| `core/orchestrator.py` | `ChatOrchestrator`：情感 → RAG → 角色卡 → LLM → 复读/出戏守卫 → 记忆 |
| `core/persona_prompt.py` | 提示词装配：`build_*_context`（分桶渲染 + 预算）、`BUDGETED_SCORE_GROUPS`、`_score_group` |
| `core/text_norm.py` / `text_algo.py` | 角色字段文本规范化（迭代到不动点，hypothesis 锁幂等）/ 共享算法层 |
| `core/degrade.py` | 统一降级出口 `degrade(logger, where, exc)`（12-05 新增，替代散落的手写 `logger.warning`） |
| `core/net_local.py` | 本机地址/端口探测（`localhost` → 127.0.0.1 归一） |
| `core/quality_guard.py` / `repetition_guard.py` | 生成后质量自检 / 复读抑制 |
| `core/character_card.py` / `character_normalizer.py` / `character_repo.py` | 角色卡模型、规范化、仓库 |
| `core/llm/` | LLM 适配：`base` `openai_like` `mock` `factory` `endpoint_guard` |
| `core/emotion/` | 情感识别与动作映射 |
| `core/rag/` | RAG 抽象层：`base` `factory` `memory` `chroma_store` |
| `core/voice/` | `stt` `tts` `clip_store` `voice_reply` |
| `core/knowledge/` | **知识层核心**，见下表 |
| `core/session_memory.py` | 会话记忆与摘要 |
| `models/` | 数据模型（`character` `chat` `prompt_config`） |
| `assets/characters/wu_ming_zhe.json` | 角色数据 |

**`core/knowledge/` 明细（剧情 RAG 的重心）：**

| 文件 | 职责 |
|---|---|
| `plot_corpus.py` | 剧情语料切块（781 行）。**语料隔离三重白名单**（目录/文件名 `^BV...`/头部「来源：B站」「机器提取」）；逐块判定 `zh/en/other` 写 meta |
| `plot_graph.py` | 剧情图谱抽取（1700+ 行）。**中英文两套抽取提示词**（中文约 :100，英文 prompt 在 `:106-112`，要求「实体名保留英文原文、relation 写中文谓语」）；别名裁决、实体挖掘 |
| `plot_semantic.py` | 跨语言语义检索通道。语料指纹校验（`schema/embedder/dim/corpus_sha` 四项）、**语言掩码**（`:54-58`，把候选池限成英文块） |
| ~~`plot_rerank.py`~~ | **已于 12-21 删除**（`plot_rerank_topup_enabled` 等残留配置项还在 `config.py:346`）。现在没有 LLM 重排 |
| `plot_entity_expand.py` | 中文称谓 → 英文专名的桥 |
| `graph_store.py` / `graph_search.py` / `graph_ppr.py` | 图存储 / 图检索 / PPR 个性化传播 |
| `graph_extract.py` | 通用图抽取（`:134` 说明按语种切提示词） |
| `vector_store.py` | 向量 + 关键词存储。**分词规则：中文按字 bigram，英文/数字按词**（`:83-98`） |
| `retrieval_trace.py` | 检索链路追踪（调试 top-k 为何如此） |
| `embedder.py` / `factory.py` | 嵌入器适配与装配 |
| `ingest.py` / `document_ingest.py` / `extractors.py` / `event_extractor.py` | 入库与抽取 |
| `profile.py` / `profile_models.py` / `character_store.py` / `memory_tier.py` / `web_search.py` | 画像 / 角色存储 / 分层记忆 / 联网查询 |
| `relation_vocab.py` | 关系谓词词表（`:524` 是「英文字母或数字」过滤规则） |
| `compendium_adapter.py` | ⭐ **正典 RAG 适配层**：`CompendiumSearcher.retrieve(query, role_names, qvec)` / `CompendiumRegistry`（12-21/22 改造核心：RRF 融合分排序 + vector/lex） |
| `channels/` | 五条知识通道：`lore_vector` / `plot_graph` / `lore_graph` / `compendium` / `web` + `base.py` 模板方法 |
| `registry.py` / `ports.py` | `ChannelRegistry` + `ChannelDescriptor` 契约（热切换、落盘 `data/knowledge/channels.json`） |
| `vector_index.py` | `VectorMatrixCache` / `cosine_scores`（numpy 矩阵化的大向量检索内核，12-05 新增） |
| `security_utils.py` | 安全小工具（注入文本清洗等） |

### 2.2 `src/compendium_rag/` — 独立的正典 GraphRAG 库（**15 文件，≈0.3 MB** · 2026-12-22 实测）

| 文件 | 职责 |
|---|---|
| `cli.py` | 命令行入口（入库/检索/评测的调度点） |
| `config.py` | 本库配置 |
| `corpus.py` | 读 `vendor/Reverse1999-Story-Compendium`，产出 `doc_id/script_id` |
| `chunker.py` | 切块（**5,280 chunk**，12-21 前为 3,695） |
| `extract.py` | 实体/关系抽取（25 KB） |
| `relation_vocab.py` / `relation_norm.py` / `relation_vocab.vendor.json` | 关系谓词归一（**中文谓语标准在这里**） |
| `graph_store.py` | 图存储 |
| `retriever.py` | 检索（70 KB，本库最大的一个文件：四通道 graph/mention/vector/lex + RRF 融合） |
| `compose.py` | 上下文拼装 |
| `llm.py` / `embedder.py` | LLM 与嵌入适配 |
| `pipeline.py` | 流水线编排 |
| `__init__.py` | 包导出（`GraphStore` / `retriever` 门面等） |

> 注意：`src/compendium_rag/relation_vocab.py` 与 `src/roleplay/core/knowledge/relation_vocab.py` 是**两份逐字节相同的副本**（D1 裁决：compendium 有「不 import roleplay.*」的独立性契约，故受控词表以 vendor 副本落地，来源与 sha256 记在 `relation_vocab.vendor.json`）。
> 改词表仍需两边同步，但**漏改会立刻被测试抓住**：`tests/test_relation_vocab_parity.py` 从结构/行为/指纹/vendor 清单四个层面断言等价。四步流程见该测试的 docstring。

---

## 3. 数据地图（最大的磁盘占用）

> **2026-12-22 实测**（10-21 的旧读数已大幅变化：`data/knowledge/_archive/` 已删、compendium 重建后变大）。

| 路径 | 体积 | 内容 |
|---|---|---|
| `models/` | **8,529 MB** | `bge-reranker-base-onnx` / `bge-reranker-large` / `bge-reranker-v2-m3` + `audio8/`（TTS 模型，约 4.4 GB） |
| `data/knowledge/` | **450.0 MB** | 剧情 RAG 数据，见下 |
| `data/compendium_rag/` | **379.2 MB** | 正典 RAG 数据，见下 |
| `vendor/Reverse1999-Story-Compendium/` | **104.7 MB** | 别人的剧情库 clone。结构：`readable/story_reader_linked/{en,cn}/{mainline,activity,anecdote,character,appendix_unbound}/...`（`.json` + `.md`）、`structured/`、`exports/`、`web-reader/` |
| `data/voice/` | 129.5 MB | 语音素材 |
| `data/lore/` | 29.3 MB | ASR 原始素材：`wu_ming_zhe/`（含 `视频文案/` 与 `canon_zh/`）、`_bilibili_tmp/`、`_huiji_cache/` |
| `data/eval_set_i/` | 4.0 MB | 人工标注评测集：`annotated.jsonl`、`adjudication.json`、`rejected.jsonl`、`manifest_*.json` |
| `data/sessions/` | 0.2 MB | 会话存档（250 个 json） |

### 3.1 `data/knowledge/` 关键文件（剧情 RAG）

| 文件 | 大小 | 是什么 |
|---|---|---|
| `plot_index_wu_ming_zhe.npz` | 111.4 MB | **语义向量索引**（删掉 = 退回纯词法/图模式） |
| `graph_wu_ming_zhe.json` | 54.6 MB | lore 图谱（3846 实体 / 3608 边） |
| `plot_corpus_wu_ming_zhe.json` | 21.6 MB | 切块后语料（14,247 块；无向量，换嵌入器不失效） |
| `plot_graph_wu_ming_zhe.json` | 10.1 MB | 剧情图谱（14,931 实体 / 23,345 边；**通道关闭**） |
| `lore_wu_ming_zhe.json` | 7.5 MB | lore 向量库数据（472 块） |
| `docs.json` / `episodic.json` / `events.json` / `persona.json` | — | 文档 / 情节 / 事件 / 人设 |
| `_audit/` | — | 评测与审计产物（`plot_rag_eval_report*.json` 系列、`rag_testset_300*`、`compendium_*_339_*.json`） |
| `plot_cache*/` | — | 抽取缓存（多个 bak 备份目录） |
| `channels.json` / `profile.json` | — | **运行态 / 用户画像** —— 已 gitignore，**不入库**（profile 含用户真实信息） |

> `data/knowledge/_archive/`（10-21 记的 337.7 MB）**已于本机删除**；不要按旧尺寸找它。

### 3.2 `data/compendium_rag/` 关键文件（正典 RAG，2026-12-21 重建后）

| 文件 | 大小 | 是什么 |
|---|---|---|
| `entity_index.npz` | **87.4 MB** | 实体向量索引（22,855 行） |
| `corpus.json` | 29.2 MB | 语料（221 章） |
| `chunk_index.npz` | **20.1 MB** | 块向量索引（5,280 × 1024） |
| `graph.json` | **25.5 MB** | 图谱（22,855 实体 / 59,272 边，`fingerprint 1140141905505d5c`） |
| `chunks.json` | **15.9 MB** | 块文本（5,280 块） |
| `entity_candidates_*.json` | — | 实体候选：`_i`（英文向）/ `_native` / `_300_cn`（中文向）三套 |
| `predicate_grouping_v1.json` / `relation_direction_v1.json` / `inverse_predicate_map.json` | — | 谓词分组、方向、逆谓词 |
| `repairs_v1...v12/` | — | 12 轮图修复产物 |
| `reports/` | — | 评测报告与日志（`cbi_*.json/md`、`_85_*.json` 等） |
| `er2/` `huiji_pages/` `cache/` | — | 中间产物 |
| `backups/` | — | **已 gitignore**（12-22）；活快照另在 `backups/compendium_post_extract_20261221/` |

---

## 4. 文档地图（`docs/`）

| 目录 | 内容 | 先读哪个 |
|---|---|---|
| `docs/README.md` | 文档总索引（**31 份 / 0.66 MB**，每份标 token 成本；2026-12-21/22 新增 `refactor-2026/` 三篇 RAG 审查）；清理台账 `docs/CLEANUP_20261217.md`（删 56 份的摘要 + 归档位置 + SHA-16） | ⭐ 从这里进 |
| `docs/roleplay-core/` | 主架构：`architecture/ARCHITECTURE.md`、`RAG接口清单.md`、`CHRONICLE.md`（历史档 10 条） | ⭐ `ARCHITECTURE.md` |
| `docs/plot-graph-rag/` | 剧情 RAG：`CHRONICLE.md`（历史档 62 条）、`corpus/剧情术语对照词表.md`（可读版；机器真源 `data/lore/wu_ming_zhe/plot_glossary.json`） | ⭐ `CHRONICLE.md` |
| `docs/compendium-rag/` | 正典 RAG：`CHRONICLE.md`（107 份过程档合并）、`architecture.md`（现行权威）、两份在途计划书（`计划书_增量补充新剧情_20261214`、`计划书_compendium向量路与G2标定_20261216`） | ⭐ `CHRONICLE.md` → `architecture.md` |
| `docs/frontend/` | 现行前端五篇：`11-前端审查报告_20261219.md`（审查报告 + 分级优化方案，已知问题与修复进度都在这）、`10-细节打磨_20261217.md`（`polish.css` 细节层）、`09-多造型舞台_20261217.md`（3 Live2D + 3 Spine 小人、造型衣橱）、`08-官网风格改版_20261217.md`、`07-v3体验优化_20261217.md` | ⭐ `11`（要改代码先看）→ `10` → `09` |
| `docs/voice-desktop/` | 语音与桌面宠物：`voice/调研-点击触发语音交互规范.md`（语音交互参数推导链，`pet-voice.js` 的实现依据）、`voice/语音台词集使用说明.md`、`pet-design/DESKTOP_PET_DESIGN.md`（v0.2 架构，经 `/docs/DESKTOP_PET_DESIGN.md` 供前端）、历史过程档全在 `CHRONICLE.md` | ⭐ `CHRONICLE.md` |
| `docs/qq/` | QQ 渠道方案 | — |
| `docs/refactor-2026/` | **仍被引用的性能结论 6 篇**：`数学优化空间推导_2026-12-05.md`、`极限优化与不变量证明_2026-12-10.md`、`图RAG-vs-向量RAG-实测结论_2026-11-15.md`、`RAG结构与注入逻辑审查_20261221.md`、`RAG数学审查_向量通道上线_20261221.md`、`RAG数学审查_lex通道与grade证伪_20261222.md`（最后一篇 = **当前生产检索的最新口径**：RRF 融合分排序 + vector w=3 + lex w=4/k=1 → 339 条 303/338） | ⭐ 最后一篇 → 向量通道那篇 |
| `docs/CLEANUP_20261217.md` / `docs/BRANCHES.md` / `docs/图RAG-通用施工计划书_v1_2026-10-25.md` | 清理台账；分支职责；通用图 RAG 施工单（与本仓无关） | — |

**计划书位置**：在途计划在 `docs/compendium-rag/`；**被归档的 56 份**（旧 frontend 01–06/README/99、frontend-rebuild-plan*、canvas-layer-design、refactor-2026 的 10 份 MD + measurements、compendium 的 P9/P10/v9/handover/尺子/消歧表/baseline、plot 的 corpus 五份 + wiki 查证 + acceptance + plan、roleplay-core 的 GRAPHRAG加强计划书/ENHANCEMENT_PLAN/RAG_SYSTEM_DESIGN/四张 mermaid）原文都在 `backups/docs-20261217-pre-compress/`，逐条见 `docs/CLEANUP_20261217.md`。

---

## 5. 脚本地图（`scripts/`）

> **2026-12-22 实测**：顶层 28 个 `.py` + 6 `.sh` + 4 `.js`（**12-22 删了 431 个一次性脚本**，
> 见 `git show 9e7a4fa --stat`；被删的可 `git show 9e7a4fa^:<path>` 取回）。
> 旧的「按前缀分组 549 个」表已作废 —— 现在少到可以直接列完：

| 分组 | 脚本 |
|---|---|
| 构建 / 索引 | `build_graph.py`、`build_plot_graph.py`、`build_plot_index.py`、`normalize_graph_relations.py`、`apply_manual_edges.py`、`archive_backup.py` |
| 评测台 | `eval_plot_rag.py`、`eval_roleplay_quality.py`、`eval_compendium_vector_channel.py`（339 条四变体，**12-22 新增**）、`compendium_rag_eval300.py`、`compendium_rag_p4_allocator_ab.py`、`compendium_rag_test_resume.py`、`compendium_rag_vocab_drift.py`、`bench_turn.py` |
| 审计 / 守卫 | `audit_common.py`、`audit_full_corpus.py`、`audit_l3.py`、`check_layers.py`、`verify_wiki_canonical.py` |
| 抓取 / 抽取 | `cloud_extract.py`、`huiji_alias_apply.py`、`huiji_canon_corpus.py`、`plot_timeline.py`、`test_plot_graph_retrieval.py` |
| 探针 | `probe_all_features.py`、`probe_deep_features.py`、`probe_write_ops.py` |
| shell / js | `*.sh`（compendium 回归门 5 个 + `ablate_plot_params.sh`）、`verify_llm_*.js` 4 个 |
| 子目录 | `scripts/audio8/`（Audio8 TTS 服务端）、`scripts/voice_pipeline/`（语音流水线）、`scripts/_archive/`（4 个前端原型页 + 旧数据） |

**已删除的脚本**（12-22）：431 个（compendium_* 55 / apply_* 46 / cbi_* 31 / diag_* 15 / ab_* 13 / eval_* 10 / …）。
其中**仍被文档提到**的：`verify_rag.py`、`ingest_lore.py`、`migrate_rag_kb.py`、`triage_plot_rag.py`、
`eval_rag_standard.py`、`_miss_vector_reach.py` 等 —— 见 `docs/CLEANUP_20261217.md`（§2.1）与 git 历史。
⚠️ **再引用已删脚本之前先 `Test-Path`**：`tests/test_scripts_referenced_by_code_exist.py` 只看 `src/` 引用。

---

## 6. 测试地图（`tests/`，**76 个** test_*.py + `tests/compendium_rag/` 14 个 + `tests/property/` 16 个 = 106）

| 分组 | 文件 |
|---|---|
| 剧情 RAG | `test_plotrag_*.py`（m0_hardening / m0_verification / p0 / semantic / trace / eval_metrics / eval_m12 / huiji_canon / negative_guard / optimization / real_dialogue / retrieval_live）、`test_plot_graph.py`、`test_plot_timeline.py`、`test_rag_graphrag_audit.py` |
| 正典 RAG | `tests/compendium_rag/`：`test_pipeline.py` `test_retriever.py` `test_chunker.py` `test_corpus.py` `test_extract.py` `test_graph_store.py` `test_compose.py` `test_relation_norm.py` `test_llm_parse.py` `test_online.py` `test_independence.py` `test_p4_harness.py` 等（**库本体**，14 个）；适配层 `test_compendium_adapter.py`、`test_compendium_vector_channel.py`（**25 条**：qvec + lex + RRF 融合分 + 权重回退），通道 `test_orchestrator_channels.py`、`test_rag_injection_fixes.py`（10 条注入层不变量） |
| 主应用 | `test_orchestrator.py` `test_api.py` `test_api_voice.py` `test_knowledge.py` `test_kb_channels.py` `test_document_ingest.py` `test_relation_vocab_parity.py` `test_rag*.py` `test_config.py` `test_settings_namespaces.py` |
| 提示词 | `test_prompt_p0/p1/p2.py` |
| 语音/QQ/桌面 | `test_voice.py` `test_voice_router.py` `test_voice_queue.py` `test_voice_pipeline.py` `test_voice_center.py` `test_qq_onebot.py` `test_qq_voice.py` |
| 其他 | `test_character_*` `test_emotion.py` `test_mapping.py` `test_profile.py` `test_session_memory.py` `test_repetition_guard.py` `test_security.py` `test_llm_*` `test_qa_verification.py` |
| 属性测试 | `tests/property/`（16 个 hypothesis：`test_prop_text_norm_counterexample` / `test_prop_prompt_memory` / `test_prop_security` / `test_prop_vector_and_cache` …） |
| 全量基线 | `pytest -q -m "not live"` → **2399 passed / 10 skipped**（2026-12-22）；`tests/compendium_rag` 454 passed |

---

## 7. 常见任务的入口速查

| 我想…… | 去哪 |
|---|---|
| 看整体架构 | `docs/roleplay-core/architecture/ARCHITECTURE.md` |
| 改默认前端（`frontend-v3/`） | `frontend-v3/README.md` → `docs/frontend/10-细节打磨_20261217.md`（`polish.css` 细节层：直角化、1px 铜下划线 tab、hover 右移、四角菱形、入场时长）；`docs/frontend/09-多造型舞台_20261217.md`（3 套 Live2D + 3 只 Spine 小人、造型衣橱、动态神情/动作菜单、qa-looks 32 项）；`docs/frontend/08-官网风格改版_20261217.md`（主题层 `styles/theme-1999.css` + `SceneCursor.tsx`）；`docs/frontend/07-v3体验优化_20261217.md`（性能/a11y/分包/竞态）；`docs/frontend/11-前端审查报告_20261219.md`（已知问题清单、分级优化方案、修复进度） |
| 看剧情 RAG 怎么做的 | `docs/plot-graph-rag/CHRONICLE.md` → `src/roleplay/core/knowledge/plot_*.py` |
| 看正典 RAG 怎么做的 | `docs/compendium-rag/CHRONICLE.md` → `docs/compendium-rag/architecture.md` → `src/compendium_rag/` |
| 查某个阈值/参数为什么是这个值 | `src/roleplay/config.py`（注释里带实测数据）与 `docs/*/CHRONICLE.md` |
| 查评测分数/回归数据 | `data/knowledge/_audit/plot_rag_eval_report*.json`、`data/compendium_rag/reports/`、`deliverables/qa_reports/` |
| 查中文名 ↔ 英文名的实体对照 | `docs/plot-graph-rag/corpus/剧情术语对照词表.md`、`data/compendium_rag/entity_candidates_*.json` |
| 重跑评测 | `scripts/eval_plot_rag.py`（剧情）；`scripts/eval_compendium_vector_channel.py`（正典适配层 / 339 条，四变体同跑，`--qvec-cache data/_cache_qvecs_339.json`）；CBI 脚本已于更早轮次移出工作区，原文与读数在 `docs/CLEANUP_20261217.md` §2.1 |
| 查 QA 结论 | `deliverables/qa_reports/00-SUMMARY.md` |

---

## 8. 陷阱与注意事项

1. **两套 RAG 别混淆**：`roleplay/core/knowledge/` ≠ `compendium_rag/`。改一个不会影响另一个，测试也不互通。
2. **两份 `relation_vocab.py`**（见 §2.2 末）：现在是**逐字节相同的 vendor 副本**，改词表两边同步——`tests/test_relation_vocab_parity.py` 会在漏改时失败（不再靠人记）。
3. **`docs/` 内外有重复计划书**（根目录 vs `docs/**`），引用前确认版本。
4. ~~`data/knowledge/_archive/`（337 MB）与 `.agent_tmp/`（1,479 MB）可安全清理~~ —— **两个目录 12-22 已不存在**（已删）。现存可清的是 `graphify-out/`（34 MB）、`tmp_pytest_cmp/`（47 MB）、`tmp_agent_extract/`（19 MB），均已 gitignore。
5. **`models/` 8.5 GB** 是本地 reranker + Audio8 TTS 模型，删了要重下，别当垃圾。
6. **GitHub 状态**：**2026-12-22 已把 `refactor/baseline` 推上远端**（`dd77190 → ca67f37`，11 个 commit），`src/compendium_rag/` 现在**在 GitHub 上了**（此前「不在」的说法作废）。`origin/main` 与 `origin/plotrag/M0` 仍是旧骨架/旧发布线。
   标签：`pre-push-20261222`（推送前 `e3e26db`，回滚锚）、`rag-rrf-lex-20261222`（`ca67f37`）。
7. **`.venv` 里的包名不要当源码搜**：`npz` / `plot` 之类关键词会在 `.venv`、`vendor`、`node_modules` 里命中几十万次，搜索时先限定目录。
8. **`.gitignore` 有 41 行 12-22 新增的防护**（`/backups/`、`tmp_upstream/*.tar`、`data/knowledge/profile.json` 等）——`data/knowledge/profile.json` 是**用户真实画像**，任何时候都不要入库；`git status` 干净不代表这些文件不存在（它们只是被 ignore）。
9. **文档里的数字会过期**：图谱 7033/27110/3695 已是 12-21 前的旧值（现 22,855 / 59,272 / 5,280）。写数字前先 `data/` 实测。
