/* ============================================================================
 * morph-test.js —— 粒子扩散最小验证（Gate 1 + Gate 2a）
 * ----------------------------------------------------------------------------
 * 目的：用真实像素回答一个问题——「页面从几个点散开成粒子，到底好不好看」。
 *       如果不难看，再谈取色合成（Gate 2b）、聚合（Gate 3）、全链路（Gate 4）。
 *
 * 设计依据（每条都对应计划文档里的一个约束）：
 *   1. Voronoi 分配 —— 每个粒子归到最近的种子，只在「自己的领地」扩散。
 *      否则多个圆盘重叠处密度翻倍，画面上是一条明显的亮带。
 *   2. 速度 = SPEED * sqrt(u) * rand(0.55,1.35)
 *      · sqrt(u) 让面密度恒定。所有粒子同速 → 同时到达同一半径 →
 *        画出一个越来越大的「空心圆环」（冲击波观感，一眼假）。
 *      · rand 抖动是「像烟」与「像烟花」的分界线，去掉它立刻变廉价。
 *   3. 阻尼 DAMP —— 一个乘法就是「水」和「爆炸」的全部差别。
 *   4. prefers-reduced-motion 时**完全不播**。本项目每个装饰层都守这条
 *      （rain.js / canvas-fx.js / index.css / pet.css），此处不例外。
 *
 * 纯装饰：任何异常静默失败，不影响主流程（先例见 rain.js / canvas-fx.js）。
 * 不碰 canvas-fx.js，独立 canvas 挂在 .stage 上，z-index:3。
 *
 * 触发：Ctrl+Shift+D   或   __morphTest.run()
 * ========================================================================== */
(function () {
  "use strict";

  var stage = document.querySelector(".stage");
  if (!stage) return;

  var reduce = window.matchMedia &&
    window.matchMedia("(prefers-reduced-motion: reduce)").matches;

  /* ------------------------------------------------------------ 可调参数 */

  var N = 800;          // 粒子数（Gate 1 建议 800，密集档 1500~2000）
  var DAMP = 0.965;     // 阻尼：0.99≈爆炸 / 0.965≈水烟 / 0.93≈黏稠
  var SPEED = 320;      // px/s 峰值速度
  var LIFE = 1.2;       // 秒，单颗寿命上限
  var JIT_LO = 0.55;    // 速度抖动下限（见设计依据 2）
  var JIT_HI = 1.35;    // 速度抖动上限
  var USE_SEED_COLOR = false;  // Gate 2a：true 则从种子位置的 DOM 取色

  /* ---------------------------------------------------------------- 画布 */

  var cv = document.createElement("canvas");
  cv.className = "morph-canvas";
  cv.setAttribute("aria-hidden", "true");
  cv.style.cssText = "position:absolute;inset:0;width:100%;height:100%;" +
    "pointer-events:none;z-index:3;opacity:0;";
  stage.appendChild(cv);
  var g = cv.getContext("2d");

  var W = 0, H = 0, DPR = 1;
  var parts = [], seeds = [];
  var raf = 0, t0 = 0, frames = 0, playing = false;
  var lastMs = 0;

  /* ------------------------------------------------------------- 工具 */

  function rand(a, b) { return a + Math.random() * (b - a); }
  function clamp(v, a, b) { return v < a ? a : (v > b ? b : v); }

  function measure() {
    var r = stage.getBoundingClientRect();
    W = Math.max(1, Math.round(r.width));
    H = Math.max(1, Math.round(r.height));
    // 与 canvas-fx.js:1636 的 Math.min(2, ...) 对齐，避免两层分辨率不一致
    DPR = Math.min(2, window.devicePixelRatio || 1);
    cv.width = Math.round(W * DPR);
    cv.height = Math.round(H * DPR);
    g.setTransform(DPR, 0, 0, DPR, 0, 0);
  }

  /* --------------------------------------------------------- 种子与取色 */

  /**
   * 6 个种子：3×2 网格 + 小幅抖动。
   * Gate 1 用网格是因为它最省事；真实实现应换成「按梯度显著度选点」
   * （种子落在角色轮廓 / 文字块边缘 / 控件密集处 → 从信息最密的地方开始碎裂）。
   */
  function pickSeeds() {
    seeds = [];
    var cx = [1 / 6, 3 / 6, 5 / 6];
    var cy = [1 / 4, 3 / 4];
    for (var j = 0; j < cy.length; j++) {
      for (var i = 0; i < cx.length; i++) {
        seeds.push({
          x: W * cx[i] + rand(-W * 0.05, W * 0.05),
          y: H * cy[j] + rand(-H * 0.05, H * 0.05)
        });
      }
    }
  }

  /**
   * 从种子位置的真实 DOM 抽一个代表性颜色（不需要截图 / html2canvas）。
   *
   * 局限（必须说清楚）：取不到 Live2D 角色的真实颜色 —— 角色是 canvas，
   * elementFromPoint 只会返回 canvas 元素本身，它的 backgroundColor 是透明的。
   * 所以这里取到的是**界面**的颜色（聊天区 / 输入框 / 背景渐变）。
   * 先回答「彩色散布比单色好看吗」，答案是好再去做 Gate 2b 的分层合成。
   */
  function seedColor(x, y) {
    var el = document.elementFromPoint(x, y);
    while (el && el !== document.body) {
      var cs;
      try { cs = getComputedStyle(el); } catch (_) { break; }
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
    // 兜底：与 canvas-fx.js 的暖色 TINTS[2] 一致，保证这一层不会忽然变冷色，
    // 与「白炽灯 + 蛾」的场景气质冲突。
    return [255, 236, 206];
  }

  /* ---------------------------------------------------------------- 建粒子 */

  function build() {
    pickSeeds();
    parts = [];

    for (var k = 0; k < N; k++) {
      // ① 先在全屏随机取点，归到最近的种子（Voronoi 分配）。
      //    这是「种子圆盘重叠 → 亮带」的解法：每个粒子只在自己的领地扩散，
      //    圆盘不会互相侵入，密度就均匀了。2000×6 = 12,000 次距离比较，
      //    一次性开销，可忽略。
      var px = Math.random() * W;
      var py = Math.random() * H;
      var best = 0, bd = 1e18;
      for (var s = 0; s < seeds.length; s++) {
        var qx = px - seeds[s].x;
        var qy = py - seeds[s].y;
        var d2 = qx * qx + qy * qy;
        if (d2 < bd) { bd = d2; best = s; }
      }
      var sd = seeds[best];

      // ② 起点：种子附近一小团（不是满屏撒开），所以开场能看出「从点上散开」
      var a0 = Math.random() * 6.2832;
      var r0 = Math.sqrt(Math.random()) * 26;
      var x = sd.x + Math.cos(a0) * r0;
      var y = sd.y + Math.sin(a0) * r0;

      // ③ 速度分布（见文件头设计依据 2）：sqrt(u) 保面密度恒定，抖动避免机械感
      var u = Math.random();
      var dir = Math.random() * 6.2832;
      var v = SPEED * Math.sqrt(u) * rand(JIT_LO, JIT_HI);

      // ④ 颜色
      var col;
      if (USE_SEED_COLOR) {
        var c = seedColor(sd.x, sd.y);
        // 每颗轻微扰动，避免整团死板同色
        var jit = rand(0.82, 1.15);
        col = "rgba(" + Math.round(clamp(c[0] * jit, 0, 255)) + "," +
                        Math.round(clamp(c[1] * jit, 0, 255)) + "," +
                        Math.round(clamp(c[2] * jit, 0, 255)) + ",";
      } else {
        col = "rgba(255,236,206,";
      }

      parts.push({
        x: x, y: y,
        vx: Math.cos(dir) * v,
        vy: Math.sin(dir) * v,
        // 半径必须有方差：一样大的点读成「均匀撒的粉」，不是「介质」
        r: rand(1.4, 3.4),
        col: col,
        a: rand(0.55, 1.0),
        life: LIFE * rand(0.75, 1.15)
      });
    }
  }

  /* ---------------------------------------------------------------- 每帧 */

  function frame(now) {
    var t = (now - t0) / 1000;
    var dt = Math.min(0.05, (now - lastMs) / 1000) || 1 / 60;
    lastMs = now;

    g.clearRect(0, 0, W, H);
    var alive = 0;

    for (var i = 0; i < parts.length; i++) {
      var p = parts[i];
      if (t > p.life) continue;
      alive++;

      // 阻尼衰减 —— 这一个乘法就是「水」和「爆炸」的全部差别
      p.vx *= DAMP;
      p.vy *= DAMP;
      p.x += p.vx * dt;
      p.y += p.vy * dt;

      // 生命末段淡出（70% 之后开始），避免粒子「啪」地消失
      var fade = 1 - Math.max(0, (t / p.life - 0.7) / 0.3);
      g.fillStyle = p.col + (p.a * Math.max(0, fade)).toFixed(3) + ")";
      g.beginPath();
      g.arc(p.x, p.y, p.r, 0, 6.2832);
      g.fill();
    }

    frames++;

    if (alive > 0) {
      raf = requestAnimationFrame(frame);
    } else {
      cv.style.opacity = "0";
      playing = false;
      raf = 0;
      g.clearRect(0, 0, W, H);
    }
  }

  /* ---------------------------------------------------------------- 触发 */

  function run() {
    if (reduce) {
      // 无障碍硬约束：不播粒子。
      // 真实实现里这里换成「纯 DOM 交叉淡入淡出」——无位移、无频闪、无亮度跳变。
      // 这不只是合规：偏好减少动效的人群（前庭障碍 / 偏头痛 / 光敏 / 焦虑）
      // 恰好是「需要安慰」的高发人群，给他们翻涌的页面方向是反的。
      console.info("[morph-test] prefers-reduced-motion 开启，跳过粒子");
      return;
    }
    if (raf) cancelAnimationFrame(raf);

    measure();
    if (W <= 1 || H <= 1) {
      console.warn("[morph-test] .stage 尺寸为 0，无法运行");
      return;
    }

    build();
    cv.style.opacity = "1";
    playing = true;
    frames = 0;
    t0 = performance.now();
    lastMs = t0;
    raf = requestAnimationFrame(frame);
  }

  window.addEventListener("resize", function () {
    if (raf) { cancelAnimationFrame(raf); raf = 0; }
    cv.style.opacity = "0";
    playing = false;
  });

  window.addEventListener("keydown", function (e) {
    if (e.ctrlKey && e.shiftKey && (e.key === "D" || e.key === "d")) {
      e.preventDefault();
      run();
    }
  });

  /* ------------------------------------------------------------ 调试接口 */
  // Console 里用这些改参数，每次 run() 后截 0.4s 那张图做对比。
  // 建议扫：damp 0.99 / 0.965 / 0.93，n 400 / 800 / 2000。

  window.__morphTest = {
    run: run,
    get playing() { return playing; },
    get frames() { return frames; },
    get bad() { return null; },   // 占位：与 canvas-fx.js:1803 的诊断接口风格对齐
    info: function () {
      return {
        n: N, seeds: seeds.length, damp: DAMP, speed: SPEED, life: LIFE,
        jitter: [JIT_LO, JIT_HI], useColor: USE_SEED_COLOR,
        size: [W, H, DPR], reduce: !!reduce
      };
    },
    // 种子坐标 dump：排查「圆盘重叠亮带」时看这个
    seedDump: function () {
      return seeds.map(function (s) {
        return [Number((s.x / W).toFixed(3)), Number((s.y / H).toFixed(3))];
      });
    },
    /** 粒子位置 dump：排查「空心圆环」时看半径分布是否均匀 */
    radiusDump: function () {
      return parts.map(function (p) {
        var best = 0, bd = 1e18;
        for (var s = 0; s < seeds.length; s++) {
          var qx = p.x - seeds[s].x, qy = p.y - seeds[s].y;
          var d2 = qx * qx + qy * qy;
          if (d2 < bd) { bd = d2; best = s; }
        }
        return Math.round(Math.sqrt(bd));
      }).sort(function (a, b) { return a - b; });
    },
    set n(v) { N = v; },
    set damp(v) { DAMP = v; },
    set speed(v) { SPEED = v; },
    set life(v) { LIFE = v; },
    set jitter(v) {                        // jitter = [lo, hi]
      if (v && v.length === 2) { JIT_LO = v[0]; JIT_HI = v[1]; }
    },
    set useColor(v) { USE_SEED_COLOR = !!v; }
  };
})();
