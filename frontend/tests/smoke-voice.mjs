// voice 域功能探针：验证两个入口的 API 完整性与方案切换控件。
import { spawn } from "node:child_process";
import { mkdtempSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

const CHROME = "C:\\Users\\Lenovo\\AppData\\Local\\Google\\Chrome\\Application\\chrome.exe";
const PORT = Number(process.env.CDP_PORT || 9231);
const profile = mkdtempSync(join(tmpdir(), "rp-v-"));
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
let id = 0; const pend = new Map(); let errs = [];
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

const pages = [
  { name: "index", url: "http://127.0.0.1:8011/index.html" },
  { name: "pet", url: "http://127.0.0.1:8011/pet.html" },
];
const out = {};

for (const p of pages) {
  errs = [];
  await send("Page.navigate", { url: p.url + "?v=" + Date.now() });
  await sleep(Number(process.env.PROBE_SETTLE || 8000));
  out[p.name] = {
    api: await ev(`(() => {
      const V = window.RoleplayVoice;
      if (!V) return { missing: true };
      const want = ["init","startRecording","stopRecording","toggleRecording","speak","stopSpeaking","isRecording","isSpeaking","getSettings","toggleVoicePanel"];
      const types = {}; want.forEach(k => types[k] = typeof V[k]);
      return { types, isModule: !!V.__module, hasEventsBus: !!window.RoleplayEvents,
               hasBridge: !!window.RoleplayEvents };
    })()`),
    ui: await ev(`(() => {
      const g = id => { const e = document.getElementById(id); return e ? (e.textContent || "").trim() : null; };
      const sw = document.getElementById("voice-switch");
      const sel = document.getElementById("voice-switch-select");
      return {
        hasVoicePanel: !!document.getElementById("voice-panel"),
        hasSwitch: !!sw,
        switchOptions: sel ? Array.from(sel.options).map(o => o.textContent) : null,
        switchValue: sel ? sel.value : null,
        switchDisabled: sel ? sel.disabled : null,
        hint: g("voice-switch-hint"),
        micBtnExists: !!document.getElementById("mic-btn"),
        micBtnDisplay: document.getElementById("mic-btn") ? document.getElementById("mic-btn").style.display : null,
      };
    })()`),
    debug: await ev(`(() => {
      // 通过 getSettings 验证 store 通路
      try { return { settings: window.RoleplayVoice.getSettings(), isRecording: window.RoleplayVoice.isRecording(), isSpeaking: window.RoleplayVoice.isSpeaking() }; }
      catch (e) { return { __err: e.message }; }
    })()`),
    uncaught: errs.slice(),
  };
}

console.log(JSON.stringify(out, null, 2));
chrome.kill("SIGKILL");
await sleep(300);
try { rmSync(profile, { recursive: true, force: true }); } catch {}
