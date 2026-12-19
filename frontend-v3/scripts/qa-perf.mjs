/**
 * Streaming performance probe (main-thread work during one streamed reply).
 *
 * Serves one built `dist/` folder locally, proxies every API call to the real
 * backend at 127.0.0.1:8000, and answers `/chat/stream` with a deterministic
 * synthetic SSE reply (fixed token count & cadence) so two builds can be
 * compared on identical input. A pre-seeded conversation with markdown makes
 * the cost of re-rendering history visible.
 *
 * Usage: node scripts/qa-perf.mjs <distDir> <label>
 * Output: deliverables/frontend-v3/perf-<label>.json
 */
import { chromium } from "playwright-core";
import { createServer } from "node:http";
import { readFile, writeFile, mkdir, stat } from "node:fs/promises";
import path from "node:path";
import { fileURLToPath } from "node:url";

const dir = path.dirname(fileURLToPath(import.meta.url));
const outDir = path.resolve(dir, "../../deliverables/frontend-v3");
await mkdir(outDir, { recursive: true });
const distDir = path.resolve(process.argv[2] ?? path.join(dir, "../dist"));
const label = process.argv[3] ?? "current";
const edge = "C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe";
const BACKEND = "http://127.0.0.1:8000";

const TOKENS = 900;
const TOKEN_INTERVAL_MS = 8;
const TOKEN_TEXT = "月光落在桌沿，她把茶盏推到你面前，声音轻得像怕惊动什么。";
const HISTORY_MESSAGES = 16;

function historyContent(i) {
  return [
    `## 往事的第 ${i} 段`,
    "",
    "她说起那年的雨，**长街**上只剩灯影，像是有人在等一封不会来的信。",
    "",
    "- 第一件小事：她把伞留在了门口",
    "- 第二件小事：炉火燃到深夜",
    "",
    "| 时间 | 地点 | 心绪 |",
    "| --- | --- | --- |",
    "| 黄昏 | 沙龙 | 安静 |",
    "| 深夜 | 长廊 | 怀念 |",
    "",
    "> 有些记忆不是为了记住，而是为了在某个夜里被轻轻翻到。",
    "",
    "```text",
    "line one",
    "line two",
    "```",
    "",
    "窗外的月与那晚一样亮。",
  ].join("\n");
}

const contentTypes = {
  ".html": "text/html; charset=utf-8",
  ".js": "text/javascript; charset=utf-8",
  ".css": "text/css; charset=utf-8",
  ".json": "application/json",
  ".svg": "image/svg+xml",
  ".woff": "font/woff",
  ".woff2": "font/woff2",
  ".png": "image/png",
};

const server = createServer(async (req, res) => {
  const url = new URL(req.url ?? "/", "http://127.0.0.1");
  if (url.pathname === "/chat/stream") {
    res.writeHead(200, {
      "Content-Type": "text/event-stream",
      "Cache-Control": "no-cache",
      Connection: "keep-alive",
    });
    res.write(`event: emotion\ndata: ${JSON.stringify({ emotion: "happy", score: 0.9 })}\n\n`);
    let i = 0;
    const timer = setInterval(() => {
      if (i >= TOKENS) {
        clearInterval(timer);
        res.write(
          `event: done\ndata: ${JSON.stringify({ follow_ups: ["你还想说些什么？"], live2d: { expression: "e_weixiao" } })}\n\n`,
        );
        res.end();
        return;
      }
      res.write(`event: chunk\ndata: ${JSON.stringify(TOKEN_TEXT)}\n\n`);
      i += 1;
    }, TOKEN_INTERVAL_MS);
    req.on("close", () => clearInterval(timer));
    return;
  }
  let filePath = path.join(distDir, decodeURIComponent(url.pathname));
  try {
    let info = await stat(filePath).catch(() => null);
    if (!info || !info.isFile()) {
      if (url.pathname === "/" || !path.extname(url.pathname)) filePath = path.join(distDir, "index.html");
      info = await stat(filePath);
    }
    const body = await readFile(filePath);
    res.writeHead(200, { "Content-Type": contentTypes[path.extname(filePath)] ?? "application/octet-stream" });
    res.end(body);
    return;
  } catch {
    /* fall through to proxy */
  }
  try {
    const chunks = [];
    for await (const chunk of req) chunks.push(chunk);
    const upstream = await fetch(BACKEND + url.pathname + url.search, {
      method: req.method,
      headers: { "Content-Type": req.headers["content-type"] ?? "application/json" },
      body: ["GET", "HEAD"].includes(req.method ?? "GET") ? undefined : Buffer.concat(chunks),
    });
    const text = await upstream.text();
    res.writeHead(upstream.status, { "Content-Type": upstream.headers.get("content-type") ?? "application/json" });
    res.end(text);
  } catch (error) {
    res.writeHead(502, { "Content-Type": "application/json" });
    res.end(JSON.stringify({ detail: String(error) }));
  }
});

await new Promise((resolve) => server.listen(0, "127.0.0.1", resolve));
const port = server.address().port;
const base = `http://127.0.0.1:${port}/`;

const browser = await chromium.launch({
  executablePath: edge,
  headless: true,
  args: ["--enable-webgl", "--ignore-gpu-blocklist", "--use-angle=swiftshader", "--disable-features=msEdgeFirstRunExperience"],
});
const context = await browser.newContext({ viewport: { width: 1440, height: 900 }, locale: "zh-CN", colorScheme: "dark" });
const page = await context.newPage();

// Pre-seed a conversation with markdown-heavy history so each re-render of the
// message list has real work to do.
await page.addInitScript(
  ({ HISTORY_MESSAGES, historyContentSource }) => {
    if (sessionStorage.getItem("__perf_seeded")) return;
    sessionStorage.setItem("__perf_seeded", "1");
    const build = new Function("i", `return (${historyContentSource})(i)`);
    const now = Date.now();
    const messages = [];
    for (let i = 0; i < HISTORY_MESSAGES; i += 1) {
      if (i === 0) {
        messages.push({
          id: "greet-1",
          role: "assistant",
          content: "这不是我们第一次见面了，但请容我重新介绍自己——无名者。",
          createdAt: now - 60_000,
          emotion: "neutral",
          greeting: true,
          followUps: [],
        });
        continue;
      }
      messages.push({
        id: `u-${i}`,
        role: "user",
        content: `继续讲讲第 ${i} 段往事吧。`,
        createdAt: now - 60_000 + i * 1000,
      });
      messages.push({
        id: `a-${i}`,
        role: "assistant",
        content: build(i),
        createdAt: now - 60_000 + i * 1000 + 1,
        emotion: "neutral",
        followUps: [],
      });
    }
    const session = {
      id: "perf-session",
      title: "性能探针 · 历史对话",
      createdAt: now - 60_000,
      updatedAt: now,
      messages,
    };
    localStorage.setItem("lunaria.sessions.v1", JSON.stringify([session]));
    localStorage.setItem("lunaria.current.v1", "perf-session");
    localStorage.setItem("lunaria.preferences.v1", JSON.stringify({ ambient: false, reduceMotion: true }));
  },
  { HISTORY_MESSAGES, historyContentSource: historyContent.toString() },
);

const cdp = await context.newCDPSession(page);
await cdp.send("Performance.enable");
const readMetrics = async () => {
  const { metrics } = await cdp.send("Performance.getMetrics");
  const pick = (name) => metrics.find((m) => m.name === name)?.value ?? 0;
  return {
    taskDuration: pick("TaskDuration"),
    scriptDuration: pick("ScriptDuration"),
    layoutDuration: pick("LayoutDuration"),
    recalcStyleDuration: pick("RecalcStyleDuration"),
  };
};

await page.goto(base, { waitUntil: "domcontentloaded", timeout: 30_000 });
await page.waitForSelector(".app-shell", { timeout: 40_000 });
await page.waitForFunction(
  () => {
    const stage = document.querySelector(".l2d-stage");
    return stage?.getAttribute("data-status") === "ready" || stage?.getAttribute("data-status") === "error";
  },
  { timeout: 45_000 },
);
await page.waitForTimeout(1500);
const historyRendered = await page.locator(".message").count();

const before = await readMetrics();
const started = Date.now();
await page.locator("#chat-input").fill("说说你现在的心情。");
await page.locator("#chat-input").press("Enter");
await page.locator(".stop-btn").waitFor({ state: "detached", timeout: 60_000 });
await page.waitForTimeout(400);
const elapsed = Date.now() - started;
const after = await readMetrics();

const renderCheck = await page.evaluate(() => ({
  replyLength: document.querySelector(".message-assistant:last-child .assistant-prose")?.textContent?.trim().length ?? 0,
  followUps: document.querySelectorAll(".followups button").length,
}));

const round = (n) => Math.round(n * 1000) / 1000;
const report = {
  label,
  tokens: TOKENS,
  tokenIntervalMs: TOKEN_INTERVAL_MS,
  historyMessagesRendered: historyRendered,
  elapsedMs: elapsed,
  mainThreadTaskMs: round((after.taskDuration - before.taskDuration) * 1000),
  scriptMs: round((after.scriptDuration - before.scriptDuration) * 1000),
  recalcStyleMs: round((after.recalcStyleDuration - before.recalcStyleDuration) * 1000),
  layoutMs: round((after.layoutDuration - before.layoutDuration) * 1000),
  ...renderCheck,
};
await writeFile(path.join(outDir, `perf-${label}.json`), JSON.stringify(report, null, 2));
console.log(JSON.stringify(report));
await browser.close();
server.close();
