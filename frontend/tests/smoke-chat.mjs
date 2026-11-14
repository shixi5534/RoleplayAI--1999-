// chat 域功能探针：验证首屏 HUD、欢迎语、发送一轮真实对话、快捷键、角色面板。
import { spawn } from "node:child_process";
import { mkdtempSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

const CHROME = "C:\\Users\\Lenovo\\AppData\\Local\\Google\\Chrome\\Application\\chrome.exe";
const PORT = Number(process.env.CDP_PORT || 9240);
const profile = mkdtempSync(join(tmpdir(), "rp-chat-"));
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
await send("Page.navigate", { url: "http://127.0.0.1:8011/index.html?chat=" + Date.now() });
await sleep(9000);

const out = {};

// 1) 首屏：HUD 已填充、欢迎语已出现、API 形状
out.boot = await ev(`(() => {
  const g = id => { const e = document.getElementById(id); return e ? e.textContent.trim() : null; };
  return {
    chatApi: { send: typeof (window.RoleplayChat||{}).send, getSessionId: typeof (window.RoleplayChat||{}).getSessionId },
    hud: { temp: g("hud-temp"), speed: g("hud-speed"), zoom: g("hud-zoom"), model: g("hud-model"), theme: g("hud-theme"), pos: g("hud-pos"), llm: g("hud-llm") },
    bubbles: document.querySelectorAll("#messages .bubble").length,
    firstBubbleText: (document.querySelector("#messages .bubble-text")||{}).textContent,
    theme: document.body.dataset.theme,
  };
})()`);

// 2) 快捷键：按 '-' 降温度，HUD 要变
out.shortcut = await ev(`(async () => {
  const before = document.getElementById("hud-temp").textContent;
  document.body.focus && document.body.focus();
  document.dispatchEvent(new KeyboardEvent("keydown", { key: "-", bubbles: true }));
  await new Promise(r => setTimeout(r, 150));
  const after = document.getElementById("hud-temp").textContent;
  return { before, after, changed: before !== after };
})()`);

// 3) Ctrl+C 保护：不能清空对话（modifier guard）
out.ctrlCGuard = await ev(`(async () => {
  const bubblesBefore = document.querySelectorAll("#messages .bubble").length;
  document.dispatchEvent(new KeyboardEvent("keydown", { key: "c", ctrlKey: true, bubbles: true }));
  await new Promise(r => setTimeout(r, 200));
  const bubblesAfter = document.querySelectorAll("#messages .bubble").length;
  return { bubblesBefore, bubblesAfter, preserved: bubblesBefore === bubblesAfter };
})()`);

// 4) 真实发送一轮对话（会走 /chat/stream）
out.sendRound = await ev(`(async () => {
  const input = document.getElementById("message-input");
  const btn = document.getElementById("send-btn");
  input.value = "你好";
  btn.click();
  // 等流式完成（最多 45s）
  const t0 = Date.now();
  while (Date.now() - t0 < 45000) {
    await new Promise(r => setTimeout(r, 500));
    if (!btn.disabled) break;
  }
  const bubbles = Array.from(document.querySelectorAll("#messages .bubble"));
  return {
    elapsedMs: Date.now() - t0,
    btnEnabled: !btn.disabled,
    bubbleCount: bubbles.length,
    lastTexts: bubbles.slice(-3).map(b => (b.querySelector(".bubble-text")||{}).textContent?.slice(0, 60)),
  };
})()`);

// 5) 角色面板可开 + 加载角色
out.charPanel = await ev(`(async () => {
  const btn = document.getElementById("btn-characters");
  if (!btn) return { missing: true };
  btn.click();
  await new Promise(r => setTimeout(r, 2000));
  const rows = document.querySelectorAll("#char-list .char-row").length;
  document.getElementById("char-close").click();
  await new Promise(r => setTimeout(r, 300));
  return { rows, opened: true };
})()`);

out.uncaught = errs;
console.log(JSON.stringify(out, null, 2));
chrome.kill("SIGKILL");
await sleep(300);
try { rmSync(profile, { recursive: true, force: true }); } catch {}
