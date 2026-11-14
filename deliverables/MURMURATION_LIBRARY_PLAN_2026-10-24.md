# murmuration · 多点扩散 + 力场聚集引擎

## 独立功能计划书 v1.2（实施版）

> **一句话**：一个运行时零依赖、框架无关的 2D 前端库，让一组粒子从多个原点扩散，
> 再通过目标吸引与局部分离聚成数字、短文字或点阵形状，最后驻留或释放。
>
> **核心边界**：库负责“怎么动”，宿主负责“何时动、为什么动、是否获准动”。
> `roleplay-ai` 是首个验证项目，不是库的边界。
>
> **本版原则**：先把一个真实用例做美、做稳，再扩展平台与生态。
> v0.1 不同时建设 WebGL、MCP、完整文档站和多框架适配器。

## 版本变更

| 版本 | 变更 |
|---|---|
| v1.0 | 初稿：定位、约束、API、架构、预设、路线图 |
| v1.1 | 增加动机、接入阶梯、指令格式、prompt 模板、安全约束与双通道语义 |
| **v1.2** | **收敛 MVP 范围**；统一核心 `Timeline` 与 directive 的映射关系；修正 API 示例、预设调用和配对守恒；明确固定步长、初始化、中断、Promise、ResizeObserver 与字体/图片异步语义；将未实测指标改为待验证预算；补 DOM 快照、CORS、并发、后台恢复和流式指令边界；性能 CI 改为确定性的回归预算 + 固定设备基准；路线图按验收门槛安排；删除重复论述和未经证实的市场/效果断言 |

---

# 零、为什么写这个

## 0.1 原始需求与职责拆分

需求方原话：

> 「所有的页面装饰元素，在必要条件下，可以溃散成粒子，再由粒子转换成数字，文字，画面，
> 比如当前 AI 认定用户需要安慰，就执行，调低曝光度，放音乐，同时用文字表示有人爱他。」

| 层 | 内容 | 本库职责 |
|---|---|---|
| 视觉 | 装饰元素扩散成粒子，再聚成其他形态 | **负责** |
| 叙事 | 粒子短暂显示角色内部状态 | **提供能力，不决定内容** |
| 判断 | AI 判断用户状态并决定干预 | **不负责** |
| 环境 | 曝光、音乐、色温等连续氛围控制 | **不负责；由宿主氛围系统负责** |

「所有页面装饰元素」意味着它应是可复用的统一材质，而不是某个组件里的一次性特效。
需求方随后收敛出的两句话就是产品定义：

> 「那就扩散，从不同的点扩散画布。」
> 「这样就可以得到粒子了，再用鸟群算法聚集成需要的样子。」

## 0.2 从需求到设计约束

| 原始需求 | 推论 | 设计结论 |
|---|---|---|
| 所有装饰元素 | 必须寄生在既有页面，不能独占宿主画布 | 独立 overlay，不修改既有子元素 |
| 所有变化是同一套函数 | 阶段不应产生四套算法 | 同一积分器，阶段只改力、目标和初速度 |
| 扩散后再转换 | 必须支持完整往返 | `scatter → assemble → hold → release` |
| 转换成数字 | 少量点即可产生高叙事价值 | 数字是 MVP 第一等用例 |
| 必要条件 | 不应常驻翻动 | 事件触发的短转场 |
| AI 认定后执行 | 判断和授权属于业务层 | 库只执行已授权的播放命令 |
| 项目遵守 reduced motion | 动效必须默认安全 | reduce 下默认 0 粒子、0 位移 |
| 项目无打包器且有严格 CSP | 不能只发 ESM | ESM + 浏览器 UMD/IIFE；无 `eval` |
| 实测运行期 filter 极慢 | 柔化不能靠逐帧滤镜 | 启动时烘焙纹理，运行期零 filter |

## 0.3 两件明确不做、但不能忘记的事

### ① 氛围导演

曝光、音乐、色温应由宿主的一组连续状态驱动，例如：

```ts
interface AmbienceState {
  warmth: number;          // 0..1
  exposure: number;        // 0..1
  motionBudget: number;    // 0..1；宿主可将 reduced-motion 映射为 0
  particleDensity: number; // 0..1
  ambientAlpha: number;    // 0..1
}
```

`murmuration` 只消费宿主显式传入的粒子数量、速度和动效开关。
它不读取情绪、不播放音乐、不控制全局亮度，也不拥有 `AmbienceState`。

### ② 用户授权闸门

「消息看起来悲伤」不能直接推出「替用户调暗环境、播放音乐」。
陪伴产品必须区分：**识别状态、建议动作、获得授权、执行动作**。

- 角色用粒子表达自己：低权限视觉表达，可经宿主频率限制后执行。
- 系统改变用户环境：高权限行为，必须经过宿主的授权、设置和随时关闭机制。
- reduced-motion 是产品正确性要求，不只是合规项；剧烈翻涌和亮度变化可能伤害最需要温和界面的人。

首个接入项目若尚无授权模型，**只能先做角色表达通道，不得借本库实现环境干预**。

## 0.4 用例优先级

点数只是设计估算，最终由字形、字体、尺寸和设备实测决定，不写成跨字体保证。

| 形态 | 典型规模 | 优先级 | 说明 |
|---|---:|---|---|
| 数字、短符号 | 约 80–250 点 | **P0** | 成本低、可读性高、叙事价值强 |
| 2–4 个短字符 | 约 200–800 点 | **P0/P1** | 受字体和字号影响大 |
| 一句话 | 通常 1000+ 点 | P2 | 不做常驻，仅静止时可能可读 |
| 整幅画面 | 通常 5000+ 点 | **不做** | 不承诺用粒子重建照片或复杂图像 |

在 `roleplay-ai` 中，短暂聚成 `valence -0.31` 再散掉，可表达“面具滑了一下”。
这是一种叙事装置，而不是对用户的诊断或环境干预。

## 0.5 为什么不是现成库的薄封装

| 方案 | 缺口 |
|---|---|
| CSS / GSAP | 没有粒子级多点扩散和目标编队 |
| 传统 Boids | 自由群体行为不等于指定目标成形；cohesion 还可能破坏字形 |
| 通用粒子引擎 | 偏场景和转场，未必适合作为既有 DOM 的轻量覆盖层 |
| DOM 拆解库 | 通常只解决“拆”，不解决“聚成任意点集” |
| 手写 | 容易重踩密度、种子重叠、逐帧滤镜、生命周期泄漏等坑 |

本库不是完整 Boids，而是 **formation flocking（目标编队）**：只保留局部分离，加入明确目标吸引。
`murmuration` 是审美命名，不是完整 Boids 算法声明。

---

# 一、定位与成功标准

## 1.1 核心模型

```text
扩散：粒子属于 K 个种子区域，速度按面积均匀分布初始化，向外衰减扩散
聚集：每颗粒子受目标吸引、局部分离与阻尼，使用同一个固定步长积分器
```

## 1.2 三个必须内置解决的坑

| 坑 | 原因 | 默认解法 |
|---|---|---|
| 空心冲击波 | 所有粒子同速、同时到达同一半径 | 圆盘采样使用 `r = R * sqrt(u)`，并加入方向/速度抖动 |
| 多种子重叠亮带 | 同一点被多个圆盘重复覆盖 | 源点按最近种子做 Voronoi 分配；重叠仅作可选效果 |
| 逐帧 filter 掉帧 | 每个粒子绘制都触发昂贵滤镜 | 预烘焙 sprite atlas，运行期不使用 `ctx.filter` |

## 1.3 成功标准与证据口径

| 指标 | 目标 | 口径 |
|---|---|---|
| 运行时依赖 | 0 | npm dependencies 为空；开发依赖不计 |
| 核心体积 | ≤12 KB min+gzip | 只含 core + Canvas2D + number/text/points + UMD；WebGL、预设、directive 另计 |
| 首次接入 | 3–5 行可运行 | 从安装到一次 `play()`，不含容器业务代码 |
| 默认性能预算 | 800 粒流畅 | v0.1 在约定测试机实测；不预先承诺所有设备 60fps |
| 扩展性能预算 | 2000 粒 Canvas2D、8000 粒 WebGL | 分别作为 v0.2/v0.3 实验门槛，未实测前不得写成“实测上限” |
| 无障碍 | reduce 默认无粒子 | 不创建粒子 canvas；显示文本仍由宿主保留 |
| 清理 | 无残留、无泄漏 | `destroy()` 后无自有 DOM、rAF、observer、监听器 |

**所有 fps、包体积、字形点数、接入耗时都要记录测试环境。没有测量就写“目标”，不写“实测”。**

---

# 二、七条架构硬约束

## 约束 1 · 不接管宿主画布

库在容器内插入自己的覆盖层，不读取或修改其他 canvas，不改变既有子元素的样式。

```js
const fx = new Murmuration({ container: document.querySelector('.stage') });
```

默认行为：

- canvas 使用 `position:absolute; inset:0; pointer-events:none; aria-hidden:true`。
- 容器若原为 `position:static`，仅对容器设置 `position:relative`，并在 `destroy()` 时恢复原值。
- 不修改容器 `overflow`；需要裁剪时使用自己的绝对定位 wrapper。
- `zIndex` 可配置；宿主负责层叠上下文。
- DPR 默认封顶 2；CSS 像素作为公开坐标单位。
- `ResizeObserver` 更新后备尺寸；尺寸变化时重新映射目标，已在飞行的播放可选择重采样或取消，默认重采样。

## 约束 2 · 不假设框架

核心是原生 ES 类，无框架 API。React/Vue 适配器属于后续独立薄包，核心不能 import 它们。

## 约束 3 · 不假设构建工具

MVP 发布：

- `dist/index.mjs`：ESM；
- `dist/murmuration.umd.min.js`：浏览器 `<script>`，暴露 `window.Murmuration`；
- `dist/index.d.ts`：类型；
- CJS 按实际用户需求增加，不与 UMD/IIFE 重复计算预算。

无构建接入不得依赖 CDN 才能运行；严格 CSP 项目可自托管脚本。

## 约束 4 · 不假设目标形状

```ts
interface Sampler {
  sample(ctx: SampleContext): SamplePoint[] | Promise<SamplePoint[]>;
}
```

内置 `number/text/points`，后续增加 `image/domRect`。自定义 sampler 只存在于受信任的 JS API，
**LLM directive 不允许引用函数、URL 或任意选择器**。

## 约束 5 · 不假设种子来源

MVP 支持 `grid/random/manual`，后续支持 `dom/saliency`。
`dom` 只从宿主显式给出的元素列表读取几何信息，不接受模型传入的任意 CSS selector。

## 约束 6 · 不假设可以运动

`motion: 'respect'` 为默认值。`prefers-reduced-motion: reduce` 或 `motion:'off'` 时：

- 不创建粒子 canvas，不启动 rAF；
- 不自动改写宿主 DOM；
- 若播放包含可访问文本，宿主继续显示原文；
- 若宿主需要视觉交叉淡化，可显式调用独立 fallback helper；默认 `play()` 返回 `Playback`，其 `done` 结算为 `{ status:'skipped', reason:'reduced-motion' }`。

`motion:'force'` 只用于明确的用户选择，不允许模型指令设置。

## 约束 7 · 不假设粒子数充裕

- 目标点少于粒子数：允许一点对多粒子，但最终由最小间距和透明度避免亮斑。
- 目标点多于粒子数：默认按稳定顺序降采样到 `count`，而不是把未分配粒子的目标遗留在旧位置。
- `dev:true` 时报告原始点数、实际点数、降采样比例及建议 `step`。
- 采样器根据 `particleCount` 自动选择步长时，必须有上下限，避免零点和爆炸式点数。

---

# 三、能力边界

| 不做 | 原因/替代 |
|---|---|
| 常驻全页粒子介质 | 运动中的文字不可读，且持续耗电 |
| 用粒子重建整幅复杂画面 | 点数与收益不匹配；图片可用于来源采样，不承诺画面级重建 |
| 刚体、碰撞、软体、3D | 使用专门物理引擎或 three.js |
| 内建音频反应 | 可做宿主插件，不进核心 |
| AI 情绪判断、触发决策、用户授权 | 宿主业务职责 |
| 任意 DOM/WebGL 页面自动截图 | 独立且困难；见 §6.4 |
| 完整 Boids | 本库只使用 separation，不使用 alignment/cohesion |
| 在核心实现 MCP/插件平台 | 属外部分发或宿主集成，不是渲染引擎职责 |

---

# 四、公开 API 契约

## 4.1 最小示例

```js
import { Murmuration } from 'murmuration';

const fx = new Murmuration({ container: document.querySelector('.stage') });
const playback = fx.play({
  scatter: { seeds: 'grid', count: 6, duration: 350 },
  assemble: {
    sampler: { type: 'number', value: 0.44, size: 96 },
    duration: 500
  },
  hold: 1200,
  release: { to: 'fade', duration: 300 }
});
const result = await playback.done;
```

## 4.2 构造配置

```ts
type Unsubscribe = () => void;

interface MurmurationOptions {
  container: HTMLElement;
  renderer?: 'canvas2d' | 'webgl' | 'auto'; // v0.1 只有 canvas2d；请求 webgl 时明确回落
  dpr?: number | 'auto';                   // auto 封顶 2
  zIndex?: number;                         // 默认 3
  antialias?: boolean;                     // Canvas2D sprite 已抗锯齿；不依赖运行期 filter

  count?: number;                          // 默认 800；公开上限由后端配置决定
  sizeRange?: [number, number];             // CSS px，默认 [1.4, 3.4]
  alphaRange?: [number, number];            // 默认 [0.55, 1]
  texture?: 'circle' | 'soft' | 'square' | HTMLImageElement | HTMLCanvasElement;

  damping?: number;                         // 60Hz 参考值，默认 0.965；内部换算到 dt
  separationRadius?: number;                // CSS px，默认 20
  separationWeight?: number;                // 默认 30；v0.1 标定后冻结单位
  attractWeight?: number;                   // 默认 900；v0.1 标定后冻结单位

  motion?: 'respect' | 'force' | 'off';
  seed?: number | string;                   // 可复现随机数；视觉测试必须固定
  autoCleanup?: boolean;                    // 播完清空，不销毁实例
  dev?: boolean;
  throwOnError?: boolean;                   // 默认 false
}
```

权重单位必须在实现前通过基准场景标定，不能直接把不同阻尼下的数字当成物理常数。
公开配置和 preset 一经发布，不得无版本地改变其视觉语义。

## 4.3 播放与控制

```ts
type PlayStatus = 'completed' | 'cancelled' | 'skipped' | 'failed';
type SkipReason = 'reduced-motion' | 'zero-size' | 'destroyed' | 'unsupported';

interface PlayResult {
  status: PlayStatus;
  reason?: SkipReason | string;
  error?: Error;
}

interface Playback {
  id: number;
  done: Promise<PlayResult>; // 正常完成、跳过、取消均 settle；不会永久 pending
  stop(opts?: { fadeOut?: number; reason?: string }): Promise<PlayResult>;
}

play(timeline: Timeline): Playback;
stop(opts?: { fadeOut?: number; reason?: string }): Promise<PlayResult>;
destroy(): void;
set(options: Partial<Omit<MurmurationOptions, 'container'>>): void;
on(event: MurmurationEvent, handler: Function): Unsubscribe;
```

**并发规则**：同一实例同时只有一个活动播放。新 `play()` 先取消旧播放，再初始化新播放；
旧 `done` 以 `{status:'cancelled'}` 结算。旧播放的异步采样完成后必须检查 playback id，不能覆盖新播放。

**错误规则**：默认不让装饰层异常击穿宿主；错误通过 `on('error')` 和 `PlayResult` 暴露。
`throwOnError:true` 时 `done` reject，但取消和 reduced-motion 跳过不属于异常。
开发模式不能把“静默”变成吞掉所有诊断。

## 4.4 核心 Timeline（唯一渲染契约）

```ts
interface Timeline {
  scatter?: {
    seeds?: 'grid' | 'random' | 'manual' | SeedStrategy;
    points?: Array<{ x: number; y: number }>; // manual 必填
    count?: number;                  // 默认 6，范围 1..24
    colors?: 'uniform' | 'custom' | 'from-dom' | 'from-image';
    palette?: string[];              // custom 时最多 8 个
    duration?: number;               // 默认 350ms
    speed?: number;                  // 峰值 CSS px/s，默认 320
  };
  assemble: {
    sampler: Sampler | SamplerConfig;
    duration?: number;               // 默认 500ms
    easing?: 'inOut' | 'out' | ((t: number) => number);
  };
  hold?: number;                     // 默认 1000ms；0 表示跳过
  release?: {
    to?: 'fade' | 'scatter';
    duration?: number;               // 默认 300ms
  };
}
```

核心 API 可以接收函数和自定义对象；**directive 只是这个契约的安全 JSON 子集**，见 §15.3。
所有时长使用毫秒，所有公开坐标和尺寸使用 CSS px。

## 4.5 采样器

```ts
interface SamplePoint {
  x: number;
  y: number;
  color?: [number, number, number]; // RGB 0..255
  weight?: number;                  // v0.1 不实现；预留时不进入稳定类型
}

interface SampleContext {
  width: number;
  height: number;
  particleCount: number;
  signal: AbortSignal;
}

type SamplerConfig =
  | { type: 'text'; value: string; font?: string; size?: number; step?: number; color?: string }
  | { type: 'number'; value: number | string; size?: number; step?: number; color?: string }
  | { type: 'image'; src: HTMLImageElement | HTMLCanvasElement; step?: number }
  | { type: 'domRect'; elements: Element[]; mode?: 'fill' | 'edge'; step?: number }
  | { type: 'points'; points: Array<[number, number]> };
```

约定：

- 返回点以容器左上角为原点，避免“相对原点或归一化”的双重语义。
- 采样器负责裁剪到合法边界；核心再做一次有限数校验和最大点数限制。
- 文本采样前等待 `document.fonts.ready` 或明确指定字体加载完成；失败则使用 fallback font 并报告。
- 图片源必须已加载且未受跨域污染；异步获取由宿主完成，核心不隐式发网络请求。
- `NaN/Infinity`、空点集、全透明采样均返回可诊断错误，不进入死循环。

## 4.6 生命周期事件

`scatterStart/scatterEnd/assembleStart/assembleEnd/holdStart/releaseEnd/error/cancelled`。
`assembleStart` 携带 `{ requestedPoints, usedPoints, particleCount }`。
事件回调异常被隔离并上报，不能中断引擎清理。

---

# 五、架构与算法

```text
Public API / Playback state machine
        ↓
Timeline orchestration
        ↓
Sampler + Seeds + Color + Pairing   ← 仅初始化或阶段切换时运行
        ↓
Field fixed-step simulation         ← 每帧唯一持续计算
        ↓
Canvas2D / optional WebGL renderer
```

## 5.1 时间步与帧循环

`dt` 不能直接无上限地交给积分器。采用固定模拟步长（如 1/120s 或 1/60s，实现时标定），
每帧限制累计时间和最大子步数，防止后台恢复后“爆炸式追帧”。

- 使用 `performance.now()` 计算时间；阶段时长以时间轴为准，不按帧数。
- `document.hidden` 时取消 rAF；恢复时重置时间基准，不补算隐藏期间模拟。
- 阻尼用指数形式换算到实际步长，保证 60Hz/120Hz 下观感接近。
- 粒子的位置、速度使用结构化数组或等效紧凑存储，避免每帧分配对象。
- 一帧内先统一计算力，再统一积分，避免数组遍历顺序改变结果。

## 5.2 同一积分器，不同阶段参数

```ts
// 伪代码：先初始化所有力，再统一更新
forceX = (targetX - x) * attractWeight + separationX * separationWeight;
forceY = (targetY - y) * attractWeight + separationY * separationWeight;
velocity = (velocity + force * fixedDt) * dampingFor(fixedDt);
position += velocity * fixedDt;
```

| 阶段 | 目标吸引 | 初速度/外力 | 目标 |
|---|---:|---|---|
| scatter | 0 | 由种子初始化速度，按时间衰减； separation 可选 | 无目标 |
| assemble | 标定值 | separation | 分配后的采样点 |
| hold | 更高吸引或临界阻尼弹簧 | separation 限幅 | 同一采样点，收敛后停止不必要的模拟 |
| release:fade | 保持或弱吸引 | alpha 衰减 | 防止淡出时字形崩坏 |
| release:scatter | 0 | 新的低幅初速度 | 无目标 |

**不要写“hold 必然 0.2s 收敛”**。验收应以字体快照和位置误差阈值实测；
达到阈值后可冻结粒子，仅保留静态绘制，降低耗电。

分离力必须限幅。重合粒子不能只靠 `d2 < 1e-6` 跳过，应使用稳定伪随机方向拆开，
否则完全重合会永久形成亮斑。

## 5.3 初始化与种子分配

1. 宿主提供来源点/颜色，或由库在指定矩形内生成源点。
2. 每个源点只分配给最近种子；距离相同用稳定索引打破平局。
3. 使用带固定 seed 的 PRNG 生成方向、半径和抖动。
4. `r = R * sqrt(random())` 仅保证圆盘面积均匀；若要有机效果，再叠加受控噪声。
5. `scatter` 不能靠“目标=当前位置”产生运动；必须显式初始化速度或外力。

来源为现有 DOM 时，MVP 不要求完整像素级复刻：可从元素矩形/显式点表/宿主位图获取源点。
“任意 DOM 区域”是接入目标，不等于库承诺无依赖完整 DOM 栅格化。

## 5.4 Pairing：守恒且可测试

双轴排序是低成本启发式，不声称“与最优几乎不可分辨”。v0.1 用视觉基线验证，
必要时比较角度排序、分层网格或近似最近邻，但不在转场中运行匈牙利算法。

```ts
function assignTargets(particles: Particle[], targets: Point[]): void {
  const sortedParticles = [...particles].sort(compareXY);
  const sortedTargets = [...targets].sort(compareXY);
  if (!sortedTargets.length) throw new EmptySampleError();

  // targets < particles：允许多个粒子共用一个目标，后续做间距/透明度处理
  // targets > particles：先稳定降采样，再一对一分配
  sortedParticles.forEach((p, i) => {
    p.target = sortedTargets[i % sortedTargets.length];
  });
}
```

测试必须分别覆盖 `targets = particles`、目标较少、目标较多、空目标和重复坐标。
“无重复、无遗漏”只适用于一对一情形，不能作为所有情形的统一断言。

## 5.5 空间哈希

- cell size 与 separation radius 一致；查询相邻 9 格。
- 使用可复用 bucket，避免每帧创建大量数组和字符串键。
- 邻接结果与暴力搜索做随机等价测试。
- 不以“2000 粒每帧 2 万浮点”作为先验事实；实际比较次数取决于空间密度。
- 极端聚集时可能退化，需要邻居数上限/力限幅，并在基准中包含最坏分布。

---

# 六、渲染、来源捕获与性能

## 6.1 后端策略

| 后端 | 定位 | 何时做 |
|---|---|---|
| Canvas2D | 默认；核心包；sprite atlas + 批量绘制 | **v0.1** |
| WebGL | 可选子入口；大数据量或更丰富逐粒子属性 | **v0.3，仅确有预算需要时** |

`renderer:'auto'` 在只有 Canvas2D 时选择 Canvas2D；将来依据粒子数、能力和基准选择，
不能只按 `count` 猜测所有设备性能。WebGL 初始化失败可回落一次并报告；上下文丢失处理在 WebGL 阶段实现。

## 6.2 纹理与颜色

启动或首次使用时烘焙 `circle/soft/square`，运行期禁止 `ctx.filter`。
按离散 alpha/size 档位缓存 sprite，避免无界 atlas。
Canvas2D 逐粒子着色可能昂贵；v0.1 先支持有限调色板和单色，基准后再开放任意颜色。

## 6.3 性能预算与测量

以下均为**待验证预算**，不是既有实测结论：

| 项目 | 初始预算 | 验证方式 |
|---|---:|---|
| 首次初始化（含 atlas） | ≤80ms | 固定桌面测试机，warm/cold 分开记录 |
| 800 粒默认场景 | 接近显示器刷新率，P95 帧耗时不持续超预算 | 真机 rAF 帧分布 |
| 2000 粒 Canvas2D | 目标 ≥55fps | 固定场景、固定设备、200 帧以上 |
| `step()` 算法回归 | 相对基线退化不超过 10% | CI 确定性运算计时，多轮中位数 |
| 内存/rAF/listener | 重复播放不持续增长 | 自动化计数 + heap 趋势 |

**共享 CI 不用绝对 fps 作为硬门槛**，因为宿主机负载和虚拟化会让结果失真。
CI 做确定性算法回归；绝对 fps 在固定物理设备或固定 benchmark runner 验收。

## 6.4 DOM / Canvas / 图片捕获边界

本库接受点、矩形和宿主准备好的位图，不内建通用页面截图。

- `html2canvas` 等工具不能天然捕获所有 WebGL/跨域内容，也不能保证样式完全一致。
- WebGL 读回取决于创建上下文和渲染时机；`preserveDrawingBuffer:true` 有性能代价，不能默认开启。
- Electron `capturePage()` 属于宿主能力，不进入浏览器核心。
- 跨域图片没有正确 CORS 授权时会污染 canvas；必须预检并在失败时降级。
- 文档提供“显式点表、宿主位图、应用内分层合成”三种路径，不承诺任意网页一键粒子化。

---

# 七、预设

预设属于 `murmuration/presets` 子入口；调用返回核心 `Timeline`，不发明第二套配置格式。

```js
import { presets } from 'murmuration/presets';

const timeline = presets.ash({
  assemble: { sampler: { type: 'text', value: '再见' } }
});
fx.play(timeline); // 返回 Playback；需要完成状态或取消时保留该句柄
```

| 预设 | 观感 | 用途 |
|---|---|---|
| `smoke` | 中速、柔和 | 默认通用 |
| `fire` | 快速、高能量 | 强调/警示，需特别注意频闪 |
| `water` | 低速、黏滞 | 平静场景 |
| `ink` | 低速、扩散 | 中文/书法视觉 |
| `dust` | 轻、缓慢 | 极静场景 |
| `ash` | 低幅、下落 | 告别/结束 |

预设只冻结参数，不承诺审美适配所有项目。每个预设均需固定随机种子的视觉基线，
并验证 reduced-motion 下同样完全跳过。

---

# 八、框架适配器

## React（v0.3）

- `useEffect` 内创建实例，cleanup 中 `destroy()`。
- `StrictMode` 双挂载可重复执行且无残留。
- ref 尚未挂载、SSR、container 更换均有明确行为。
- hook 返回稳定控制对象，不因每次 render 重建实例。

## Vue（v0.3）

`onMounted/onUnmounted` 管理生命周期；响应式配置通过显式 `set()` 同步，避免无意重播。

## Web Component（暂缓）

`<murmuration-layer>` 涉及 slot、尺寸、shadow DOM 和宿主层叠上下文，不应只凭“天然隔离”就列为必做。
在至少两个真实项目需要声明式接入后再立项，不阻塞 v1.0。

---

# 九、无障碍、可见性与降级矩阵

| 条件 | 行为 |
|---|---|
| `prefers-reduced-motion: reduce` | 返回 skipped；0 粒子、0 rAF、0 自动 DOM 改写；监听偏好变化并停止后续播放 |
| `motion:'off'` | 同上，但不修改系统偏好 |
| Canvas2D 不可用 | 返回 unsupported；不抛未捕获异常 |
| WebGL 上下文丢失 | WebGL 阶段实现：阻止默认行为、尝试恢复一次、失败回落/结束 |
| 页面隐藏 | 停止 rAF；恢复时重置时钟，不追帧 |
| 容器尺寸为 0 | 返回 skipped；observer 可在后续播放时重新读取尺寸 |
| 容器移除/实例 destroy | 取消异步任务与 rAF，解绑事件和 observer |
| 低性能设备 | 优先使用实测自适应降级，不仅凭 `hardwareConcurrency` 判断 |
| 采样失败/图片污染 | 本次 failed 或 skipped，宿主原内容不受影响 |

canvas 始终 `aria-hidden="true"`。粒子文本不是可访问文本的替代品，宿主必须保留语义化内容。
自动降低闪烁、亮度突变和大面积运动；不能仅靠 reduced-motion 处理所有安全问题。

---

# 十、打包与分发

## 10.1 产物

| 文件/入口 | 阶段 | 预算（min+gzip） |
|---|---|---:|
| `dist/index.mjs` | v0.1 | core ≤12KB |
| `dist/murmuration.umd.min.js` | v0.1 | 同一 core 预算 |
| `dist/index.d.ts` | v0.1 | 不计 gzip 预算 |
| `murmuration/directive` | v0.1 | 独立 ≤4KB，目标而非既有事实 |
| `murmuration/presets` | v0.2 | 独立计量 |
| `murmuration/webgl` | v0.3 | 独立计量 |

`directive` 不依赖渲染核心，可用于服务端校验；浏览器和 Node 都不能依赖 DOM 全局变量。
`sideEffects:false` 只在确认模块顶层无副作用后设置。

## 10.2 package.json 原则

- 明确 `exports`、types、browser 使用方式和 files 白名单。
- 不在 exports 中声明尚未生成的文件。
- `docs/prompt.md`、schema、变更日志和安全说明随包发布。
- 对 ESM、UMD、Node directive 分别做真实安装冒烟测试。
- 发布前检查 npm 名称可用性、包名占用和商标，不预设“名称没被占用”。

License 计划为 MIT；正式发布前确认所有代码、字体样例、图片样例和第三方素材均可再分发。

---

# 十一、测试、基准与完成定义

## 11.1 测试分层

| 层 | 工具 | 重点 |
|---|---|---|
| 单元 | Vitest | PRNG、配对、空间哈希、采样边界、固定步长、directive、schema |
| 状态机 | Vitest + fake timers/AbortController | 连播、取消、异步采样竞争、destroy、Promise 结算 |
| 浏览器集成 | Playwright | DOM 清理、DPR/resize、字体、CORS、reduced-motion、后台恢复 |
| 视觉回归 | Playwright 截图 | 固定字体、随机种子、时间点和 DPR；允许抗锯齿容差，不盲目逐像素零误差 |
| 性能 | 固定 benchmark harness | 帧分布、首帧、step、内存趋势；记录设备和版本 |
| 安全 | 单元 + fuzz | 非 JSON、深层/超长输入、未知键、原型污染键、数值边界、流式残片 |

## 11.2 必须通过的断言

- `pair/assignTargets` 三种数量关系均守恒，所有粒子都有合法目标。
- 空间哈希与暴力邻居搜索对随机及高密度点集等价。
- 同一 seed + 同一输入产生同一初始状态；不同刷新率下轨迹误差在预算内。
- 完全重合粒子不会永久粘在一起；所有位置和速度保持有限数。
- 文本空字形、字体未加载、点数过多/过少均安全结束。
- reduce/off 下不创建粒子 canvas、不启动 rAF。
- 播放中再次 `play()`：旧 Promise 以 cancelled 结算，旧异步采样不会污染新播放。
- `stop()`、`destroy()`、组件卸载均幂等；连续播放无 listener/rAF/observer 增长。
- `ResizeObserver`、DPR 改变和页面后台恢复不会产生 NaN 或瞬移追帧。
- directive 只返回安全 Timeline；`__proto__`、函数、URL、HTML、未知键不会进入配置。

## 11.3 每个版本的完成定义（DoD）

代码完成不等于版本完成。每个版本必须同时具备：

1. 核心测试和安全测试通过；
2. 文档示例复制后可运行；
3. 真实浏览器 demo 通过；
4. 包体积、安装产物和类型冒烟通过；
5. 对应验收项有记录，未达标项明确降级或砍范围；
6. 不为了赶清单跳过 reduced-motion、取消/清理和错误处理。

---

# 十二、路线图与止损门槛

工期按 1 名熟悉图形与前端的工程师估算，是规划假设，不是承诺。
每阶段先验证再继续；视觉不成立时停止扩张，而不是靠 WebGL/MCP 掩盖核心问题。

## v0.1 · 核心闭环（约 1–2 周）

**范围**

- Field：固定步长、attract、separation、damping、空间哈希。
- Scatter：grid/random/manual、 seeded PRNG、Voronoi 分配。
- Sampler：number/text/points，含字体和边界处理。
- Pairing、Canvas2D atlas、完整四段时间线。
- 播放状态机：连播、停止、异步取消、destroy、错误结果。
- reduced-motion、零尺寸、后台暂停、resize。
- ESM + UMD + d.ts。
- `murmuration/directive`：解析、校验、安全映射、流式结果协议。
- 一个真实项目 demo：散 → 聚成数字 → 驻留 → 淡出。

**验收/止损**

- 在 `roleplay-ai` 跑通完整闭环，宿主无需 fork 库。
- 固定种子视觉评审通过；若仍像冲击波/噪点，先修算法，不进入适配器和 WebGL。
- 800 粒达到约定测试机预算；未达到可先降低默认 count，不虚报 2000 粒能力。
- reduced-motion、取消和清理测试全部通过。

**不在此阶段**：image/domRect、saliency、六预设、WebGL、框架适配器、MCP、文档站。

## v0.2 · 可复用（约 2 周）

- image/domRect、dom/manual 扩展、显式来源颜色。
- 预设子入口、运行时 `set()`、完整事件与 dev 诊断。
- `docs/prompt.md`、安全说明、capture 指南。
- 单元/状态机/Playwright/视觉基线齐备。
- 至少一个静态 HTML 和一个非 roleplay-ai 的 L2 demo 接入。

**验收**：新宿主按一页快速开始在 30 分钟内完成接入；记录实际耗时和阻塞点。

## v0.3 · 平台适配（约 2 周，按证据裁剪）

- 只有 Canvas2D 实测不足时开发 WebGL 子入口。
- React/Vue 薄适配器，各自真实示例。
- 固定设备性能基准与算法 CI 回归护栏。
- 一个已有事件系统的 L3 外部项目接入验证。

**验收**：适配器 SSR/卸载无泄漏；WebGL 若开发，需验证上下文丢失和真实收益，否则不发布。

## v1.0 · 稳定（发布前约 1 周）

- API 冻结、semver、完整 d.ts、安全与迁移说明。
- Chrome/Safari/Firefox/Edge 矩阵；iOS Safari/Android 真机抽测。
- 包体积与许可证审计；npm/CDN/自托管安装测试。
- 文档站只包含已验证能力和可运行 demo。

**不在 v1.0 关键路径**：Web Component、SillyTavern 扩展、`murmuration-mcp`。
这些应在有真实外部用户或明确需求后单独立项，避免首发范围失控。

---

# 十三、风险清单

| 风险 | 概率 | 影响 | 应对 |
|---|---|---|---|
| 视觉效果不成立 | 中 | 致命 | v0.1 真实像素评审；失败先停止扩平台 |
| Canvas2D 达不到预算 | 中 | 高 | 降低 count/颜色/atlas 档位；确有收益再做 WebGL |
| 固定步长或权重导致不同设备观感不同 | 中 | 高 | 多刷新率轨迹测试；标定后冻结参数语义 |
| 异步字体/图片/采样造成竞态 | 高 | 高 | playback id + AbortSignal + 状态机测试 |
| 指令被频繁滥用 | 高 | 中 | prompt 约束 + 宿主频率限制 + 使用统计；不宣称 prompt 必然有效 |
| 指令被当作环境控制通道 | 中 | 高 | 双通道语义、字段白名单、后端授权 |
| 自动 DOM 捕获达不到预期 | 高 | 高 | 明确输入边界；宿主提供位图/点表 |
| 包体积超标 | 中 | 中 | 子入口拆分；CI size-limit；先砍功能不砍安全 |
| Safari/移动端性能或生命周期异常 | 中 | 高 | 早测真机；后台暂停、DPR 上限、自适应粒子数 |
| 绝对 fps 在共享 CI 抖动 | 高 | 中 | 算法回归与固定设备绝对性能分开 |
| 生态建设挤占核心开发 | 高 | 高 | MCP/扩展/Web Component 移出首发关键路径 |
| 无人使用 | 高 | 中 | 先验证 2–3 个真实接入，再决定生态投入 |

README 必须声明：**本库不负责把任意页面变成一张图，也不负责判断何时适合进行情绪相关视觉表达。**

---

# 十四、与 roleplay-ai 的关系及首个接入

## 14.1 关系

- `roleplay-ai` 是首个使用方和严格验证环境，不向核心泄漏业务类型。
- 核心不 import 项目代码，不认识角色、情绪、SSE 或 `AmbienceConsent`。
- 接入层可以独立放在宿主仓库；库更新通过版本约束管理。
- 先真实场景验证，再开源推广。

## 14.2 首个接入任务

按现有文本指令和 SSE 通道接入，不为一个前端动画另起 MCP 进程。

| 工作 | 责任方 |
|---|---|
| 增加 `murmur` 指令解析分支，剥离显示文本 | 宿主 + directive |
| 把安全 DTO 映射为 Timeline，调用 `fx.play()` | 宿主 |
| 保留角色原文和可访问内容 | 宿主 |
| 限制每轮次数、总时长、文本长度和触发频率 | 宿主 + directive 提供统计 |
| 新增 ambience 授权设置和事件（若未来需要） | 宿主后端/产品 |
| 粒子渲染、降级、清理 | 库 |

“约 60 行”只能作为待验证估算，不能作为验收承诺；以“不改库、不新增协议、职责不混”作为标准。

## 14.3 双通道语义

| | A. `murmur` 文本指令 | B. `ambience` 结构化事件 |
|---|---|---|
| 决策者 | 模型/角色 | 系统/后端规则 |
| 语义 | 角色自己的短暂表达 | 用户环境变化 |
| 例子 | 粒子聚成数字后散掉 | 调整曝光、色温、音乐 |
| 权限 | 低，仍需频率与安全限制 | 高，必须显式授权、可撤销 |

**directive 永远没有 ambience、曝光、音频、URL、任意 CSS 或 DOM 控制字段。**

---

# 十五、接入指南

## 15.1 接入职责

| 事项 | 负责方 |
|---|---|
| 命令来源（点击、AI、滚动、事件） | 宿主 |
| JSON 子集格式、解析、校验、映射 | 库 `directive` |
| 教模型何时少量使用 | 库提供模板，宿主最终审查 |
| overlay、渲染、生命周期 | 库核心 |
| 流式聚合、权限、频率、用户设置 | 宿主 |

核心结论：**接入 = 用宿主已有管道，把安全 Timeline 子集交给 `fx.play()`。**

## 15.2 接入阶梯

| 级别 | 宿主 | 接入方式 |
|---|---|---|
| L0 | 静态网页 | 自托管 UMD + 构造实例 + `play()` |
| L1 | 有 JS、无模型 | ESM + 业务事件调用 `play()` |
| L2 | 有 LLM、无指令系统 | `parseDirective()` + prompt + 前端调用 |
| L3 | 已有模型到前端通道 | 在现有分支中解析并映射，不新增协议 |
| L4 | 模型在第三方客户端 | 另行评估 MCP/扩展；不是核心渲染前提 |

## 15.3 Directive DTO 与核心 Timeline 的唯一映射

推荐 fenced JSON：

````text
我来晚了。```murmur
{"assemble":{"number":-0.31},"hold":1200}
```
````

```js
import { parseDirective } from 'murmuration/directive';

const result = parseDirective(fullText, { limits: defaultLimits });
// 多指令时返回数组，绝不靠“只取第一个”隐式吞掉其余指令：
// {
//   clean: string,
//   directives: Array<{ timeline?: Timeline, errors: DirectiveError[], range:[number,number] }>,
//   stats: { found:number, valid:number, rejected:number }
// }
```

### DTO（安全子集）

```ts
interface MurmurDirective {
  scatter?: {
    seeds?: 'grid' | 'random'; // directive 不开放 manual/dom/saliency
    count?: number;
    duration?: number;
    speed?: number;
    palette?: string[];
  };
  assemble: {
    number?: number | string;  // 与 text 二选一
    text?: string;
    size?: number;
    duration?: number;
  };
  hold?: number;
  release?: { to?: 'fade' | 'scatter'; duration?: number };
}
```

### 映射规则（必须只有一份实现）

```text
assemble.number → { type:'number', value, size }
assemble.text   → { type:'text', value, size }
assemble.duration → assemble.duration
scatter/hold/release → 同名字段经校验后复制
```

- `assemble.number/text` 必须恰好一个；`oneOf` 同时禁止两者都存在。
- 只有 DTO 字段可进入 directive；核心 Timeline 的函数、自定义 sampler、elements、motion、renderer 等不开放。
- `roleplay-ai` 的现有内联格式通过独立 adapter 转成同一个 DTO，**不复用另一套正则直接构造 Timeline**。
- 解析失败不产生半有效配置；该指令 rejected，`clean` 是否移除无效块采用明确统一策略并测试。
- schema 与运行时校验必须同源生成或做一致性测试，避免“schema 允许、执行器拒绝”的漂移。

建议默认限制：`scatter.count 1..24`、时长上限 5000ms、`hold 0..10000ms`、
文本按 Unicode 码点限制（MVP 建议 8 个码点，而不是宣称 24 字都可读）、palette 最多 8 项、
所有数值必须有限。上限只是资源安全，不代表视觉可读性。

## 15.4 流式输出协议

SSE/流式文本不能直接把每个 token 交给 `JSON.parse`：

1. 宿主聚合流，识别未闭合的 ```` ```murmur ```` 块。
2. 不完整块保留在缓冲区，不进入显示文本，也不执行。
3. 只有在代码块闭合、JSON 完整、schema 通过后才产生 directive。
4. `done/abort` 时仍未闭合的块按协议标记为 rejected/incomplete，不执行半截指令。
5. 同一轮多条指令全部返回，由宿主按频率策略决定执行哪一条；拒绝原因可观测。
6. 解析器不自行猜测代码块跨 chunk 的规则；宿主把累计文本或明确 chunk 状态交给流式 adapter。

## 15.5 Prompt 模板

### 标准版（L2）

```text
你可以在确有必要时插入一个 ```murmur 代码块，内容为 JSON：
{"scatter":{"seeds":"grid"},"assemble":{"number":-0.31},"hold":1200}

规则：
1. 每轮最多一次；不使用是默认状态。
2. assemble 只使用 number 或 text 之一；text 不超过 8 个字符。
3. 只表达自己的短暂状态，不要求用户行动，不写入隐私信息。
4. 不输出未列出的字段，不输出 URL、HTML 或代码。
5. 它不能改变曝光、音乐、设备或用户环境。
```

### 角色扮演补充（L3）

```text
这是表达“难以直接说出口的状态”的罕见通道。
只在明显情绪转折时使用，不作常规装饰，也不保证对方一定看见。
```

prompt 只是降低滥用的手段，**不是安全边界**；是否有效必须通过实际模型和宿主日志评估。

## 15.6 外部宿主与 MCP 的定位

- SillyTavern 等已有扩展/消息事件的宿主：优先使用已有扩展 API。
- Vue/React 宿主：使用薄适配器，不另造模型通道。
- 已有 MCP 的项目：复用其事件和插件体系，不因为本库再引入一套。
- 模型位于第三方客户端时，MCP/客户端扩展可作为独立分发项目评估。

MCP Apps 的协议版本、宿主支持和 UI 能力会变化；若未来立项，必须根据当时官方规范重新验证，
不把本计划中的外部协议描述当成稳定 API，也不阻塞核心 v1.0。

## 15.7 安全约束

**LLM 输出是不可信输入。**

- 只使用 `JSON.parse` 和白名单映射，绝不 `eval`/`Function`。
- 解析前限制指令总字节数、块数量和嵌套深度；防止超长输入拖垮主线程。
- 丢弃或拒绝未知键，策略保持一致；推荐整个指令拒绝并报告，便于发现模型漂移。
- 所有数值检查 `Number.isFinite` 并 clamp/拒绝；长度按码点而非 UTF-16 code unit 统计。
- 不接受 URL、HTML、CSS、函数、任意 selector、任意字体文件或网络获取。
- `__proto__` 等键只作为普通不可信字段处理；最终配置通过显式属性构造，不做深层 merge。
- `parseDirective` 不操作 DOM、不播放、不修改用户设置。
- 频率限制、授权和内容政策在宿主执行；库提供 `stats` 和错误信息。

---

# 十六、最终验收

## A 组 · 核心能力

| # | 场景 | 通过标准 |
|---|---|---|
| 1 | 无构建静态 HTML | 自托管 UMD + 5 行内跑通，严格 CSP 下无 eval |
| 2 | 真实 roleplay-ai 用例 | 数字完整闭环；不 fork 库；不破坏聊天与既有 canvas |
| 3 | 生命周期 | 连播/取消/卸载/隐藏/resize 均无残留、无未结算 Promise |
| 4 | 可访问性 | reduce 下无粒子且原语义内容仍在；不是空白 |
| 5 | 性能 | 在记录的固定设备达到当前版本预算；报告 P50/P95 而非只报平均 fps |

## B 组 · 广泛接入

| # | 场景 | 通过标准 |
|---|---|---|
| 6 | 一个 L2 项目 | 一页快速开始 + prompt + directive，30 分钟内接入，记录实测 |
| 7 | 一个 L3 项目 | 复用已有通道，无新增协议，胶水目标 <100 行且职责清晰 |
| 8 | React/Vue（v0.3 后） | 适配器可安装，SSR/StrictMode/卸载测试通过 |

## 反向验收（任一即不通过）

- 为接入必须 fork 或修改核心。
- reduce 下空白、继续翻涌或失去原文。
- 新播放会被旧异步结果覆盖，或停止后 Promise 永久 pending。
- `destroy()` 后仍有 rAF、observer、监听器或自有 DOM。
- 通过“平均 60fps”掩盖持续卡顿，或把目标数字写成未实测结论。
- schema、DTO、核心 Timeline 各自维护且映射不一致。
- 模型能通过文本指令改变环境、加载 URL、执行代码或控制任意 DOM。
- 为了完成 v1.0 清单而同时强行交付未验证的 WebGL、MCP、扩展和文档站。

---

## 附：命名与下一步

`murmuration` 指椋鸟群飞现象，符合“大量粒子协同变形”的审美，但不代表实现完整 Boids。
备选名保留 `scatterfield`、`particulate`、`driftwood`；发布前实际检查 npm 与仓库可用性。

**优化后的下一步不是继续扩写计划，而是完成 v0.1 的三个验证：**

1. 一个固定种子的视觉原型，证明扩散不是冲击波、聚集能读清数字；
2. 一个完整播放状态机，证明连播、取消、reduce 和 destroy 都安全；
3. 一个 `roleplay-ai` 最小接入，证明安全 DTO → Timeline → 播放的链路足够短。

这三项成立后，再投入 WebGL、框架适配器和外部分发。
