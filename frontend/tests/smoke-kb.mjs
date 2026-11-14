// knowledge 域功能探针：验证面板可开、文档可载、通道 404 优雅降级。
import { spawn } from "node:child_process";
import { mkdtempSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

const CHROME = "C:\\Users\\Lenovo\\AppData\\Local\\Google\\Chrome\\Application\\chrome.exe";
const PORT = Number(process.env.CDP_PORT || 9230);
const URL_ = process.env.PROBE_URL || "http://127.0.0.1:8011/index.html";
const profile = mkdtempSync(join(tmpdir(), "rp-kb-"));
const chrome = spawn(CHROME, ["--headless=new", "--disable-gpu", "--no-first-run",
  "--mute-audio", "--window-size=1440,900", `--remote-debugging-port=${PORT}`,
  `--user-data-dir=${profile}`, "about:blank"], { stdio: "ignore" });
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

let wsUrl;
for (let i = 0; i < 60; i++) {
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
  if (m.method === "Runtime.exceptionThrown") errs.push(m.params.exceptionDetails.exception?.description || m.params.exceptionDetails.text);
});
const send = (method, params = {}) => new Promise((res) => { const mid = ++id; pend.set(mid, res); ws.send(JSON.stringify({ id: mid, method, params })); });
const ev = async (x) => {
  const r = await send("Runtime.evaluate", { expression: x, returnByValue: true, awaitPromise: true });
  if (r.exceptionDetails) return { __err: r.exceptionDetails.exception?.description || r.exceptionDetails.text };
  return r.result?.value;
};

await send("Page.enable"); await send("Runtime.enable");
await send("Page.navigate", { url: URL_ + (URL_.includes("?") ? "&" : "?") + "kb=" + Date.now() });
await sleep(Number(process.env.PROBE_SETTLE || 8000));

const out = {};

out.api = await ev(`(() => {
  const K = window.KnowledgePanel;
  if (!K) return { missing: true };
  return { keys: Object.keys(K).sort(), isModule: !!K.__module,
           types: {open: typeof K.open, close: typeof K.close, toggle: typeof K.toggle, refresh: typeof K.refresh} };
})()`);

// 打开面板，等数据加载
out.panel = await ev(`(async () => {
  window.KnowledgePanel.open();
  await new Promise(r => setTimeout(r, 2500));
  const g = id => { const e = document.getElementById(id); return e ? e.textContent.trim() : null; };
  const chWrap = document.getElementById("kb-channels");
  const chSel = document.getElementById("kb-channel");
  const hint = document.getElementById("kb-channel-hint");
  return {
    open: document.getElementById("kb-backdrop").classList.contains("open"),
    nsOptions: Array.from(document.querySelectorAll("#kb-ns option")).map(o => o.textContent),
    count: g("kb-count"),
    docRows: document.querySelectorAll(".kb-doc-row").length,
    channelsWrapChildren: chWrap ? chWrap.children.length : null,
    channelSelectExists: !!chSel,
    channelDisabled: chSel ? chSel.disabled : null,
    channelHint: hint ? hint.textContent : null,
    state: window.KnowledgePanel.debugState ? window.KnowledgePanel.debugState() : null,
  };
})()`);

out.uncaught = errs;
console.log(JSON.stringify(out, null, 2));
chrome.kill("SIGKILL");
await sleep(300);
try { rmSync(profile, { recursive: true, force: true }); } catch {}
