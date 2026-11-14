/**
 * probe-order.mjs —— 实测「经典脚本 vs ES module」的真实执行顺序。
 *
 * 为什么值得留一个探针：这是本次重构最大的技术约束，而且**没有任何文档提到**。
 * 结论（实测）：
 *   classic-defer(a) → module(b) → classic-defer(c) → module(d)
 * 即 module 一律延迟到文档解析完成后执行，与写在 HTML 第几行无关。
 *
 * 用法（需要先起一个静态服务，把 order-probe.html 与 4 个探针 js 放在根目录）：
 *   cd frontend/tests && .venv python -m http.server 8012
 *   node probe-order.mjs
 *
 * 也可以直接用现网页面验证：把 URL_ 换成 index.html，看 window 上各全局的
 * __module 标记与 HUD 文案是否符合预期。
 */
import { spawn } from "node:child_process";
import { mkdtempSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

const CHROME = process.env.CHROME_BIN ||
  "C:\\Users\\Lenovo\\AppData\\Local\\Google\\Chrome\\Application\\chrome.exe";
const PORT = Number(process.env.CDP_PORT || 9223);
const TARGET = process.env.PROBE_URL || "http://127.0.0.1:8013/order-probe.html";

const profile = mkdtempSync(join(tmpdir(), "rp-ord-"));
const chrome = spawn(CHROME, ["--headless=new", "--disable-gpu", "--no-first-run",
  "--mute-audio", `--remote-debugging-port=${PORT}`, `--user-data-dir=${profile}`, "about:blank"],
  { stdio: "ignore" });
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

let wsUrl;
for (let i = 0; i < 60; i++) {
  try {
    const list = await (await fetch(`http://127.0.0.1:${PORT}/json/list`)).json();
    const p = list.find((t) => t.type === "page");
    if (p?.webSocketDebuggerUrl) { wsUrl = p.webSocketDebuggerUrl; break; }
  } catch { /* 浏览器还没起来 */ }
  await sleep(250);
}

const ws = new WebSocket(wsUrl);
await new Promise((r) => ws.addEventListener("open", r, { once: true }));
let id = 0; const pending = new Map();
ws.addEventListener("message", (e) => {
  const m = JSON.parse(e.data);
  if (m.id && pending.has(m.id)) { pending.get(m.id)(m.result); pending.delete(m.id); }
});
const send = (method, params = {}) => new Promise((res) => {
  const mid = ++id;
  pending.set(mid, res);
  ws.send(JSON.stringify({ id: mid, method, params }));
});

await send("Page.enable");
await send("Runtime.enable");
await send("Page.navigate", { url: TARGET + (TARGET.includes("?") ? "&" : "?") + "v=" + Date.now() });
await sleep(4000);

const r = await send("Runtime.evaluate", {
  expression: `JSON.stringify({
    order: window.__order || [],
    rendered: (document.getElementById("result") || {}).textContent || null,
    globalsWithModuleFlag: Object.keys(window).filter(k => /^Roleplay|^KnowledgePanel/.test(k))
      .filter(k => window[k] && window[k].__module)
  })`,
  returnByValue: true,
});

console.log(JSON.stringify(JSON.parse(r.result.value), null, 2));
chrome.kill("SIGKILL");
await sleep(300);
try { rmSync(profile, { recursive: true, force: true }); } catch { /* 忽略 */ }

