// 群飞粒子（murmuration）宿主接入端到端验证。
//
// 为什么需要这个脚本：murmuration 库自己的 scripts/browser-check.mjs 只证明
// 「库在 demo 页里能跑」；它完全不知道 roleplay-ai 是否存在、bridge 有没有
// 挂上、#murmur-layer 会不会被 CSS 挡掉。计划 §14.2 的验收要求是「在 roleplay-ai
// 跑通完整闭环，宿主无需 fork 库」——那必须在真实宿主页面上量。
//
// 这里不做单元测试已经覆盖的事（解析、脱敏、时长预算都是库/bridge 的纯函数，
// 已在 vitest 里验过）。这里只验浏览器里才会暴露的问题：
//   1. 三个 <script> 的加载顺序/全局符号
//   2. #murmur-layer 的 CSS 是否真的让覆盖层有非零尺寸且不挡点击
//   3. 走真实 handleReply() 后画布有没有出现、有没有像素、阶段有没有推进
//   4. 连播两次是否只留一个 canvas（不累积 DOM）
//   5. 全过程没有未捕获异常、没有 404
//
// 依赖：已有的 8000 端口服务（start_server.bat 起的那个）+ 本机 Edge。
// 用法：node scripts/verify_murmur_e2e.js
"use strict";

const { spawn } = require("child_process");
const { mkdtempSync, rmSync, mkdirSync, writeFileSync } = require("fs");
const { tmpdir } = require("os");
const path = require("path");

const EDGE_CANDIDATES = [
  "C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe",
  "C:/Program Files/Microsoft/Edge/Application/msedge.exe",
  "C:/Program Files/Google/Chrome/Application/chrome.exe",
];
const fs = require("fs");
const EDGE = EDGE_CANDIDATES.find((p) => fs.existsSync(p));
if (!EDGE) {
  console.error("找不到 Edge/Chrome：" + EDGE_CANDIDATES.join(" / "));
  process.exit(2);
}

const HOST = process.env.HOST_URL || "http://127.0.0.1:8000/";
const PORT = Number(process.env.CDP_PORT || 10096);
const OUT = path.resolve(__dirname, "..", "..", "murmuration", "demo", "browser");

const profile = mkdtempSync(path.join(tmpdir(), "murmur-e2e-"));
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

const child = spawn(EDGE, [
  "--headless=new",
  `--remote-debugging-port=${PORT}`,
  `--user-data-dir=${profile}`,
  "--no-first-run",
  "--no-default-browser-check",
  "--disable-sync",
  "--disable-component-update",
  "--disable-gpu",
  "--hide-scrollbars",
  "--window-size=1200,860",
  HOST,
], { stdio: "ignore" });

const results = [];
const step = (name, ok, detail) => {
  results.push({ name, ok, detail });
  console.log(`${ok ? "PASS" : "FAIL"}  ${name}${detail ? "  — " + detail : ""}`);
};

let exitCode = 0;

async function main() {
  // ---- CDP 连接 -----------------------------------------------------------
  let pages = null;
  for (let i = 0; i < 20; i++) {
    try {
      const res = await fetch(`http://127.0.0.1:${PORT}/json`);
      pages = await res.json();
      if (pages.some((t) => t.type === "page")) break;
    } catch (_) {}
    await sleep(500);
  }
  if (!pages) throw new Error("devtools 没起来");

  const page =
    pages.find((t) => t.type === "page" && t.url.includes("8000")) ||
    pages.find((t) => t.type === "page");
  if (!page) throw new Error("没有可用的 page target");

  // 自己实现一个带 id 路由的最小 CDP 客户端（Node 24 有全局 WebSocket）。
  const ws = new WebSocket(page.webSocketDebuggerUrl);
  let seq = 0;
  const pending = new Map();
  const pageErrors = [];
  const logErrors = [];
  // 消息表里方法名不带 sessionId，因为这里是直接连在 page target 上。
  ws.addEventListener("message", (ev) => {
    const msg = JSON.parse(ev.data);
    if (msg.id && pending.has(msg.id)) {
      const { resolve, reject } = pending.get(msg.id);
      pending.delete(msg.id);
      if (msg.error) reject(new Error(msg.error.message));
      else resolve(msg.result);
      return;
    }
    if (msg.method === "Runtime.exceptionThrown") {
      pageErrors.push(msg.params.exceptionDetails.exception?.description || "exception");
    }
    if (msg.method === "Log.entryAdded" && msg.params.entry.level === "error") {
      logErrors.push(msg.params.entry.text);
    }
  });
  const send = (method, params = {}) =>
    new Promise((resolve, reject) => {
      const id = ++seq;
      pending.set(id, { resolve, reject });
      ws.send(JSON.stringify({ id, method, params }));
    });
  await new Promise((resolve, reject) => {
    ws.addEventListener("open", resolve, { once: true });
    ws.addEventListener("error", () => reject(new Error("ws error")), { once: true });
  });

  await send("Runtime.enable");
  await send("Log.enable");
  await send("Page.enable");
  // 页面是启动参数直接打开的，等它把脚本跑完。
  await sleep(4000);

  const evalJs = async (expression, awaitPromise = false) => {
    const res = await send("Runtime.evaluate", {
      expression,
      returnByValue: true,
      awaitPromise,
    });
    if (res.exceptionDetails) {
      throw new Error("eval 抛异常: " + (res.exceptionDetails.exception?.description || "?"));
    }
    return res.result.value;
  };

  // ---- 1. 三个脚本都到位 --------------------------------------------------
  const globals = await evalJs(`({
    lib: typeof window.Murmuration,
    directive: typeof window.MurmurationDirective,
    bridge: typeof window.RoleplayMurmur,
    parse: window.MurmurationDirective ? typeof window.MurmurationDirective.parseDirective : "n/a",
  })`);
  step("murmuration UMD 已加载", globals.lib === "function", "window.Murmuration = " + globals.lib);
  step("directive UMD 已加载", globals.directive === "object", "parseDirective = " + globals.parse);
  step("宿主桥接已加载", globals.bridge === "object", "window.RoleplayMurmur = " + globals.bridge);

  // ---- 2. 显示过滤器：指令块不能漏到气泡里 -------------------------------
  // 这是用户唯一能直接看见的错误形态：模型输出 JSON，气泡里出现裸 JSON。
  const filterOut = await evalJs(`(() => {
    const f = window.RoleplayMurmur.createDisplayFilter();
    const a = f.push("我来晚了。");
    const b = f.push("\\n\\n\\u0060\\u0060\\u0060murmur\\n{\\"assemble\\":{\\"number\\":42}}");
    const c = f.push("\\n\\u0060\\u0060\\u0060\\n");
    const d = f.push("好。");
    const e = f.flush();
    return { joined: a + b + c + d + e };
  })()`);
  const leaked = /murmur/.test(filterOut.joined) || /assemble/.test(filterOut.joined);
  step(
    "显示过滤器扣掉指令块、保留正文",
    !leaked && filterOut.joined.includes("我来晚了") && filterOut.joined.includes("好。"),
    JSON.stringify(filterOut.joined)
  );

  // ---- 3. 覆盖层容器与 CSS ------------------------------------------------
  // 先不创建，确认「库没播之前页面上一像素都没有」。
  const before = await evalJs(`document.getElementById('murmur-layer') ? 'present' : 'absent'`);
  step("播放前覆盖层不存在（惰性创建）", before === "absent", before);

  // ---- 4. 走真实 handleReply：安全 DTO → Timeline → 播放 ------------------
  const played = await evalJs(`(async () => {
    window.RoleplayMurmur.beginReply();
    const reply = '我来晚了。\\n\\n\\u0060\\u0060\\u0060murmur\\n' +
      '{"scatter":{"seeds":"grid","count":6},"assemble":{"number":42},"hold":900}\\n' +
      '\\u0060\\u0060\\u0060\\n';
    const r = window.RoleplayMurmur.handleReply(reply);
    return r;
  })()`, true);
  step("handleReply 播放了一条合法指令", played && played.played === true, JSON.stringify(played));

  const layer = await evalJs(`(() => {
    const h = document.getElementById('murmur-layer');
    if (!h) return null;
    const r = h.getBoundingClientRect();
    const cs = getComputedStyle(h);
    return {
      w: Math.round(r.width), h: Math.round(r.height),
      pos: cs.position, pe: cs.pointerEvents, z: cs.zIndex,
      ariaHidden: h.getAttribute('aria-hidden'),
      parentIsChat: h.parentElement && h.parentElement.classList.contains('chat'),
      canvases: h.querySelectorAll('canvas').length,
    };
  })()`);
  step("覆盖层已挂到 .chat 上", !!layer && layer.parentIsChat === true, layer ? "parent=.chat" : "no layer");
  step("覆盖层有非零尺寸（CSS 生效）", !!layer && layer.w > 0 && layer.h > 0, layer ? `${layer.w}x${layer.h}` : "n/a");
  step("覆盖层不挡鼠标", !!layer && layer.pe === "none", layer ? "pointer-events=" + layer.pe : "n/a");
  step("覆盖层对屏幕阅读器隐藏", !!layer && layer.ariaHidden === "true", layer ? "aria-hidden=" + layer.ariaHidden : "n/a");
  step("播放创建了且只创建了一个 canvas", !!layer && layer.canvases === 1, layer ? "canvases=" + layer.canvases : "n/a");

  // ---- 5. 等进入 hold，量真实像素 ----------------------------------------
  //
  // 「有像素」这个断言本身几乎没有信息量：散开阶段画布上就有像素，而且那时
  // 粒子铺满整个面板。真正要证明的是「粒子聚成了一个集中的形状」——那才是
  // 这段动画存在的意义。所以这里量的是亮像素的包围盒占画布的比例：
  //   - 散开中：粒子铺满面板，包围盒 ≈ 100%
  //   - 聚合后：粒子挤在中间一小块，包围盒远小于 100%
  // 用包围盒而不是「有像素」，是为了让这条检查在算法退化（例如粒子均匀铺开
  // 从不聚合）时真的会失败。
  //
  // 时间点：scatter 350 + assemble 500 = 850ms 后进入 hold（900ms）。取
  // 1200ms，稳稳落在 hold 里，而不是靠轮询碰运气。
  await sleep(1200);

  const assembled = await evalJs(`(() => {
    const h = document.getElementById('murmur-layer');
    const c = h && h.querySelector('canvas');
    if (!c) return null;
    const g = c.getContext('2d');
    const d = g.getImageData(0, 0, c.width, c.height).data;
    const W = c.width, H = c.height;
    let lit = 0, minX = W, maxX = -1, minY = H, maxY = -1;
    for (let y = 0; y < H; y++) {
      for (let x = 0; x < W; x++) {
        const a = d[(y * W + x) * 4 + 3];
        if (a > 8) {
          lit++;
          if (x < minX) minX = x;
          if (x > maxX) maxX = x;
          if (y < minY) minY = y;
          if (y > maxY) maxY = y;
        }
      }
    }
    if (!lit) return { lit: 0, total: W * H, pct: 0, bboxPct: 0 };
    const bw = maxX - minX + 1, bh = maxY - minY + 1;
    return {
      lit, total: W * H,
      pct: +(100 * lit / (W * H)).toFixed(2),
      bboxW: bw, bboxH: bh,
      bboxPct: +(100 * (bw * bh) / (W * H)).toFixed(1),
    };
  })()`);
  step(
    "hold 阶段画布上有真实像素",
    !!assembled && assembled.pct > 0.5,
    assembled ? `${assembled.pct}% of ${assembled.total} px` : "no canvas"
  );
  // 阈值 45%：散开满布时是 ~100%，聚成一个数字时通常在 15–30%。留足余量，
  // 免得把「聚得不够紧」误判成失败，又不会放过「根本没聚合」这种退化。
  step(
    "粒子聚成集中形状（包围盒远小于整块画布）",
    !!assembled && assembled.bboxPct > 0 && assembled.bboxPct < 45,
    assembled ? `bbox ${assembled.bboxW}x${assembled.bboxH} = ${assembled.bboxPct}% of canvas` : "n/a"
  );

  // 颜色种类：验证不是一块纯色填充。
  const variety = await evalJs(`(() => {
    const h = document.getElementById('murmur-layer');
    const c = h && h.querySelector('canvas');
    if (!c) return 0;
    const d = c.getContext('2d').getImageData(0, 0, c.width, c.height).data;
    const s = new Set();
    for (let i = 0; i < d.length; i += 4 * 11) s.add((d[i]>>4)+','+(d[i+1]>>4)+','+(d[i+2]>>4)+','+(d[i+3]>>4));
    return s.size;
  })()`);
  step("画布不是纯色填充", variety > 12, `${variety} 种量化颜色`);

  // ---- 6. 截图存证 --------------------------------------------------------
  const shot = await send("Page.captureScreenshot", { format: "png" });
  try {
    mkdirSync(OUT, { recursive: true });
    const p = path.join(OUT, "host-integration.png");
    writeFileSync(p, Buffer.from(shot.data, "base64"));
    console.log("  截图: " + p);
  } catch (err) {
    console.log("  截图写入失败（不影响判定）: " + err.message);
  }

  // ---- 7. 连播两次：不允许 canvas 累积 ------------------------------------
  //
  // 「不累积」的正确判据是**同时**存在的 canvas 数，不是播完还剩几个。
  // `autoCleanup:true`（README:165「播放结束移除 canvas」）在每个终态都会
  // 释放渲染器，所以播完后 canvases === 0 才是对的。早期这一项断言 === 1，
  // 等于把「播完不清理」这个泄漏当成了期望值——库修掉泄漏后它反而变红。
  // 现在全程采样：任何时刻不许超过 1 个，且终态必须回到 0。
  await evalJs(`(async () => {
    window.RoleplayMurmur.stop();
    // stop() 后冷却时间还在，直接改策略字段绕过它——这里要验的是 DOM 累积，
    // 不是频率策略（那条策略在 handleReply 的 reason 里已经能观察到）。
    window.RoleplayMurmur.POLICY.minGapMs = 0;
    return true;
  })()`, true);

  const sampleCanvases = async () =>
    await evalJs(`(() => {
      const h = document.getElementById('murmur-layer');
      return {
        canvases: h ? h.querySelectorAll('canvas').length : -1,
        layers: document.querySelectorAll('#murmur-layer').length,
      };
    })()`);

  let peakCanvases = 0;
  let peakLayers = 0;
  for (let round = 0; round < 2; round++) {
    const r = await evalJs(`(async () => {
      window.RoleplayMurmur.beginReply();
      const reply = '\\u0060\\u0060\\u0060murmur\\n{"assemble":{"text":"42"},"hold":400}\\n\\u0060\\u0060\\u0060\\n';
      return window.RoleplayMurmur.handleReply(reply);
    })()`, true);
    if (!r || r.played !== true) {
      step(`第 ${round + 1} 次重播发出`, false, JSON.stringify(r));
    }
    // 播放中高频采样：泄漏会在第二次播放时表现为 2 个 canvas 并存。
    for (let t = 0; t < 9; t++) {
      const s = await sampleCanvases();
      if (s.canvases > peakCanvases) peakCanvases = s.canvases;
      if (s.layers > peakLayers) peakLayers = s.layers;
      await sleep(200);
    }
  }

  const after = await sampleCanvases();
  step(
    "连播后只有一个覆盖层",
    after.layers === 1 && peakLayers === 1,
    `layers=${after.layers} peak=${peakLayers}`,
  );
  step("连播全程同时最多一个 canvas", peakCanvases === 1, "peak=" + peakCanvases);
  step(
    "终态释放了 canvas（autoCleanup 生效）",
    after.canvases === 0,
    "canvases=" + after.canvases,
  );

  // ---- 8. 频率策略可观测 --------------------------------------------------
  // 先等过冷却窗口，否则第一条会被 cooldown 挡掉，测到的就不是「每轮上限」。
  // 两个限制是不同的 reason，必须分别验到，否则分不清是策略生效还是解析失败。
  await sleep(4200);
  const limited = await evalJs(`(() => {
    window.RoleplayMurmur.POLICY.minGapMs = 4000;
    window.RoleplayMurmur.beginReply();
    const reply = '\\u0060\\u0060\\u0060murmur\\n{"assemble":{"number":7}}\\n\\u0060\\u0060\\u0060\\n';
    const first = window.RoleplayMurmur.handleReply(reply);
    const second = window.RoleplayMurmur.handleReply(reply);
    return { first: first.played, firstReason: first.reason, second: second.played, secondReason: second.reason };
  })()`);
  step(
    "同一轮第一条能播、第二条被每轮上限挡下",
    limited.first === true && limited.second === false && limited.secondReason === "reply-limit",
    JSON.stringify(limited)
  );

  // ---- 9. destroy 之后不留 DOM ------------------------------------------
  const afterDestroy = await evalJs(`(() => {
    window.RoleplayMurmur.destroy();
    return {
      layer: document.getElementById('murmur-layer') ? 'present' : 'absent',
      canvases: document.querySelectorAll('canvas').length,
    };
  })()`);
  step("destroy() 移除覆盖层", afterDestroy.layer === "absent", afterDestroy.layer);

  // ---- 10. 全程无未捕获异常 ---------------------------------------------
  // 分两类看，因为它们的含义完全不同：
  //   - exceptionThrown = JS 真的抛了没人接的异常，一条都不能有。
  //   - Log error = 浏览器打的错误日志，可能来自与本功能无关的既有代码。
  // desktop-pet.js 会去探测 http://127.0.0.1:<随机端口>/ping，而页面 CSP 是
  // connect-src 'self'，所以每次都被拒绝、每次都记一条 error。这是接入前就
  // 存在的行为，与群飞粒子无关——排除它，但把排除规则写死在这里，而不是
  // 「忽略所有 error」那种会让真问题溜过去的做法。
  step("没有未捕获的 JS 异常", pageErrors.length === 0, pageErrors.slice(0, 3).join(" | ") || "none");

  const noisy = logErrors.filter(
    (e) => !/Content Security Policy|Refused to connect|Cannot load http:\/\/127\.0\.0\.1:\d+\/ping|favicon/i.test(e)
  );
  step("没有新增的错误日志（已排除桌面宠物 /ping 的既有 CSP 噪音）", noisy.length === 0, noisy.slice(0, 3).join(" | ") || "none");


  ws.close();
}

main()
  .catch((err) => {
    console.error("\n验证中断: " + err.message);
    exitCode = 1;
  })
  .finally(async () => {
    child.kill();
    await sleep(400);
    try { rmSync(profile, { recursive: true, force: true }); } catch (_) {}

    const failed = results.filter((r) => !r.ok);
    console.log(`\n${results.length - failed.length}/${results.length} 项通过`);
    if (failed.length || exitCode) {
      console.log("失败: " + failed.map((f) => f.name).join(", "));
      process.exit(1);
    }
  });
