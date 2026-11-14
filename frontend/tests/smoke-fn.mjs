// 功能等价性探针：不只验证「没报错」，还要验证「行为对」。
// 对 LLM 域：init 后 window.RoleplayLLM 的公开方法必须与重构前同签名可调用，
// 且 buildOverride/getDisplayName 的返回值语义与原逻辑一致。
import { spawn } from "node:child_process";
import { mkdtempSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

const CHROME = "C:\\Users\\Lenovo\\AppData\\Local\\Google\\Chrome\\Application\\chrome.exe";
const PORT = Number(process.env.CDP_PORT || 9224);
const URL_ = process.env.PROBE_URL || "http://127.0.0.1:8011/index.html";
const profile = mkdtempSync(join(tmpdir(), "rp-fn-"));
const chrome = spawn(CHROME, ["--headless=new", "--disable-gpu", "--no-first-run",
  "--mute-audio", "--window-size=1440,900", `--remote-debugging-port=${PORT}`,
  `--user-data-dir=${profile}`, "about:blank"], { stdio: "ignore" });
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

let wsUrl;
for (let i = 0; i < 60; i++) {
  try {
    const list = await (await fetch(`http://127.0.0.1:${PORT}/json/list`)).json();
    const p = list.find((t) => t.type === "page");
    if (p?.webSocketDebuggerUrl) { wsUrl = p.webSocketDebuggerUrl; break; }
  } catch {}
  await sleep(250);
}
const ws = new WebSocket(wsUrl);
await new Promise((r) => ws.addEventListener("open", r, { once: true }));
let id = 0; const pending = new Map(); const errors = [];
ws.addEventListener("message", (e) => {
  const m = JSON.parse(e.data);
  if (m.id && pending.has(m.id)) { pending.get(m.id)(m.result); pending.delete(m.id); }
  if (m.method === "Runtime.exceptionThrown") {
    errors.push(m.params.exceptionDetails.exception?.description || m.params.exceptionDetails.text);
  }
});
const send = (method, params = {}) => new Promise((res) => { const mid = ++id; pending.set(mid, res); ws.send(JSON.stringify({ id: mid, method, params })); });
const evaly = async (expr) => {
  const r = await send("Runtime.evaluate", { expression: expr, returnByValue: true, awaitPromise: true });
  if (r.exceptionDetails) return { __error: r.exceptionDetails.exception?.description || r.exceptionDetails.text };
  return r.result?.value;
};

await send("Page.enable"); await send("Runtime.enable");
await send("Page.navigate", { url: URL_ + (URL_.includes("?") ? "&" : "?") + "fnprobe=" + Date.now() });
await sleep(Number(process.env.PROBE_SETTLE || 7000));

const out = {};

// 1) LLM 域公开 API 完整性（与重构前 llm-switch.js 逐项对齐）
out.llmApi = await evaly(`(() => {
  const L = window.RoleplayLLM;
  if (!L) return { missing: "window.RoleplayLLM 不存在" };
  const want = ["init","toggle","open","close","isOpen","buildOverride","getDisplayName","onChanged"];
  const types = {};
  want.forEach(k => { types[k] = typeof L[k]; });
  return { types, isModule: !!L.__module };
})()`);

// 2) buildOverride 语义
out.buildOverride = await evaly(`(() => {
  const L = window.RoleplayLLM;
  const r = L.buildOverride();
  return { value: r, isNullWhenUnconfigured: r === null };
})()`);

// 3) getDisplayName 不能抛、不能是空
out.displayName = await evaly(`(() => {
  const L = window.RoleplayLLM;
  return { value: L.getDisplayName(), isOpen: L.isOpen() };
})()`);

// 4) 弹层能打开并渲染出关键控件（真实 DOM 交互）
out.panelOpen = await evaly(`(async () => {
  const L = window.RoleplayLLM;
  L.open();
  await new Promise(r => setTimeout(r, 400));
  const bd = document.getElementById("llm-backdrop");
  const res = {
    backdropExists: !!bd,
    open: L.isOpen(),
    hasProvider: !!document.getElementById("llm-provider"),
    hasModel: !!document.getElementById("llm-model"),
    hasBaseUrl: !!document.getElementById("llm-base-url"),
    hasApiKey: !!document.getElementById("llm-api-key"),
    providerOptions: Array.from(document.querySelectorAll("#llm-provider option")).map(o => o.value),
  };
  L.close();
  await new Promise(r => setTimeout(r, 300));
  res.closedAfter = !L.isOpen();
  return res;
})()`);

// 5) HUD 是否被 chat.js 正常填充（说明 onChanged/init 通路可用）
out.hud = await evaly(`(() => {
  const g = (id) => { const e = document.getElementById(id); return e ? e.textContent.trim() : null; };
  return { hudLlm: g("hud-llm"), hudTemp: g("hud-temp"), btnLlmName: g("btn-llm-name") };
})()`);

out.uncaughtErrors = errors;

console.log(JSON.stringify(out, null, 2));
chrome.kill("SIGKILL");
await sleep(300);
try { rmSync(profile, { recursive: true, force: true }); } catch {}
