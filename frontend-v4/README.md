# Lunaria · 浮窗手记（frontend-v4）

一版审美原型：把用户手稿（横线本上的铅笔草图）翻成一个真能跑的前端。**不改默认前端**，构建产物挂在
**`http://127.0.0.1:8000/v4/`**。

![浮窗手记 · 液态玻璃](../deliverables/frontend-v4/01-collapsed.png)

## 现在的样子（液态玻璃 · 暗场）

- **暮光底 + 彩色光团**：深蓝→靛紫→暖橙的渐变，两团柔光缓慢漂移（纯 CSS）。
- **玻璃**：`backdrop-filter: blur(26px) saturate(150%)` + 半透明渐变面 + 内缘高光 + 1px 轮缘（`::after` 的 mask 描边）+ 指针受光（`GlassLight` 把鼠标坐标写进 `--mx/--my`，`::before` 在指针处泛一团柔光）。
- **版式只剩三块玻璃**：顶栏胶囊；中间舞台（左半 = 她说的那句话大字，右半 = Live2D 人物整身「脚踩底边」站在光底上，最下一条药丸）；下方消息 + 输入一整块玻璃。
- **两侧收起来**：左右边缘各凸出一枚 34px 的玻璃握把（左「记」右「态」）；**鼠标移上去**或**点击钉住**（再点/ Esc 解除）抽屉才从边缘滑出，宽度 296px，覆盖在画面上，不挤压主区。
- **舞台脚**（`say` 那句话 + 神情/动作药丸）在正常文档流里，不再和气泡互相压住。

## 手稿 → 界面

| 手稿 | 现在 |
| --- | --- |
| 中间「Live2D 窗口（可以取消）」 | 人物直接站在光底上；悬停时右上角出现「换造型 / 收起」，收起 = 卸载 PIXI 与贴图，留一行「Live2D 已收起 · 唤回」 |
| 右侧「模型、语言 TTS、联网、服务状态」 | 右握把滑出：模型 / 语音 / 联网（可点）/ 服务 + 「此刻」卡片（情绪·造型·朗读） + 回馈 / 测试页签 |
| 左侧「一列条目 RAG / 网络 / 模式；点条目变大其余变小；滚轮上下切换」 | 左握把滑出：记忆（5 路真实通道，开关直连 `PUT /api/knowledge/channels`）、网络、模式（弹幕/书页/打字机 + 减少动态）；点条目放大，滚轮或 ↑↓ 切换聚焦，Enter/点圆点切换 |
| 底部「回馈 / 测试」 | 左右抽屉底部都有：回馈（五档 + 备注，存本机）、测试（`/health` 等五个只读探针，带毫秒） |
| 「消息表现形态（内似弹幕）可切换 ── 流式也要是弹」 | 弹幕：一句一弹，流式中写完一句就浮上来，最后一弹带光标；点一弹放大、其余变淡。另有 书页 / 打字机 两形态 |

## 真接了什么

- 真 Live2D：三套 314701 / 314702 / 314704（`/assets`），神情/动作菜单按模型真实清单生成，SSE `emotion` 驱动表情。
- 真流式 `/chat/stream`，token 按帧合并；语音朗读 `/voice/tts` → Edge 回退。
- 本机 `localStorage` 独立命名空间 `f4.*`（会话、偏好、形态、页签、造型、舞台收起），启动时与 `/api/sessions/{id}/history` 对齐。

## 运行

```powershell
# 后端（若未启动）
$env:PYTHONPATH = "src"
.\.venv\Scripts\python.exe -m uvicorn roleplay.main:app --host 127.0.0.1 --port 8000
# 打开 http://127.0.0.1:8000/v4/
```

```powershell
cd frontend-v4
npm run build          # tsc --noEmit && vite build → dist/
npx vitest run         # 11 条纯 Node 单测
node scripts/shot.mjs  # Edge 无头 + 真后端：19 张截图 + v4-report.json → deliverables/frontend-v4/
```

> `frontend-v4/node_modules` 是指向 `frontend-v3/node_modules` 的目录联接（Junction）。

## 结构

```text
frontend-v4/src/
├── App.tsx                  # 编排；左右抽屉的 hover/pin 状态
├── components/
│   ├── LeftRail.tsx         # 左抽屉 + 握把（记忆/网络/模式 + 回馈/测试）
│   ├── RightRail.tsx        # 右抽屉 + 握把（读数 + 回馈/测试）
│   ├── StatusPanel.tsx      # StatusStrip / FeedbackForm / ProbeList
│   ├── StageWindow.tsx      # 舞台：人物 + 那句话 + 药丸，文档流排布
│   ├── Live2DStage.tsx      # 复用 v3，加了 cover 适配
│   ├── DanmakuLayer.tsx     # 弹幕形态
│   ├── MessageDeck.tsx      # 书页 / 打字机
│   ├── Composer.tsx         # 输入
│   ├── InkCursor.tsx        # 光标光点
│   ├── GlassLight.tsx       # 玻璃受光（指针 → --mx/--my）
│   └── Markdown.tsx
├── lib/window-model.ts(+test)  # splitDanmaku / buildDanmaku / wheelStepper / itemScale
├── lib/{api,utils,storage,frame-coalescer,load-script,model-catalog}.ts
└── styles/v4.css            # 全部样式（暗场液态玻璃）
```

## 已知取舍

- 造型只做三套 Live2D；没接角色档案/声音工坊/思考引擎等完整抽屉、录音、导出。
- 抽屉是覆盖式（滑出时盖住主区），不挤压 Live2D 尺寸。
- 玻璃效果依赖 `backdrop-filter`（Chromium/Edge 支持）。
