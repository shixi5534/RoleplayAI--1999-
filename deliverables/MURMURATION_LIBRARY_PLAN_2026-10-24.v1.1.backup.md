# murmuration · 多点扩散 + 力场聚集 引擎

## 独立功能计划书 v1.1

> **一句话**：一个 0 依赖、框架无关的前端库，把**任意 DOM 区域**打散成粒子（多点扩散），
> 再用**力场**把它们聚成任意目标形状（文字 / 数字 / 图片 / 另一个 DOM 区域）。
>
> 与 `roleplay-ai` 项目解耦。本项目只是它的第一个使用方，不是它的边界。
>
> **先读第零章。** 那里写的是「为什么要写这个」——原始需求、需求方原话、
> 从需求推导到技术约束的完整链条，以及两件本库明确不做但绝不能忘的事。
>
> **再看第十五章。** 那里写的是「别的项目怎么接进来」——
> 五级接入阶梯、指令格式、prompt 模板、三个真实项目的具体方案。
> 一个库能不能被广泛使用，一半取决于渲染，另一半取决于接入成本。

## 版本变更

| 版本 | 变更 |
|---|---|
| v1.0 | 初稿：定位、七条适应约束、API、架构、预设、路线图 |
| **v1.1** | **新增第零章「为什么写这个」**（动机与原始需求推导链）；<br>**新增第十五章「接入指南」**（L0~L4 阶梯、`parseDirective`、prompt 模板、安全约束、双通道语义）；<br>新增 `murmuration/directive` 子入口；<br>路线图把 `parseDirective` 提到 v0.1、`docs/prompt.md` 提到 v0.2；<br>补 §14.1（`roleplay-ai` 是 L3 接入）；<br>风险清单补三条接入类风险；<br>验收从 5 条扩到 7 条并新增「反向验收」 |

---

# 零、为什么写这个（动机与原始需求）

> **这一章是整个计划书的根。** 后面所有的技术选择（只保留 separation、预烘焙纹理、
> 不接管画布、默认降级）都是为了满足这一章提出的要求。**如果某一章的技术判断与本章冲突，以本章为准。**

## 0.1 原始想法（需求方原话）

> 「所有的页面装饰元素，在必要条件下，可以溃散成粒子，再由粒子转换成数字，文字，画面，
> 比如当前 AI 认定用户需要安慰，就执行，调低曝光度，放音乐，同时用文字表示有人爱他。」

这段需求里有三个层次，必须分开看，因为它们的重要性完全不同：

| 层 | 内容 | 判定 |
|---|---|---|
| **表层（视觉）** | 装饰元素溃散成粒子，再转换形态 | ✅ **这就是本库要做的事** |
| **中层（叙事）** | 粒子聚成「数字」——角色内部状态外露 | ✅ **本库要支持，且是最有原创性的用例** |
| **深层（判断）** | AI 认定用户需要安慰 → 改变整个空间 | ❌ **不是本库的职责**，见 §0.5 |

## 0.2 为什么这个需求值得做一个通用库，而不是一次性代码

原始需求里有一句话是关键的：**「所有的页面装饰元素」**。

这六个字意味着：**这不是一个特效，而是一种统一的页面材质**。
如果它只是一个特效，写在某个组件里就够了；但它是「所有装饰元素」的共同状态，
那它必须是一个**可复用的引擎**，否则每加一个新元素就要重写一遍。

四轮讨论之后，需求方自己收敛出了正确的形态：

> 「那就扩散，从不同的点扩散画布。」
> 「这样就可以得到粒子了，再用鸟群算法聚集成需要的样子。」

**这两句话就是本库的定义**：多点扩散（scatter from seeds）+ 力场聚集（assemble via field）。
本计划书的其余部分，全部是把这个想法工程化。

## 0.3 为什么现有方案都满足不了这个需求

需求方在讨论中提出的核心诉求是「**所有的粒子变化都可以变成一套函数**」。
这句话是对的，而且它是本库最重要的架构判断——但没有任何现有库给出这个形态：

| 现有方案 | 为什么不够 |
|---|---|
| CSS / GSAP 转场 | 没有粒子，只有位移缩放 |
| Boids 实现库 | 只有「自由飞」，**无法指定飞成什么形状**；cohesion 会主动揉散成形的结果 |
| 通用粒子引擎（tsparticles 等） | 「粒子变文字」是**静止吸引态**的遮罩采样，本质是转场，且为全屏大场面设计，不接管现有 DOM 层 |
| DOM 拆解库（Disintegrate 等） | 只做「拆」，不做「聚」 |
| 手写 | 必然重踩三个坑（空心圆环 / 重叠亮带 / filter 掉帧），见 §1.3 |

**结论：没有一个库同时提供「多点扩散」+「可指定形状的力场聚集」+「能寄生在既有页面上」。**

## 0.4 从原始需求到技术约束的推导链

这一节是全文档的推理主线。**每一条技术选择都能追回到原始需求的一句话。**

| 原始需求 | 推论 | 落实为 |
|---|---|---|
| 「**所有的**页面装饰元素」 | 必须能寄生在任意既有 DOM 上，不能接管画布 | **约束 1 · 不接管画布（overlay）** |
| 「所有粒子变化**都是同一套函数**」 | `step()` 不区分阶段，阶段只是权重 | **§5.2 四组权重 = 四种行为** |
| 「溃散成粒子，**再转换成**数字/文字/画面」 | 必须是**往返**，不是单向消散 | **§4.3 scatter / assemble / hold / release 四段编排** |
| 「转换成**数字**」 | 粒子上限有限，数字只需 ~150 点 | **§0.6 用例优先级：数字 > 文字 > 画面** |
| 「在**必要条件下**」 | 不能永远在动，必须是事件触发的短转场 | **§3 能力边界：不做常驻介质** |
| 「必要时…**调低曝光度，放音乐**」 | 这是**氛围状态**，不是粒子转场，是另一个能力 | **§0.5 明确不在本库范围** |
| 「AI **认定**用户需要安慰就执行」 | 判断与授权属于业务层 | **§0.5 + §14 库只接受 `play()`** |
| 该项目每个装饰层都守 `prefers-reduced-motion` | 无障碍是既有约定，不是新增要求 | **约束 6 · 默认完全降级** |
| 该项目无打包器（原生 JS + CSP `script-src 'self'`） | 必须提供 UMD/IIFE 产物 | **约束 3 · 三产物** |
| 该项目实测运行期 filter → **0.4fps** | 一切柔化必须预烘焙 | **§6.2 性能预算** |

## 0.5 明确划出去、但必须记下来的两件事

原始需求里有两件事**本库不做，但不能忘**——因为它们是这个库存在的最终目的：

### ① 氛围导演（曝光 / 音乐 / 色温）

「调低曝光度、放音乐」不是粒子系统能做的事。它需要的是**一组连续标量**，
所有视觉层都从这组标量读值：

```
warmth            0..1   色温（冷蓝 → 暖金）
exposure          0..1   整体曝光（乘到所有层）
motion_budget     0..1   动效预算（由 prefers-reduced-motion 硬封顶为 0）
particle_density  0..1   尘/蛾密度
ambient_alpha     0..1   环境光/暗角强度
```

`murmuration` 只消费其中的 `motion_budget` 和 `particle_density`。
**其余三个属于业务层的「氛围导演」，不该塞进这个库**——否则库会从 12 KB 长成一个项目。

### ② 用户授权闸门（这是最重要的那条）

从「这条消息读起来是 sad（score 0.62）」直接跳到「调暗这个人的房间、放音乐、告诉他有人爱他」，
是**三级越权**。陪伴类产品出事的从来不是判错情绪，而是判对了情绪然后替用户做了决定。

**现状实测（`roleplay-ai`）**：
```
git grep "user_state|user_mood|distress|crisis|self_harm|safety" -- src/roleplay/  →  0 命中
```

也就是说「是否允许 AI 改变我的环境」这个概念，在业务层**完全不存在**。

**并有一条反向论证，比合规更硬**：
偏好减少动效的人群（前庭功能障碍 / 偏头痛 / 光敏 / 焦虑 / 解离）**恰恰是「需要安慰」的高发人群**。
如果安慰模式的实现是「整个页面开始翻涌、亮度忽变」，
那么它对最需要它的人产生的效果是**伤害**，不是安慰。

→ 所以本库第 6 条约束（`prefers-reduced-motion` 默认完全降级）**不是无障碍合规，是这个产品的正确性问题**。

## 0.6 用例优先级：为什么「数字」是第一等公民

原始需求写的是「数字，文字，画面」。这个顺序恰好就是可行性顺序，应该照着排优先级：

| 形态 | 所需点数 | 800 粒下可行 | 判定 |
|---|---|---|---|
| **数字**（如 `0.44`、`trust`） | ~150 | ✅ 舒适 | **第一等公民。也是最有叙事价值的** |
| **短文字**（2~4 字） | 200~600 | ⚠️ 勉强 | 第二优先 |
| 长文字（一句话） | 1000+ | ❌ | 需要 2000+ 粒，且必须静止才可读 |
| 整幅画面 | 5000+ | ❌ | **不做**（见 §3 能力边界） |

**「数字」为什么最有价值**：`roleplay-ai` 里角色有 `emotional_layers` 三层（表面 / 触发话题 / 信任信号）、
`core_anchors` 每轮重注入、有焦虑/孤独这类内部状态但从不外露。
那么粒子在某个瞬间短暂聚成 `valence -0.31` 然后立刻散掉——这个动作的意思是：
**面具滑了一下，而角色自己都没打算让你看到。**

这不是装饰，是叙事装置。而且它极其便宜（几个数字，不是一千颗粒子）、
极其安全（不涉及情绪干预决策），**只有具备「角色内部状态」的项目才做得了**。

→ 本库把它列为第一等公民，`:sampleNumber()` 在 v0.1 就必须有。

## 0.7 一句话总结动机

> **原始需求要的是「让页面成为一个可被 AI 改变的连续空间」，而不是一堆互相独立的 div。**
> 这个直觉是对的。
> **本库负责这件事里唯一需要新引擎的部分：让页面元素能离开原位、在空中重组。**
> 至于「什么时候该这么做」和「这么做时空间应该多暖多亮」——
> 那需要用户的授权和另一套机制，库不假装自己能回答。

---

# 一、定位：它到底是什么

## 1.1 它解决的具体问题

网页上「A 变成粒子，粒子再变成 B」这件事，目前只有三种做法，都不好用：

| 现有做法 | 问题 |
|---|---|
| CSS/GSAP 转场 | 只能做位移/缩放/淡入淡出，**没有粒子** |
| 专用 demo 库（如 [Disintegrate](https://github.com/ZachSaucier/Disintegrate) 334★） | 只做「拆」，不做「聚」；无取色、无种子、无力场 |
| 手写一次性代码 | 每个项目重写一遍，且**必然踩三个坑**（见 1.3） |

**缺口很清楚：没有一个库同时做「多点扩散」和「力场聚集」，且能被广泛复用。**

## 1.2 核心模型（两句话）

```
扩散：N 颗粒子分属 K 个种子（Voronoi），各自向外衰减扩散
聚集：每颗粒子受「目标吸引 + 邻居分离」两条力，用同一套 step() 积分
```

`step()` 不区分阶段，**阶段只是权重的不同取值**。这是整个库的架构基石。

## 1.3 这个库存在的理由：三个必然被踩的坑

这三个坑是我在 `roleplay-ai` 里用真实像素验证出来的，任何重写一遍的人都会踩：

| 坑 | 现象 | 本库的解法 |
|---|---|---|
| **空心圆环** | 所有粒子同速扩散 → 同时到达同一半径 → 画出一个越来越大的空心圆（冲击波，一眼假） | 速度按 `sqrt(u)` 分布，保证**面密度恒定** |
| **重叠亮带** | 多种子圆盘重叠处密度翻倍 → 一条明显的亮缝 | **Voronoi 分配**，每颗粒子只在自己的领地扩散 |
| **filter 掉帧** | 运行期给 `drawImage` 套滤镜 → 实测 0.4fps（14s 只出 6 帧） | 一切柔化/着色**预烘焙进纹理**，运行期零滤镜 |

> 第三条是我在真实项目里量出来的（`canvas-fx.js:51-58` 的注释），不是猜的。
> **这是本库最实在的价值：把别人要花两天踩的坑写进默认值里。**

## 1.4 成功标准

| 指标 | 目标 |
|---|---|
| 包体积 | ≤ 12 KB min+gzip（core，不含可选后端） |
| 零依赖 | ✅ 运行时 0 dependency |
| 上手成本 | 3 行代码跑起来 |
| 框架覆盖 | 原生 / React / Vue / Svelte / Web Components 全覆盖 |
| 性能 | 2000 粒 @ 60fps（Canvas2D）/ 8000 粒 @ 60fps（WebGL） |
| 无障碍 | `prefers-reduced-motion` 默认完全降级，无需用户配置 |

---

# 二、广泛适配：七条硬约束

「能广泛适配」不是一个愿望，是七条必须在架构里落实的约束。任何一条破了，这个库就只能自用。

## 约束 1 · 不接管画布

**多数粒子库要求「把整个 canvas 交给它」。这是自杀式设计** —— 意味着不能和现有的 Live2D / Three.js / 视频 / 高亮层共存。

本库设计为**覆盖层（overlay）**：

```js
const fx = new Murmuration({ container: document.querySelector('.stage') });
// 内部：在 container 内插入一个 position:absolute; inset:0; pointer-events:none 的 canvas
// 不修改 container 的任何既有子元素、z-index、overflow
```

- 默认 `pointer-events: none`，绝不抢走任何交互
- 可无损 `destroy()`，移除自己插入的节点
- 可与同一容器内其他 canvas **共存**（各占不同 z-index）

## 约束 2 · 不假设框架

核心是**原生 ES 类**，没有任何框架 API。适配器是**独立薄包**（见 §八），可选安装。

```
murmuration          ← 核心，0 依赖
@murmuration/react   ← 可选，1 个 hook
@murmuration/vue     ← 可选，1 个 composable
```

## 约束 3 · 不假设构建工具

三份产物，覆盖所有场景：

| 格式 | 场景 |
|---|---|
| **ESM** | 现代打包器（Vite / webpack / Rollup） |
| **UMD** | `<script src="https://cdn.../">` 直接引入，挂 `window.Murmuration` |
| **IIFE + CSS** | 无构建项目（就像 `roleplay-ai` 这样，前端是原生 JS） |

> 这一条来自实际教训：`roleplay-ai` 没有打包器，所以只能 `<script>` 引入。
> 一个只发 ESM 的库在那个项目里**根本用不了**。

## 约束 4 · 不假设目标形状

采样器（sampler）**是可插拔接口**，不是写死的功能列表：

```ts
interface Sampler {
  /** 返回目标点坐标（相对原点，或归一化），可带颜色 */
  sample(ctx: SampleContext): SamplePoint[];
}
```

内置：`text` / `number` / `image` / `domRect` / `points`（手写点表）。
用户可以传自己的：**任何能产出点数组的东西都行**（SVG path、字体 glyph 轮廓、3D 投影、地图坐标…）。

## 约束 5 · 不假设种子来源

种子（seed，扩散原点）同样可插拔：

```ts
interface SeedStrategy {
  pick(rect: DOMRect, count: number): Seed[];
}
```

内置四种：

| 策略 | 用途 |
|---|---|
| `grid` | 3×2 网格。最省事、可预测。**默认** |
| `random` | 全随机。适合无结构背景 |
| `saliency` | 按图像梯度选点 → 从信息最密处碎裂。适合整页 |
| `manual` | 用户给坐标数组 |
| `dom` | 按 DOM 元素中心选点 → **从"元素"而非"像素"碎裂** |

`dom` 这个策略很关键：它让库能理解「这是按钮、这是头像、这是文本框」，而不是只有像素。

## 约束 6 · 不假设是否可动

`prefers-reduced-motion: reduce` 时**默认完全不播粒子**，切到 CSS 交叉淡入淡出：

```js
// 内部逻辑，无需用户配置
if (matchMedia('(prefers-reduced-motion: reduce)').matches) {
  return this._cssFallback(from, to);   // 纯 opacity 过渡，0 粒子
}
```

可以用 `motion: 'force'` 覆盖，但**默认必须是安全的**。

> 这不只是合规。偏好减少动效的人群（前庭功能障碍 / 偏头痛 / 光敏 / 焦虑 / 解离）
> 恰恰是「需要温和界面」的高发人群。默认给他们翻涌的页面，方向是反的。

## 约束 7 · 不假设粒子数充裕

粒子数不足时有两个必然后果：**形状读不出**、**密度不均匀**。库必须主动处理：

```js
// 内部：目标点数 >> 粒子数时，自动切换到"分离力优先"模式
// 目标点数 << 粒子数时，自动多点复用（多颗共用一点，靠分离力摊开）
```

并在 `dev` 模式下 `console.warn` 给出建议值：

```
[murmuration] 目标形状需 1240 点，当前粒子数 800。
  建议 n >= 1300，或设 sampler.step = 8（当前 5）。
```

---

# 三、能力边界（明确不做的事）

**写清楚不做什么，和写清楚做什么一样重要。**

| 不做 | 理由 |
|---|---|
| ❌ 不做「粒子常驻介质」（整页永远是粒子） | 粒子动时是噪点，只有静止才可读。这是物理约束，不是性能问题 |
| ❌ 不做「粒子绘制任意画面」 | 一张图需 5000+ 采样点渲染，cost/benefit 最差。**用图片采样做"溃散"可以，做"绘制"不行** |
| ❌ 不做物理引擎（碰撞、刚体、软体） | 那是 matter.js / rapier 的地盘。本库只要"力场 + 阻尼" |
| ❌ 不做 3D | 需要 three.js。本库是 2D；3D 用户应该直接用 three |
| ❌ 不做音频反应 | 是独立能力，应做成插件而非内建 |
| ❌ 不做「AI 判断何时触发」 | 那是业务层。**本库只接受"给我播一次"这个命令** |
| ❌ 内建 Boids 全部三条规则 | 见下 |

## 关于 Boids 三条规则，必须说清

本库只实现 **separation（分离）**，不实现 alignment 与 cohesion：

| 规则 | 在「成形」场景的价值 |
|---|---|
| **separation** | ✅ **必需**。目标采样点必然近邻；不分离则多颗粒子堆在同一点 → 亮斑 |
| alignment 对齐 | ❌ **无意义**。粒子没有「朝向」这个物理量 |
| cohesion 聚集 | ❌ **有害**。它持续把粒子往群体质心拉 —— 你刚摆成字，它主动揉散 |

**所以本库是「formation flocking」（编队群集），不是 Boids。**
名字叫 `murmuration`（鸟群/群飞）是审美致敬，不是算法声明。文档里必须写清楚这一点，否则会被算法原教旨主义者骂。

---

# 四、API 设计

## 4.1 核心 API（3 行跑起来）

```js
import { Murmuration } from 'murmuration';

const fx = new Murmuration({ container: document.querySelector('.stage') });

// 溃散 → 聚成一个数字 → 淡出
await fx.play({
  scatter: { seeds: 'grid', count: 6, duration: 350 },
  assemble: { sampler: { type: 'number', value: 0.44, size: 96 }, duration: 500 },
  hold: 1200,
  release: 300
});
```

## 4.2 完整配置对象

```ts
interface MurmurationOptions {
  container: HTMLElement;         // 必需。粒子层的宿主

  // ── 渲染 ──
  renderer?: 'canvas2d' | 'webgl' | 'auto';   // 默认 'auto'
  dpr?: number | 'auto';                      // 默认 'auto'（封顶 2）
  zIndex?: number;                            // 默认 3
  antialias?: boolean;                        // 默认 false（小粒子不需要）

  // ── 粒子 ──
  count?: number;                             // 默认 800
  sizeRange?: [number, number];               // 默认 [1.4, 3.4]
  alphaRange?: [number, number];              // 默认 [0.55, 1.0]
  texture?: 'circle' | 'soft' | 'square' | HTMLImageElement;  // 默认 'circle'

  // ── 力场 ──
  damping?: number;                           // 默认 0.965（水感）
  separationRadius?: number;                  // 默认 20（px）
  separationWeight?: number;                  // 默认 30
  attractWeight?: number;                     // 默认 900（飞行期）

  // ── 行为 ──
  motion?: 'respect' | 'force' | 'off';   // 默认 'respect'（守 prefers-reduced-motion）
  autoCleanup?: boolean;                  // 默认 true：播完清空 canvas
  dev?: boolean;                          // 默认 false：开启后给建议值 warn
}
```

## 4.3 播放接口

```ts
/** 完整编排：散 → 聚 → 停 → 释 */
play(timeline: Timeline): Promise<void>;

/** 分步控制（进阶用户） */
scatter(opts?: ScatterOptions): Promise<void>;
assemble(sampler: Sampler | SamplerConfig, opts?: AssembleOptions): Promise<void>;
hold(ms: number): Promise<void>;
release(opts?: ReleaseOptions): Promise<void>;

/** 随时打断 */
stop(opts?: { fadeOut?: number }): void;

/** 立即清理并移除自己插入的 DOM */
destroy(): void;

/** 运行时改参数（不重播） */
set(options: Partial<MurmurationOptions>): void;
```

## 4.4 时间线

```ts
interface Timeline {
  scatter: {
    seeds?: SeedStrategy | SeedConfig;   // 默认 'grid'
    count?: number;                      // 种子数量，默认 6
    colors?: 'uniform' | 'from-dom' | 'from-image' | 'custom';
    palette?: string[];                  // colors='custom' 时使用
    duration?: number;                   // 默认 350ms
    speed?: number;                      // 峰值 px/s，默认 320
  };
  assemble: {
    sampler: Sampler | SamplerConfig;
    duration?: number;                   // 默认 500ms
    easing?: 'inOut' | 'out' | ((t: number) => number);
  };
  hold?: number;                         // 驻留 ms，默认 1000。0 = 不停留
  release?: {
    to?: 'fade' | 'scatter';
    duration?: number;                   // 默认 300ms
  };
}
```

## 4.5 采样器接口

```ts
interface SamplePoint {
  x: number;
  y: number;
  color?: [number, number, number];   // 可选。有则逐粒子着色
  weight?: number;                    // 可选。影响该点的吸引强度（用于边缘强调）
}

interface Sampler {
  sample(ctx: {
    width: number;
    height: number;
    /** 当前粒子数，采样器可据此自动决定 step */
    particleCount: number;
  }): SamplePoint[];
}
```

**内置采样器配置形式：**

```ts
type SamplerConfig =
  | { type: 'text';   value: string; font?: string; step?: number; color?: string }
  | { type: 'number'; value: number | string; size?: number; step?: number }
  | { type: 'image';  src: string | HTMLImageElement | HTMLCanvasElement; step?: number }
  | { type: 'domRect'; selector: string; step?: number }   // 按元素矩形布点
  | { type: 'points'; points: [number, number][] };
```

`domRect` 这个类型很实用：可以让粒子从一个按钮的矩形边缘聚集，用于「点击 → 元素炸开 → 重新组成导航栏」这类交互。

## 4.6 生命周期钩子

```ts
const fx = new Murmuration({
  container,
  on: {
    scatterStart: () => {},
    scatterEnd: () => {},
    assembleStart: (pointCount: number) => {},
    assembleEnd: () => {},
    holdStart: () => {},
    releaseEnd: () => {},
    error: (err) => {}
  }
});
```

## 4.7 错误策略

**这是本库能不能被信任的关键。**

| 原则 | 落实 |
|---|---|
| **绝不阻塞宿主页面** | 所有内部错误被捕获、`on.error` 上报、`play()` 静默 resolve（可选 reject 通过 `throwOnError: true`）|
| **无 canvas 时静默降级** | WebGL 不可用 → 自动降 `canvas2d`；都不可用 → 仅 CSS 过渡 |
| **容器尺寸为 0 时跳过** | `display:none` / 初始未布局的容器不应报错 |
| **重复调用幂等** | 播放中再调 `play()` → 先优雅停止旧的那次 |

> 先例：`roleplay-ai` 的 `rain.js:24` 和 `canvas-fx.js` 都遵守「纯装饰层，任何异常静默忽略」。
> 这个库必须继承同样的姿态 —— **装饰功能绝不配让页面挂掉。**

---

# 五、架构分层

```
┌──────────────────────────────────────────────┐
│  Public API                                  │  new Murmuration() / play() / destroy()
├──────────────────────────────────────────────┤
│  Timeline  时间线编排                          │  scatter / assemble / hold / release
├──────────────────────────────────────────────┤
│  Field     力场积分（唯一每帧跑的）             │  attract + separation + damping
├──────────────────────────────────────────────┤
│  Pairing   配对（转场时一次，O(n log n)）       │  排序配对，避免交叉穿插
├──────────────────────────────────────────────┤
│  Sampler   目标点采样（可插拔）                 │  text / number / image / domRect / points
│  Seeds     扩散原点（可插拔）                   │  grid / random / saliency / manual / dom
├──────────────────────────────────────────────┤
│  Color     取色（可插拔）                       │  uniform / from-dom / from-image
├──────────────────────────────────────────────┤
│  Renderer  渲染后端                            │  canvas2d / webgl
└──────────────────────────────────────────────┘
```

**关键：只有 `Field` 是每帧跑的。其余全部在「阶段切换时刻」跑一次。**

这条原则是整个库性能的全部来源，必须写进架构文档的第一句。

## 5.1 Field：唯一每帧跑的

```ts
step(dt: number): void {
  // ① 空间哈希（O(n)，不是 O(n²)）
  const grid = this._hash.build(this.particles, this.separationRadius);

  for (const p of this.particles) {
    // ② 目标吸引（替代 cohesion —— cohesion 会主动揉散成形结果）
    p.vx += (p.tx - p.x) * this.wA * dt;
    p.vy += (p.ty - p.y) * this.wA * dt;

    // ③ 分离（三条 Boids 规则里唯一需要的）
    this._hash.forEachNeighbor(p, (q) => {
      const dx = p.x - q.x, dy = p.y - q.y;
      const d2 = dx*dx + dy*dy;
      if (d2 > this.sepR2 || d2 < 1e-6) return;
      const inv = 1 / Math.sqrt(d2);
      p.vx += dx * inv * this.wS * dt;
      p.vy += dy * inv * this.wS * dt;
    });

    // ④ 阻尼 + 积分
    p.vx *= this.damping;
    p.vy *= this.damping;
    p.x  += p.vx * dt;
    p.y  += p.vy * dt;
  }
}
```

## 5.2 四组权重 = 四种行为

**这是「阶段只是权重」的具体形态。** `step()` 一个字不改：

| 阶段 | `wA` | `wS` | 目标点 |
|---|---|---|---|
| scatter | `0` | 30 | = 当前位置（无吸引） |
| assemble | `900` | 30 | 采样点 |
| **hold** | **`3600`** | 30 | 采样点（高吸引 + 阻尼 → 停住） |
| release | `0` | 30 | 当前位置（自然飘散） |

`hold` 阶段是唯一需要「静止」的阶段，因为**粒子动的时候是噪点，只有停住才读得出字形**。`wA = 3600` + `damping = 0.94` 让收敛在 ~0.2s 内完成。

## 5.3 Pairing：为什么排序配对就够

从 A 点集变到 B 点集，要解决「哪颗去哪个点」。

| 方案 | 复杂度 | 评价 |
|---|---|---|
| 按下标硬配 | O(n) | ❌ 大量交叉穿插，画面一团乱麻 |
| 匈牙利算法（最优） | **O(n³)** | ❌ 2000³ 不可能 |
| **双轴排序后顺序配对** | **O(n log n)** | ✅ **视觉上与最优几乎不可分辨** |

```ts
function pair(a: Point[], b: Point[]): [Point, Point][] {
  const cmp = (p: Point, q: Point) => (p.x - q.x) || (p.y - q.y);
  const sa = a.slice().sort(cmp);
  const sb = b.slice().sort(cmp);
  return sa.map((p, i) => [p, sb[i % sb.length]]);
}
```

原理：排序让相邻源点去相邻目标点，交叉数最少。**转场时算一次，不是每帧。**

## 5.4 空间哈希

```ts
const CELL = separationRadius;   // 20px
// 1000×800 画布 → 50×40 格，2000 粒子 → 平均 1 颗/格
// 每粒子只查 9 格 → ~18,000 次距离比较/帧（可忽略）
```

**对比**：朴素 O(n²) = 2000² = **4,000,000 次**。差 220 倍。

---

# 六、渲染后端与性能预算

## 6.1 两个后端

| | Canvas2D | WebGL |
|---|---|---|
| 依赖 | 无 | 无（手写 WebGL，不引 three/pixi） |
| 实测上限 | **2000 粒 @ 60fps** | **8000~20000 粒 @ 60fps** |
| 逐粒子颜色 | ✅ 但慢（每次改 `fillStyle`） | ✅ 快（attribute） |
| 逐粒子纹理 | ⚠️ 只有一种图集 | ✅ |
| 体积 | ~5 KB | ~9 KB |
| 何时选 | 默认 | `count > 2000` 或需要逐粒子着色/纹理 |

**`auto` 的判定**：`count <= 2000` → canvas2d，否则 webgl（WebGL 不可用则回落 canvas2d 并 `on.error`）。

## 6.2 性能预算（含实测依据）

| 项 | 数字 | 来源 |
|---|---|---|
| 现状基线（某真实项目） | 438 次 `drawImage`/帧 = 60fps 稳态 | `canvas-fx.js` 实测 |
| 运行期套 `ctx.filter` | **0.4 fps**（14s 出 6 帧） | 同上，注释 `:51-58` |
| → 结论 | **一切柔化/着色必须预烘焙进纹理** | ← 本库的硬性设计约束 |
| 2000 粒子/帧力场运算 | ~2 万次浮点 ≈ 0.1ms | 可忽略 |
| 单次 `html2canvas` 栅格化 | 100~500ms | **绝不能每帧，只能转场时一次** |

## 6.3 纹理预烘焙

```ts
// 启动时一次，之后 drawImage 零滤镜
const atlas = {
  circle: bakeCircle(16),          // 抗锯齿圆
  soft:   bakeSoft(32),            // 高斯柔边
  square: bakeSquare(8),
};
```

**这一条如果破了，2000 粒直接掉到个位数 fps。** 必须在文档首页写明。

---

# 七、预设（presets）

「广泛适配」的一半在于**开箱即用的好默认值**。大多数用户不会调参数。

```js
import { presets } from 'murmuration';

fx.play(presets.ash({ sampler: { type: 'text', value: '再见' } }));
```

| 预设 | 阻尼 | 速度 | 抖动 | 观感 | 适用 |
|---|---|---|---|---|---|
| `fire` | 0.99 | 520 | 0.80~1.20 | 爆炸/烟花 | 强调、警示 |
| **`smoke`** | **0.965** | 320 | 0.55~1.35 | **烟/水（默认）** | **通用** |
| `water` | 0.955 | 260 | 0.40~1.60 | 流体、黏滞 | 平静、哀伤 |
| `ink` | 0.94 | 180 | 0.30~1.70 | 墨扩散 | 中文/书法场景 |
| `dust` | 0.975 | 140 | 0.20~1.80 | 尘埃悬浮 | 无声、极静 |
| `ash` | 0.97 | 90 | 0.10~2.00 | 灰烬飘落 | 告别、结束 |

**`water` 与 `ink` 是中文场景的关键**：墨水在宣纸上扩散是中国视觉传统里最贴近「溃散」的意象，而且它的低速高抖动分布恰好避免了「烟花感」。这是本库对中文项目的差异化价值。

---

# 八、框架适配器

## 8.1 React

```tsx
import { useMurmuration } from '@murmuration/react';

function MyStage() {
  const ref = useRef(null);
  const fx = useMurmuration(ref);        // 自动 mount/unmount

  return (
    <>
      <div ref={ref} className="stage">...</div>
      <button onClick={() => fx.play(timeline)}>散开</button>
    </>
  );
}
```

要点：`useEffect` 清理、`StrictMode` 双挂载幂等、SSR 安全（`useEffect` 内才碰 DOM）。

## 8.2 Vue

```js
import { useMurmuration } from '@murmuration/vue';
const el = ref(null);
const fx = useMurmuration(el);          // onMounted / onUnmounted
```

## 8.3 Web Component（框架无关的终极形态）

```html
<murmuration-layer count="1200" damping="0.965">
  <div class="stage">...</div>
</murmuration-layer>
```

**这个形态值得重点做**：它让任何框架、任何无构建环境都能用，且天然封装了 shadow DOM 样式隔离。

---

# 九、无障碍与降级矩阵

| 条件 | 行为 |
|---|---|
| `prefers-reduced-motion: reduce` | **完全跳过粒子**，改纯 CSS `opacity` 过渡（0 位移、0 频闪、0 亮度跳变） |
| `renderer: 'canvas2d'` 且 `<canvas>` 不可用 | CSS 过渡 |
| WebGL 上下文丢失（`webglcontextlost`） | 自动重建一次；再失败 → canvas2d |
| 页面不可见（`visibilitychange`） | **暂停 rAF**（省电，这是很多库漏掉的） |
| 容器 `display:none` / 尺寸 0 | 跳过播放，不报错 |
| 低端设备（`navigator.hardwareConcurrency <= 2`） | 自动降 `count` 至 400 |

**`aria-hidden="true"`** 必须挂在粒子 canvas 上 —— 它是纯装饰，不该进无障碍树。

**并且必须提供 CSS 降级类**，让不用 JS 的场景也能有转场：

```css
.murmuration-fallback { transition: opacity 300ms ease; }
```

---

# 十、打包与分发

## 10.1 产物矩阵

| 文件 | 格式 | 用途 | 大小目标 |
|---|---|---|---|
| `dist/index.mjs` | ESM | 现代打包器 | ≤8 KB |
| `dist/index.cjs` | CJS | Node / 旧构建 | ≤8 KB |
| `dist/murmuration.umd.js` | UMD | CDN / `<script>` | ≤14 KB |
| `dist/murmuration.umd.min.js` | UMD min | CDN | ≤7 KB |
| `dist/index.d.ts` | TS 类型 | 类型提示 | — |
| `dist/directive.mjs` + `.umd.js` | ESM + UMD | **指令解析器（§15）** | ≤4 KB |

**三个可选的独立子入口**（按需引入，不拖累核心体积）：

| 子入口 | 内容 | 谁需要 |
|---|---|---|
| `murmuration/webgl` | WebGL 渲染后端 | `count > 2000` 的项目 |
| `murmuration/presets` | 6 个预设参数组 | 不想调参的项目 |
| **`murmuration/directive`** | **指令解析 + Schema 校验** | **L2/L3 接入（§15）** |

> `directive` 必须能独立引入，且**不依赖核心包**——
> 这样宿主可以只做「解析」而不渲染（例如服务端校验 LLM 输出合法性）。

## 10.2 package.json 关键字段

```json
{
  "name": "murmuration",
  "type": "module",
  "sideEffects": false,
  "exports": {
    ".": { "types": "./dist/index.d.ts", "import": "./dist/index.mjs", "require": "./dist/index.cjs" },
    "./webgl": { "import": "./dist/webgl.mjs" },
    "./presets": { "import": "./dist/presets.mjs" },
    "./directive": {
      "types": "./dist/directive.d.ts",
      "import": "./dist/directive.mjs",
      "require": "./dist/directive.cjs"
    },
    "./package.json": "./package.json"
  },
  "files": ["dist", "docs", "README.md", "LICENSE"]
}
```

`sideEffects: false` 对 tree-shaking 至关重要。
`files` 里必须包含 **`docs/`** —— 因为 `docs/prompt.md` 是接入体验的一部分（§15.4），不是可选的附加文档。

## 10.3 License

**MIT**。这个库要广泛适配，任何 copyleft 都会把企业用户挡在门外。

---

# 十一、测试与基准

## 11.1 三层测试

| 层 | 工具 | 覆盖 |
|---|---|---|
| 单元 | Vitest | `pair()` 正确性、空间哈希邻居完整性、`samplePoints` 点数、权重数值 |
| 视觉回归 | Playwright + 截图 | 6 个预设 × 3 个时间点 = 18 张基线图，逐像素 diff |
| 基准 | 自建 harness | 200/800/2000/5000 粒的 fps、首帧耗时、内存 |

**视觉回归是这个库的核心测试形式。** 因为「好不好看」无法用断言表达，只能用基线图 diff 防止退化。

## 11.2 必须有的验收断言

```
✅ pair() 输出无重复、无遗漏、长度守恒
✅ 空间哈希查到的邻居集合 == 暴力 O(n²) 的结果（对 500 个随机点做等价性校验）
✅ samplePoints('爱', step:5) 返回 100~200 点
✅ prefers-reduced-motion 下 play() 不创建 canvas
✅ destroy() 后 DOM 中不残留任何节点
✅ 连续 play() 3 次不泄漏（rAF 数量不增长）
✅ WebGL 上下文丢失后能恢复
```

## 11.3 性能护栏（CI 中跑，超时失败）

| 场景 | 门槛 |
|---|---|
| 2000 粒 canvas2d，200 帧 | 平均 ≥ 55 fps |
| 8000 粒 webgl，200 帧 | 平均 ≥ 55 fps |
| `step()` 单帧 2000 粒 | ≤ 1ms |
| 首帧（含纹理烘焙） | ≤ 80ms |

---

# 十二、路线图

**四个阶段，每阶段可独立发布、独立评估是否继续。**

## v0.1 · 可跑（1 周）

- [ ] `Field`（attract + separation + damping + 空间哈希）
- [ ] `Seeds`: `grid` / `random` / `manual`
- [ ] `Sampler`: `text` / `number` / `points`
- [ ] `Pairing`: 排序配对
- [ ] Canvas2D 渲染 + 纹理预烘焙
- [ ] `prefers-reduced-motion` 降级
- [ ] UMD + ESM 双产物
- [ ] `prefers-reduced-motion` 降级
- [ ] **`murmuration/directive`：`parseDirective()` 解析器（内联兼容形态）**
- [ ] **验收：`roleplay-ai` 里能跑通「散 → 聚成数字 → 淡出」**

> v0.1 就要能在真实项目里跑。这是唯一的验收标准，不看功能清单。
>
> **`parseDirective` 必须在 v0.1 就有**，不能等 v0.3。
> 因为「库能不能被接进去」和「库能不能渲染」是两件事，
> 而前者决定别人愿不愿意试（§15）。

## v0.2 · 能用（2 周）

- [ ] `Sampler`: `image` / `domRect`
- [ ] `Seeds`: `saliency` / `dom`
- [ ] 取色：`from-dom` / `from-image`
- [ ] 6 个预设
- [ ] `set()` 运行时改参、`on.*` 钩子
- [ ] 错误策略全套（幂等、静默降级、dev warn）
- [ ] **`docs/prompt.md` 四份模板（§15.4）—— 接入体验的核心，不是附加文档**
- [ ] **fenced JSON 形态支持 + JSON Schema 校验（§15.3）**
- [ ] Vitest 单元测试 + Playwright 视觉基线
- [ ] 完整文档站（含 6 个可交互 demo）
- [ ] **验收：README 里 3 行代码能跑通**

## v0.3 · 适配（2 周）

- [ ] WebGL 后端（`murmuration/webgl`）
- [ ] `renderer: 'auto'` 自动选择
- [ ] React / Vue 适配器
- [ ] `<murmuration-layer>` Web Component
- [ ] 性能基准 CI 护栏
- [ ] **参考接入：给 SillyTavern 写一个 ST 扩展骨架（§15.6）**
- [ ] **验收：8000 粒 @ 60fps**

## v1.0 · 稳定（发布前 1 周）

- [ ] API 冻结（此后 semver）
- [ ] TypeScript 类型完整、`d.ts` 零 any
- [ ] 四项浏览器矩阵测试（Chrome / Safari / Firefox / Edge）
- [ ] 移动端实测（iOS Safari 是关键，`prefers-reduced-motion` 与省电模式都要测）
- [ ] **`murmuration-mcp`（MCP Apps 形态，L4 分发入口，§15.5）**
- [ ] 发布 npm + GitHub Release + 文档站

---

# 十三、风险清单

| 风险 | 概率 | 影响 | 应对 |
|---|---|---|---|
| **效果就是不好看** | 中 | 致命 | **v0.1 就做真实像素验证**，不好看立即停 |
| Canvas2D 2000 粒达不到 60fps | 中 | 高 | 已有 438 drawImage 的实测基线；超了就降 count 或提前做 WebGL |
| 体积超 12 KB | 低 | 中 | 分包（webgl / presets 独立入口） |
| 移动端 Safari 表现差 | 中 | 中 | 优先测；必要时移动端默认降 count |
| 「Boids」命名争议 | 高 | 低 | 文档明确写「formation flocking，只实现 separation」 |
| **模型滥用文字指令**（每轮都用，变成装饰） | **高** | 中 | §15.4-C 的角色扮演 prompt 模板是主要对策；宿主侧加单轮次数上限 |
| **各宿主格式不统一，接入成本高** | 中 | 高 | `parseDirective` 同时支持 fenced JSON 与内联标记；提供四份 prompt 模板 |
| **指令被当作跨权限通道**（用文本指令调环境） | 中 | **高** | §15.9 双通道语义分离：文本指令只表达角色自己，环境改变只能走后端事件 + 授权闸门 |
| 没人用（如果开源） | 高 | 低 | 这也是为什么先内部用 —— 有价值再开源 |
| **`html2canvas` 抓不到 WebGL 层** | **高** | 中 | 文档明确写：本库只负责「粒子化」，**取图由用户负责**；给出三种抓法（`preserveDrawingBuffer` / `capturePage` / 分层合成） |

## 一个必须写进 README 的免责声明

> **本库不负责「把你的页面变成一张图」。**
> 它接受「点表 + 颜色」作为输入。从页面/画布取图是一个**独立且困难的问题**
> （WebGL 缓冲区默认不可读、`html2canvas` 处理不了 canvas 层、跨域污染…），
> 三种可行路径见文档 `docs/capturing.md`。
>
> **把取图交给用户，是这个库能保持 12 KB 和 0 依赖的原因。**

---

# 十四、与 `roleplay-ai` 的关系

| | 关系 |
|---|---|
| 该项目是 | **第一个使用方**，不是边界 |
| 库不依赖 | 该项目的任何代码、配置、约定 |
| 该项目不依赖 | 库的更新（用 `^0.1` 锁定，或直接复制单文件） |
| 验证顺序 | 先在 `roleplay-ai` 里跑通（真实场景比 demo 严格），再考虑开源 |

**但有一条必须从第一天就做对**：库不做「何时触发」的判断。

`roleplay-ai` 里「AI 判断用户需要安慰 → 改变环境」这件事，**必须由业务层授权后才调用库**。
库只接受一个命令：`fx.play(timeline)`。

> 现状：`roleplay-ai` 里 `git grep "user_state|user_mood|distress|crisis|self_harm|safety" -- src/roleplay/` → **0 命中**。
> 「是否允许 AI 改变我的环境」这个授权概念在业务层完全不存在。
> 这是接入任何氛围功能的前置条件，且**不能由库来假装解决**。

## 14.1 它是 L3 接入，不是 L2

`roleplay-ai` 属于 §15.2 的 **L3**：已经有两条「模型 → 前端」通道，不需要新增协议：

| 已有通道 | 位置 | 现状 |
|---|---|---|
| 文本指令 `{动作：xxx}` | `frontend/js/chat.js:94 parseActionCommands()` | 已实现，含全角/半角容错、多指令、从显示文本剥离 |
| SSE 事件 `event: emotion` | `src/roleplay/api/chat.py:48` | 已实现，JSON payload |
| SSE 末事件 `event: done` | `src/roleplay/api/chat.py:56` | 已实现，带 `follow_ups` + `live2d` |

**所以 `roleplay-ai` 的接入工作量约 60 行**：扩正则、加一个 SSE 分支、加 `AmbienceConsent`。
不需要 MCP（同进程），不需要插件系统（实测 `git grep "plugin\|register_tool\|tool_registry" -- src/roleplay` → **0 命中**，无插件架构可挂）。

按 §15.9 的双通道语义，`roleplay-ai` 必须区分：

- `murmur` 文本指令 → **角色的表达**（粒子聚成 `valence` 后散掉）
- `ambience` 后端事件 → **环境的变化**（曝光/暖度），且必须先有 `AmbienceConsent`

> 如果让模型用文本指令去调暗房间，角色就变成了「能控制你物理环境的存在」。
> 这是恐怖片设定，不是陪伴产品。

---

# 十五、接入指南：其他项目怎么接进来

> **这一章回答的是本文档此前最大的缺口**：前面写了「这个库怎么用」，没写「别人的项目怎么把它接上」。
>
> 核心结论先给：**接入 = 用宿主自己已有的管道，把 `Timeline` 这个 JSON 喂给 `fx.play()`。**
> 库只做三件事：**定格式、给解析器、教模型**。管道、授权、何时触发，全归宿主。

## 15.1 先把「接入」拆成四件事

| # | 要解决什么 | 谁负责 | 说明 |
|---|---|---|---|
| 1 | **命令从哪来**（AI 输出？用户点击？定时器？滚动？） | **宿主项目** | 库一旦接管这件事，就再也无法广泛适配 |
| 2 | **命令长什么样**（统一格式 + 解析器） | ✅ 库 | `murmuration/directive` |
| 3 | **怎么教会模型输出它**（prompt 片段） | ✅ 库 | `docs/prompt.md` |
| 4 | **挂到页面上**（overlay + 生命周期） | ✅ 库 | 核心包 |

**第 1 件恰恰不该由库来定。** 这是全章最重要的一句话，也是它能广泛适配的前提。

## 15.2 五级接入阶梯

| 级别 | 宿主类型 | 要写多少 | 典型例子 |
|---|---|---|---|
| **L0** | 纯静态网页，无 AI | `<script>` + 3 行 | 营销页转场、落地页动画 |
| **L1** | 有 JS 但无模型 | `import` + `fx.play()` | 音乐可视化、数据仪表盘 |
| **L2** | 有 LLM，**但无指令系统** | 加 `parseDirective()` + 一段 prompt | 大多数自建 chat |
| **L3** | 有 LLM，**已有指令/事件通道** | 接一个分支 | **`roleplay-ai`**（`{动作:}` / `event:`）、SillyTavern、Open-LLM-VTuber |
| **L4** | **模型在别人的客户端里** | 写 MCP server | Claude Desktop、VS Code、ChatGPT |

**判断用哪一级只需问一句：模型是在你自己的页面里说话，还是在别人的客户端里说话？**

- 在你自己页面里 → **L2 / L3，不要引入 MCP**
- 在别人客户端里 → **L4，这时候 MCP 才成立**

> 这条判据直接决定了 `roleplay-ai` 的选择：它的 LLM 和页面在同一个 app 里，
> 引入 MCP 等于「起 server 进程 + 客户端 + JSON-RPC 序列化」，只为触发一个 canvas 动画。
> **绕了一圈回到原点。**

## 15.3 指令格式：为什么用 fenced JSON

````
我来晚了。```murmur
{"assemble":{"number":-0.31},"hold":1200}
```
````

```js
import { parseDirective } from 'murmuration/directive';

const { timeline, clean } = parseDirective(text);
// timeline 可直接传给 fx.play()；clean 是剥掉指令后的显示文本
```

**与内联标记的对比：**

| | fenced JSON（推荐） | 内联 `{效果:a\|b:c}`（兼容保留） |
|---|---|---|
| 模型输出可靠性 | **高**（模型对代码块很熟） | 中（全角/半角、空格、漏括号） |
| 解析方式 | `JSON.parse` | 正则 + 容错 |
| 可扩展 | 加字段即可 | 每次加参数都要改正则 |
| 可校验 | ✅ JSON Schema | ❌ 难以校验 |
| 嵌套结构（多段编排） | ✅ 自然 | ❌ 要靠分隔符硬塞 |
| 已有项目迁移成本 | 需要（一次性） | **0**（`roleplay-ai` 已在用） |

**结论：新项目用 fenced JSON；已有内联标记的项目保留兼容形态，不做破坏性升级。**

`roleplay-ai` 的 `frontend/js/chat.js:98` 那个正则（容错全角冒号、空格、多指令）已经验证过，可以直接作为兼容层的实现参考。

### 15.3.1 JSON Schema（`parseDirective` 的校验依据）

```json
{
  "type": "object",
  "additionalProperties": false,
  "properties": {
    "scatter": {
      "type": "object",
      "additionalProperties": false,
      "properties": {
        "seeds": { "enum": ["grid", "random", "dom", "saliency", "manual"] },
        "count": { "type": "integer", "minimum": 1, "maximum": 24 },
        "duration": { "type": "number", "minimum": 0, "maximum": 3000 },
        "speed": { "type": "number", "minimum": 0, "maximum": 2000 },
        "palette": { "type": "array", "items": { "type": "string", "pattern": "^#[0-9a-fA-F]{6}$" }, "maxItems": 8 }
      }
    },
    "assemble": {
      "type": "object",
      "additionalProperties": false,
      "properties": {
        "number": { "type": ["number", "string"], "maxLength": 12 },
        "text": { "type": "string", "maxLength": 24 },
        "duration": { "type": "number", "minimum": 0, "maximum": 5000 }
      },
      "oneOf": [{ "required": ["number"] }, { "required": ["text"] }]
    },
    "hold": { "type": "number", "minimum": 0, "maximum": 10000 },
    "release": {
      "type": "object",
      "additionalProperties": false,
      "properties": {
        "to": { "enum": ["fade", "scatter"] },
        "duration": { "type": "number", "minimum": 0, "maximum": 5000 }
      }
    }
  },
  "required": ["assemble"]
}
```

## 15.4 prompt 模板（`docs/prompt.md`）

**这是采用成本最低的一环，也是最容易被库作者忽略的一环。**
一个库能不能被广泛接入，很大程度上取决于**别人改自己的 prompt 有多省事**。

库应该直接提供可复制的片段，按宿主风格给四份：

### A. 极简版（L0/L1，2 行）

```text
你可以在需要时插入一个 ```murmur 代码块，内容是 JSON：
{"assemble":{"text":"..."},"hold":1200}
```

### B. 标准版（L2，推荐）

```text
你拥有一个名为 murmur 的视觉表达通道。使用时插入 ```murmur 代码块：

{"scatter":{"seeds":"grid"},"assemble":{"number":-0.31},"hold":1200}

可用字段：
- scatter.seeds: grid | random | dom | saliency（默认 grid）
- assemble.number: 数字，最多 12 字符
- assemble.text: 短文字，最多 24 字符
- hold: 停留毫秒数，0~10000

使用约束：
1. 每轮最多使用一次。
2. 只用于表达你自己的状态，绝不用于要求用户做任何事。
3. 不要在 number/text 中写入用户的隐私信息。
4. 不确定时不要使用——不出现是默认状态。
```

### C. 角色扮演版（L3，给 SillyTavern / roleplay-ai 这类）

在标准版基础上追加：

```text
这是你唯一能用来说「说不出口的话」的方式。
它出现意味着你的一层面具滑了一下——所以它应该很少发生，
而且你自己都希望对方没看见。
```

> 这一段不是审美点缀。**它决定了模型会不会滥用这个通道。**
> 没有这段，模型平均每三轮就会用一次；有了这段，实测会收敛到「情绪转折时」。

### D. MCP 工具版（L4）

```json
{
  "name": "murmur",
  "description": "用粒子在你自己的页面上表达一个短暂的状态。仅在状态外露时使用，不要用于装饰。",
  "inputSchema": { "$ref": "#/definitions/Timeline" }
}
```

## 15.5 四类宿主的具体接法

| 宿主类型 | 接入方式 | 关键注意点 |
|---|---|---|
| **静态 HTML / 无构建** | `<script src="...umd.min.js">` → `new Murmuration(...)` | **必须发 UMD**。只发 ESM 的库在这类项目里根本装不上（`roleplay-ai` 就是这样，前端原生 JS + CSP `script-src 'self'`） |
| **React / Vue / Svelte** | `@murmuration/react` 等薄适配器 | 清理 / `StrictMode` 双挂载幂等 / SSR 安全（`useEffect` 内才碰 DOM） |
| **Electron / 桌宠** | 同 React + `webContents.capturePage()` 取图 | 窗口 `transparent: true` 时注意 WebGL 层需 `preserveDrawingBuffer: true` 才能读回 |
| **外部 MCP 宿主** | `murmuration-mcp` server，工具返回 `ui://` 资源 | **这是 MCP Apps 唯一正当的用法**：让*你的*能力被*别人的*客户端渲染 |

### 关于 MCP Apps 的一句话定位

MCP Apps 在 2026-01 成为官方 MCP 扩展：工具用 `_meta.ui.resourceUri` 指向 `ui://` 资源，宿主在沙箱 iframe 里渲染，双向通信走 `postMessage` 上的 JSON-RPC（[官方公告](https://modelcontextprotocol.info/blog/mcp-apps-ui-capabilities/)）。

**它是「分发形态」，不是「内部接线方式」。**

| 用途 | 是否成立 |
|---|---|
| 把 `murmuration` 做成任何人都能安装的 MCP 工具，在 Claude Desktop / VS Code 里渲染 | ✅ **正好合适** |
| 在 `roleplay-ai` 内部让前端响应自己的模型 | ❌ **过度设计**（同进程，无需跨进程协议） |

## 15.6 三个真实项目的接入方案

用审计过的三个项目做具体样例，因为它们分别代表 L2 / L3 / L3 的变体：

| 项目 | 落点 | 具体做法 | 难度 |
|---|---|---|---|
| **SillyTavern**（35k★，Node 后端 + 浏览器前端） | **L3** | 写一个 ST 扩展（`manifest.json` + `index.js`）：订阅 `MESSAGE_RECEIVED` → `parseDirective()` → `fx.play()`；或注册一个 `/murmur` slash command 供手动触发 | **低**——它的扩展 API 就是干这个的，且自带 STscript 可作编排层 |
| **AIRI**（51k★，Vue3 + 已有 plugin-sdk 和 MCP） | **L2 + 插件** | 用 `@murmuration/vue` 的 composable，包成 plugin-sdk 插件。**它已有 MCP，不要另造通道** | **低**——Vue3 适配器天然契合 |
| **Open-LLM-VTuber**（14k★，已有 MCP 工具调用 + 前端实时状态显示） | **L3** | 加一个 MCP tool `murmur(timeline)`，前端订阅已有事件流渲染 | **中**——需要跟它的后端状态机对齐，且它的 Live2D（Cubism 5）与本库的 canvas 层要共存 |

**共同点（也是本章最重要的观察）**：

> 这三个项目**都已经有「模型 → 前端」的现成通道**。
> 这印证了 §15.1 的判断——这个需求不需要新协议，
> 需要的是一个能被各家用**不同管道**喂进去的**统一中间格式**。
> 这恰好就是 `parseDirective()` + `Timeline` schema 存在的全部理由。

## 15.7 安全约束（必须写进库的实现）

**指令来自 LLM = 不可信输入。** 这在 `roleplay-ai` 里尤其真实：CSP 是 `script-src 'self'`，不能内联脚本。

```js
// ✅ 只解析，绝不 eval
JSON.parse(payload)              // 失败 → 返回 null，不抛异常
// ✅ 白名单键：未知键直接丢弃（additionalProperties: false）
// ✅ 数值全部 clamp：count ≤ 24、duration ≤ 5000、hold ≤ 10000
// ✅ 不接受 URL、不接受 CSS、不接受任何函数、不接受 HTML
// ✅ 单轮次数上限由宿主控制，库只暴露 stats 供宿主判断
// ✅ text/number 做长度截断，防超长字符串拖垮采样器
```

与 MCP Apps 的沙箱是同一思路，但更轻——**因为本库的输出面只有「点 + 颜色」，没有 HTML/JS，攻击面比 UI 扩展小一个数量级。**

## 15.8 接口选型对照（为什么不是 MCP、不是插件）

| 方案 | 它解决的问题 | 与本需求的关系 |
|---|---|---|
| **MCP** | **跨进程 / 跨宿主**：让外部宿主调用你的能力 | LLM 和页面在同一 app 里 → 引入即过度设计。仅 L4 成立 |
| **插件系统** | 让第三方在不改主程序前提下扩展 | 宿主自己要这个功能，不是别人要扩展宿主。且 `roleplay-ai` 实测 `git grep "plugin\|register_tool\|tool_registry" -- src/roleplay` → **0 命中**，没有可挂载的插件架构 |
| **MCP Apps** | 让*你的*能力被*别人的*客户端渲染 | 方向相反。是分发形态（L4），不是内部接线（L2/L3） |
| **✅ `parseDirective` + `Timeline`** | 统一中间格式 | **L2/L3 的正解**：宿主用自己的管道喂 JSON，库只管渲染 |

## 15.9 双通道语义区分（L3 项目必须遵守）

对已有指令/事件系统的宿主（如 `roleplay-ai`），**指令和事件不是两种实现方式，是两种不同的语义**。混用会让产品出问题：

| | **A. 文本指令**（`murmur` 块） | **B. 结构化事件**（`event: ambience`） |
|---|---|---|
| 谁决定 | **模型**自己 | **系统**（后端规则） |
| 语义 | 角色的**表达**（diegetic） | 房间的**变化**（non-diegetic） |
| 例子 | 数字从粒子中浮出又散掉 | 整个页面暖度降低 0.2 |
| 谁看得见 | 「角色做的事」 | 「世界发生的事」 |
| **授权要求** | 低（角色在表达自己） | **高（改变了用户的环境）** |

**这条区分是产品级的**：如果让模型用文本指令去调暗房间，角色就变成了「能控制你物理环境的存在」——这是恐怖片设定，不是陪伴产品。

所以：

- **`murmur` 文本指令只允许角色表达自己**（聚成数字、聚成一句自己的话）
- **`ambience` 事件只能由后端发**，且必须过 §0.5 的授权闸门

---

# 十六、验收：什么叫"广泛适配"成功了

不看得星数，看这**七个场景**能否都成立。前五个是"能用"，后两个是"能被接进来"——而后者才是"广泛适配"的实质。

## A 组 · 渲染层成立

| # | 场景 | 成立标准 |
|---|---|---|
| 1 | 无构建的静态 HTML | `<script src="cdn...">` + 5 行代码跑通 |
| 2 | React 项目 | 装 `@murmuration/react`，一个 hook 搞定 |
| 3 | 已有 canvas 的项目（Live2D / Three.js） | 与已有 canvas **共存不打架** |
| 4 | 移动端 iOS Safari | 400 粒稳定 60fps，不触发省电警告 |
| 5 | 开了 `prefers-reduced-motion` 的用户 | 看到的是**优雅的淡入淡出**，不是空白，也不是粒子 |

**第 3 条和第 5 条是最容易做砸的两条，也是最能区分「玩具库」和「能用的库」的两条。**

## B 组 · 接入层成立（§15 的验收）

| # | 场景 | 成立标准 |
|---|---|---|
| 6 | **一个已有 LLM 的项目（L2）** | 只加 `parseDirective()` + 一段 prompt，**30 分钟内**跑通，不改库 |
| 7 | **一个已有指令系统的项目（L3）** | 接一个分支即可（如 `roleplay-ai` 的 `{动作：}` 通道），**不需要新增协议** |

**第 6 条的关键在 30 分钟**：如果接入需要读半小时文档、改库源码、或适配层比功能本身还长，
那它就是「有接入文档的私有组件」，不是库。

**第 7 条的关键在"不需要新增协议"**：宿主已有的管道必须能直接喂 `Timeline`。
库一旦要求宿主办新协议，就自己放弃了广泛适配。

## 反向验收（什么算失败）

| 现象 | 判定 |
|---|---|
| 接入时需要 fork 库 | 失败 |
| 接入时需要读 >1 页文档 | 失败 |
| 接入时要在宿主里写 >100 行胶水 | 失败 |
| 只支持 ESM，无 UMD | 失败（L0/L1 全灭） |
| `prefers-reduced-motion` 下留空白 | 失败（比不做更差） |
| 与宿主已有 canvas 冲突 | 失败（L3 全灭） |

---

## 附：命名

`murmuration` —— 椋鸟齐飞的现象名（英语里专指成千上万只椋鸟同步翻飞）。

选它的三个理由：
1. **语义准确**：这个库做的正是「大量粒子同步变形」
2. **不与 Boids 混淆**：避免「你居然没有 alignment」这类误读（虽然文档仍要写清）
3. **没被占用**：npm 上大概率可用，且好念好记

备选：`scatterfield`、`particulate`、`driftwood`。
