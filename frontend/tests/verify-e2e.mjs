/**
 * 独立端到端验证（不依赖子代理留下的探针）。
 *
 * 目的：ES module 化最大的风险是「静默失效」——模块最晚执行导致
 * `if (window.X) init()` 被跳过，页面看着正常但没有功能，且不报错。
 * 所以这里必须真起浏览器、真读 DOM、真抓 uncaught 异常。
 *
 * 用法：node frontend/tests/verify-e2e.mjs <baseURL>
 */
import { spawn } from "node:child_process";
import { setTimeout as sleep } from "node:timers/promises";

const BASE = process.argv[2] || "http://127.0.0.1:8032";
const CHROME =
  process.env.CHROME_PATH ||
  "C:\\Users\\Lenovo\\AppData\\Local\\Google\\Chrome\\Application\\chrome.exe";
const PORT = 9333;

const pages = [
  { name: "index", url: BASE + "/index.html", ready: "#chat-input, #message-input, textarea" },
  { name: "pet", url: BASE + "/pet.html", ready: "body" },
];

async function http(path) {
  const r = await fetch(`http://127.0.0.1:${PORT}${path}`);
  return r.json();
}

function rpc(ws, id, method, params, sessionId) {
  return new Promise((resolve, reject) => {
    const msg = { id, method, params };
    if (sessionId) msg.sessionId = sessionId;
    const onMsg = (ev) => {
      const d = JSON.parse(ev.data);
      if (d.id === id) {
        ws.removeEventListener("message", onMsg);
        d.error ? reject(new Error(JSON.stringify(d.error))) : resolve(d.result);
      }
    };
    ws.addEventListener("message", onMsg);
    ws.send(JSON.stringify(msg));
    setTimeout(() => reject(new Error(`rpc timeout: ${method}`)), 20000);
  });
}

const chrome = spawn(CHROME, [
  `--remote-debugging-port=${PORT}`,
  "--headless=new",
  "--disable-gpu",
  "--no-first-run",
  "--no-default-browser-check",
  "--user-data-dir=" + (process.env.TEMP || "/tmp") + "\\verify-e2e-profile-" + Date.now(),
  "about:blank",
]);
chrome.stderr.on("data", () => {});

let ws;
let msgId = 0;
const report = { pages: [], totalErrors: 0, totalCsp: 0 };

try {
  // 等 CDP 就绪
  let version = null;
  for (let i = 0; i < 40; i++) {
    try {
      version = await http("/json/version");
      break;
    } catch {
      await sleep(250);
    }
  }
  if (!version) throw new Error("CDP 未就绪");

  ws = new WebSocket(version.webSocketDebuggerUrl);
  await new Promise((res, rej) => {
    ws.addEventListener("open", res);
    ws.addEventListener("error", rej);
  });

  for (const p of pages) {
    const { targetId } = await rpc(ws, ++msgId, "Target.createTarget", { url: "about:blank" });
    const { sessionId } = await rpc(ws, ++msgId, "Target.attachToTarget", {
      targetId,
      flatten: true,
    });

    const errors = [];
    const csp = [];
    const consoleErrs = [];

    // 监听器：必须是 per-session
    const listener = (ev) => {
      const d = JSON.parse(ev.data);
      if (d.sessionId !== sessionId) return;
      if (d.method === "Runtime.exceptionThrown") {
        const t = d.params.exceptionDetails;
        errors.push(
          (t.exception && (t.exception.description || t.exception.value)) || t.text
        );
      }
      if (d.method === "Log.entryAdded") {
        const e = d.params.entry;
        if (e.level === "error") {
          const txt = e.text || "";
          if (/Content Security Policy|CSP/i.test(txt)) csp.push(txt.slice(0, 160));
          else consoleErrs.push(txt.slice(0, 200));
        }
      }
      if (d.method === "Runtime.consoleAPICalled" && d.params.type === "error") {
        const txt = d.params.args.map((a) => a.value ?? a.description ?? "").join(" ");
        consoleErrs.push(txt.slice(0, 200));
      }
    };
    ws.addEventListener("message", listener);

    await rpc(ws, ++msgId, "Runtime.enable", {}, sessionId);
    await rpc(ws, ++msgId, "Log.enable", {}, sessionId);
    await rpc(ws, ++msgId, "Page.enable", {}, sessionId);

    await rpc(ws, ++msgId, "Page.navigate", { url: p.url }, sessionId);
    await sleep(6000);

    // 读 DOM：验证模块真的跑起来了
    const evalRes = await rpc(
      ws,
      ++msgId,
      "Runtime.evaluate",
      {
        expression: `(() => {
          const q = (s) => document.querySelector(s);
          const txt = (s) => (q(s)?.textContent || "").trim().slice(0, 120);
          return {
            title: document.title,
            bodyLen: document.body ? document.body.innerHTML.length : 0,
            hasChatInput: !!q("#chat-input, #message-input, textarea"),
            hasStage: !!q("#live2d-canvas, canvas, #stage"),
            scripts: [...document.querySelectorAll('script[src]')].length,
            modules: [...document.querySelectorAll('script[type=module]')].length,
            // 自举痕迹：模块应把自身挂到 window 供其他模块发现
            globals: Object.keys(window).filter(k => /^(Roleplay|RP)/.test(k)),
            hud: txt('#hud, .hud, #status, .status'),
            sample: txt('body')
          };
        })()`,
        returnByValue: true,
      },
      sessionId
    );

    ws.removeEventListener("message", listener);

    const v = evalRes.result.value || {};
    report.pages.push({
      name: p.name,
      url: p.url,
      title: v.title,
      bodyLen: v.bodyLen,
      hasChatInput: v.hasChatInput,
      hasStage: v.hasStage,
      scripts: v.scripts,
      modules: v.modules,
      globals: v.globals,
      uncaught: errors.length,
      uncaughtSamples: errors.slice(0, 3),
      csp: csp.length,
      consoleErrors: consoleErrs.length,
      consoleSamples: consoleErrs.slice(0, 3),
    });
    report.totalErrors += errors.length;
    report.totalCsp += csp.length;

    await rpc(ws, ++msgId, "Target.closeTarget", { targetId });
  }
} catch (e) {
  report.fatal = String(e);
} finally {
  try {
    ws?.close();
  } catch {}
  chrome.kill();
}

console.log(JSON.stringify(report, null, 2));
const ok =
  !report.fatal &&
  report.pages.length === pages.length &&
  report.pages.every((p) => p.uncaught === 0 && p.bodyLen > 500);
process.exit(ok ? 0 : 1);
