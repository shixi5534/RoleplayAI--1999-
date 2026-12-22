// frontend-v4（液态玻璃 · 可收起抽屉）验收截图：真实后端 + 真实模型 + 真实流式对话。
import { chromium } from "playwright-core";
import { mkdir, rm, writeFile } from "node:fs/promises";
import path from "node:path";
import { fileURLToPath } from "node:url";

const dir = path.dirname(fileURLToPath(import.meta.url));
const outDir = path.resolve(dir, "../../deliverables/frontend-v4");
await mkdir(outDir, { recursive: true });

const edge = "C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe";
const url = process.argv[2] ?? "http://127.0.0.1:8000/v4/";
const browser = await chromium.launch({
  executablePath: edge,
  headless: true,
  args: ["--enable-webgl", "--ignore-gpu-blocklist", "--use-angle=swiftshader", "--disable-features=msEdgeFirstRunExperience"],
});
const context = await browser.newContext({ viewport: { width: 1440, height: 900 }, deviceScaleFactor: 1, locale: "zh-CN", colorScheme: "light" });
const page = await context.newPage();
const consoleMessages = [];
const pageErrors = [];
page.on("console", (m) => {
  if (["error", "warning"].includes(m.type())) consoleMessages.push({ type: m.type(), text: m.text().slice(0, 220) });
});
page.on("pageerror", (e) => pageErrors.push(String(e).slice(0, 220)));

const shot = async (name) => {
  await page.screenshot({ path: path.join(outDir, name) });
  console.log("shot", name);
};

await page.goto(url, { waitUntil: "domcontentloaded", timeout: 30_000 });
await page.evaluate(() => {
  localStorage.clear();
  const now = Date.now();
  const mk = (id, role, content, extra = {}) => ({ id, role, content, createdAt: now, ...extra });
  localStorage.setItem(
    "f4.sessions.v1",
    JSON.stringify([
      {
        id: "s-v4-demo",
        title: "雨夜 · 浮窗手记",
        createdAt: now,
        updatedAt: now,
        messages: [
          mk("g", "assistant", "这不是我们第一次见面了，但请容我重新介绍自己——无名者，很幸运能成为你箱子里的一员。", { greeting: true, emotion: "neutral" }),
          mk("u1", "user", "今晚外面下雨了。你那边呢？"),
          mk("a1", "assistant", "雨声？*侧耳听了一会儿* 这间屋子里只有钟在走。不过——你既然提起，我可以假装看见了。窗上该有水痕，灯会洇成一团橘色。"),
          mk("u2", "user", "那你会觉得吵吗？"),
          mk("a2", "assistant", "不会。**安静太久了，人会把心跳当成噪音。** 有点雨，倒是提醒我世界还在外面转。"),
        ],
      },
    ]),
  );
  localStorage.setItem("f4.current.v1", "s-v4-demo");
});
await page.reload({ waitUntil: "domcontentloaded" });
await page.waitForSelector(".v4", { timeout: 30_000 });
await page
  .waitForFunction(() => {
    const s = document.querySelector(".l2d-stage");
    return s?.getAttribute("data-status") === "ready" || s?.getAttribute("data-status") === "error";
  }, { timeout: 40_000 })
  .catch(() => {});
await page.waitForTimeout(2600);
await page.mouse.move(720, 500);
await page.waitForTimeout(250);

const state = async () =>
  page.evaluate(() => {
    const vis = (el) => {
      if (!el) return null;
      const r = el.getBoundingClientRect();
      const cs = getComputedStyle(el);
      return { x: Math.round(r.x), y: Math.round(r.y), w: Math.round(r.width), h: Math.round(r.height), v: cs.visibility };
    };
    return {
      stageStatus: document.querySelector(".l2d-stage")?.getAttribute("data-status") ?? null,
      left: vis(document.querySelector(".dock-left .dock-panel")),
      right: vis(document.querySelector(".dock-right .dock-panel")),
      flow: vis(document.querySelector(".flow")),
      mid: vis(document.querySelector(".mid")),
      dmLines: document.querySelectorAll(".dm-line").length,
      overflowX: document.documentElement.scrollWidth > document.documentElement.clientWidth + 1,
    };
  });

const collapsed = await state();
console.log("collapsed", JSON.stringify(collapsed));
await shot("01-collapsed.png");

// 悬停左握把 → 滑出
const gripL = page.locator(".dock-left .dock-grip");
await gripL.hover();
await page.waitForTimeout(520);
await shot("02-left-hover.png");
const leftOpen = await state();
console.log("leftOpen", JSON.stringify(leftOpen));

// 点条目放大 → 滚轮
const item = page.locator(".side-item").nth(1);
await item.click();
await page.waitForTimeout(360);
await shot("03-left-item-focus.png");
await page.locator(".side-list").hover();
await page.mouse.wheel(0, 140);
await page.waitForTimeout(360);
await shot("04-left-wheel.png");

// 点击握把钉住；移到测试
await gripL.click();
await page.waitForTimeout(200);
await page.locator(".dock-left .side-foot button", { hasText: "测试" }).click();
await page.waitForTimeout(1500);
await shot("05-left-probe.png");
await page.locator(".dock-left .side-foot button", { hasText: "回馈" }).click();
await page.waitForTimeout(300);
await page.locator(".fb-row button").nth(3).click();
await shot("06-left-feedback.png");
await gripL.click(); // 解钉
await page.mouse.move(720, 470);
await page.waitForTimeout(600);
await shot("07-left-closed-again.png");

// 悬停右握把 → 滑出读数
const gripR = page.locator(".dock-right .dock-grip");
await gripR.hover();
await page.waitForTimeout(520);
await shot("08-right-hover.png");
const rightOpen = await state();
console.log("rightOpen", JSON.stringify(rightOpen));
await page.locator(".right-foot button", { hasText: "测试" }).click();
await page.waitForTimeout(1500);
await shot("09-right-probe.png");
await page.locator(".right-foot button", { hasText: "读数" }).click();
await page.mouse.move(720, 470);
await page.waitForTimeout(600);

// 三种形态
await page.locator(".flow-tabs button", { hasText: "书页" }).click();
await page.waitForTimeout(400);
await shot("10-list.png");
await page.locator(".flow-tabs button", { hasText: "打字机" }).click();
await page.waitForTimeout(2200);
await shot("11-typewriter.png");
await page.locator(".flow-tabs button", { hasText: "弹幕" }).click();
await page.waitForTimeout(350);
const line = page.locator(".dm-line.is-her").nth(2);
await line.click();
await page.waitForTimeout(420);
await shot("12-danmaku-focus.png");
await line.click();

// 真流式对话
await page.locator(".composer textarea").fill("用两句话说说你现在看到的窗外。");
await page.locator(".composer-act").click();
await page.waitForTimeout(1500);
await shot("13-streaming.png");
await page.waitForFunction(() => !document.querySelector(".composer-act.is-stop"), { timeout: 60_000 }).catch(() => {});
await page.waitForTimeout(800);
await shot("14-after-reply.png");

// 收起 / 唤回 / 换造型
await page.locator(".win").hover();
await page.locator(".win-tools button[aria-label='收起 Live2D']").click();
await page.waitForTimeout(400);
await shot("15-collapsed-stage.png");
await page.locator(".restore button").click();
await page.waitForTimeout(2600);
await page.locator(".win").hover();
await page.locator(".win-tools button[aria-label='换造型']").click();
await page.waitForTimeout(300);
await shot("16-look-picker.png");
await page.locator(".win-picker button").nth(2).click();
await page.waitForTimeout(3400);
await shot("17-look-314704.png");

await page.setViewportSize({ width: 1280, height: 720 });
await page.waitForTimeout(1200);
await shot("18-1280x720.png");
await page.setViewportSize({ width: 390, height: 844 });
await page.waitForTimeout(900);
await shot("19-mobile-390.png");
const mobile = await state();

await writeFile(path.join(outDir, "v4-report.json"), JSON.stringify({ url, collapsed, leftOpen, rightOpen, mobile, consoleMessages, pageErrors }, null, 2));
console.log("mobile", JSON.stringify(mobile));
console.log(JSON.stringify({ consoleMessages, pageErrors }));
await browser.close();
try {
  await rm(path.resolve(dir, "../../data/sessions/s-v4-demo.json"), { force: true });
} catch {
  /* 不存在即可 */
}
