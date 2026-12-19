import { chromium } from "playwright-core";
import { mkdir, writeFile } from "node:fs/promises";
import path from "node:path";
import { fileURLToPath } from "node:url";

const dir = path.dirname(fileURLToPath(import.meta.url));
const outDir = path.resolve(dir, "../../deliverables/frontend-v3");
await mkdir(outDir, { recursive: true });

const edge = "C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe";
const browser = await chromium.launch({
  executablePath: edge,
  headless: true,
  args: ["--enable-webgl", "--ignore-gpu-blocklist", "--use-angle=swiftshader", "--disable-features=msEdgeFirstRunExperience"],
});
const context = await browser.newContext({
  viewport: { width: 1440, height: 900 },
  deviceScaleFactor: 1,
  locale: "zh-CN",
  colorScheme: "dark",
});
const page = await context.newPage();
const consoleMessages = [];
const pageErrors = [];
page.on("console", (message) => {
  if (["error", "warning"].includes(message.type())) {
    consoleMessages.push({ type: message.type(), text: message.text() });
  }
});
page.on("pageerror", (error) => pageErrors.push(String(error)));

const url = process.env.QA_URL ?? "http://127.0.0.1:8000/";
await page.goto(url, { waitUntil: "domcontentloaded", timeout: 30_000 });
await page.waitForSelector(".app-shell", { timeout: 30_000 });
await page.waitForFunction(
  () => {
    const stage = document.querySelector(".l2d-stage");
    return stage?.getAttribute("data-status") === "ready" || stage?.getAttribute("data-status") === "error";
  },
  { timeout: 35_000 },
).catch(() => {});
await page.waitForTimeout(2200);

const metrics = await page.evaluate(() => {
  const stage = document.querySelector(".l2d-stage");
  const canvas = document.querySelector(".l2d-canvas canvas");
  const rect = (selector) => {
    const node = document.querySelector(selector);
    if (!node) return null;
    const r = node.getBoundingClientRect();
    return { x: Math.round(r.x), y: Math.round(r.y), w: Math.round(r.width), h: Math.round(r.height) };
  };
  return {
    title: document.title,
    stageStatus: stage?.getAttribute("data-status") ?? null,
    canvas: canvas ? { width: canvas.width, height: canvas.height, rect: rect(".l2d-canvas canvas") } : null,
    shell: rect(".app-shell"),
    sidebar: rect(".sidebar"),
    stage: rect(".stage"),
    chat: rect(".chat-panel"),
    scene: rect(".stage-scene"),
    speechBubble: rect(".speech-bubble"),
    messages: rect(".messages"),
    composer: rect(".composer-card"),
    dock: rect(".stage-dock"),
    text: (document.querySelector(".stage-name-row h1")?.textContent ?? "").trim(),
    messageCount: document.querySelectorAll(".message").length,
    hasHorizontalOverflow: document.documentElement.scrollWidth > document.documentElement.clientWidth + 1,
  };
});
await page.screenshot({ path: path.join(outDir, "desktop-1440.png") });
await writeFile(
  path.join(outDir, "smoke-desktop.json"),
  JSON.stringify({ url, metrics, consoleMessages, pageErrors }, null, 2),
);
console.log(JSON.stringify({ metrics, consoleMessages, pageErrors }, null, 2));
await browser.close();
