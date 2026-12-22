# docs/ 索引（2026-12-17 清理后）

> **给 AI / 新会话的第一份读物。** 全仓文档止于本索引 + 各子系统目录，根目录不放文档。
>
> **本次清理（2026-12-17）**：`docs/` 从 **80 份 / 3.7 MB** 压到 **26 份 / 0.61 MB**（删 56 份；净减 54 份，因新增 `CLEANUP` 与 `frontend/09` 两篇；0 份被改写）。清理之后又补了 `frontend/10-细节打磨_20261217.md`；2026-12-19 再补 `frontend/11-前端审查报告_20261219.md`（V3 审查报告 + 分级优化方案）；2026-12-21/22 再补 `refactor-2026/` 三篇（RAG结构与注入逻辑审查、RAG数学审查_向量通道上线、RAG数学审查_lex通道与grade证伪），**现为 31 份 / 0.66 MB**（2026-12-22 复核）。
> 全部被删原文整树备份在 `backups/docs-20261217-pre-compress/`，带 SHA-16 清单（`_inventory_20261217.tsv`）——
> 每份「为什么删、原来讲什么、真要找回上哪找」逐条写在 **[`CLEANUP_20261217.md`](CLEANUP_20261217.md)**。
> 删之前已 `git grep` 过：清理后留下的这批里**没有任何一份**被 `src/` `tests/` `scripts/` 运行期读取（原索引里那些「被脚本读正文」的文档全部属于已归档的历史评测线，所属脚本本次清理前已不在工作区）。
>
> **规模**：31 份 / ≈24.6 万 token（按「token」列合计，**XLM-R 分词器实测**，见 §「token 列怎么来的」）。**前 8 份就占一半**（见「token」列）——别整目录 `cat`，按需取。

## 怎么用这份索引

1. **先定子系统**（三套系统同源于《重返未来：1999》，共享角色名，靠词面无法区分）。
2. 读该目录的 `CHRONICLE.md` 尾部（最近 3–5 条）—— 那里是「现在处于什么状态」。
3. 只有要改代码/改口径时，才打开权威文档（表格里标 ⭐ 的那几份）。
4. 查「某个数字为什么是这个值」→ `src/roleplay/config.py` 注释 + 对应 `CHRONICLE.md`；查已删文档的旧数字 → `docs/CLEANUP_20261217.md` 的「一句话摘要」列。

## 子系统判别指纹

| 子系统 | 代码 / 产物 | 判别指纹（用这些区分，别用角色名） | 目录 |
|---|---|---|---|
| **compendium-rag**（正典图谱，**当前主线**） | `src/compendium_rag/`、`data/compendium_rag/` | 图 **22,855 实体 / 59,272 边**（`fingerprint 1140141905505d5c`，2026-12-21 重建）、5,280 块、CBI / hit@6 | [`compendium-rag/`](compendium-rag/) |
| **plot-graph-rag**（剧情图谱，前身/并行） | `src/roleplay/core/knowledge/plot_*.py` | 图 **14,931 实体 / 23,345 边**、14,247 块、inject_pass / strict_pass、灰机 wiki | [`plot-graph-rag/`](plot-graph-rag/) |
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
| [`README.md`](README.md) | 本文，索引 | 6.6K |
| [`CLEANUP_20261217.md`](CLEANUP_20261217.md) | **2026-12-17 文档清理台账**：删了哪 56 份、每份一句话摘要 + 归档位置 + SHA-16、保留判据、恢复方法 | 6.5K |
| [`BRANCHES.md`](BRANCHES.md) | Git 分支职责与状态（主开发分支 `refactor/baseline`） | 1.5K |
| [`图RAG-通用施工计划书_v1_2026-10-25.md`](图RAG-通用施工计划书_v1_2026-10-25.md) | 可直接照做的通用图 RAG 施工单（L0–L7 + 验收门）；**与本仓代码无绑定，未开工** | 15.7K |

### compendium-rag/（4 份）

| 文件 | 性质 | token |
|---|---|---|
| [`CHRONICLE.md`](compendium-rag/CHRONICLE.md) | **历史编年史 49 条**（107 份过程档合并而来）。每个阶段结论的唯一去处，先读；**首条 2026-12-22（当前生产检索口径）** | 21.5K |
| [`architecture.md`](compendium-rag/architecture.md) | ⭐ 现行架构权威（全模块职责、检索通路、§4 四缺口已修记录） | 13.2K |
| [`计划书_增量补充新剧情_20261214.md`](compendium-rag/计划书_增量补充新剧情_20261214.md) | **已完成的执行记录**（12-21）：新增 1,538 块 → 并入图谱 22,855 / 59,272 + 索引 5,280 行 | 4.3K |
| [`计划书_compendium向量路与G2标定_20261216.md`](compendium-rag/计划书_compendium向量路与G2标定_20261216.md) | **已部分实施的方案**：W2（向量通道）12-21 实施、lex 12-22 追加；W1/W3/W4/W5 未做 | 10.9K |

> 状态快照（2026-12-22）：四缺口 G1–G4 **已于 2026-10-22（`d5fe570`）修复**，仅 G2 阈值保持 None；
> 原 v9/P9/P10/handover/baseline/尺子/消歧表等 11 份**已完成使命**，已归档 —— 见 `CLEANUP_20261217.md` §2。
> **生产检索口径**（12-21/22 改）：RRF 融合分排序 + vector(w=3) + lex(w=4,k=1) → 339 条 hit@3 **303 / 89.6%**；
> 详见 `refactor-2026/` 后两篇。**grade 在场重排被证伪，不要填 `entity_aliases`**。

### plot-graph-rag/（2 份）

| 文件 | 性质 | token |
|---|---|---|
| [`CHRONICLE.md`](plot-graph-rag/CHRONICLE.md) | **历史编年史 62 条**（含 summary/ 阶段计划与审计） | 15.6K |
| [`corpus/剧情术语对照词表.md`](plot-graph-rag/corpus/剧情术语对照词表.md) | 中英名对照（**机器可读真源是 `data/lore/wu_ming_zhe/plot_glossary.json`**，本文是它的可读注释版） | 6.6K |

### roleplay-core/（3 份）

| 文件 | 性质 | token |
|---|---|---|
| [`CHRONICLE.md`](roleplay-core/CHRONICLE.md) | 历史编年史 11 条（架构 / 提示词 / 画像 / 审计；首条 2026-12-21 注入层） | 4.9K |
| [`architecture/ARCHITECTURE.md`](roleplay-core/architecture/ARCHITECTURE.md) | ⭐ **看整体架构从这里进** | 8.0K |
| [`RAG接口清单.md`](roleplay-core/RAG接口清单.md) | ⭐ RAG 全部接口实测清单：14 条 HTTP 端点 + 5 条通道契约 + 配置生效值 + 已知缺口 | 9.4K |

### voice-desktop/（5 份）

| 文件 | 性质 | token |
|---|---|---|
| [`CHRONICLE.md`](voice-desktop/CHRONICLE.md) | 历史编年史（含 v0.3 呈现层重设计、STT/TTS 8 轮、Low 完整性排障） | 7.0K |
| [`voice/调研-点击触发语音交互规范.md`](voice-desktop/voice/调研-点击触发语音交互规范.md) | ⭐ 语音交互参数推导链；`pet-voice.js:8`/`:58` 注释指向它 | 22.8K |
| [`voice/Audio8接入与声音中心.md`](voice-desktop/voice/Audio8接入与声音中心.md) | Audio8 TTS 接入命令与踩坑（推理服务要自己起） | 8.6K |
| [`voice/语音台词集使用说明.md`](voice-desktop/voice/语音台词集使用说明.md) | 台词集约定 | 2.4K |
| [`pet-design/DESKTOP_PET_DESIGN.md`](voice-desktop/pet-design/DESKTOP_PET_DESIGN.md) | ⭐ 桌宠 v0.2 架构。**URL 契约**：`main.py` 挂 `/docs/DESKTOP_PET_DESIGN.md`，`desktop-pet.js:140` 打开 —— **磁盘路径可动，URL 不可动** | 9.0K |

### qq/（2 份）

| 文件 | 性质 | token |
|---|---|---|
| [`QQ语音回复方案.md`](qq/QQ语音回复方案.md) | OneBot v11 / NapCat 语音链路（P0 已实施 / P1–P2 未做） | 6.1K |
| [`CHRONICLE.md`](qq/CHRONICLE.md) | 历史编年史 1 条 | 0.3K |

### frontend/（5 份）—— 现行默认前端 `frontend-v3/` 的实作记录与审查

| 文件 | 性质 | token |
|---|---|---|
| [`11-前端审查报告_20261219.md`](frontend/11-前端审查报告_20261219.md) | ⭐ **审查报告 + 分级优化方案**：7 处 P1（流式空白归一化损坏内容、人设编辑丢稿、舞台资源泄漏、无 ErrorBoundary、源码未入库）、18 处 P2、四阶段方案；**要改 v3 代码先看这份**；执行记录在 §5 | 7.2K |
| [`10-细节打磨_20261217.md`](frontend/10-细节打磨_20261217.md) | ⭐ **细节层**：`polish.css` —— 直角化、1px 铜下划线 tab、hover 右移、列表双竖线、四角菱形、入场 440~480ms；QA 全绿 | 3.4K |
| [`09-多造型舞台_20261217.md`](frontend/09-多造型舞台_20261217.md) | ⭐ **多造型**：三套 Live2D 立绘 + 三只 Spine 小人；造型衣橱、动态神情/动作菜单、造型持久化与容错；qa-looks 32 项 | 6.1K |
| [`08-官网风格改版_20261217.md`](frontend/08-官网风格改版_20261217.md) | ⭐ V3 视觉改版：1999 官网实测拆解 → `theme-1999.css` + `SceneCursor.tsx`；字体回退踩坑 | 4.7K |
| [`07-v3体验优化_20261217.md`](frontend/07-v3体验优化_20261217.md) | ⭐ V3 体验优化：流式主线程 −89%、a11y 行为化、分包与抽屉懒加载、竞态修复 | 8.1K |

> 原 `frontend/README.md`、`01–06`、`99` 是**旧 `frontend/` 页面的重构计划**（待开工、从未实施），2026-12-17 随旧线归档。

### refactor-2026/（6 份）—— 仍被引用的性能结论

| 文件 | 性质 | token |
|---|---|---|
| [`数学优化空间推导_2026-12-05.md`](refactor-2026/数学优化空间推导_2026-12-05.md) | 检索链路数学优化：已实施等价变换 + 否定结论 + 剩余瓶颈（p50 口径警告） | 13.0K |
| [`极限优化与不变量证明_2026-12-10.md`](refactor-2026/极限优化与不变量证明_2026-12-10.md) | 被证明并落地的等价变换、被证伪的方向、真实瓶颈 | 10.7K |
| [`图RAG-vs-向量RAG-实测结论_2026-11-15.md`](refactor-2026/图RAG-vs-向量RAG-实测结论_2026-11-15.md) | 339 题实测：纯图 R@3 0.445 vs 纯向量 0.752 → 「给图 RAG 补向量路」的主证据 | 2.5K |
| [`RAG结构与注入逻辑审查_20261221.md`](refactor-2026/RAG结构与注入逻辑审查_20261221.md) | 检索完备性 + 注入层不变量审查（eff 分写回、预算改 continue、向量兜底 numpy 化） | 2.2K |
| [`RAG数学审查_向量通道上线_20261221.md`](refactor-2026/RAG数学审查_向量通道上线_20261221.md) | 纯数学找突破口：RRF 融合分被丢弃 → 排序改融合分 + 启动向量通道；339 条 43→206 / 338 | 4.2K |
| [`RAG数学审查_lex通道与grade证伪_20261222.md`](refactor-2026/RAG数学审查_lex通道与grade证伪_20261222.md) | 词面 lex 通道上线（206→303 / 89.6%）+ **grade 在场重排被证伪**（填别名 206→50，不要修） | 3.3K |

## 不在 `docs/` 但属于文档体系（有意保留原位）

| 路径 | 原因 |
|---|---|
| `PROJECT_MAP.md`（仓库根） | 文件级索引：目录/源码/脚本/测试地图 + 常见任务入口速查 |
| `frontend-v3/README.md` | 默认前端的实作说明（结构、配色、QA 脚本、验收读数） |
| `frontend-v4/README.md` | 审美原型「浮窗手记」（挂 `/v4/`，不改默认前端）的设计说明 |
| `frontend-v2/README.md`、`desktop/CHANGES.md`、`src/roleplay/core/settings/README.md` | 上一代前端 / 桌宠变更记录 / 配置域视图（**均属存量**，未归档） |
| `README.md`（仓库根） | 项目总览与快速开始 |
| `backups/docs-20261217-pre-compress/` | 本次归档的 56 份原文 + `_inventory_20261217.tsv`（尺寸/SHA-16） |
| `data/compendium_rag/repairs_v*/**.md`、`data/compendium_rag/reports/**` | 带 **SHA-16 冻结锁**的证据链（`.gitattributes` 声明 `-text`），不是手写文档 |
| `deliverables/qa_reports/`、`deliverables/frontend-v3/` | QA 报告与截图（`looks-report.json` 等） |

> ⚠️ `src/roleplay/core/settings/README.md` 里有 1 条悬空链接（`docs/refactor-2026/涉及面总图_v1_2026-11-13.md`
> 已于 12-17 归档）；该文件**未修改**，因为它在 `src/`（改它要过分层守卫），且属存量注释。
> 原报告在 `backups/docs-20261217-pre-compress/refactor-2026/`。

## token 列怎么来的

**实测**：用本仓 `models/bge-reranker-v2-m3/tokenizer.json`（XLM-R 分词器，对中文/英文同一把尺）
数了每份文档 `len(tok.encode(text).ids)`，取整到 0.1K。2026-12-22 重算过一遍：
旧的 31 行数字是 12-17 清理时的**估算**（普遍偏低 1.3–1.7×，等价于按「字数」拍的），
本轮已全部替换为实测值，合计 **24.6 万 token**（旧「18.6 万」= 估算）。
复算命令（只读，不改文件）：

```python
from tokenizers import Tokenizer
tok = Tokenizer.from_file("models/bge-reranker-v2-m3/tokenizer.json")
print(len(tok.encode(open("docs/<path>", encoding="utf-8").read()).ids))
```

⚠️ 注意：分词器不同数字会差 ±15%（XLM-R 对中文偏碎）；换尺子要整列重算，
**不要混用**两把尺的读数。

## 维护纪律

- **新的一次性报告写完就蒸馏**：结论进对应 `CHRONICLE.md`（带日期、来源路径、SHA-16、要点），原文归档。
- **只有仍在生效的**（基线 / 规范 / 在途计划 / 被代码读的）才留独立文件。
- **删文档前先 `git grep --fixed-strings <文件名>`**（含 `tests/` `scripts/` `src/`）；本仓历史上有多份「被脚本读正文」的文档。
- 删除一律先整树复制到 `backups/docs-<日期>-pre-compress/` 并写 `_inventory_<日期>.tsv`，再写 `docs/CLEANUP_<日期>.md` 台账。
- 日志类：`logs/` 可清；`backups/` 属归档，**不要随手删**。
- **数字不要手抄**：图谱实体/边、块数这类会变的量，写之前去 `data/` 实测（或看 `CHRONICLE.md` 的日期 + 出处）；
  2026-12-22 的这次整理就发现 4 份文档还停在 12-21 重建前的 7033/27110/3695。

## 2026-12-22 文档梳理（只改数字/口径，不删文件）

> 目的：把 12-21 图谱增量重建、12-22 脚本清理、12-22 git push 之后**已经不对的陈述**改正。
> **没有删任何文档**，`docs/` 仍是 31 份。

**实测得到的真值**（写进文档的依据）：

| 量 | 旧（12-20 前） | 新（12-22 实测） |
|---|---|---|
| compendium 图谱 | 7,033 实体 / 27,110 边，指纹 `14daf1bbfa407388` | **22,855 / 59,272**，指纹 `1140141905505d5c` |
| compendium 块 | 3,695 | **5,280**（221 章） |
| plot 图谱 | 10,406 / 7,582 | **14,931 / 23,345**（14,247 块） |
| lore 图谱 / lore 库 | 3,846 / 3,608；472 块 | 同（未变）；`events` 6 → **14 块** |
| `scripts/` | 549 文件 | **156**（28 .py 顶层） |
| `tests/` | 56 + 12 | **76 + 14 + 16(property)** = 106 |
| 文档 token 合计 | 18.6 万（估算） | **24.6 万**（XLM-R 实测） |
| git 状态 | 本地领先 143 | **已推** `origin/refactor/baseline` @ `ca67f37` |

**改了哪 8 份**（全是「陈述过期」而不是「内容错」）：

| 文件 | 改了什么 |
|---|---|
| `docs/README.md`（本文件） | token 列**整列重算**（+方法论一节）；指纹表数字；两份计划书状态（「在途」→ 已完成 / 已部分实施）；CHRONICLE 条数；§「不在 docs 但属体系」补 `frontend-v4` 等 4 份；新增本节 |
| `PROJECT_MAP.md` | §1 顶层目录表（全表重测，删掉 3 个已不存在目录）、§2 源码地图补 11 个新模块 / 删 `plot_rerank.py`、§3 数据地图（全表重测）、§5 脚本地图（重写：409 → 28 py）、§6 测试地图（计数 + property）、§8 陷阱（GitHub 已推 / 已删目录 / 隐私文件 / 数字过期） |
| `docs/compendium-rag/architecture.md` | §6 数据工件表 → 新数字 + 历史口径注；§7.1 加「这是 10-21 当时读数」警示；4 处悬空脚本引用标「12-22 已删」 |
| `docs/compendium-rag/CHRONICLE.md` | 表头加注：旧条目里的脚本多已删、图谱数字是旧值（**正文不改**） |
| `docs/roleplay-core/RAG接口清单.md` | 附录资产表 4 行；3 处悬空脚本（`verify_rag.py` / `ingest_lore.py`）标注 + 取回命令；CLI 行 |
| `docs/roleplay-core/architecture/ARCHITECTURE.md` | 「脚本」两行：删掉的脚本名换现存 + 取回命令 |
| `docs/plot-graph-rag/CHRONICLE.md` | 表头加注（旧脚本名多已删） |
| `docs/BRANCHES.md` | 加「当前远端状态」表（SHA 全登记）+ 标签 |

**体检脚本（临时，跑完可删）**：内链 44/44 有效（唯一 1 条悬空在 `src/roleplay/core/settings/README.md`，属 `src/` 未动）；
`docs/` 全 31 份都被本索引引用（0 漏）。**没有**新增自动化守卫——
如需防回归，可在 `tests/` 加一条「README 里 token 列 == 实测」的测试（本次未做，留下一条待办）。
