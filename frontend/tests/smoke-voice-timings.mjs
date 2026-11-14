// 验收探针：面板的三段耗时是否真的渲染出**非零**数字（而不仅仅是"还没合成过"）。
//
// 为什么单独一支：smoke-voice-status.mjs 证明了结构与"排队中 3 条"，
// 但那台服务没合成过，last_stats.has_run 是 false。这次先让服务真的跑一次
// 合成（Audio8 指向本地假服务），再读面板，才能证明"三段耗时会显示"。
import { spawn } from "node:child_process";
import { mkdtempSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

const CHROME = "C:\\Users\\Lenovo\\AppData\\Local\\Google\\Chrome\\Application\\chrome.exe";
const PORT = Number(process.env.CDP_PORT || 9234);
const ORIGIN = process.env.RP_ORIGIN || "http://127.0.0.1:8077";
const profile = mkdtempSync(join(tmpdir(), "rp-vt-"));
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

// 触发一次真实合成（走 /voice/preview → VoiceService.synthesize）。
// 注意 synthesize 不走 pipeline，所以不会写 last_stats——真正要的是下面那步。
out.preview = await ev(`fetch("/voice/preview", {method:"POST", headers:{"Content-Type":"application/json"},
  body: JSON.stringify({text:"Panel timing check.", engine:"audio8"})})
  .then(async r => ({ status: r.status, bytes: (await r.blob()).size }))
  .catch(e => ({ error: String(e) }))`);

// 直接确认后端 last_stats 有没有数字（面板读的就是它）
out.backendStats = await ev(`fetch("/voice/capabilities").then(r=>r.json())
  .then(j => j.last_stats).catch(e => ({ error: String(e) }))`);

// 打开面板并读渲染文本
out.rendered = await ev(`(async () => {
  document.getElementById("voice-panel-btn")?.click();
  await new Promise(r => setTimeout(r, 1500));
  const box = document.getElementById("voice-status");
  if (!box) return { error: "没有 #voice-status" };
  const rows = Array.from(box.querySelectorAll(".voice-status-timing")).map(x => ({
    text: x.textContent.replace(/\\s+/g, " ").trim(),
  }));
  return {
    queue: document.getElementById("voice-status-queue")?.textContent,
    route: document.getElementById("voice-status-route")?.textContent,
    timingRows: rows.map(r => r.text),
    meta: box.querySelector(".voice-status-meta")?.textContent,
    full: box.innerText.replace(/\\n+/g, " | "),
  };
})()`);

out.uncaught = errs;
console.log(JSON.stringify(out, null, 2));

chrome.kill("SIGKILL");
await sleep(300);
try { rmSync(profile, { recursive: true, force: true }); } catch {}
