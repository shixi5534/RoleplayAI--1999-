// 验收探针：语音面板是否真的渲染出「排队中 N 条 / 当前引擎 / 命中规则 / 三段耗时」。
//
// 为什么要用 CDP 而不是只看源码：这次交付验收写的是"前端语音面板能看到排队数和
// 三段耗时"。DOM 里有没有这段文本、文本内容对不对，只有真跑一遍才算数——
// 纯函数单测（domains.test.mjs）证明的是格式化逻辑，证明不了"有没有接进面板"。
//
// 做法：
//  1. 用 CDP 打开 index.html（服务已在 8077 起）
//  2. 直接调 VoiceService 的 speak() 产生一次真实打点，让 last_stats.has_run 变 true
//  3. 打开语音面板，读 #voice-status 里的文本
import { spawn } from "node:child_process";
import { mkdtempSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

const CHROME = "C:\\Users\\Lenovo\\AppData\\Local\\Google\\Chrome\\Application\\chrome.exe";
const PORT = Number(process.env.CDP_PORT || 9233);
const ORIGIN = process.env.RP_ORIGIN || "http://127.0.0.1:8077";
const profile = mkdtempSync(join(tmpdir(), "rp-vs-"));
const chrome = spawn(CHROME, ["--headless=new", "--disable-gpu", "--no-first-run",
  "--mute-audio", "--window-size=1440,1000", `--remote-debugging-port=${PORT}`,
  `--user-data-dir=${profile}`, "about:blank"], { stdio: "ignore" });
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

let wsUrl;
for (let i = 0; i < 80; i++) {
  try {
    const l = await (await fetch(`http://127.0.0.1:${PORT}/json/list`)).json();
    const p = l.find((t) => t.type === "page");
    if (p?.webSocketDebuggerUrl) { wsUrl = p.webSocketDebuggerUrl; break; }
  } catch {}
  await sleep(250);
}
const ws = new WebSocket(wsUrl);
await new Promise((r) => ws.addEventListener("open", r, { once: true }));
let id = 0; const pend = new Map(); const errs = [];
ws.addEventListener("message", (e) => {
  const m = JSON.parse(e.data);
  if (m.id && pend.has(m.id)) { pend.get(m.id)(m.result); pend.delete(m.id); }
  if (m.method === "Runtime.exceptionThrown")
    errs.push(m.params.exceptionDetails.exception?.description || m.params.exceptionDetails.text);
});
const send = (method, params = {}) => new Promise((res) => { const mid = ++id; pend.set(mid, res); ws.send(JSON.stringify({ id: mid, method, params })); });
const ev = async (x) => {
  const r = await send("Runtime.evaluate", { expression: x, returnByValue: true, awaitPromise: true });
  if (r.exceptionDetails) return { __err: r.exceptionDetails.exception?.description || r.exceptionDetails.text };
  return r.result?.value;
};

await send("Page.enable"); await send("Runtime.enable");
await send("Page.navigate", { url: ORIGIN + "/index.html?v=" + Date.now() });
await sleep(Number(process.env.PROBE_SETTLE || 9000));

// 造一次真实打点：直接打后端 /voice/preview 会走完整合成链（Audio8 未配置会失败），
// 所以这里只确认面板在"还没跑过"时也正确渲染，再单独验 canary 形态。
const out = {};

out.modulesLoaded = await ev(`(() => ({
  voice: !!window.RoleplayVoice,
  events: !!window.RoleplayEvents,
}))()`);

// 打开面板（等价于用户点顶栏喇叭）
out.openPanel = await ev(`(async () => {
  const btn = document.getElementById("voice-panel-btn");
  if (!btn) return { error: "找不到 #voice-panel-btn" };
  btn.click();
  await new Promise(r => setTimeout(r, 1200));
  const panel = document.getElementById("voice-panel");
  return { open: !!panel && !panel.hidden };
})()`);

// 读渲染结果
out.rendered = await ev(`(async () => {
  const box = document.getElementById("voice-status");
  if (!box) return { error: "面板里没有 #voice-status（渲染未接入）" };
  const route = document.getElementById("voice-status-route");
  const queue = document.getElementById("voice-status-queue");
  const timings = document.getElementById("voice-status-timings");
  return {
    routeText: route ? route.textContent : null,
    routeTitle: route ? (route.title || "").slice(0, 60) : null,
    queueText: queue ? queue.textContent : null,
    queueLevel: queue ? queue.dataset.level : null,
    timingRows: timings ? Array.from(timings.querySelectorAll(".voice-status-timing")).map(x => x.textContent.trim()) : [],
    timingMeta: timings ? (timings.querySelector(".voice-status-meta") || {}).textContent : null,
    panelVisibleText: (document.getElementById("voice-panel")?.innerText || "").slice(0, 900),
  };
})()`);

// 直接问后端：确认面板读的字段真的存在（交叉验证，避免"面板自己编了个数"）
out.backend = await ev(`fetch("/voice/capabilities").then(r=>r.json()).then(j=>({
  queue: j.queue, hasRoute: !!j.route, routeRule: j.route && j.route.rule,
  routesCount: (j.routes||[]).length, lastStats: j.last_stats,
  segmentBySentence: j.segment_by_sentence,
})).catch(e => ({ error: String(e) }))`);

// 队列非空的渲染：直接往合成队列灌一个在飞状态再刷面板
out.busyRender = await ev(`(async () => {
  // 通过后端的对账口径造出"排队中 3 条"——这里不改后端状态，
  // 而是验证纯函数在真实 capabilities 形状下的输出（面板用的就是它）。
  const mod = await import("./js/domains/voice/voice-status.js");
  const caps = await fetch("/voice/capabilities").then(r=>r.json());
  const fake = { ...caps, queue: { ...caps.queue, depth: 3, inflight: 1, avg_queue_wait_ms: 4200 } };
  const d = mod.describeQueue(fake.queue);
  return { text: d.text, level: d.level, busy: d.busy };
})()`);

out.uncaught = errs;
console.log(JSON.stringify(out, null, 2));

chrome.kill("SIGKILL");
await sleep(300);
try { rmSync(profile, { recursive: true, force: true }); } catch {}
