# Lunaria · 夜航手记

RoleplayAI 的第三代前端，默认接管根路径 `http://127.0.0.1:8000/`。它不沿用旧页面的布局、样式或状态管理，而是围绕无名者 Live2D 重新做了一套「月下沙龙」体验。

![Lunaria 桌面端](../deliverables/frontend-v3/desktop-1440.png)

## 设计与配色（2026-12-17 改版：参照《重返未来：1999》官网）

> 视觉语言取自 <https://re1999.bluepoch.com/en/home/> 的实测拆解：近纯黑底、铜橙单色强调、米白衬线正文、1px 发丝线分栏、胶囊描边按钮 + 箭头、首字放大标题、铜色自定义光标。新增样式集中在 `src/styles/theme-1999.css`（在 `responsive.css` 之后加载，只覆盖不重构），旧六份样式表的色值也由两轮脚本化变换统一到同一暖色系；细节层（直角化、1px 铜下划线 tab、hover 右移、列表双竖线、四角菱形、入场 440~480ms）在 `src/styles/polish.css`（最后加载，见 `docs/frontend/10-细节打磨_20261217.md`）。

- **夜黑**：`#050505`（页底）/ `#0a0908`（卡片）/ `#0f0e0d`（抬升面）——官网的 body 是纯黑，这里保留黑纸质感。
- **铜橙（唯一强调色）**：`#db6f39` / 深铜 `#b55829`，用于标题首字、激活态、主按钮、发丝描边、光标。
- **米白 / 羊皮纸**：`#e9dccd`（正文标题）/ `#bba893`（次级文本）/ `#8b7c6c`（弱化标注）。
- **发丝线**：`rgba(233,220,205,.12)` 分隔一切；选中态是「2px 铜色左边线 + 铜色渐隐」而不是整块高亮。
- **状态色**：在线 = 铜橙实心点；危险 / 报错仍是原来的珊瑚红（`--rose` 未被换色）。
- **字体**：全站衬线。拉丁与展示标题用自托管 Cormorant Garamond + Manrope；中文衬线按 `"Noto Serif SC" → "Songti SC" → "STSong" → "SimSun"` 走**系统字体**（本机已装 Noto Serif SC / 宋体），**不再打包 Noto Serif SC 网页字体**——实测 100 个 woff2（5.75 MB）会把 900-token 流式的主线程耗时从 ~1.8 s 拉回 ~8.9 s（逐帧文本重排），系统宋体只需 ~1.8 s。代码块保持等宽。
- **自定义光标**：细指针设备 + 未开启「减少动态」时，铜色圆点 + 缓动细环跟随鼠标（`components/SceneCursor.tsx`，`aria-hidden`、不拦截点击、输入框自动切回文本光标；触屏 / `prefers-reduced-motion` 自动禁用）。

## 功能

| 模块 | 能力 |
| --- | --- |
| 舞台 · 多造型 | **6 套造型**：3 套 Live2D 立绘（`314701` 无名·初见 / `314702` 无名·无尽路 / `314704` 无名·沉影探戈）+ 3 只 Spine 小人（`314701_s` 手箱简化版 / `314701` / `314702`）。「造型衣橱」抽屉一键换装（选中即真加载，localStorage `lunaria.look.v1` 持久化、脏值回退 314701）；页头「造型 · 名字」入口；鼠标跟随、点击人物头部/身体/下摆互动；**神情/动作菜单按当前造型真实拥有的清单动态生成**（314701：6 神情 8 动作；314704：7 神情 11 动作含冷漠/闭眼/花束，无扇子遮面；Spine 小人：7 档情绪 + 2 或 8 个骨骼动作）；「互动一下」；自动随情绪事件切表情与动作；沉浸模式（Esc 退出） |
| 对话 | `/chat/stream` 真 SSE 流式；Markdown / 代码 / 链接渲染；停止生成、错误重试、复制、朗读、后续话题、联网开关、Ctrl/⌘+K 新对话 |
| 会话 | 本地多会话保存、重载恢复、服务端 `/api/sessions/{id}/history` 对齐、单会话清空、Markdown 导出、全量 JSON 导出 |
| 角色档案 | 浏览、新增、编辑、删除、激活切换；新人设写入后下一轮对话生效 |
| 记忆与书库 | 多通道启停、命名空间切换、文档分页、知识片段预览、文档删除、文件/拖拽上传、混合检索预览、联网采集 |
| 思考引擎 | 服务端脱敏配置、OpenAI 兼容 / DeepSeek / 本地 Ollama / 离线模拟、拉取模型、连通性测试、浏览器会话级覆盖、写入服务端默认（二次确认） |
| 声音 | 自动/手动朗读、静音、语速与在线音色、声音方案切换、试听、浏览器录音 + 服务端转写；Audio8 离线时自动走 Edge 在线音色，仍失败再由浏览器朗读兜底 |
| 偏好与数据 | 回复温度、星尘氛围、减少动态、默认联网、导出/清空本地数据、唤起桌面伴侣 |
| 响应式 | 1440 / 1280 桌面三栏；≤1120 收纳导航；≤900 舞台 + 聊天上下布局；390px 手机无横向溢出 |
| 键盘与读屏 | 抽屉/确认框焦点陷阱与焦点归还（`aria-labelledby`）；舞台表情/动作 APG menu-button（↑↓/Home/End/Esc）；Live2D 舞台可聚焦、Enter/Space 互动；消息区 `role="log"` |
| 性能 | SSE token 按帧合并（不再每 token 整树重渲染）；历史消息与 Markdown `memo`；`localStorage` 写入防抖 + 页面隐藏时 flush；抽屉按需懒加载 |

## 启动与构建

后端由仓库 `.env` 配置，无需另起静态服务器：

```powershell
cd frontend-v3
npm install
npm run build          # 输出 dist/，后端自动在根路径托管
```

开发模式（Vite 把 `/chat`、`/api`、`/voice`、`/assets` 代理到 `127.0.0.1:8000`）：

```powershell
npm run dev            # http://127.0.0.1:5173/
```

> Live2D 运行时、模型、Spine 小人的 `.skel/.atlas/.png` 与映射仍来自仓库 `frontend/assets/`，由后端只读挂载到 `/assets/`；legacy `frontend/js/spine.js` 由 `/js/` 挂载。Spine 只加载 `spine-player.js` + `spine.js`（约 0.7 MB），只在选中小人时按需加载。旧 `/v2/` 仍依赖 `/js/`，因此旧 `frontend/js/` 也被保留挂载。

## 验证

后端运行后：

```powershell
npm run qa:smoke       # 1440×900 渲染 + Live2D 就绪 + 布局指标
npm run qa:e2e         # 59 项：真实模型流式对话、模型覆盖、持久化、各面板、语音回退、移动端
npm run qa:write       # 16 项：角色新建/编辑/删除、资料上传/原名显示/删除、联网采集（自动清理临时数据）
npm run qa:a11y        # 19 项：懒加载分包、焦点陷阱/归还、菜单键盘、对话框语义、Enter 互动
npm run qa:looks       # 32 项：三套 Live2D + 三只 Spine 小人逐套真加载、菜单随造型变化、持久化、脏值回退、移动端
npm run qa:perf        # 流式性能探针：本地合成 SSE + CDP Performance 指标（自带静态服务器，需后端在 8000）
npx vitest run         # 41 个纯 Node 单测：帧合并器、焦点陷阱、造型目录（21 项）
```

最近一次验收结果（2026-12-17，含多造型舞台与细节层后）：端到端 **59/59**、写入操作 **16/16**、可访问性 **19/19**、造型 **32/32**、单测 **41/41**，控制台错误 0，未捕获异常 0。流式性能探针（900 chunk / 31 条带 Markdown 历史消息）：主线程耗时 **13.6 s → 1.3~1.8 s**（纯优化版 1.3~1.5 s，加主题后 1.76 s，加细节层后三次 2.09 / 1.62 / 1.66 s，见 `perf-after*.json` / `perf-after-theme.json` / `perf-after-looks.json` / `perf-after-polish*.json`），脚本耗时 **12.4 s → 0.46~0.66 s**；首屏 JS **467 KB → 410 KB raw**（gzip 145 → 128 KB，5 个抽屉改为懒加载 chunk）；CSS 106 → 134.8 KB raw（gzip 30.7 KB，含 `theme-1999.css` 与 `polish.css`）。另外已实测真实流式对话的 `use_web=true` 联网检索（问题：Python 官网网址 → 正确回答 python.org）。报告与全部截图位于仓库 [deliverables/frontend-v3](../deliverables/frontend-v3/)；完整优化记录见 [docs/frontend/07-v3体验优化_20261217.md](../docs/frontend/07-v3体验优化_20261217.md)，官网风格改版见同目录 `08-官网风格改版_20261217.md`，多造型舞台见 `09-多造型舞台_20261217.md`，细节层见 `10-细节打磨_20261217.md`。

构建分包（`vite.config.ts` 的 `manualChunks`）：`react`（运行时全家桶，必须同包）/ `markdown`（react-markdown + remark-gfm 闭包）/ `icons`（lucide-react，仍 tree-shake）/ 兜底 `vendor`；`KnowledgeDrawer`、`ModelDrawer`、`VoiceDrawer`、`CharacterDrawer`、`SettingsDrawer` 五个抽屉由 `App.tsx` 以 `React.lazy` 按需加载，不进首屏。`node scripts/measure-build.mjs` 可只读统计 `dist/` 各文件 raw + gzip。

回归测试：

```powershell
# 仓库根目录
$env:PYTHONPATH = "src"
.\.venv\Scripts\python.exe -m pytest tests/test_main.py tests/test_llm_config.py -q
```

## 结构

```text
frontend-v3/src/
├── App.tsx                     # 状态编排：启动、会话、SSE、语音、模型覆盖
├── components/
│   ├── Live2DStage.tsx         # PIXI / Cubism 接入（按 model prop 加载任一 model3）、内容边界测量、点击区域、上报真实神情/动作清单
│   ├── SpineStage.tsx          # Spine 小人舞台：复用 legacy window.RoleplaySpine 单例，handle 与 Live2D 同形状
│   ├── LooksDrawer.tsx         # 造型衣橱：3 套 Live2D + 3 只 Spine 小人的陈列/预选/换上
│   ├── Stage.tsx               # 月下沙龙场景、气泡、表情/动作 dock
│   ├── ChatPanel.tsx           # 消息、入口建议、后续话题、输入区
│   ├── CharacterDrawer.tsx     # 人设档案 CRUD
│   ├── KnowledgeDrawer.tsx     # 通道、文档、上传、网页采集、检索
│   ├── ModelDrawer.tsx         # 请求级覆盖与服务端默认
│   ├── VoiceDrawer.tsx         # 方案、偏好、试听、离线提示
│   ├── SettingsDrawer.tsx      # 温度、氛围、数据与桌面伴侣
│   ├── ConfirmDialog.tsx       # 受控 alertdialog（焦点陷阱/归还）
│   ├── DrawerShell.tsx         # 抽屉外壳：focus trap、aria-labelledby、Esc
│   ├── Markdown.tsx            # memo 化的 Markdown 渲染
│   ├── SceneCursor.tsx         # 铜色圆点 + 缓动圆环的自定义光标（主题装饰）
│   └── ToastHost.tsx           # 轻提示
├── lib/
│   ├── api.ts                  # 所有后端调用与 SSE 解析
│   ├── storage.ts              # 会话、偏好、模型状态；密钥只进 sessionStorage
│   ├── utils.ts                # 标题、时间、Markdown 纯文本、动作指令剥离
│   ├── model-catalog.ts        # 造型唯一清单（3 Live2D + 3 Spine）、神情/动作菜单构建、归一化（纯函数）
│   ├── load-script.ts          # 经典脚本（IIFE）加载器
│   ├── frame-coalescer.ts      # 流式 chunk 的按帧合并器（可注入调度器，纯 Node 可测）
│   └── use-focus-trap.ts       # 焦点陷阱 hook + 可聚焦元素/循环索引纯函数
└── styles/                     # base / shell / stage / chat / drawers / responsive / theme-1999 / looks / polish（依次加载，后三者只覆盖）
```

脚本（`frontend-v3/scripts/`）：`qa-smoke.mjs`、`qa-e2e.mjs`、`qa-write-ops.mjs`、`qa-a11y.mjs`、`qa-looks.mjs`、`qa-perf.mjs`、`measure-build.mjs`。QA 默认用本机 Edge（`C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe`）无头运行，后端需在 `127.0.0.1:8000`。

## 相对后端的配套修正

1. `src/roleplay/main.py`：根路径优先挂载 `frontend-v3/dist`；旧页面移入 `/legacy/`，同时保留 `/v2/`、`/assets/`、`/js/`。没有 V3 构建产物时仍回退旧首页，因此现有部署与测试不会中断。
2. `src/roleplay/api/llm_config.py`：`POST /api/llm/test` 仅在 provider 与端点都和当前服务端配置一致时复用已保存的密钥；换地址绝不回退。这样默认模型「测试连接」无需重新输入仅服务端持有的 Key。
3. `src/roleplay/api/knowledge.py`：上传文档的 `title` 显式写回用户看到的原名（此前会显示随机 `kb_upload_*` 临时文件名）。
4. 本地 `.env` 增加 `ROLEPLAY_ENABLE_URL_INGEST=true`，放开「联网采集」；它只处理公开搜索结果，不会因此开放任意 URL 抓取（`/api/knowledge/ingest` 的 URL 主机白名单仍独立生效）。
5. 模型选择保存在 `localStorage` 的非敏感字段，API Key 只放 `sessionStorage`，关闭标签页即清除；只有「设为服务端默认」才写入服务端配置。

## 素材与许可

Live2D 模型 ×3、Spine 小人 ×3 的贴图与动作来自仓库已有素材；拉丁字体来自 Fontsource（OFL）。本前端不引入外部图片或脚本 CDN，运行时联网仅用于聊天网关、语音、知识采集与联网检索。
