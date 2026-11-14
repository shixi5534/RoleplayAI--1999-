// 零依赖 CDP 前端冒烟器：用 Chrome headless + 原生 WebSocket 抓页面真实错误。
// 为什么不用 playwright：这是临时验证工具，不引 npm 依赖，项目本体是零依赖前端。
import { spawn } from "node:child_process";
import { mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

const CHROME = process.env.CHROME_BIN ||
  "C:\\Users\\Lenovo\\AppData\\Local\\Google\\Chrome\\Application\\chrome.exe";
const PORT = Number(process.env.CDP_PORT || 9222);
const targets = JSON.parse(process.env.SMOKE_TARGETS || "[]");
const OUT = process.env.SMOKE_OUT || join(process.cwd(), "smoke-result.json");

const profile = mkdtempSync(join(tmpdir(), "rp-smoke-"));
const chrome = spawn(CHROME, [
  "--headless=new", "--disable-gpu", "--no-first-run", "--no-default-browser-check",
  "--disable-extensions", "--mute-audio", "--window-size=1440,900",
  `--remote-debugging-port=${PORT}`, `--user-data-dir=${profile}`, "about:blank",
], { stdio: ["ignore", "pipe", "pipe"] });

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

async function targetsReady() {
  for (let i = 0; i < 60; i++) {
    try {
      const r = await fetch(`http://127.0.0.1:${PORT}/json/list`);
      const list = await r.json();
      const page = list.find((t) => t.type === "page");
      if (page?.webSocketDebuggerUrl) return page.webSocketDebuggerUrl;
    } catch { /* 浏览器还没起来 */ }
    await sleep(250);
  }
  throw new Error("chrome CDP 未就绪");
}

function rpc(ws) {
  let id = 0;
  const pending = new Map();
  const events = [];
  ws.addEventListener("message", (ev) => {
    const msg = JSON.parse(ev.data);
    if (msg.id && pending.has(msg.id)) {
      const { resolve, reject } = pending.get(msg.id);
      pending.delete(msg.id);
      msg.error ? reject(new Error(JSON.stringify(msg.error))) : resolve(msg.result);
    } else if (msg.method) {
      events.push(msg);
    }
  });
  return {
    events,
    send(method, params = {}) {
      const mid = ++id;
      return new Promise((resolve, reject) => {
        pending.set(mid, { resolve, reject });
        ws.send(JSON.stringify({ id: mid, method, params }));
      });
    },
  };
}

async function runOne(ws, url, settleMs) {
  const { send, events } = rpc(ws);
  events.length = 0;
  const started = Date.now();
  await send("Page.navigate", { url });
  // 固定观察窗口：模块化后网络请求数变多，靠固定等待而非 load 事件更稳
  await sleep(settleMs);
  return { url, elapsed: Date.now() - started, events: events.slice() };
}

const results = [];
try {
  const wsUrl = await targetsReady();
  const ws = new WebSocket(wsUrl);
  await new Promise((res, rej) => {
    ws.addEventListener("open", res, { once: true });
    ws.addEventListener("error", rej, { once: true });
  });
  const { send } = rpc(ws);
  // Log 域才有 CSP 违规与网络错误；Runtime 拿未捕获异常
  await send("Page.enable");
  await send("Runtime.enable");
  await send("Log.enable");
  await send("Network.enable");

  for (const t of targets) {
    const raw = await runOne(ws, t.url, t.settleMs ?? 4000);
    const exceptions = [];
    const consoleErrors = [];
    const cspViolations = [];
    const failedRequests = [];
    const httpErrors = [];

    for (const ev of raw.events) {
      if (ev.method === "Runtime.exceptionThrown") {
        const d = ev.params.exceptionDetails;
        exceptions.push(d.exception?.description || d.text || "unknown");
      } else if (ev.method === "Runtime.consoleAPICalled" && ev.params.type === "error") {
        consoleErrors.push(ev.params.args.map((a) => a.value ?? a.description ?? a.type).join(" "));
      } else if (ev.method === "Log.entryAdded") {
        const e = ev.params.entry;
        const line = `${e.source}/${e.level}: ${e.text}${e.url ? " @" + e.url : ""}`;
        if (/Content Security Policy|Refused to/i.test(e.text)) cspViolations.push(line);
        else if (e.source === "network" && e.level === "error") failedRequests.push(line);
        else if (e.level === "error") consoleErrors.push(line);
      } else if (ev.method === "Network.loadingFailed") {
        failedRequests.push(`${ev.params.type} ${ev.params.errorText}`);
      } else if (ev.method === "Network.responseReceived") {
        const { status, url: rurl } = ev.params.response;
        if (status >= 400) httpErrors.push(`${status} ${rurl}`);
      }
    }

    // 探测全局工厂是否都在：模块化最容易在这里翻车
    const probe = await send("Runtime.evaluate", {
      expression: `JSON.stringify({
        globals: Object.keys(window).filter(k => /^Roleplay|^KnowledgePanel|^__/.test(k)).sort(),
        hasPetApi: typeof window.petApi !== "undefined",
        hasPIXI: typeof window.PIXI !== "undefined",
        hasSpine: typeof window.spine !== "undefined",
        docTitle: document.title,
        bodyChildren: document.body ? document.body.children.length : -1
      })`,
      returnByValue: true,
    });

    results.push({
      name: t.name,
      url: t.url,
      globals: JSON.parse(probe.result?.value || "{}"),
      exceptions,
      consoleErrors: [...new Set(consoleErrors)],
      cspViolations: [...new Set(cspViolations)],
      failedRequests: [...new Set(failedRequests)],
      httpErrors: [...new Set(httpErrors)],
    });
    console.log(`\n=== ${t.name} (${t.url}) ===`);
    console.log("  globals:", JSON.parse(probe.result?.value || "{}").globals?.join(","));
    console.log("  exceptions:", exceptions.length, "consoleErrors:", consoleErrors.length,
      "csp:", cspViolations.length, "failedReq:", failedRequests.length, "http>=400:", httpErrors.length);
    exceptions.slice(0, 6).forEach((e) => console.log("   EXC:", e.split("\n")[0]));
    consoleErrors.slice(0, 6).forEach((e) => console.log("   ERR:", e.slice(0, 160)));
    cspViolations.slice(0, 6).forEach((e) => console.log("   CSP:", e.slice(0, 160)));
    httpErrors.slice(0, 10).forEach((e) => console.log("   HTTP:", e.slice(0, 160)));
  }

  writeFileSync(OUT, JSON.stringify({ at: new Date().toISOString(), results }, null, 2));
  console.log(`\n写入 ${OUT}`);
} finally {
  chrome.kill("SIGKILL");
  await sleep(300);
  try { rmSync(profile, { recursive: true, force: true }); } catch { /* 临时目录被占用就算了 */ }
}
