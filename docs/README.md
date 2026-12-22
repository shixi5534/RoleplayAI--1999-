# docs/ 索引（2026-12-17 清理后）

> **给 AI / 新会话的第一份读物。** 全仓文档止于本索引 + 各子系统目录，根目录不放文档。
>
> **本次清理（2026-12-17）**：`docs/` 从 **80 份 / 3.7 MB** 压到 **26 份 / 0.61 MB**（删 56 份；净减 54 份，因新增 `CLEANUP` 与 `frontend/09` 两篇；0 份被改写）。清理之后又补了 `frontend/10-细节打磨_20261217.md`；2026-12-19 再补 `frontend/11-前端审查报告_20261219.md`（V3 审查报告 + 分级优化方案）；2026-12-21/22 再补 `refactor-2026/` 三篇（RAG结构与注入逻辑审查、RAG数学审查_向量通道上线、RAG数学审查_lex通道与grade证伪），**现为 31 份 / 0.64 MB**。
> 全部被删原文整树备份在 `backups/docs-20261217-pre-compress/`，带 SHA-16 清单（`_inventory_20261217.tsv`）——
> 每份「为什么删、原来讲什么、真要找回上哪找」逐条写在 **[`CLEANUP_20261217.md`](CLEANUP_20261217.md)**。
> 删之前已 `git grep` 过：以下 30 份里**没有任何一份**被 `src/` `tests/` `scripts/` 运行期读取（原索引里那些「被脚本读正文」的文档全部属于已归档的历史评测线，所属脚本本次清理前已不在工作区）。
>
> **规模**：31 份 / ≈18.6 万 token（按「token」列合计）。**前 9 份就占一半**（见「token」列）——别整目录 `cat`，按需取。

## 怎么用这份索引

1. **先定子系统**（三套系统同源于《重返未来：1999》，共享角色名，靠词面无法区分）。
2. 读该目录的 `CHRONICLE.md` 尾部（最近 3–5 条）—— 那里是「现在处于什么状态」。
3. 只有要改代码/改口径时，才打开权威文档（表格里标 ⭐ 的那几份）。
4. 查「某个数字为什么是这个值」→ `src/roleplay/config.py` 注释 + 对应 `CHRONICLE.md`；查已删文档的旧数字 → `docs/CLEANUP_20261217.md` 的「一句话摘要」列。

## 子系统判别指纹

| 子系统 | 代码 / 产物 | 判别指纹（用这些区分，别用角色名） | 目录 |
|---|---|---|---|
| **compendium-rag**（正典图谱，**当前主线**） | `src/compendium_rag/`、`data/compendium_rag/` | 图 7033 实体 / 27110 边、CBI / hit@6 | [`compendium-rag/`](compendium-rag/) |
| **plot-graph-rag**（剧情图谱，前身/并行） | `src/roleplay/core/knowledge/plot_*.py` | 图 10406/7582、inject_pass / strict_pass、灰机 wiki | [`plot-graph-rag/`](plot-graph-rag/) |
| **roleplay-core**（主应用架构 / lore 向量层 / 画像 / 提示词） | `src/roleplay/`、`data/knowledge/lore_*.json` | `lore_wu_ming_zhe`、VectorStore、`persona_prompt` | [`roleplay-core/`](roleplay-core/) |
| **voice-desktop**（语音与桌宠） | `src/roleplay/core/voice/`、`frontend/js/pet-*.js`、`desktop/` | Live2D、TTS、pet-v0.3、口型 | [`voice-desktop/`](voice-desktop/) |
| **qq**（QQ 通道） | `src/roleplay/channels/` | OneBot v11 / NapCat | [`qq/`](qq/) |
| **frontend**（现行默认前端 `frontend-v3/`） | `frontend-v3/` | Lunaria · 夜航手记、theme-1999、造型衣橱 | [`frontend/`](frontend/) |

> ⚠️ **compendium-rag 与 plot-graph-rag 不可混用指标**：不同系统、不同题集、不同口径。
> 历史上外部审查用 plot 层短板解释 compendium 层指标，直接导致方向误判。

## 全部 31 份

### 根（4 份：README / CLEANUP / BRANCHES / 通用施工计划书）

| 文件 | 性质 | token |
|---|---|---|
| [`README.md`](README.md) | 本文，索引 | 3.4K |
| [`CLEANUP_20261217.md`](CLEANUP_20261217.md) | **2026-12-17 文档清理台账**：删了哪 56 份、每份一句话摘要 + 归档位置 + SHA-16、保留判据、恢复方法 | 3.8K |
| [`BRANCHES.md`](BRANCHES.md) | Git 分支职责与状态（主开发分支 `refactor/baseline`） | 0.7K |
| [`图RAG-通用施工计划书_v1_2026-10-25.md`](图RAG-通用施工计划书_v1_2026-10-25.md) | 可直接照做的通用图 RAG 施工单（L0–L7 + 验收门）；**与本仓代码无绑定，未开工** | 12.5K |

### compendium-rag/（4 份）

| 文件 | 性质 | token |
|---|---|---|
| [`CHRONICLE.md`](compendium-rag/CHRONICLE.md) | **历史编年史**（107 份过程档合并而来）。每个阶段结论的唯一去处，先读 | 14K |
| [`architecture.md`](compendium-rag/architecture.md) | ⭐ 现行架构权威（全模块职责、检索通路、§4 四缺口已修记录） | 8.5K |
| [`计划书_增量补充新剧情_20261214.md`](compendium-rag/计划书_增量补充新剧情_20261214.md) | **在途计划**：只把上游新增 70 章抽进图谱（严禁全量重抽） | 5.3K |
| [`计划书_compendium向量路与G2标定_20261216.md`](compendium-rag/计划书_compendium向量路与G2标定_20261216.md) | **待拍板方案**：生产通路补向量路 + G2 `vector_min_score` 标定 | 7.0K |

> 状态快照（2026-12-17）：四缺口 G1–G4 **已于 2026-10-22（`d5fe570`）修复**，仅 G2 阈值保持 None；
> 原 v9/P9/P10/handover/baseline/尺子/消歧表等 11 份**已完成使命**，已归档 —— 见 `CLEANUP_20261217.md` §2。

### plot-graph-rag/（2 份）

| 文件 | 性质 | token |
|---|---|---|
| [`CHRONICLE.md`](plot-graph-rag/CHRONICLE.md) | **历史编年史 62 条**（含 summary/ 阶段计划与审计） | 11.4K |
| [`corpus/剧情术语对照词表.md`](plot-graph-rag/corpus/剧情术语对照词表.md) | 中英名对照（**机器可读真源是 `data/lore/wu_ming_zhe/plot_glossary.json`**，本文是它的可读注释版） | 4.1K |

### roleplay-core/（3 份）

| 文件 | 性质 | token |
|---|---|---|
| [`CHRONICLE.md`](roleplay-core/CHRONICLE.md) | 历史编年史 10 条（架构 / 提示词 / 画像 / 审计） | 3.0K |
| [`architecture/ARCHITECTURE.md`](roleplay-core/architecture/ARCHITECTURE.md) | ⭐ **看整体架构从这里进** | 5.4K |
| [`RAG接口清单.md`](roleplay-core/RAG接口清单.md) | ⭐ RAG 全部接口实测清单：14 条 HTTP 端点 + 5 条通道契约 + 配置生效值 + 已知缺口 | 5.9K |

### voice-desktop/（5 份）

| 文件 | 性质 | token |
|---|---|---|
| [`CHRONICLE.md`](voice-desktop/CHRONICLE.md) | 历史编年史（含 v0.3 呈现层重设计、STT/TTS 8 轮、Low 完整性排障） | 5.0K |
| [`voice/调研-点击触发语音交互规范.md`](voice-desktop/voice/调研-点击触发语音交互规范.md) | ⭐ 语音交互参数推导链；`pet-voice.js:8`/`:58` 注释指向它 | 17.4K |
| [`voice/Audio8接入与声音中心.md`](voice-desktop/voice/Audio8接入与声音中心.md) | Audio8 TTS 接入命令与踩坑（推理服务要自己起） | 6.3K |
| [`voice/语音台词集使用说明.md`](voice-desktop/voice/语音台词集使用说明.md) | 台词集约定 | 1.7K |
| [`pet-design/DESKTOP_PET_DESIGN.md`](voice-desktop/pet-design/DESKTOP_PET_DESIGN.md) | ⭐ 桌宠 v0.2 架构。**URL 契约**：`main.py` 挂 `/docs/DESKTOP_PET_DESIGN.md`，`desktop-pet.js:140` 打开 —— **磁盘路径可动，URL 不可动** | 6.8K |

### qq/（2 份）

| 文件 | 性质 | token |
|---|---|---|
| [`QQ语音回复方案.md`](qq/QQ语音回复方案.md) | OneBot v11 / NapCat 语音链路（P0 已实施 / P1–P2 未做） | 4.3K |
| [`CHRONICLE.md`](qq/CHRONICLE.md) | 历史编年史 1 条 | 0.2K |

### frontend/（5 份）—— 现行默认前端 `frontend-v3/` 的实作记录与审查

| 文件 | 性质 | token |
|---|---|---|
| [`11-前端审查报告_20261219.md`](frontend/11-前端审查报告_20261219.md) | ⭐ **审查报告 + 分级优化方案**：7 处 P1（流式空白归一化损坏内容、人设编辑丢稿、舞台资源泄漏、无 ErrorBoundary、源码未入库）、18 处 P2、四阶段方案；**要改 v3 代码先看这份**；执行记录在 §5 | 4.8K |
| [`10-细节打磨_20261217.md`](frontend/10-细节打磨_20261217.md) | ⭐ **细节层**：`polish.css` —— 直角化、1px 铜下划线 tab、hover 右移、列表双竖线、四角菱形、入场 440~480ms；QA 全绿 | 3.6K |
| [`09-多造型舞台_20261217.md`](frontend/09-多造型舞台_20261217.md) | ⭐ **多造型**：三套 Live2D 立绘 + 三只 Spine 小人；造型衣橱、动态神情/动作菜单、造型持久化与容错；qa-looks 32 项 | 3.9K |
| [`08-官网风格改版_20261217.md`](frontend/08-官网风格改版_20261217.md) | ⭐ V3 视觉改版：1999 官网实测拆解 → `theme-1999.css` + `SceneCursor.tsx`；字体回退踩坑 | 3.1K |
| [`07-v3体验优化_20261217.md`](frontend/07-v3体验优化_20261217.md) | ⭐ V3 体验优化：流式主线程 −89%、a11y 行为化、分包与抽屉懒加载、竞态修复 | 5.3K |

> 原 `frontend/README.md`、`01–06`、`99` 是**旧 `frontend/` 页面的重构计划**（待开工、从未实施），2026-12-17 随旧线归档。

### refactor-2026/（6 份）—— 仍被引用的性能结论

| 文件 | 性质 | token |
|---|---|---|
| [`数学优化空间推导_2026-12-05.md`](refactor-2026/数学优化空间推导_2026-12-05.md) | 检索链路数学优化：已实施等价变换 + 否定结论 + 剩余瓶颈（p50 口径警告） | 8.8K |
| [`极限优化与不变量证明_2026-12-10.md`](refactor-2026/极限优化与不变量证明_2026-12-10.md) | 被证明并落地的等价变换、被证伪的方向、真实瓶颈 | 7.6K |
| [`图RAG-vs-向量RAG-实测结论_2026-11-15.md`](refactor-2026/图RAG-vs-向量RAG-实测结论_2026-11-15.md) | 339 题实测：纯图 R@3 0.445 vs 纯向量 0.752 → 「给图 RAG 补向量路」的主证据 | 1.9K |
| [`RAG结构与注入逻辑审查_20261221.md`](refactor-2026/RAG结构与注入逻辑审查_20261221.md) | 检索完备性 + 注入层不变量审查（eff 分写回、预算改 continue、向量兜底 numpy 化） | 5.7K |
| [`RAG数学审查_向量通道上线_20261221.md`](refactor-2026/RAG数学审查_向量通道上线_20261221.md) | 纯数学找突破口：RRF 融合分被丢弃 → 排序改融合分 + 启动向量通道；339 条 43→206 / 338 | 8K |
| [`RAG数学审查_lex通道与grade证伪_20261222.md`](refactor-2026/RAG数学审查_lex通道与grade证伪_20261222.md) | 词面 lex 通道上线（206→303 / 89.6%）+ **grade 在场重排被证伪**（填别名 206→50，不要修） | 7K |

## 不在 `docs/` 但属于文档体系（有意保留原位）

| 路径 | 原因 |
|---|---|
| `PROJECT_MAP.md`（仓库根） | 文件级索引：目录/源码/脚本/测试地图 + 常见任务入口速查 |
| `frontend-v3/README.md` | 默认前端的实作说明（结构、配色、QA 脚本、验收读数） |
| `README.md`（仓库根） | 项目总览与快速开始 |
| `backups/docs-20261217-pre-compress/` | 本次归档的 56 份原文 + `_inventory_20261217.tsv`（尺寸/SHA-16） |
| `data/compendium_rag/repairs_v*/**.md`、`data/compendium_rag/reports/**` | 带 **SHA-16 冻结锁**的证据链（`.gitattributes` 声明 `-text`），不是手写文档 |
| `deliverables/qa_reports/`、`deliverables/frontend-v3/` | QA 报告与截图（`looks-report.json` 等） |

## 维护纪律

- **新的一次性报告写完就蒸馏**：结论进对应 `CHRONICLE.md`（带日期、来源路径、SHA-16、要点），原文归档。
- **只有仍在生效的**（基线 / 规范 / 在途计划 / 被代码读的）才留独立文件。
- **删文档前先 `git grep --fixed-strings <文件名>`**（含 `tests/` `scripts/` `src/`）；本仓历史上有多份「被脚本读正文」的文档。
- 删除一律先整树复制到 `backups/docs-<日期>-pre-compress/` 并写 `_inventory_<日期>.tsv`，再写 `docs/CLEANUP_<日期>.md` 台账。
- 日志类：`logs/` 可清；`backups/` 属归档，**不要随手删**。
