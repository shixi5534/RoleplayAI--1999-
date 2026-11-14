# RoleplayAI 项目审计 + GitHub 同类项目功能对标

> 审计日期：2026-10-24 · 环境：Windows / Python 3.13 / PowerShell
> 方法：全部结论来自本机实测（命令输出、`git` 查询、真实跑完整测试套件），
> 不采信仓库文档里的自述数字；GitHub 项目数据来自 `img.shields.io` 实时 star 数与各项目官方文档。
> 本文替代此前 `deliverables/qa_reports/` 的结论（那批报告是 2026-09-29 的，已被修复并已过时）。

---

## 第一部分 · 项目审计

### 1.1 定位

一个**中文角色扮演 AI 的单体全栈工程**：FastAPI 后端 + 原生 JS 前端 + Electron 桌宠壳 + QQ 渠道，
核心卖点是「角色卡 + 情感编排 + 三层 RAG（lore 向量 / 剧情图谱 / 正典图谱）+ Live2D 表现层 + 原声语音」。

### 1.2 规模的实测数字

| 部分 | 文件数 | 行数 |
|---|---|---|
| `src/roleplay/`（主应用） | 92 个 .py | 23,188 |
| `src/compendium_rag/`（图谱 RAG 子系统） | 14 个 .py | 4,323 |
| `tests/` | 57 个 `test_*.py` | 15,692 |
| `scripts/` | **406 个 .py** | **90,751** |
| `frontend/`（js + html，不含 assets/lib） | 15 个 js + 6 个 html | 13,090 |
| `desktop/src/` | — | 1,532 |

**第一个结构性问题：`scripts/` 有 90,751 行，是 `src/`（27,511 行）的 3.3 倍、测试的 5.8 倍。**
这些是历史评测/一次性分析脚本（`cbi_*`、`_p3_*`、`_rank_*`、`_decide_*` 等），
它们和 `src/` 共享数据契约、被测试引用、被文档按行号写死引用。
这不是"临时文件"，而是一层**无接口、无所有权、无清理机制的影子代码库**——项目里最重的技术债。

磁盘占用（含被 gitignore 的本地资产）：

```
data          1,427.8 MB      models        5,687.5 MB
vendor        1,005.1 MB      desktop         561.4 MB
scratch_r12     277.0 MB      frontend         44.9 MB
assets-src       22.3 MB      src               3.4 MB
```

`models/` 5.7 GB 是 bge-m3 / bge-reranker / whisper 本地模型，`data/` 1.4 GB 是剧情语料与图谱工件，
`vendor/` 1 GB。这些都在 `.gitignore` 里（`vendor/` tracked=0、`scratch_r12/` tracked=0），处理得当。

但 **`data/` 有 7,833 个文件被 git 跟踪**（全仓 tracked 共 8,890）——88% 的仓库内容是数据，
`.git` 已达 124 MB，而且 `data/compendium_rag/reports/` 下的评测报告是**测试断言的读取对象**
（改报告正文会让 `cbi_acceptance_audit.py` 判 FAIL），数据与代码耦合到了文档层面。

### 1.3 架构质量（这是项目最强的一面）

Clean Architecture 落地得比绝大多数同类业余项目扎实：

- **端口/适配器真实存在**：`LLMPort` / `EmotionPort` / `VectorStore` 是抽象，
  `mock` / `openai_like` / `inmemory` / `chroma` 是可替换实现，靠配置切换（`ROLEPLAY_LLM_PROVIDER`）。
- **渠道隔离**：`channels/qq_onebot.py` 零业务逻辑，Web 与 QQ 共用同一个 `ChatOrchestrator` 大脑。
- **`compendium_rag` 的依赖方向被硬约束**（架构文档 §1 明文）：不 import `roleplay.*`，`roleplay` 可反向依赖；
  零第三方图库（纯 dict + JSON，不用 networkx/neo4j）；每条边强制携带 `chunk_ids` + `evidence` 可溯源。
  这是**正确的、可验证的架构纪律**，不是口号。
- **安全工具层存在且写得对**：`core/knowledge/security_utils.py` 用正向 allowlist + 解析后私有 IP 拦截
  防 SSRF（含 `169.254.169.254` 云元数据、IPv6 ULA），`safe_local_path` 用 `realpath` 收敛防穿越。
  这是按 OWASP 写的，不是抄个正则。
- **CORS 通配与 credentials 的非法组合被显式处理**（`main.py:34` 的注释与实现一致）。

### 1.4 测试现状（我自己跑的，不是文档里的数字）

```
.\.venv\Scripts\python.exe -m pytest tests -q -p no:cacheprovider -p _qa_tmpfix
=> 1 failed, 1492 passed, 8 skipped in 189.77s
```

唯一失败的 `test_plotrag_m0_verification.py::test_default_invocation_returns_zero`
是**沙箱环境缺陷**：它要写 `data/knowledge/_audit/full_issues.jsonl`，被 DSH 文件沙箱拒绝（`PermissionError [Errno 13]`），
断言的是子进程 returncode==0。**不是产品 bug。**

对比 `deliverables/qa_reports/07-FIX-REPORT.md` 记录的 1,367 passed → 现在 1,492，测试仍在增长。

**这个套件的真实性值得单独肯定**：历史 QA 报告自己承认了一个教科书级盲区——
`ChatOrchestrator` 曾完全忽略构造函数注入的 LLM，而测试注入的 `MockLLMProvider` 与全局 mock 同类，
所以**套件近全绿也发现不了**，掩盖了会把内存吃到 7.3 GB 的会话历史指数膨胀缺陷。
该缺陷现已修复（`orchestrator.py` 新增 `_resolve_llm`，我已复核代码存在），并补了带回溯断言的回归测试。
**能自己找出"测试为什么骗了自己"的项目，比测试数量多的项目稀有。**

但测试体系仍有三个硬缺口：
1. **没有覆盖率统计**（无 `coverage` / `pytest-cov` 配置）。
2. **没有超时保护**（未装 `pytest-timeout`），套件含真发网络请求和跑真实语料的用例，跑满 3 分钟以上。
3. **前端/桌面只有 `node --check` 语法检查**，零行为测试（无 vitest/playwright）。

### 1.5 CI / 工程规范：基本为零

| 项 | 状态 |
|---|---|
| `.github/` | **不存在** —— 无 CI、无 PR 模板、无 issue 模板 |
| ruff / mypy / black 配置 | **不存在**（`pyproject.toml` 只有 `[tool.pytest.ini_options]`） |
| LICENSE 文件 | **不存在**（`desktop/package.json` 写了 `"license": "MIT"`，但仓库根没有许可文件 → 法律上是 all rights reserved） |
| Dockerfile / 部署配置 | **不存在** |
| pre-commit | 不存在 |

`pyproject.toml` 里的依赖固定得很好（`fastapi==0.115.6`、`pydantic==2.10.3`、`uvicorn==0.51.0` 全 pin），
`numpy` 从 extras 提到基线依赖的注释也把踩坑原因写清楚了——说明作者有工程意识，
但**只做到了"自己能跑"，没做到"别人能验"**。

### 1.6 安全问题（按严重度排序）

**P0 — 全站零鉴权。** `middleware.py` / `main.py` / `api/deps.py` 里
`Authorization` / `api_key` / `Bearer` **一次都没出现**（实测 grep 0 命中）。
`/api/llm_config/*`（读写 API Key、切换模型）、`/api/characters/*`（增删角色）、
`/api/knowledge/*`（写入知识库）、`/api/desktop_pet/launch`（**拉起进程**）全部裸奔。
对 `127.0.0.1` 本地绑定尚可接受，但：

**P0 — `POST /api/desktop-pet/launch` 是一个无鉴权的进程拉起接口。**
它只校验 `request.client.host` 是否回环（`_is_loopback`），然后 `subprocess` 启动 Electron。
`client.host` 判断挡得住外部 IP，**挡不住 CSRF**——恶意网页用 `fetch('http://127.0.0.1:8000/api/desktop-pet/launch', {method:'POST', mode:'no-cors'})`
就能触发（POST + 无自定义头 = 简单请求，不发 preflight），而默认 `cors_origins="*"` 让响应也没被阻止。
危害是拉起本地 Electron 窗口（不是任意命令执行，`_electron_command` 只返回固定路径），
但**这是把"网页能启动本地二进制"做成了一等公民**，任何同机浏览器访问的页面都可以。

**P1 — `cors_origins: str = "*"` 是默认值。** `main.py` 的处理本身正确（`*` 时强制 `credentials=False`），
但默认开着通配，且没有任何启动期警告。生产环境必须显式收紧，而项目没有"生产模式"这个概念。

**P1 — `.env` 里的 API Key 明文落盘。** `.env` 未被 git 跟踪（`.gitignore:32` 正确），
但根目录躺着 `.env`、`.env.bak-20261023-preA`、`.env.env.bak.20260831_232917` 三份备份——
备份文件不在 `.gitignore` 的精确覆盖里（`.env.*.bak*` 只匹配 `xxx.env.bak` 形态，`preA` 后缀的匹配情况需逐项确认），
存在误提交风险。

**P2 — 限流是单进程内存实现**（`ratelimit.py` 自述），60 次/分钟/IP，
换 uvicorn 多 worker 即失效，也没有对多 worker 的警告。

**做对的地方**：SSRF 防护、路径穿越防护、安全响应头、限流存在本身，
以及 `desktop_pet.py` 特意注释说明"不使用 `cmd /c npm start` 而直接定位 electron.exe 以避免批处理控制台"——
这类细节说明作者是踩过坑的人。

### 1.7 已知的功能缺口（来自代码，不是猜的）

| 缺口 | 证据 |
|---|---|
| **无 MCP / 无 function calling** | `git grep "mcp\|function_call\|tools=" -- src` → **0 命中** |
| **无视觉输入** | `image_url` 在 `src/` **0 命中**；无多模态消息构造 |
| **无群聊 / 多角色同场** | `group_chat` / `multi_character` **0 命中** |
| **Character Card V2 只实现了子集** | 无 `alternate_greetings`、无 `creator`、无 `character_version`、无 `tags`、无 PNG 内嵌卡导入（`PIL`/`PngImagePlugin` 0 命中）。有 `character_book`（lorebook 关键词触发，`character_card.py:307` 真实实现） |
| **无语音打断（barge-in）** | `voice/` 下只有 `stt.py` / `tts.py` / `voice_reply.py` / `clip_store.py`，无 VAD 层 |
| **无 3D / VRM** | 只有 `pixi-live2d-display-cubism4` |
| **检索四缺口 G1–G4 已定稿未实施** | `docs/compendium-rag/检索四缺口修复计划_v10_2026-10-21.md` 状态栏自述"已定稿、未实施" |

关于 **G4（PPR 的 dangling 质量均摊错误）**：文档里的实测很硬——
图 `7033 实体 / 27110 边`，`build_adjacency` 产出 5900 节点，其中 **1133 个孤立节点**；
单孤立种子 PPR 后**全部 27110 条边 `sc>0`**，于是 top-30 裁剪变成"全图随机抽取"，
`graph_channel` 产出 **91 个无关块**。修正后同种子应得 0 条边、0 个块。
这是**项目里唯一有实测收益的检索修复，且尚未做**。

### 1.8 RAG 的实际水平（据实读数，别被"RAG"两个字骗了）

`compendium_rag` 是项目的技术核心，也是它区别于所有同类项目的地方：

- 图：7,033 实体 / 27,110 边 / 3,695 块（剧情更新至 3.8，151 章 / 115,823 轮）
- 检索：实体链接 → 四通道（lex / vector / mention / graph-PPR）→ RRF 融合 → 窗口规划
- 评测：**`hit@6 = 0.857143`（answerable, n=196）、`MRR = 0.662245`**；`graph_only` 模式 hit@6 0.806
- 向量：bge-m3 1024 维，本地 Ollama
- 关系词表：77 个 canonical 关系 + 8,313 个自由谓语的归组 sidecar（边覆盖 0.8545）
- 成本控制：内容哈希幂等缓存，`NORMALIZER_VERSION=n2` / `PROMPT_VERSION=v3`，重建无云成本

**这是真实的、可复现的、有基线锁的评测体系**（`baseline/BASELINE_v7_20260928.md`），
比绝大多数 GitHub 上的"RAG 项目"只有 demo 没有指标要强一个量级。
文档甚至诚实到写"G3 是契约正确性修复，当前召回收益 ≈ 0。不得宣称任何召回/性能提升"——
这种自我否定在开源项目里极其罕见。

**但**：`hit@6=0.857` 是在 **206 条选题的 196 条 answerable 子集**上测的，
且是**本项目自己出的题、自己定的判分尺子**（`判分尺子_CBI统一rubric_v2.md`）。
它证明了"检索在自建测试集上能用"，**没有证明"跨领域通用"**。对标 LightRAG / Graphiti 时要注意这个口径差异。

---

## 第二部分 · GitHub 功能对标

> star 数为 2026-10-24 通过 `img.shields.io/github/stars/<repo>` 实时取得。

### 2.1 对手清单（按可比性排序，不按 star 排）

| 类别 | 项目 | Star | 与本项目的关系 |
|---|---|---|---|
| **AI 伴侣/VTuber 全栈** | [moeru-ai/airi](https://github.com/moeru-ai/airi) | **51k** | 最直接竞品：Live2D+VRM+语音+角色卡+桌宠+MCP |
| | [Open-LLM-VTuber](https://github.com/Open-LLM-VTuber/Open-LLM-VTuber) | **14k** | 最直接竞品：语音伴侣+视觉+MCP+直播+桌宠 |
| | [xszyou/Fay](https://github.com/xszyou/Fay) | **14k** | 数字人框架，国内同赛道 |
| **角色扮演前端** | [SillyTavern/SillyTavern](https://github.com/SillyTavern/SillyTavern) | **35k** | 角色卡/World Info/群聊的事实标准 |
| **LLM 桌面客户端** | [CherryHQ/cherry-studio](https://github.com/CherryHQ/cherry-studio) | **53k** | 多 provider + MCP + 知识库的客户端标杆 |
| **IM 渠道** | [zhayujie/chatgpt-on-wechat](https://github.com/zhayujie/chatgpt-on-wechat) | **48k** | QQ/微信/飞书渠道 + 插件的标杆 |
| **图谱 RAG** | [HKUDS/LightRAG](https://github.com/HKUDS/LightRAG) | **40k** | `compendium_rag` 的直接对标 |
| | [getzep/graphiti](https://github.com/getzep/graphiti) | **32k** | 双时态知识图谱记忆 |
| **记忆层** | [mem0ai/mem0](https://github.com/mem0ai/mem0) | **68k** | extract-and-update 记忆 |
| | [letta-ai/letta](https://github.com/letta-ai/letta) | **25k** | MemGPT / 有状态 agent |
| | [agiresearch/A-mem](https://github.com/agiresearch/A-mem) | 1.2k | agentic memory + Zettelkasten 链接 |
| **语音基建** | [k2-fsa/sherpa-onnx](https://github.com/k2-fsa/sherpa-onnx) | **15k** | 离线 ASR/TTS |
| | [FunAudioLLM/CosyVoice](https://github.com/FunAudioLLM/CosyVoice) | **24k** | 声音克隆 TTS |

### 2.2 功能矩阵（★=本项目有且实现扎实 ◐=有但残缺 ○=没有）

| 功能 | 本项目 | AIRI 51k | Open-LLM-VTuber 14k | SillyTavern 35k | Cherry Studio 53k | chatgpt-on-wechat 48k |
|---|---|---|---|---|---|---|
| LLM 多 provider 可切换 | ★ mock/openai/deepseek/ollama，运行时可切+连通性测试 | ★ OpenAI/OpenRouter/DeepSeek/Ollama/Qwen/Gemini/Claude | ★ 11+ 家 | ★ 极多 | ★ 极多 | ★ |
| **MCP / 工具调用** | **○ 0 命中** | ★ plugin-sdk + MCP | ★ MCP，前端实时显示工具状态 | ◐ 靠扩展 | ★ 核心卖点 | ◐ 插件式 |
| **视觉/多模态输入** | **○ `image_url` 0 命中** | ◐ 在路线图 | ★ 摄像头/录屏/截图 | ◐ 靠扩展（图像生成） | ★ | ○ |
| 角色卡 | ◐ V2 子集（无 alternate_greetings/tags/PNG 导入） | ★ | ★ 自定义 prompt + 音色克隆 | **★ 事实标准（V2 全字段 + PNG 内嵌）** | ◐ | ○ |
| **Lorebook / World Info** | ◐ `character_book` 关键词触发（`character_card.py:307`） | ◐ | ◐ | **★ World Info（业界标杆）** | ○ | ○ |
| **群聊 / 多角色** | **○ 0 命中** | ○ | ★ 多 AI 角色同场 | ★ Group chats（多 bot 房间） | ○ | ◐ |
| 长期记忆 | ★ session_memory + memory_tier + event_extractor + profile | ★ | ★ 基于 **Letta** | ★ 扩展（摘要） | ◐ | ◐ |
| **记忆写读分离 / 冲突消解** | **○** 只有抽取，无 mem0 式 update 仲裁 | ○ | ○ | ○ | ○ | ○ |
| 向量 RAG | ★ inmemory/chroma + BM25 混合 | ◐ | ◐ | ★ Data Bank | ★ 知识库 | ★ |
| **图谱 RAG / PPR** | **★★ 四通道+RRF+PPR，hit@6 0.857 有基线锁** | ○ | ○ | ○ | ○ | ○ |
| **双时态 / 时间维度** | **○** 剧情有时间轴文档，但图无 bi-temporal | ○ | ○ | ○ | ○ | ○ |
| Live2D | ★ Cubism 4 | ★ Live2D + **VRM/3D** | ★ **Cubism 5** | ◐ 扩展（表情立绘） | ○ | ○ |
| TTS | ★ edge-tts + **角色原声切片**（manifest + 双语字幕） | ★ | ★ 14 种（含 CosyVoice/GPTSoVITS） | ★ 扩展 | ◐ | ◐ |
| STT | ★ faster-whisper（88.8% 相似度实测） | ★ | ★ 7 种 | ◐ 扩展 | ○ | ◐ |
| **语音打断 barge-in** | **○ 无 VAD** | ★ | ★ 无需耳机可打断 | ○ | ○ | ○ |
| 桌宠（透明/置顶/穿透） | ★ Electron 43 + 物理 + 自主漫步 | ★ | ★ 窗口/桌宠双模式 | ○ | ○ | ○ |
| **桌面感知（OCR/截屏）** | ★ tesseract.js 截图+OCR+关键词触发 | ◐ | ★ 录屏+截图 | ○ | ○ | ○ |
| **IM 渠道** | ◐ QQ OneBot v11 / NapCat（单渠道） | ★ Discord/Telegram/Minecraft/Factorio | ★ B 站直播弹幕 | ○ | ○ | **★ 微信/QQ/飞书/钉钉 + 插件生态** |
| **插件/扩展系统** | **○**（`scripts/` 不是插件） | ★ plugin-sdk | ★ 模块化可继承 Agent | ★ STscript + 扩展商店 | ★ | ★ 插件 |
| 情感驱动表现层 | ★ 15 类情感 → Live2D 表情/动作 | ◐ | ★ 表情后端控制 | ★ 扩展 | ○ | ○ |
| 复读/出戏守卫 | ★ repetition_guard + quality_guard | ○ | ○ | ◐ | ○ | ○ |
| 自动化测试 | ★ **1,492 passed**（含 RAG 回归） | ◐ vitest | ◐ | ◐ | ◐ | ◐ |
| **RAG 评测基线锁** | **★★ BASELINE_v7 冻结 + 判分尺子 v2** | ○ | ○ | ○ | ○ | ○ |
| **CI** | **○ 无 `.github/`** | ★ | ★ | ★ | ★ | ★ |
| **LICENSE** | **○ 无文件** | ★ | ★ | ★ AGPL-3.0 | ★ | ★ |
| **Docker / 一键部署** | **○** | ◐ | ★ | ★ | ★ | ★ |
| 前端技术栈 | 原生 JS（15 模块，无框架无构建） | Vue3+TS+Vite+Pinia+UnoCSS | Vue/TS | 原生 JS | Electron+React | Python |
| 国际化 | ○ 纯中文 | ★ | ★ | ★ | ★ | ○ |

### 2.3 逐项结论

**本项目在两个维度上是真·领先，别的地方全面落后。**

#### 领先 1：图谱 RAG 的工程深度（对手全无）

LightRAG（40k）做 dual-level 检索，Graphiti（32k）做双时态图，Mem0（68k）做 extract-and-update 记忆。
**没有一家做"四通道 RRF 融合 + 个性化 PageRank + 关系谓词归组 + 逐边可溯源 + 冻结基线"这一整套。**

`compendium_rag` 里的 `predicate_grouping_v1.json`（8,313 个自由谓语归组到 77 个 canonical 关系，边覆盖 0.8545）
是**真正的脏活**——中文剧情文本抽出来的关系谓语极其发散（"凝视着/望向/看了一眼"），
把这件事工程化解决，是全仓最有价值的资产。

而且它诚实地记录了失败：G4 的 PPR dangling 错误、G3 的"收益≈0"、G2 阈值必须从本地分布（0.32–0.67，中位数 0.50）
而不是 BGE 官方推荐的 0.6 标定。**这种"我的优化没有收益"的记录，比任何 benchmark 都值钱。**

#### 领先 2：中文角色扮演的"漂移对抗"

`core_anchors`（3–5 条核心锚点每轮末尾重注入）、`emotion_strategies`（15 类情绪各自策略）、
`emotional_layers`（surface / trigger_topics / trust_signals 的防备层）、
`entity_aliases`（人工权威别名表，消解"格蕾丝/莉莉/凯拉/塞西莉都是无名者"）——
这套东西 SillyTavern 没有，AIRI 没有，Open-LLM-VTuber 没有。
**这是针对"长对话角色崩坏"这个真问题的系统性解法**，也是唯一能解释为什么要自研图谱 RAG 的理由：
先有"角色不能漂"的需求，才需要"跨100+章剧情的一致性检索"。

#### 落后 1：生态位（MCP 是 2026 年的空气）

`mcp` 在 `src/` 里 **0 命中**。而 AIRI（51k）有 plugin-sdk，Open-LLM-VTuber（14k）把 MCP 做成
"AI 可以调用外部工具，前端实时显示调用状态"，Cherry Studio（53k）整个卖点就是 MCP。
**在 2026 年，一个不能调工具的角色扮演 AI，等于一个只会说话不会做事的角色。**
这是最大的功能代差，也是最低成本能补上的（MCP 是标准协议，接进来的工作量远小于自研图谱）。

#### 落后 2：一切"非核心"的工程化

CI、LICENSE、Docker、lint、覆盖率、前端构建、国际化——**全都没有**。
这导致一个具体后果：项目 **8,890 个 tracked 文件 / 124 MB `.git` / 90,751 行 `scripts/`**，
clone 下来的人无法验证任何东西（跑测试要先手工准备 5.7 GB 模型和 `.env`），
`hit@6=0.857` 对这个世界的任何人（除了作者）都是不可复现的数字。

**对比 SillyTavern（35k）**：一个前端只做 prompt 控制的"界面"，能拿 35k star，
靠的是 V2 卡格式成为**事实标准**、World Info 成为**行业词汇**、扩展商店形成**生态**。
本项目技术含量远高于 SillyTavern 的核心，但没有一项成为标准，因为**没有一个别人能装上的分发形态**。

#### 落后 3：语音链路只到"能出声"

edge-tts（微软免费接口，非本地）+ faster-whisper，没有 VAD、没有打断、
没有声音克隆（CosyVoice 24k 和 sherpa-onnx 15k 已经把这块做到白菜价）。
**"角色原声切片 + 双语字幕"（`clip_store.py` + `frontend/assets/voice/manifest.json`）是个好点子**
——用角色原声而非合成音，这是差异化的——但只覆盖了情绪触发的固定台词，
不是"能说任意话的原声"（那需要 GPT-SoVITS / CosyVoice 级别的克隆）。

---

## 第三部分 · 该做什么（按投入产出比排序）

### P0 · 一周内能做完，直接决定项目能不能被使用

1. **加 MCP 客户端**（预计 2–3 天）。标准协议 + 现有 `core/knowledge/web_search.py` 就是第一个 MCP 工具。
   补上这个，功能代差从"一代"缩到"半代"。
2. **`POST /api/desktop-pet/launch` 加 CSRF 防护**（半小时）。
   `X-Requested-With` 自定义头要求 + 校验 `Origin` 白名单，让简单请求无法触发。
3. **补 `LICENSE`（MIT）+ `.github/workflows/ci.yml`（pytest + ruff）**（半天）。
   `desktop/package.json` 已经写了 MIT，仓库根却什么都没有，这是纯损失。
4. **实施 G4（PPR dangling 回流 teleport）**（半天 + 回归）。
   这是唯一有实测收益的检索修复，实测能把孤立种子查询的 91 个无关块降到 0。
   代码改动只有 `retriever.py:270-273` 几行。
5. **`cors_origins` 默认值改为 `127.0.0.1:8000` 并把 `*` 降级为需要显式开关**。

### P1 · 一个月量级，决定项目的技术形象

6. **把 `scripts/` 90,751 行收紧**：冻结 `scripts/`（新脚本进 `scripts/experiments/` 并加 `# FROZEN` 标记），
   把被测试/文档引用的那部分（`cbi_*`）显式登记为"契约脚本"，其余归档到 `_archive/`。
   **这是全仓最大的一笔债，不动它，任何重构都会踩雷。**
7. **把 `hit@6=0.857` 变成可复现的**：一个小型公开数据集（哪怕 50 条）+ `make eval` + CI 里跑通。
   现在这个数字只有作者能复现，等于零。
8. **补覆盖率 + `pytest-timeout` + 前端 vitest**（至少测 3 个核心 prompt 拼装函数）。
9. **Character Card V2 补齐**：`alternate_greetings` / `tags` / `creator` / PNG 内嵌卡导入。
   这是**最低成本的生态接入**——能让 SillyTavern 的 35k star 生态里的卡直接拿来用。

### P2 · 战略级判断（需要你拍板，我不建议现在动）

10. **图谱 RAG 是否要作为独立包发布？**
    `compendium_rag` 现在是 `src/` 下的子目录，靠"不 import roleplay"的纪律隔离。
    抽成 `pip install compendium-rag`（像 LightRAG 40k / Graphiti 32k 那样），
    是唯一能把这个技术优势换成外部认可的路径。
    **但它深度绑定中文剧情语料和 bge-m3，通用化成本很高。**
11. **Live2D 是否升级到 Cubism 5 / 加 VRM？**
    Open-LLM-VTuber 已支持 Cubism 5，AIRI 有 VRM。本项目的 Live2D 是"能用"级别。
    考虑到本项目的真正差异在"角色不漂"而非"皮好看"，**我建议不升级**，把精力放回 RAG 和 MCP。

---

## 附：本文所有数字的复现命令

```powershell
# 测试（唯一失败为沙箱写限制，非产品缺陷）
$env:PYTHONPATH="$PWD\deliverables\qa_reports\_logs;$PWD\src"
.\.venv\Scripts\python.exe -m pytest tests -q -p no:cacheprovider -p _qa_tmpfix

# 规模
(Get-ChildItem src -Recurse -Filter *.py | Measure-Object).Count          # 92
(git ls-files data | Measure-Object).Count                                # 7833
(git ls-files | Measure-Object).Count                                     # 8890

# 功能缺口
git grep -n "mcp\|function_call\|tools=" -- src                          # 0
git grep -n "image_url" -- src                                            # 0
git grep -n "group_chat\|multi_character\|groupchat" -- src               # 0

# 工程规范
Test-Path .github                                                          # False
git ls-files | Select-String "LICENSE|COPYING"                            # 空
```
