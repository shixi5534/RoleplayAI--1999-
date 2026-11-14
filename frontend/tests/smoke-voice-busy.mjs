// 最终验收：面板在**真实并发合成**期间是否真的显示「排队中 N 条」。
//
// 与 smoke-voice-status.mjs 的区别：那支只验"结构和空闲态"，用的是造出来的
// 数据。这支在浏览器里真的发起多个合成请求，让后端队列真的有积压，
// 然后读 #voice-status-queue 的**实际 DOM 文本**。
// —— 这是交付验收里"前端语音面板能看到排队数"的直接证据。
import { spawn } from "node:child_process";
import { mkdtempSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

const CHROME = "C:\\Users\\Lenovo\\AppData\\Local\\Google\\Chrome\\Application\\chrome.exe";
const PORT = Number(process.env.CDP_PORT || 9235);
const ORIGIN = process.env.RP_ORIGIN || "http://127.0.0.1:8077";
const profile = mkdtempSync(join(tmpdir(), "rp-vb-"));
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
await sleep(9000);

const out = {};

// 在页面里并发打 5 个合成请求（不 await），然后立刻读面板文本。
// 用 fetch 而不 await 是为了让队列在读取时仍处于积压状态。
out.busy = await ev(`(async () => {
  document.getElementById("voice-panel-btn")?.click();
  await new Promise(r => setTimeout(r, 800));

  // 5 个并发：单槽串行 → 1 个在烤、4 个排队
  const reqs = [];
  for (let i = 0; i < 5; i++) {
    reqs.push(fetch("/voice/synthesize", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ text: "Busy line " + i + " at " + Date.now() + "." }),
    }).catch(() => null));
  }
  await new Promise(r => setTimeout(r, 2400)); // 等至少一轮轮询（2s）过去，面板才有机会看到积压

  const qEl = document.getElementById("voice-status-queue");
  const rEl = document.getElementById("voice-status-route");
  const tEl = document.getElementById("voice-status-timings");
  const readout = {
    queueText: qEl ? qEl.textContent : null,
    queueLevel: qEl ? qEl.dataset.level : null,
    routeText: rEl ? rEl.textContent : null,
    timingText: (tEl?.innerText || "").replace(/\\n+/g, " | "),
    backendNow: await fetch("/voice/capabilities").then(x => x.json()).then(j => j.queue).catch(() => null),
  };
  await Promise.all(reqs);
  return readout;
})()`);

// 合成完成后：三段耗时必须是真实数字
out.afterDone = await ev(`(async () => {
  await new Promise(r => setTimeout(r, 2500));
  document.getElementById("voice-panel-btn");
  // 触发面板刷新（面板关闭再打开会 refresh）
  const btn = document.getElementById("voice-panel-btn");
  btn?.click(); await new Promise(r => setTimeout(r, 300)); btn?.click();
  await new Promise(r => setTimeout(r, 1500));
  const tEl = document.getElementById("voice-status-timings");
  return {
    timings: Array.from(tEl?.querySelectorAll(".voice-status-timing") || []).map(x => x.textContent.replace(/\\s+/g," ").trim()),
    meta: tEl?.querySelector(".voice-status-meta")?.textContent || null,
    stats: await fetch("/voice/capabilities").then(x => x.json()).then(j => j.last_stats).catch(() => null),
  };
})()`);

out.uncaught = errs;
console.log(JSON.stringify(out, null, 2));

chrome.kill("SIGKILL");
await sleep(300);
try { rmSync(profile, { recursive: true, force: true }); } catch {}


