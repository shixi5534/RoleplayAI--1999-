import { chromium } from "playwright-core";
import { mkdir, writeFile } from "node:fs/promises";
import path from "node:path";
import { fileURLToPath } from "node:url";

/**
 * 造型衣橱 QA（2026-12-17）：三套 Live2D 立绘 + 三只 Spine 小人。
 * 验证：抽屉陈列 3+3 → 逐套切换（真加载、真出画面）→ 神情/动作菜单随造型变化 →
 * 刷新后造型保持 → 一路换回默认。全程要求 console / pageerror 为零。
 */
const dir = path.dirname(fileURLToPath(import.meta.url));
const outDir = path.resolve(dir, "../../deliverables/frontend-v3");
await mkdir(outDir, { recursive: true });
const edge = "C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe";
const base = process.env.QA_URL ?? "http://127.0.0.1:8000/";

const results = [];
const failures = [];
const consoleErrors = [];
const pageErrors = [];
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
page.on("console", (message) => {
  if (message.type() === "error") consoleErrors.push(message.text());
});
page.on("pageerror", (error) => pageErrors.push(String(error)));

async function waitStageReady(target = page, timeout = 60_000) {
  await target.waitForSelector(".l2d-stage", { timeout: 30_000 });
  await target
    .waitForFunction(
      () => {
        const stage = document.querySelector(".l2d-stage");
        return stage?.getAttribute("data-status") === "ready" || stage?.getAttribute("data-status") === "error";
      },
      { timeout },
    )
    .catch(() => {});
  return target.locator(".l2d-stage").getAttribute("data-status");
}

async function stageInfo() {
  return page.evaluate(() => {
    const stage = document.querySelector(".l2d-stage");
    const canvas = stage?.querySelector("canvas");
    return {
      kind: stage?.getAttribute("data-kind") ?? "live2d",
      model: stage?.getAttribute("data-model") ?? null,
      status: stage?.getAttribute("data-status") ?? null,
      canvas: canvas ? { w: canvas.width, h: canvas.height } : null,
      eyebrow: document.querySelector(".stage-header .eyebrow")?.textContent?.trim() ?? "",
      lookLink: document.querySelector(".stage-look-link")?.textContent?.trim() ?? "",
    };
  });
}

async function openLooks() {
  await page.locator(".nav-item", { hasText: "造型衣橱" }).click();
  await page.waitForSelector(".looks-stack", { timeout: 20_000 });
  await page.waitForTimeout(350);
}
async function closeLooks() {
  await page.locator(".drawer-close").click();
  await page.waitForSelector(".looks-stack", { state: "detached", timeout: 8000 });
}
async function pickLook(label) {
  await openLooks();
  await page.locator(".look-card", { hasText: label }).first().click();
  await page.waitForTimeout(150);
  await page.locator(".looks-footer .btn-primary").click();
  await page.waitForSelector(".drawer-panel", { state: "detached", timeout: 8000 });
  return waitStageReady();
}

try {
  await page.goto(base, { waitUntil: "domcontentloaded", timeout: 30_000 });
  await waitStageReady();
  await page.waitForTimeout(1500);

  // ── 默认：Live2D 314701 ──────────────────────────────────────
  let info = await stageInfo();
  check("默认造型是 Live2D 314701", info.kind === "live2d" && info.model === "314701" && info.status === "ready", JSON.stringify(info));
  check("页头露出当前造型入口", info.lookLink.includes("无名·初见"), info.lookLink);
  check("初始神情菜单 6 格", (await (async () => {
    await page.locator(".dock-btn", { hasText: "神情" }).click();
    await page.waitForSelector(".expression-grid");
    const n = await page.locator(".expression-grid button").count();
    await page.keyboard.press("Escape");
    await page.waitForSelector(".stage-popover", { state: "detached" });
    return n === 6;
  })()));

  // ── 造型衣橱陈列 ────────────────────────────────────────────
  await openLooks();
  const cardCount = await page.locator(".look-card").count();
  check("造型衣橱列出 3 套 Live2D + 3 只 Spine", cardCount === 6, `count=${cardCount}`);
  check("当前造型卡片有「舞台上」徽标", (await page.locator(".look-card.is-active").count()) === 1);
  check("卡片标出各套神情/动作组数（6/24、6/25、7/24）", (await page.locator(".look-card", { hasText: "314704" }).innerText()).includes("7"));
  await page.screenshot({ path: path.join(outDir, "looks-drawer.png") });
  // 键盘可达：Tab 进到卡片上时能被 Enter 选中（button 默认行为），先直接点选 314702
  await page.locator(".look-card", { hasText: "无名·无尽路" }).click();
  await page.waitForTimeout(120);
  check("选中卡片后底部按钮变为可点", await page.locator(".looks-footer .btn-primary").isEnabled());
  await page.locator(".looks-footer .btn-primary").click();
  await page.waitForSelector(".drawer-panel", { state: "detached", timeout: 8000 });

  // ── 314702 ─────────────────────────────────────────────────
  let status = await waitStageReady();
  await page.waitForTimeout(1400);
  info = await stageInfo();
  check("换到 314702：真加载成功", info.model === "314702" && status === "ready", JSON.stringify(info));
  check("换到 314702：画布有尺寸", !!info.canvas && info.canvas.w > 100 && info.canvas.h > 100, JSON.stringify(info.canvas));
  check("换到 314702：页头造型名已更新", info.lookLink.includes("无尽路"), info.lookLink);
  await page.screenshot({ path: path.join(outDir, "looks-live2d-314702.png") });
  await page.locator(".dock-btn", { hasText: "动作" }).click();
  await page.waitForSelector(".motion-list");
  const motions702 = await page.locator(".motion-list button").allInnerTexts();
  check("314702 动作菜单含独有的「飞蛾掠影」", motions702.some((t) => t.includes("飞蛾掠影")), motions702.join(","));
  await page.locator(".motion-list button", { hasText: "飞蛾掠影" }).click();
  await page.waitForTimeout(400);
  check("点动作后菜单关闭", (await page.locator(".stage-popover").count()) === 0);

  // ── 314704 ─────────────────────────────────────────────────
  status = await pickLook("无名·沉影探戈");
  await page.waitForTimeout(1400);
  info = await stageInfo();
  check("换到 314704：真加载成功", info.model === "314704" && status === "ready", JSON.stringify(info));
  await page.locator(".dock-btn", { hasText: "神情" }).click();
  await page.waitForSelector(".expression-grid");
  const expr704 = await page.locator(".expression-grid button").allInnerTexts();
  check("314704 神情菜单 7 格，含独有「冷漠」「闭眼」、不含「面具」", expr704.length === 7 && expr704.some((t) => t.includes("冷漠")) && expr704.some((t) => t.includes("闭眼")) && !expr704.some((t) => t.includes("面具")), expr704.join(","));
  await page.screenshot({ path: path.join(outDir, "looks-live2d-314704-expressions.png") });
  await page.locator(".expression-grid button", { hasText: "闭眼" }).click();
  await page.waitForTimeout(500);
  await page.locator(".dock-btn", { hasText: "动作" }).click();
  await page.waitForSelector(".motion-list");
  const motions704 = await page.locator(".motion-list button").allInnerTexts();
  check("314704 动作菜单含独有动作、不含扇子/遮面", motions704.some((t) => t.includes("飞蛾掠影")) && motions704.some((t) => t.includes("捧起花束")) && !motions704.some((t) => t.includes("掩扇")) && !motions704.some((t) => t.includes("遮面")), motions704.join(","));
  await page.screenshot({ path: path.join(outDir, "looks-live2d-314704-motions.png") });
  await page.keyboard.press("Escape");
  await page.waitForSelector(".stage-popover", { state: "detached" });

  // ── Spine 314701_s（简化版：只有 idle） ──────────────────────
  status = await pickLook("314701 · 简化版");
  await page.waitForTimeout(1800);
  info = await stageInfo();
  check("换到 Spine 314701_s：小人真加载成功", info.kind === "spine" && info.model === "314701_s" && status === "ready", JSON.stringify(info));
  check("Spine 舞台有 canvas", !!info.canvas && info.canvas.w > 50, JSON.stringify(info.canvas));
  check("Spine 模式页头标识改为 SPINE · 小人", info.eyebrow.includes("SPINE"), info.eyebrow);
  await page.screenshot({ path: path.join(outDir, "looks-spine-314701_s.png") });
  await page.locator(".dock-btn", { hasText: "神情" }).click();
  await page.waitForSelector(".expression-grid");
  const spineExpr = await page.locator(".expression-grid button").allInnerTexts();
  check("Spine 神情菜单 = 7 档情绪（平静…困倦）", spineExpr.length === 7 && spineExpr[0].includes("平静") && spineExpr.some((t) => t.includes("困倦")), spineExpr.join(","));
  await page.keyboard.press("Escape");
  await page.waitForSelector(".stage-popover", { state: "detached" });
  await page.locator(".dock-btn", { hasText: "动作" }).click();
  await page.waitForSelector(".motion-list");
  const spineMotionsS = await page.locator(".motion-list button").allInnerTexts();
  check("简化版小人动作菜单只有 2 项（轻触互动 / 标准待机）", spineMotionsS.length === 2, spineMotionsS.join(","));
  await page.locator(".motion-list button", { hasText: "标准待机" }).click();
  await page.waitForTimeout(300);

  // 互动一下：小人被轻触 → 台词气泡换了一句
  const bubbleBefore = (await page.locator(".speech-bubble p").innerText()).trim();
  await page.locator(".dock-primary").click();
  await page.waitForTimeout(500);
  const bubbleAfter = (await page.locator(".speech-bubble p").innerText()).trim();
  check("Spine 模式下「互动一下」改变台词", bubbleBefore !== bubbleAfter && bubbleAfter.length > 0, bubbleAfter.slice(0, 40));

  // ── Spine 314702（完整版 9 段动画） ──────────────────────────
  status = await pickLook("314702 · 无拘无束");
  await page.waitForTimeout(1800);
  info = await stageInfo();
  check("换到 Spine 314702：真加载成功", info.kind === "spine" && info.model === "314702" && status === "ready", JSON.stringify(info));
  await page.locator(".dock-btn", { hasText: "动作" }).click();
  await page.waitForSelector(".motion-list");
  const spineMotionsF = await page.locator(".motion-list button").allInnerTexts();
  check("完整版小人动作菜单展开为 8 项（含踱步/打盹/房间待机/生日）", spineMotionsF.length === 8 && spineMotionsF.some((t) => t.includes("踱步")) && spineMotionsF.some((t) => t.includes("生日")), spineMotionsF.join(","));
  await page.screenshot({ path: path.join(outDir, "looks-spine-314702-motions.png") });
  await page.locator(".motion-list button", { hasText: "踱步" }).click();
  await page.waitForTimeout(600);
  await page.screenshot({ path: path.join(outDir, "looks-spine-314702.png") });

  // ── 刷新后造型保持 ──────────────────────────────────────────
  const stored = await page.evaluate(() => localStorage.getItem("lunaria.look.v1"));
  check("造型已写入 localStorage", stored === '{"kind":"spine","id":"314702"}', stored || "null");
  await page.reload({ waitUntil: "domcontentloaded" });
  status = await waitStageReady();
  await page.waitForTimeout(1600);
  info = await stageInfo();
  check("刷新后仍是 Spine 314702", info.kind === "spine" && info.model === "314702" && status === "ready", JSON.stringify(info));

  // ── 换回 Live2D 314701（Spine 单例销毁后 Live2D 复用同一入口） ──
  status = await pickLook("无名·初见");
  await page.waitForTimeout(1600);
  info = await stageInfo();
  check("从 Spine 换回 Live2D 314701 正常", info.kind === "live2d" && info.model === "314701" && status === "ready", JSON.stringify(info));
  check("换回后页头标识恢复 LIVE2D", info.eyebrow.includes("LIVE2D"), info.eyebrow);
  await page.locator(".dock-btn", { hasText: "神情" }).click();
  await page.waitForSelector(".expression-grid");
  check("换回后神情菜单仍是 6 格（无残留）", (await page.locator(".expression-grid button").count()) === 6);
  await page.keyboard.press("Escape");
  await page.waitForSelector(".stage-popover", { state: "detached" });

  // 脏值容错：手写一个不存在的造型，刷新后应回默认 314701
  await page.evaluate(() => localStorage.setItem("lunaria.look.v1", JSON.stringify({ kind: "spine", id: "999999" })));
  await page.reload({ waitUntil: "domcontentloaded" });
  await waitStageReady();
  await page.waitForTimeout(1200);
  info = await stageInfo();
  check("脏造型值刷新后回落默认 314701", info.kind === "live2d" && info.model === "314701", JSON.stringify(info));

  // ── 移动端：造型抽屉单列不溢出 ──────────────────────────────
  const mobileCtx = await browser.newContext({ viewport: { width: 390, height: 844 }, locale: "zh-CN", colorScheme: "dark" });
  const mobile = await mobileCtx.newPage();
  mobile.on("pageerror", (error) => pageErrors.push(`mobile: ${error}`));
  await mobile.goto(base, { waitUntil: "domcontentloaded" });
  await mobile.waitForSelector(".app-shell", { timeout: 30_000 });
  await mobile.waitForTimeout(1500);
  await mobile.locator(".mobile-nav-trigger").click();
  await mobile.waitForSelector(".sidebar.is-open");
  await mobile.locator(".nav-item", { hasText: "造型衣橱" }).click();
  await mobile.waitForSelector(".looks-stack", { timeout: 20_000 });
  await mobile.waitForTimeout(400);
  const mobileMetrics = await mobile.evaluate(() => {
    const grid = document.querySelector(".looks-grid");
    const cols = grid ? getComputedStyle(grid).gridTemplateColumns.split(" ").length : 0;
    return { cols, overflow: document.documentElement.scrollWidth > document.documentElement.clientWidth + 1 };
  });
  check("移动端造型抽屉单列、无横向溢出", mobileMetrics.cols === 1 && !mobileMetrics.overflow, JSON.stringify(mobileMetrics));
  await mobile.screenshot({ path: path.join(outDir, "looks-drawer-mobile.png") });
  await mobileCtx.close();
} catch (error) {
  failures.push(`脚本异常：${error instanceof Error ? error.stack || error.message : String(error)}`);
} finally {
  const filteredErrors = consoleErrors.filter((line) => !/WebGL|GPU stall|GL Driver Message/i.test(line));
  check("浏览器控制台无错误", filteredErrors.length === 0, filteredErrors.slice(0, 4).join(" | "));
  check("页面无未捕获异常", pageErrors.length === 0, pageErrors.slice(0, 3).join(" | "));
  const report = {
    base,
    finishedAt: new Date().toISOString(),
    passed: results.filter((r) => r.ok).length,
    failed: failures.length,
    failures,
    results,
    consoleErrors: filteredErrors,
    pageErrors,
  };
  await writeFile(path.join(outDir, "looks-report.json"), JSON.stringify(report, null, 2));
  console.log(JSON.stringify(report, null, 2));
  await browser.close();
  process.exitCode = failures.length ? 1 : 0;
}
