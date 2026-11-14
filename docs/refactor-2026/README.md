# 重构文档索引（`docs/refactor-2026/`）

> 更新日期：2026-11-14
> 用途：这 5 份文档加起来约 2400 行。**别按顺序全读**——按下面的顺序读你此刻需要的那份。
> 本文所有进度数字都是跑出来的（命令见文末「复现」），不是估的。

---

## 0. 三十秒版

| 你在想什么 | 该读哪份 | 读它的哪一节 |
|---|---|---|
| 我完全不知道这次重构要干嘛 | **重构计划书** | §0 一页纸结论 → §4 三个方案 |
| 我要动手了，先搞清楚会牵连到谁 | **涉及面总图** ⭐ | §5 动作×波及 → §7 地雷清单 |
| 我要改语音 | **语音 Audio8 专项** | §3 目标架构 → §4 改造顺序 |
| 我要改前端 | **前端-模块化报告** | §1 结论 → §3 硬约束 → §4 技术发现 |
| 前端为什么这么改 | **前端-现状依赖图** | §0 一句话结论 |
| 现在做到哪了 | **本文 §2 进度表** | —— |
| **图 RAG 到底值不值得用** | **图RAG-vs-向量RAG-实测结论** ⭐ | §0 一句话结论 |

⭐ 如果只读一份，读**涉及面总图**。它把另外两份里"已被实测推翻的判断"都更正了，
且 §5/§7 是施工时真正照着做的那两张表。

---

## 1. 五份文档分别是什么

### 1.1 `重构计划书_v1_2026-11-13.md`（652 行）
**定位**：最初的全面方案。三方案对比、目标架构、分 6 个阶段的施工计划、9 个待拍板决策点。

**读之前必须知道**：文件开头自己挂了黄牌——部分判断已被后续实测推翻（不存在
循环依赖、配置不是"206 个扁平字段要精简"、漏算了 441 个脚本）。**不要拿它的
数字当天条**，数字以涉及面总图为准。

**仍然有效的部分**：§4 三方案对比（选型的思考过程）、§7 阶段划分（虽然顺序被
涉及面总图 §11 重排过）、§8 风险清单。

---

### 1.2 `涉及面总图_v1_2026-11-13.md`（379 行）⭐ **最重要**
**定位**：施工手册。全部数据 AST 实算。回答"动这里会牵到哪里"。

**为什么最重要**：它是唯一一份**自我更正**过的文档（§0 直接列出前两轮说错的三件事），
且 §11 按实测波及面重排了施工顺序，与原计划书不同。

**施工时真正照做的两张表**：
- **§5 每个重构动作 × 波及清单**：动作 A–H 逐条给出直接波及模块数、间接触发点、风险等级。
- **§7 地雷清单**：12 条具体地雷，每条带位置与触发条件。例如「74 处
  `getattr(settings,"x",default)` 会在字段改名后**静默返回默认值**，不报错」——
  这类问题不看清单绝对想不到。

**另外几节值得单独看**：§6 不能动的硬约束（改了必坏）、§8 大块头排名
（`plot_graph.py` 的 1425 行类比 orchestrator 还大，且**必须排除在本轮之外**）、
§9 进程级状态清单、§10 重复与重叠。

---

### 1.3 `语音-Audio8-专项_v1_2026-11-13.md`（385 行）
**定位**：主计划书**阶段 4 的替换版**。触发原因是确认生产走 Audio8 单引擎，
推翻了原计划"多引擎抽象 / 句子级流式"两条判断。

**核心约束**：Audio8 是 **6GB 显存、单并发**。并发就是 OOM，所以队列不是优化项
而是正确性要求。§5「不建议做的事」和 §6「一个可能反直觉的建议」值得先看。

---

### 1.4 `前端-模块化报告.md`（328 行）
**定位**：`frontend/**` 的模块化结果报告。用户已拍板：保持原生 JS、不引构建工具。

**看什么**：§2 拆分对照表（旧文件 → 新模块）、§3 三个必须保留的硬约束、
§5 端点清单（**全部路径未改**，可逐条核对）、§7 遗留风险、§8 可复现的验证方式。

---

### 1.5 `前端-现状依赖图.md`（260 行）
**定位**：前端**改造前**的实测快照，用 Chrome headless + CDP 抓真实运行时错误。

**它不是进度文档**，是"改造前长什么样"的证据留存。配合 1.4 一起看，
能对照出改了什么、为什么值得改。

---

## 2. 当前进度表（2026-11-14 实测）

### 2.1 验收数字

| 指标 | 基线 | 当前 | 状态 |
|---|---|---|---|
| `pytest` 通过 | 1593 | **1825 passed / 8 skipped** | ✅ 只增不减 |
| `check_layers` 违规 | 24 | **17** | ✅ 只降不升 |
| 包名 / `roleplay.main:app` / src-layout | — | 未改 | ✅ |
| 既有 API 路由路径 | — | 未改 | ✅ |
| `Settings` env 名（`ROLEPLAY_`）/ `get_settings()` | — | 未改 | ✅ |
| `core/types.py` 已定类型形状 | — | 未改 | ✅ |

`check_layers` 17 处的构成：`api-no-deep-internals` 15 / `models-no-upper` 1 /
`rag-no-domain` 1。（`knowledge-no-infra` 已从 7 处清到 0。）

复现：
```powershell
$env:PYTHONPATH="src"; $env:PYTHONIOENCODING="utf-8"
.venv\Scripts\python.exe -X utf8 -m pytest -q            # 约 390 秒
.venv\Scripts\python.exe -X utf8 scripts/check_layers.py
```

### 2.2 已完成模块

| 波次 | 模块 | 产出 | 关键约束 |
|---|---|---|---|
| **1** | `core/types.py` | `RetrievedChunk` / `VectorStore`(ABC) / `VectorStorePort` / `RetrieverPort` / `RetrievalResult` / `RetrievalTraceEntry` / `RetrievalContext` | 解耦地基，**形状不能再改** |
| **1** | `core/settings/` | 7 个 frozen 域视图（`settings.<domain>`），220 字段无遗漏 | 纯切片：每次现取、不缓存，新旧写法永远等价 |
| **1·3** | `core/voice/` | settings/router/queue/pipeline/cache/engines + service/stt/tts/profiles/clip_store | 单并发语义；队列是正确性要求 |
| **2** | `core/knowledge/` | `ports.py`(ChannelDescriptor) + `channels/`(base, lore_vector, plot_graph, lore_graph, compendium, web) + `registry.py` | 通道可热切换，落盘 `data/knowledge/channels.json` |
| **2** | `api/knowledge.py` | `GET` / `PUT /api/knowledge/channels` | 路径为**新增**，未改既有路由 |
| **2** | 前端 | `js/core/{api,events,state,dom}.js` + `js/domains/{chat,llm,knowledge,voice}/` | 保持原生 JS、无构建工具 |
| **收口** | 两份 `relation_vocab` | 等价性测试（19 例）+ vendor 清单自洽 | 见 §3.1 |
| **收口** | `api/voice.py` / `document_ingest.py` | 危险路径测试（16 + 31 例） | 见 §3.2 |

### 2.3 对应到「涉及面总图 §11」的施工顺序

| §11 顺序 | 动作 | 状态 |
|---|---|---|
| 0a | 补零测试模块的最小测试 | ✅ `api/voice`、`document_ingest`、`api/knowledge`（含 14 条路由级验收）、`voice_center` 均已覆盖 |
| 2 | 配置归属迁移 | 🟡 视图层完成（7 域 220 字段），字段归属迁移未动 |
| 3 | 语音域 | ✅ 基本完成 |
| 5 | 知识库拆域（除 plot_graph） | ✅ 通道抽象+注册表+热切换已完成并接入编排器；`plot_graph` 按计划只包装不搬内部 |
| 6 | 合并 `relation_vocab` | ✅ 已收口（**改为"机器强制等价"**，见 §3.1） |
| — | `plot_graph.py` 内部重构 | ⛔ 明确不在本轮 |

---

## 3. 收口阶段的两个判断（都推翻了原计划）

这一节是给"读了旧文档以为要那么做"的人看的。

### 3.1 两份 `relation_vocab` **没有**合并成单一真源

原计划（涉及面总图 §5 动作 F、§11 顺序 6）是"合并两份词表"。**实测后发现
三条合并路径都不可行**：

| 方案 | 结果 |
|---|---|
| 真源放 `roleplay.core.shared`，compendium 侧 re-export | ❌ 被 `tests/compendium_rag/test_independence.py::test_no_roleplay_imports` **结构性阻断**：它 AST 扫描 `src/compendium_rag/**/*.py`，断言零 `roleplay.*` 导入。compendium 的独立性是既有硬约束且有测试守护。 |
| 真源放 compendium，roleplay 侧 re-export | ❌ app 启动 ~1300ms → ~1400ms（**+11%**），并把 numpy 与 12 个 compendium 子模块拉进每次启动与每个测试会话。为一个只用 `re` 的词表引入整条 RAG 栈，依赖方向也错。 |
| 任一侧改 `from … import *` shim | ❌ `scripts/compendium_rag_vocab_drift.py` 靠 AST 静态求值取常量，shim 后取不到，直接判 `UNREADABLE`（退出码 2），现有工具失效。 |

而且 **D1 裁决已记录在 `src/compendium_rag/relation_vocab.vendor.json`**
（`byte_identical: true` + 双向 sha256 + `source_commit`），说明这不是无意重复，
是有记录的架构决定。

**实际做法**：保留两份副本，把"改词表要两边一起改"从**人的记忆**换成**测试的失败**。
`tests/test_relation_vocab_parity.py` 从四个层面钉住等价：结构（27 个导出深比较，
含私有常量与正则 flags）、行为（26 条样本比对 `classify_relation` 输出与原因码）、
指纹（规范化序列化 SHA-256 恒定）、vendor 清单自洽（清单里的 sha256 必须等于
两个真实文件的实际 sha256）。

**变异验证**：只改一侧 `MAX_RELATION_LEN` → 3 个层面同时红；两边同步改 → 等价断言
保持绿，只提示 digest 与清单需更新。即**不阻挡正当改词表，只在"忘了同步"时拦**。

> 改词表四步流程写在 `tests/test_relation_vocab_parity.py` 的 docstring 里：
> ① 改上游 ② 复制到 vendor ③ 更新清单两个 sha256 ④ 按提示更新 `GOLDEN_DIGEST`。

### 3.2 零测试的大文件按"危险路径"补测，不追覆盖率

`api/voice.py`（167 行）和 `core/knowledge/document_ingest.py`（384 行）此前
零直接测试。补测时**没有**去追覆盖率数字，而是只覆盖真正会出事的路径：

- **`api/voice.py`**（16 例）：25MB 上传上限（内存 DoS 防线，分块累加即中止）、
  0/<32 字节空音频、错误码映射（队列满→429 而非 503）、以及**所有异常路径都断言
  不回传内部字符串**。变异验证：去掉 `http_status_for` 或放大 25MB 上限，对应用例
  确实失败。
- **`document_ingest.py`**（31 例）：任意文件读（`../`、绝对路径越界）、SSRF
  （空白名单、仅 https、host 精确匹配、`169.254.169.254` 等私有地址、
  **被拒时 `_fetch_text` 一次都没被调用**——顺序即安全属性）、SQL 注入
  （非 SELECT、多语句、非法表名、`mode=ro` 只读）。变异验证：去掉
  `safe_local_path` 或把 SQLite 改可写，对应用例确实失败。

写这些测试时实测发现三处"代码实际行为和文档/直觉不一致"，已照实钉住并在
测试 docstring 里说明（多语句注入的拒绝来自 sqlite3 驱动而非自己的校验；
`preprocess_text` 的制表符最终被压成空格；`lore_namespace("///")` 得 `lore__`
而非 `default`）。

---

## 4. 建议的阅读路径

**第一次接触这个项目**：
```
本文 → 重构计划书 §0（一页纸）→ 涉及面总图 §0 + §5 + §7 → 涉及面总图 §11（施工顺序）
```

**准备动手改某个模块**：
```
涉及面总图 §5（查该动作波及面）→ §7（查有没有地雷）→ §6（查硬约束）
  → 该模块的专项文档（语音/前端）→ 本文 §2.2（看已完成的部分，别重复造）
```

**只想确认能不能提交**：
```
本文 §2.1 验收数字 → 跑复现命令
```

---

## 5. 复现

```powershell
# 全量测试（约 200 秒）
$env:PYTHONPATH="src"; $env:PYTHONIOENCODING="utf-8"
.venv\Scripts\python.exe -X utf8 -m pytest -q

# 架构守卫（应为 17 处 / 基线 24）
.venv\Scripts\python.exe -X utf8 scripts/check_layers.py

# 只跑本次收口新增的测试
.venv\Scripts\python.exe -X utf8 -m pytest tests/test_relation_vocab_parity.py `
  tests/test_api_voice.py tests/test_document_ingest.py -q

# 词表漂移独立复核（只读报告，不自动改）
.venv\Scripts\python.exe -X utf8 scripts/compendium_rag_vocab_drift.py
```

---

## 6. 相关文件（不在本目录）

| 文件 | 位置 | 说明 |
|---|---|---|
| `scripts/audit_coupling.py` / `audit_coupling_pass2.py` | `scripts/` | 生成「涉及面总图」全部数字的两个 AST 脚本。改完代码可重跑核对。 |
| `耦合审计原始数据.md` / `耦合审计原始数据2.md` | **本目录** | 上面两个脚本的输出快照（原始数据，总图是它们的人读版）。 |
