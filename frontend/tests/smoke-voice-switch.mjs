// 端到端验证：语音方案切换是否真的 PUT 到后端并生效。
import { spawn } from "node:child_process";
import { mkdtempSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

const CHROME = "C:\\Users\\Lenovo\\AppData\\Local\\Google\\Chrome\\Application\\chrome.exe";
const PORT = Number(process.env.CDP_PORT || 9232);
const profile = mkdtempSync(join(tmpdir(), "rp-vx-"));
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
await send("Page.navigate", { url: "http://127.0.0.1:8011/index.html?switch=" + Date.now() });
await sleep(8000);

// 通过 UI 真实切换：模拟 change 事件（等价于用户在选择框里选）
const result = await ev(`(async () => {
  const sel = document.getElementById("voice-switch-select");
  if (!sel) return { error: "找不到切换控件" };
  const before = sel.value;
  // 选一个与当前不同的方案
  const target = Array.from(sel.options).find(o => o.value !== before);
  if (!target) return { error: "只有一个方案", before };
  sel.value = target.value;
  sel.dispatchEvent(new Event("change"));
  await new Promise(r => setTimeout(r, 2500));
  return { before, after: target.value, label: target.textContent,
           hintNow: (document.getElementById("voice-switch-hint")||{}).textContent };
})()`);

const afterPut = await ev(`fetch("/voice/runtime").then(r=>r.json())`);
console.log(JSON.stringify({ switchResult: result, runtimeAfter: afterPut, uncaught: errs }, null, 2));

chrome.kill("SIGKILL");
await sleep(300);
try { rmSync(profile, { recursive: true, force: true }); } catch {}
