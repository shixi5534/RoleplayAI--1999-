# 粒子溃散系统 · 分阶段验证与实施计划

> 目标：先把「好不好看」用真实像素验证掉，再决定要不要写架构。
> 原则：**每一关不过就停，不要往下写。** 前几轮的教训（`canvas-fx.js` 里 20 多轮评审否决记录）
> 证明这个项目的审美判断只能靠眼睛，不能靠想象。
>
> 本计划已包含可直接运行的验证代码，配套文件：
> - `frontend/js/morph-test.js`（Gate 1 + 2a 的完整可跑代码，已生成）
> - `frontend/index.html`（已加一行 `<script>` 引入，见 §1.2）

---

## 0. 环境与入口（先跑通这个，否则后面都做不了）

```powershell
# 工作目录 C:\Users\Lenovo\WorkBuddy\2026-07-27-16-45-03\roleplay-ai
$env:PYTHONPATH = "$PWD\src"
.\.venv\Scripts\python.exe -m uvicorn roleplay.main:app --port 8000
```

浏览器打开 `http://127.0.0.1:8000/` → 应看到 `frontend/index.html` 的场景：
左栏 `.stage`（Live2D 角色 + 白炽灯 + 飞蛾 + 尘）、右栏聊天。

**页面结构实测**（`frontend/index.html`，318 行）：

```
.stage                          :63
├─ #live2d-canvas               :71   ← PIXI 挂载点（里面生成 <canvas>）
├─ .live2d-loading              :72
├─ .stage-overlay               :81   刊头 + 模型切换
├─ .stage-hud                   :100  变量面板
└─ [canvas-fx.js 动态插入两层]  z=0 后层 / z=2 前层
```

脚本加载顺序 `:293-316`，`canvas-fx.js?v=6` 在 `:299`。

**CSP 约束**（`src/roleplay/middleware.py:23-31`）：
- `script-src 'self' 'unsafe-eval'` → **不能内联脚本**，必须独立 `.js` 文件
- `style-src 'self' 'unsafe-inline'` → 内联 style 可以
- `img-src 'self' data:` → `toDataURL()` 的 data: 图可用
- `connect-src 'self'` → 不能请求外部资源

---

## Gate 0 · 5 分钟 · Live2D 像素到底能不能读回来

**为什么先做这个**：`frontend/js/live2d.js:213-221` 的 PIXI Application **没有 `preserveDrawingBuffer: true`**（Pixi 默认 false）。理论上 WebGL 缓冲区在帧结束后被丢弃，读回是空白。但**实际上要看你的 GPU / 浏览器组合**——有些组合会偶然成功。

**测试方法**：页面加载完、角色已经显示出来后，在 DevTools Console 里**连续跑 5 次**：

```js
(() => {
  const c = document.querySelector('#live2d-canvas canvas');
  if (!c) return 'no canvas';
  const t = document.createElement('canvas');
  t.width = c.width; t.height = c.height;
  const g = t.getContext('2d');
  g.drawImage(c, 0, 0);
  const d = g.getImageData(0, 0, t.width, t.height).data;
  let nz = 0;
  for (let i = 3; i < d.length; i += 4) if (d[i] > 8) nz++;
  return { px: d.length / 4, opaque: nz, ratio: +(nz / (d.length / 4)).toFixed(4) };
})()
```

**判读：**

| 结果 | 含义 | 下一步 |
|---|---|---|
| `ratio` **稳定 > 0.01** | 能读 | Gate 2b 可用真实角色取色 |
| `ratio` **全是 0** | 读不到 | 见下方三条路 |
| **5 次结果不一致**（有时 0 有时 >0） | **确认缺 `preserveDrawingBuffer`**，这是最典型的症状 | 见下方三条路 |

**如果读不到，三条路（按推荐度）：**

1. **改一行**（推荐）：`live2d.js:213` 的 `new global.PIXI.Application({...})` 加
   ```js
   preserveDrawingBuffer: true,
   ```
   代价：某些 GPU 上掉几帧。**在两种运行模式（浏览器直开 / Electron）都成立，且无损。**
2. **Electron 专用**：`desktop/src/main/windows.js:185` 的 `petWin` 用 `webContents.capturePage()`。抓的是合成后窗口，绕过 WebGL。但仅桌宠模式可用，且需 IPC + 裁剪。
3. **截图放大替换**：有损（`live2d.js:210` 的 DPR 封顶 1.5，放大必糊）、有闪烁风险、静态角色会在 0.5s 后暴露。**最后手段。**

> **Gate 0 不阻塞 Gate 1。** 扩散效果用统一色就能判断好不好看。但 Gate 2b 及之后依赖它。

---

## Gate 1 · 1 小时 · 扩散到底好不好看（决定性关卡）

**这一关是全部计划的枢纽。** 如果扩散在真实像素上像一坨噪点，那么取色、聚合、流场、截图合成都**全部不用做**。

### 1.1 代码已生成

`frontend/js/morph-test.js`（约 210 行，已创建）。核心设计：

- **800 颗粒子**，从 6 个种子点（3×2 网格）向外扩散
- **Voronoi 分配**：每个粒子归到最近种子，只在「自己的领地」扩散 → 避免圆盘重叠形成亮带
- **`速度 = SPEED × sqrt(u) × rand(0.55,1.35)`**：`sqrt(u)` 让面密度恒定（否则是空心圆环/冲击波），`rand` 抖动是「像烟」与「像烟花」的分界线
- **阻尼 `DAMP = 0.965`**：这一个乘法就是「水」和「爆炸」的全部差别
- **`prefers-reduced-motion` 时直接不播**（无障碍硬约束）

### 1.2 引入方式

`frontend/index.html` 已在 `layout.js`（`:316`）之后、`</body>` 之前加了：

```html
  <script src="./js/morph-test.js?v=1"></script>
```

> CSP 是 `script-src 'self'`，所以**必须外置文件**，不能内联。

### 1.3 触发与看什么（这是最重要的部分）

按 **`Ctrl+Shift+D`** 触发（或在 Console 跑 `__morphTest.run()`）。

**在 t=0.15s / 0.4s / 0.8s 三个时刻各截一张图**（用系统截图即可），然后逐条回答：

| # | 问题 | 判断 |
|---|---|---|
| 1 | 第一眼读得出「有东西从几个点散开了」吗？ | **读不出 → 停** |
| 2 | 像**烟/水**，还是像**烟花**？ | 像烟花 → 调 `damp` 到 0.95~0.96 |
| 3 | 有没有「空心圆环」（中间空、边上亮一圈）？ | 有 → 抖动系数太窄，放宽到 0.35~1.6 |
| 4 | 种子圆盘重叠处有亮带吗？ | 有 → Voronoi 分配有 bug，检查 `best` 循环 |
| 5 | 800 颗够不够「有质感」？ | 太稀 → 试 `__morphTest.n = 1500` |
| 6 | 像不像**白炽灯场景**里该出现的东西（暖色、克制）？ | 像"赛博特效" → 换色，参考 `canvas-fx.js:61` 的 `TINTS` |
| 7 | 帧率？`__morphTest.frames` 除以持续时间 | < 50fps → 降到 600 颗 |

### 1.4 参数扫一遍（10 分钟）

Console 里逐条跑，每次都截 0.4s 那张：

```js
__morphTest.damp = 0.99;  __morphTest.run();   // 爆炸感（对照）
__morphTest.damp = 0.965; __morphTest.run();   // 默认（水感）
__morphTest.damp = 0.93;  __morphTest.run();   // 黏稠

__morphTest.damp = 0.965; __morphTest.n = 400;  __morphTest.run();  // 稀疏
__morphTest.n = 2000; __morphTest.run();                            // 密集（看帧率）
```

**把 6 张图放在一起比。** 选出你认为最像「这个角色待的空间正在散开」的那一组。

### 1.5 Gate 1 判定

| 结果 | 下一步 |
|---|---|
| ✅ 好看，且 50fps+ | 进 Gate 2 |
| ⚠️ 好看但帧率低 | 先解决绘制方式（图集 / WebGL），再进 Gate 2 |
| ❌ 像噪点 / 像烟花 / 廉价 | **停。不写 Gate 2 之后任何代码。** 回到「要不要做这件事」重新讨论 |

> **Gate 1 失败的价值 = 省下 Gate 2/3/4 的全部工作量。这不是浪费的一小时。**

---

## Gate 2a · 30 分钟 · 颜色：不用截图也能取（推荐先做这个）

上一轮说「从种子位置采页面颜色」。**但不用截图就能做到**，而且这能避免掉整个 Live2D 抓取问题：

在每个种子点用 `document.elementFromPoint` 找到那个位置的 DOM 元素，读它的计算样式取色。

**这段已内建在 `morph-test.js` 里**（`seedColor()` 函数），Gate 1 跑通后把 `USE_SEED_COLOR` 设为 `true` 即可：

```js
__morphTest.useColor = true;
__morphTest.run();
```

实现要点：

```js
  /* 从种子位置的真实 DOM 抽一个代表性颜色（不需要截图 / html2canvas） */
  function seedColor(x, y) {
    var el = document.elementFromPoint(x, y);
    while (el && el !== document.body) {
      var cs = getComputedStyle(el);
      var bg = cs.backgroundColor;
      if (bg && bg !== "rgba(0, 0, 0, 0)" && bg !== "transparent") {
        var m = bg.match(/[\d.]+/g);
        if (m && (m.length < 4 || +m[3] > 0.15)) {
          return [+m[0], +m[1], +m[2]];
        }
      }
      var fg = cs.color;
      if (fg && fg !== "rgba(0, 0, 0, 0)") {
        var n = fg.match(/[\d.]+/g);
        if (n && n.length >= 3) return [+n[0], +n[1], +n[2]];
      }
      el = el.parentElement;
    }
    return [255, 236, 206];   // 兜底：与 canvas-fx.js 的暖色 TINTS[2] 一致
  }
```

**局限（要说清楚）**：这个办法**取不到 Live2D 角色的真实颜色**（角色是 canvas，`elementFromPoint` 只会返回 canvas 元素本身，`backgroundColor` 是透明的）。所以取到的是**界面**的颜色（聊天区、输入框、背景渐变）。

**但先这样就够了** —— 先回答「彩色散布比单色好看吗」。如果答案是好，再花力气去搞角色颜色。

### Gate 2a 判定

| 结果 | 下一步 |
|---|---|
| ✅ 彩色明显更好 | 值得为角色取色（进 Gate 2b） |
| 🤷 差不多 | **别做 Gate 2b**，单色或双色就够，省掉整个截图合成 |

---

## Gate 2b · 1~2 小时 · 真实页面取色（仅当 2a 判定「彩色明显更好」）

前置：**Gate 0 通过**（`ratio > 0.01`）。

**分层合成**（`html2canvas` 只能处理 DOM，`<canvas>` 那层它也是 `drawImage`，所以必须手工拼）：

```
1. html2canvas(.stage)            → DOM 层（html2canvas 32k）
2. + canvas-fx z=0 那层           → document.querySelectorAll('.fx-canvas')[0]
3. + #live2d-canvas canvas        → 需要 preserveDrawingBuffer（Gate 0）
4. + canvas-fx z=2 那层           → document.querySelectorAll('.fx-canvas')[1]
```

**注意 `canvas-fx.js:1736-1745` 的插入顺序**：后层插在 `#live2d-canvas` 之前（z=0），前层插在 `.stage-overlay` 之前（z=2）。所以 `querySelectorAll('.fx-canvas')` 返回 `[behind, front]`。

**`html2canvas` 的取舍**：项目**没有打包器**（前端是原生 JS，无构建）。所以要把 `html2canvas.min.js` 下载到 `frontend/assets/lib/`，像现有的 `pixi.min.js` 一样 `<script>` 引入。一次 100~500ms，**只能在转场开始时做一次，绝不能每帧。**

---

## Gate 3 · 2 小时 · 聚合（仅当 Gate 1 + Gate 2 都过）

**这一关是把「扩散」变成「往返」的地方。** 前面所有关于 Boids 的讨论在这里落地，但只需要两条力。

### 3.1 点表采样（转场时一次）

```js
/* 从任意形状取点：文字 / 数字 / 图片都走这一个函数 */
function samplePoints(source, opts) {
  // source: 字符串（文字/数字）或 HTMLCanvasElement/Image
  var w = opts.w || 400, h = opts.h || 160;
  var c = document.createElement("canvas");
  c.width = w; c.height = h;
  var g = c.getContext("2d");
  if (typeof source === "string") {
    g.fillStyle = "#fff";
    g.textAlign = "center";
    g.textBaseline = "middle";
    g.font = (opts.font || "600 " + Math.round(h * 0.6) + "px system-ui, sans-serif");
    g.fillText(source, w / 2, h / 2);
  } else {
    g.drawImage(source, 0, 0, w, h);
  }
  var step = opts.step || 5;
  var d = g.getImageData(0, 0, w, h).data;
  var pts = [];
  for (var y = 0; y < h; y += step) {
    for (var x = 0; x < w; x += step) {
      if (d[(y * w + x) * 4 + 3] > 128) {
        pts.push([x - w / 2, y - h / 2]);
      }
    }
  }
  return pts;
}
```

**点表大小先量一下**

```js
samplePoints("爱", {w:400, h:400, step:5}).length   // 24px 字 ≈ 100~200 点
```

**这就是前三轮反复出现的「粒子预算」的真实验证点。** 如果 `"爱"` 只出 80 个点而你只有 800 颗粒子，那 800 颗挤 80 个点 → 每点堆 10 颗 → 必须靠分离力。这就是分离力唯一的作用。

### 3.2 配对（转场时一次，O(n log n)）

```js
/* 源点与目标点各按 (x,y) 排序后顺序配对 —— 视觉上与匈牙利算法几乎不可分辨 */
function pair(srcPts, dstPts) {
  var byXY = function (a, b) { return (a[0] - b[0]) || (a[1] - b[1]); };
  var s = srcPts.slice().sort(byXY);
  var d = dstPts.slice().sort(byXY);
  var out = [];
  for (var i = 0; i < s.length; i++) {
    out.push({ from: s[i], to: d[i % d.length] });
  }
  return out;
}
```

**为什么不能按下标硬配**：会大量穿插交叉，画面上是一团乱麻。排序配对让相邻源点去相邻目标点，交叉最少。

### 3.3 `step()` —— 唯一每帧跑的力场

```js
/* 每颗粒子每帧：目标吸引 + 分离。只有这两条力。 */
function stepField(parts, dt) {
  // ── 空间哈希（邻居查询，O(n)）──────────────────────────
  var CELL = 20;
  var grid = new Map();
  for (var i = 0; i < parts.length; i++) {
    var p = parts[i];
    var k = ((p.x / CELL) | 0) + "," + ((p.y / CELL) | 0);
    if (!grid.has(k)) grid.set(k, []);
    grid.get(k).push(i);
  }

  for (var j = 0; j < parts.length; j++) {
    var q = parts[j];

    // ① 目标吸引（替代 Boids 的 cohesion —— cohesion 会主动把已成形的字揉散）
    var tx = q.dx - q.x, ty = q.dy - q.y;
    q.vx += tx * q.wA * dt;
    q.vy += ty * q.wA * dt;

    // ② 分离（三个 Boids 规则里唯一需要的。防止多颗粒子堆在同一点）
    var gx = (q.x / CELL) | 0, gy = (q.y / CELL) | 0;
    for (var ox = -1; ox <= 1; ox++) {
      for (var oy = -1; oy <= 1; oy++) {
        var arr = grid.get((gx + ox) + "," + (gy + oy));
        if (!arr) continue;
        for (var n = 0; n < arr.length; n++) {
          if (arr[n] === j) continue;
          var r = parts[arr[n]];
          var sx = q.x - r.x, sy = q.y - r.y;
          var ds = sx * sx + sy * sy;
          if (ds > 400 || ds < 1e-6) continue;   // 400 = 20px²
          var inv = 1 / Math.sqrt(ds);
          q.vx += sx * inv * q.wS * dt;
          q.vy += sy * inv * q.wS * dt;
        }
      }
    }

    // ③ 阻尼 + 积分
    q.vx *= 0.94;
    q.vy *= 0.94;
    q.x += q.vx * dt;
    q.y += q.vy * dt;
  }
}
```

### 3.4 四组权重 = 四种行为（你最开始说的「一套函数」）

| 阶段 | `wA` 吸引 | `wS` 分离 | 目标点 `dx,dy` | 观感 |
|---|---|---|---|---|
| 溃散 | 0 | 30 | = 当前位置 | 纯扩散 |
| 飞行 | 900 | 30 | 形状点表 | 被吸过去 |
| **驻留** | **3600** | 30 | 形状点表 | **停住（关键：wA 高 + 阻尼 0.94）** |
| 自由 | 12 | 30 | home 点 | 慢慢漂回 |

**`step()` 一个字都不用改，只改 `wA`/`wS`/`dx,dy`。** 这正是你要的那「一套函数」。

### 3.5 Gate 3 判定

| 结果 | 下一步 |
|---|---|
| ✅ 能清楚聚成「爱」/一个数字，且停住 1s 可读 | 进 Gate 4 |
| ⚠️ 聚得出来但读不清 | 加大 `wA` 或提高粒子数；**如果 3000 颗还读不清，说明这条路到顶了** |
| ❌ 聚成一团糊 | 检查配对（是否按下标硬配）、检查分离力是否失效 |

**已知天花板**：`step:5` 采样下，单字 ≈ 100~200 点。**一个数字（如 `0.44`）大约只要 150 点，是这个系统在 800 颗粒子下的舒适区。一整个画面需要 3000+ 点。**

---

## Gate 4 · 全链路（仅当 1/2/3 全过）

把 Gate 1 的扩散 + Gate 2b 的取色 + Gate 3 的聚合串成一次完整转场：

```
t=0.00        当前页面 → 截图合成 → 采点采色
t=0.00~0.35   溃散（wA=0, 分离+阻尼）
t=0.35~0.85   飞向新内容点表（wA=900）
t=0.85~1.60   驻留（wA=3600, 停住）
t=1.60~1.90   粒子淡出 ‖ DOM 淡入（交叉，不能有缝）
```

**最后一行的时序是唯一容易做坏的地方**：粒子和 DOM 必须在 0.3 秒内交替，错开会看到闪烁。建议用 CSS `transition: opacity` 两边同时：
- 粒子层 `opacity: 1 → 0`
- 新 DOM 容器 `opacity: 0 → 1`
- 两者 `transition-duration: 0.3s`，在同一帧启动

---

## 附 A · 触发点接在哪（真实接入时）

链路已经通了，实测：

- 后端 SSE 发 `event: emotion`，`frontend/js/chat.js:647` 收到 → `opts.onEmotion(d)`
- `frontend/js/live2d.js:904 onEmotionEvent(data)` 消费：`_emotionThreshold` 判阈值 → 查 `emotion_map.json` → `model.expression()` + `model.motion()`
- 15 类情绪，映射表 `src/roleplay/core/emotion/mapping.py:17-39`（`score_threshold: 0.3`）

**接入方式：在 `live2d.js:904 onEmotionEvent` 的阈值判定之后、表情切换的同时，广播一个事件给 morph 层。** 不要另开一条 SSE 通道。

**但必须先加一道闸**（这是第五轮讨论的核心）：

```js
// 不是"情绪>阈值就改整个空间"，而是"用户授权过 + 情绪>阈值"
if (!userPrefs.allowAtmosphere) return;   // ← 这个字段现在不存在，要新增
```

**现状实测**：`git grep "user_state|user_mood|distress|crisis|self_harm|safety" -- src/roleplay/` → **0 命中**。也就是说「是否允许 AI 改变你的环境」这个授权，项目里完全没有概念。**这是接任何氛围功能之前必须先补的。**

---

## 附 B · 无障碍硬约束（不可协商）

你项目里每个装饰文件都守这条：`rain.js:11`、`canvas-fx.js:23`、`index.css:173`/`:1450`、`pet.css:87`、`pet-subtitle.css:200`、`redesign.html:1145`。

**粒子转场是纯运动，必须给 reduced-motion 用户一条不经过粒子的路径**：纯 DOM 交叉淡入淡出，无位移、无频闪、无亮度跳变。

**这条不只是合规**：偏好减少动效的人群（前庭障碍、偏头痛、光敏、焦虑、解离）恰好是「需要安慰」的高发人群。给他们的安慰方式是「整个页面开始翻涌」，方向是反的。

`morph-test.js` 里已有 `if (reduce) {...}` 分支，保留它。

---

## 附 C · 决策记录（前几轮讨论的结论，本计划已内建）

| 讨论过的 | 裁定 | 理由 |
|---|---|---|
| 粒子当**持续介质**（整页常驻是粒子） | ❌ 砍 | 粒子动时是噪点，只有静止才可读 |
| 粒子**变文字**（持续可读） | ❌ 砍 | 24px 汉字 ≈100 颗/字，10 字 = 1000+；且必须静止 |
| 粒子**变画面**（画出任意图） | ❌ 砍 | 需要 5000+ 采样点渲染，cost/benefit 最差 |
| 粒子**变数字** | ✅ **保留为主菜** | 150 点，现有 800 颗预算内；且与 `emotional_layers` 叙事契合 |
| **Boids 三条规则** | ⚠️ 只要**分离** | 对齐无意义（粒子无朝向）；cohesion 会主动揉散成形结果 |
| **候鸟优化 MBO** | ❌ 无关 | 是离线组合优化求解器，不是渲染处的行为模型 |
| 线性插值 lerp | ⚠️ 能跑但架构差 | 四种行为要写四套特判；力场只需改权重 |
| **结构张量流场**（线的/水的流动） | ⏸ Gate 4 可选 | 扩散阶段用阻尼就够了；流场是「更水」的加分项 |
| 截图放大替换 Live2D | ⏸ 最后手段 | 有损（DPR 封顶 1.5）、有闪烁风险、静态会暴露 |
| `preserveDrawingBuffer: true` | ✅ **首选** | 1 行，无损，两种运行模式都成立 |
| **氛围导演（5 个标量）** | ✅ 保留，Gate 4 之后 | 只加一个 rAF，不重写渲染器；`motion_budget` 由无障碍锁死 |
| **情绪 → 全感官干预** | ⚠️ **必须加用户授权闸** | 现状 0 命中；从「这条消息 sad」直接跳到「调暗房间」是三级越权 |

---

## 附 D · 时间预算

| Gate | 内容 | 时间 | 不过的代价 |
|---|---|---|---|
| 0 | 读 Live2D 像素 | 5 min | 若失败，Gate 2b 换截图或放弃角色取色 |
| **1** | **扩散好不好看** | **1 h** | **省下后面全部 4~6 小时** |
| 2a | DOM 取色（不截图） | 30 min | 退回单色 |
| 2b | 真实合成取色 | 1~2 h | 放弃角色颜色 |
| 3 | 聚合 | 2 h | 只做「散开 + 新内容淡入」半程 |
| 4 | 全链路 + 转场编排 | 2 h | — |

**最省路径**：只做 Gate 1 + Gate 2a，合计 **1.5 小时**，就能回答「这件事到底值不值得做」。

---

## 附 E · 冒烟自检清单

跑之前确认这几条，能省掉大部分「为什么没反应」：

1. **`Ctrl+Shift+D` 没反应** → Console 里跑 `__morphTest` 看是否 `undefined`。若是，说明 `morph-test.js` 没加载（检查 `index.html` 的 `<script>` 行、检查 Network 面板是否有 404）。
2. **Console 报 CSP 错误** → 说明脚本被内联了。必须外置文件。
3. **粒子完全不出现** → 检查 `window.matchMedia("(prefers-reduced-motion: reduce)").matches` 是否为 `true`（Windows 设置 → 辅助功能 → 显示动画）。这时代码会主动跳过，属于预期行为。
4. **粒子出现但立刻消失** → `LIFE=1.2` 太短，或 `frames` 计数停止。跑 `__morphTest.info` 看 `size` 是否为 `[0,0,...]`（说明 `.stage` 尺寸没量到）。
5. **画面全白/全黑** → `z-index:3` 的覆盖层挡住了 Live2D。它在转场时才会 `opacity:1`，平时应为 `0`。
