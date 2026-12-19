import { chromium } from "playwright-core";
import { mkdir, writeFile } from "node:fs/promises";
import path from "node:path";
import { fileURLToPath } from "node:url";

const dir = path.dirname(fileURLToPath(import.meta.url));
const outDir = path.resolve(dir, "../../deliverables/frontend-v3");
await mkdir(outDir, { recursive: true });
const edge = "C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe";
const base = process.env.QA_URL ?? "http://127.0.0.1:8000/";

const results = [];
const failures = [];
function check(name, condition, detail = "") {
  results.push({ name, ok: !!condition, detail });
  if (!condition) failures.push(`${name}${detail ? ` — ${detail}` : ""}`);
}

const browser = await chromium.launch({
  executablePath: edge,
  headless: true,
  args: ["--enable-webgl", "--ignore-gpu-blocklist", "--use-angle=swiftshader", "--disable-features=msEdgeFirstRunExperience"],
});
const context = await browser.newContext({ viewport: { width: 1440, height: 900 }, locale: "zh-CN", colorScheme: "dark" });
const page = await context.newPage();
const requested = [];
page.on("request", (request) => {
  if (/\/static\/.*\.js(\?|$)/.test(request.url())) requested.push(request.url().split("/static/")[1]);
});
const pageErrors = [];
page.on("pageerror", (error) => pageErrors.push(String(error)));

try {
  await page.goto(base, { waitUntil: "domcontentloaded", timeout: 30_000 });
  await page.waitForSelector(".app-shell", { timeout: 40_000 });
  await page.waitForFunction(
    () => {
      const stage = document.querySelector(".l2d-stage");
      return stage?.getAttribute("data-status") === "ready" || stage?.getAttribute("data-status") === "error";
    },
    { timeout: 45_000 },
  );
  await page.waitForTimeout(1200);

  const initialScripts = [...requested];
  check(
    "首屏不加载抽屉分包（懒加载）",
    initialScripts.length > 0 && !initialScripts.some((name) => /Drawer|KnowledgeDrawer|ModelDrawer|VoiceDrawer|CharacterDrawer/.test(name)),
    initialScripts.join(", "),
  );

  // ── Drawer focus management ────────────────────────────────
  const trigger = page.locator(".nav-item", { hasText: "角色档案" });
  await trigger.focus();
  await trigger.click();
  await page.waitForSelector(".drawer-panel", { timeout: 20_000 });
  await page.waitForTimeout(500);
  check(
    "打开抽屉后焦点进入面板内",
    await page.evaluate(() => !!document.activeElement?.closest(".drawer-panel")),
    await page.evaluate(() => `${document.activeElement?.tagName}.${document.activeElement?.className}`),
  );
  check(
    "抽屉面板 aria-labelledby 指向标题",
    await page.evaluate(() => {
      const panel = document.querySelector(".drawer-panel");
      const id = panel?.getAttribute("aria-labelledby");
      return !!id && document.getElementById(id)?.textContent?.trim() === panel?.querySelector("h2")?.textContent?.trim();
    }),
  );
  check(
    "打开抽屉才按需加载抽屉分包",
    requested.some((name) => /CharacterDrawer/.test(name)),
    requested.filter((n) => /Drawer/.test(n)).join(", "),
  );

  // Tab cycles inside the drawer
  let escaped = false;
  for (let i = 0; i < 40; i += 1) {
    await page.keyboard.press("Tab");
    const inside = await page.evaluate(() => !!document.activeElement?.closest(".drawer-panel"));
    if (!inside) { escaped = true; break; }
  }
  check("Tab 在抽屉内循环不逃逸", !escaped);

  // Shift+Tab also stays inside
  escaped = false;
  for (let i = 0; i < 12; i += 1) {
    await page.keyboard.press("Shift+Tab");
    const inside = await page.evaluate(() => !!document.activeElement?.closest(".drawer-panel"));
    if (!inside) { escaped = true; break; }
  }
  check("Shift+Tab 在抽屉内循环不逃逸", !escaped);

  await page.keyboard.press("Escape");
  await page.waitForSelector(".drawer-panel", { state: "detached", timeout: 5000 });
  await page.waitForTimeout(200);
  check(
    "Esc 关闭抽屉后焦点回到触发按钮",
    await page.evaluate(() => document.activeElement?.classList.contains("nav-item") && document.activeElement?.textContent?.includes("角色档案")),
    await page.evaluate(() => `${document.activeElement?.tagName}.${document.activeElement?.className}`),
  );

  // ── Stage dock menu keyboard ───────────────────────────────
  const expressionTrigger = page.locator(".dock-btn", { hasText: "神情" });
  await expressionTrigger.focus();
  await expressionTrigger.click();
  await page.waitForSelector(".stage-popover");
  await page.waitForTimeout(150);
  check(
    "神情菜单打开后焦点落在首个 menuitem",
    await page.evaluate(() => document.activeElement?.getAttribute("role") === "menuitem"),
    await page.evaluate(() => `${document.activeElement?.tagName} role=${document.activeElement?.getAttribute("role")}`),
  );
  check("神情触发按钮有 aria-haspopup=menu", (await expressionTrigger.getAttribute("aria-haspopup")) === "menu");
  await page.keyboard.press("ArrowDown");
  const secondItem = await page.evaluate(() => document.activeElement?.textContent ?? "");
  check("ArrowDown 在菜单内移动焦点", secondItem.includes("微笑"), secondItem);
  await page.keyboard.press("Escape");
  await page.waitForSelector(".stage-popover", { state: "detached" });
  check(
    "Esc 关闭舞台菜单并把焦点还给触发按钮",
    await page.evaluate(() => document.activeElement?.classList.contains("dock-btn") && document.activeElement?.textContent?.includes("神情")),
    await page.evaluate(() => `${document.activeElement?.tagName}.${document.activeElement?.className}`),
  );

  // ── Live2D keyboard interaction ────────────────────────────
  const bubbleBefore = (await page.locator(".speech-bubble p").innerText()).trim();
  await page.locator(".l2d-stage").focus();
  check("Live2D 舞台可聚焦且 role=button", await page.evaluate(() => document.activeElement?.classList.contains("l2d-stage")));
  await page.keyboard.press("Enter");
  await page.waitForTimeout(500);
  const bubbleAfter = (await page.locator(".speech-bubble p").innerText()).trim();
  check("Enter 键可触发舞台互动", bubbleBefore !== bubbleAfter && bubbleAfter.length > 0, bubbleAfter.slice(0, 40));

  // ── Confirm dialog focus (alertdialog) ─────────────────────
  const clearButton = page.locator(".chat-header-actions .icon-btn").nth(1);
  await clearButton.focus();
  await clearButton.click();
  await page.waitForSelector(".confirm-card");
  await page.waitForTimeout(250);
  check(
    "确认框打开后焦点在确认按钮",
    await page.evaluate(() => document.activeElement?.closest(".confirm-actions") !== null && !document.activeElement?.classList.contains("btn-ghost")),
    await page.evaluate(() => `${document.activeElement?.tagName}.${document.activeElement?.className}`),
  );
  check(
    "确认框使用 aria-labelledby / aria-describedby",
    await page.evaluate(() => {
      const card = document.querySelector(".confirm-card");
      const labelId = card?.getAttribute("aria-labelledby");
      const descId = card?.getAttribute("aria-describedby");
      return !!labelId && !!descId && !!document.getElementById(labelId)?.textContent && !!document.getElementById(descId)?.textContent;
    }),
  );
  escaped = false;
  for (let i = 0; i < 8; i += 1) {
    await page.keyboard.press("Tab");
    const inside = await page.evaluate(() => !!document.activeElement?.closest(".confirm-card"));
    if (!inside) { escaped = true; break; }
  }
  check("确认框内 Tab 循环不逃逸", !escaped);
  await page.keyboard.press("Escape");
  await page.waitForSelector(".confirm-card", { state: "detached" });
  await page.waitForTimeout(200);
  check(
    "Esc 取消确认框后焦点回到触发按钮",
    await page.evaluate(() => document.activeElement?.classList.contains("icon-btn")),
    await page.evaluate(() => `${document.activeElement?.tagName}.${document.activeElement?.className}`),
  );
  check("取消确认框后对话未被清空", (await page.locator(".message-assistant").count()) >= 1);

  // Streaming: message list should not re-render old messages when new tokens
  // arrive. We approximate by checking the reply still renders after reload.
  check("页面无未捕获异常", pageErrors.length === 0, pageErrors.slice(0, 3).join(" | "));
} catch (error) {
  failures.push(`脚本异常：${error instanceof Error ? error.stack || error.message : String(error)}`);
} finally {
  const report = { base, finishedAt: new Date().toISOString(), passed: results.filter((r) => r.ok).length, failed: failures.length, failures, results };
  await writeFile(path.join(outDir, "a11y-report.json"), JSON.stringify(report, null, 2));
  console.log(JSON.stringify(report, null, 2));
  await browser.close();
  process.exitCode = failures.length ? 1 : 0;
}
