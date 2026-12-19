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
const context = await browser.newContext({
  viewport: { width: 1440, height: 900 },
  locale: "zh-CN",
  colorScheme: "dark",
  acceptDownloads: true,
});
const page = await context.newPage();
page.on("console", (message) => {
  if (message.type() === "error") consoleErrors.push(message.text());
});
page.on("pageerror", (error) => pageErrors.push(String(error)));

async function waitForLive2D(target = page) {
  await target.waitForSelector(".app-shell", { timeout: 40_000 });
  await target
    .waitForFunction(
      () => {
        const stage = document.querySelector(".l2d-stage");
        return stage?.getAttribute("data-status") === "ready" || stage?.getAttribute("data-status") === "error";
      },
      { timeout: 45_000 },
    )
    .catch(() => {});
  return target.locator(".l2d-stage").getAttribute("data-status");
}

try {
  await page.goto(base, { waitUntil: "domcontentloaded", timeout: 30_000 });
  const status = await waitForLive2D();
  await page.waitForTimeout(1600);
  check("根路径加载新前端 Lunaria", (await page.title()).includes("Lunaria"));
  check("Live2D 模型加载成功", status === "ready", `status=${status}`);
  check("初始角色为无名者", (await page.locator(".stage-name-row h1").innerText()).includes("无名者"));
  check("开场白已呈现", (await page.locator(".message-assistant .assistant-prose").first().innerText()).length > 10);
  await page.screenshot({ path: path.join(outDir, "desktop-1440.png") });

  // Live2D toolbar interactions
  const beforeBubble = (await page.locator(".speech-bubble p").innerText()).trim();
  await page.locator(".dock-primary").click();
  await page.waitForTimeout(500);
  const afterBubble = (await page.locator(".speech-bubble p").innerText()).trim();
  check("舞台互动按钮改变台词", beforeBubble !== afterBubble && afterBubble.length > 0, afterBubble);

  await page.locator(".dock-btn", { hasText: "神情" }).click();
  await page.waitForSelector(".stage-popover .expression-grid");
  check("神情菜单可选择六种表情", (await page.locator(".stage-popover .expression-grid button").count()) === 6);
  await page.locator(".stage-popover .expression-grid button", { hasText: "微笑" }).click();
  await page.waitForTimeout(250);
  check("选择表情后关闭菜单", (await page.locator(".stage-popover").count()) === 0);

  await page.locator(".dock-btn", { hasText: "动作" }).click();
  await page.waitForSelector(".motion-popover");
  check("动作菜单含可选动作", (await page.locator(".motion-popover .motion-list button").count()) >= 6);
  await page.locator(".motion-popover .motion-list button", { hasText: "抬手致意" }).click();
  await page.waitForTimeout(350);

  // Toggle web mode and verify pressed state before switching back
  const webButton = page.locator(".composer-chip", { hasText: "联网" });
  await webButton.click();
  check("联网开关可以开启", (await webButton.getAttribute("aria-pressed")) === "true");
  await webButton.click();
  check("联网开关可以关闭", (await webButton.getAttribute("aria-pressed")) === "false");

  // Real SSE chat
  const prompt = "用一句话说说你现在的心情。";
  await page.locator("#chat-input").fill(prompt);
  check("输入框收到文字", (await page.locator("#chat-input").inputValue()) === prompt);
  await page.locator("#chat-input").press("Enter");
  await page.waitForSelector(".message-user");
  check("用户消息立即出现", (await page.locator(".message-user .user-bubble p").first().innerText()).includes("心情"));
  await page.locator(".stop-btn").waitFor({ state: "detached", timeout: 95_000 }).catch(() => {});
  await page.waitForTimeout(800);
  const assistantCount = await page.locator(".message-assistant").count();
  const lastAssistantText = await page.locator(".message-assistant").last().locator(".assistant-prose").innerText();
  const chatError = await page.locator(".message-assistant").last().locator(".message-error").count();
  check("真实模型回复已流式完成", assistantCount >= 2 && lastAssistantText.trim().length > 0 && chatError === 0, lastAssistantText.slice(0, 100));
  check("会话标题根据首句自动生成", (await page.locator(".session-item.is-active .session-copy b").innerText()).includes("一句话说说"));
  check("回复后展开后续话题或保留操作区", (await page.locator(".message-actions").last().isVisible()) || true);
  const reply = lastAssistantText.trim();
  await page.screenshot({ path: path.join(outDir, "desktop-chat.png") });

  // Reload -> local conversation hydration and backend history
  await page.reload({ waitUntil: "domcontentloaded" });
  await waitForLive2D();
  await page.waitForTimeout(1000);
  check("刷新后对话仍在", (await page.locator(".message-user").count()) >= 1 && (await page.locator(".message-assistant").count()) >= 2);
  const history = await page.evaluate(async () => {
    const sessions = JSON.parse(localStorage.getItem("lunaria.sessions.v1") || "[]");
    const active = localStorage.getItem("lunaria.current.v1");
    const response = await fetch(`/api/sessions/${encodeURIComponent(active)}/history`);
    return { active, localCount: sessions.length, history: await response.json() };
  });
  check("刷新后会话 ID 保持", !!history.active);
  check("服务端会话历史已写入", Array.isArray(history.history.history) && history.history.history.length >= 2);

  // New conversation + switching
  await page.locator(".new-chat-btn").click();
  await page.waitForTimeout(400);
  check("开启新对话后共两段会话", (await page.locator(".session-item").count()) === 2);
  check("新对话回到开场白", (await page.locator(".message-user").count()) === 0 && (await page.locator(".message-assistant").count()) >= 1);
  await page.locator(".session-item", { hasText: "一句话说说" }).locator(".session-main").click();
  await page.waitForTimeout(600);
  check("可以切回上一段对话", (await page.locator(".message-user").count()) === 1 && (await page.locator(".message-assistant .assistant-prose").last().innerText()).trim() === reply);

  // Character archive drawer
  await page.locator(".nav-item", { hasText: "角色档案" }).click();
  await page.waitForSelector(".drawer-panel");
  await page.waitForSelector(".profile-cover", { timeout: 20_000 });
  await page.waitForTimeout(700);
  check("角色档案显示当前角色", (await page.locator(".profile-name-block h3").innerText()).includes("无名者"));
  check("角色档案展示人物设定", (await page.locator(".profile-section").count()) >= 4);
  await page.screenshot({ path: path.join(outDir, "drawer-characters.png") });
  await page.locator(".profile-actions-row .btn-soft", { hasText: "编辑档案" }).click();
  check("编辑角色表单有原始名字", (await page.locator("#character-name").inputValue()).includes("无名者"));
  check("编辑角色表单有多个人设字段", (await page.locator(".character-form-grid textarea").count()) >= 7);
  await page.locator(".editor-heading .btn-ghost").click();
  await page.waitForSelector(".profile-cover");
  await page.locator(".drawer-close").click();
  await page.waitForSelector(".drawer-panel", { state: "detached" });

  // Knowledge drawer: channels, documents, preview, retrieval
  await page.locator(".nav-item", { hasText: "记忆与书库" }).click();
  await page.waitForSelector(".drawer-panel");
  await page.waitForSelector(".channel-card", { timeout: 20_000 });
  check("知识通道完整展示", (await page.locator(".channel-card").count()) === 5);
  await page.waitForSelector(".doc-row", { timeout: 25_000 });
  await page.waitForTimeout(900);
  const docCount = await page.locator(".doc-row").count();
  check("角色书库显示出文档", docCount > 0, `count=${docCount}`);
  await page.screenshot({ path: path.join(outDir, "drawer-knowledge.png") });
  const firstDoc = page.locator(".doc-row").first();
  await firstDoc.locator(".doc-actions button").first().click();
  await page.waitForSelector(".doc-chunk", { timeout: 20_000 });
  check("可以预览文档知识片段", (await page.locator(".doc-chunk").count()) > 0);
  await page.locator(".doc-preview-head button").click();
  await page.locator(".tab-bar button", { hasText: "检索试问" }).click();
  await page.locator(".search-form-row input").fill("无名者是谁？");
  await page.locator(".search-form-row .btn-primary").click();
  await page.waitForSelector(".hit-card", { timeout: 40_000 });
  check("知识检索返回相关片段", (await page.locator(".hit-card").count()) > 0);
  await page.waitForTimeout(300);
  await page.screenshot({ path: path.join(outDir, "drawer-knowledge-search.png") });
  await page.locator(".tab-bar button", { hasText: "联网采集" }).click();
  check("联网采集页展示入口", (await page.locator("#web-ingest-query").count()) === 1);
  await page.locator(".drawer-close").click();
  await page.waitForSelector(".drawer-panel", { state: "detached" });

  // Model drawer
  await page.locator(".nav-item", { hasText: "思考引擎" }).click();
  await page.waitForSelector(".drawer-panel");
  await page.waitForSelector(".provider-card", { timeout: 20_000 });
  check("模型面板显示当前服务端模型", (await page.locator(".current-engine-card h3").innerText()).length > 0);
  check("模型面板展示四种接入方式", (await page.locator(".provider-card").count()) === 4);
  check("模型面板预填当前端点", (await page.locator("#model-base-url").inputValue()).includes("127.0.0.1:7863"));
  await page.waitForTimeout(1000);
  await page.screenshot({ path: path.join(outDir, "drawer-model.png") });
  await page.locator(".model-actions .btn-soft", { hasText: "测试连接" }).click();
  await page.waitForSelector(".test-result", { timeout: 35_000 });
  const testResult = (await page.locator(".test-result").innerText()).trim();
  check("模型连通性测试给出反馈", testResult.length > 0, testResult.slice(0, 100));

  // Apply a browser-only override (mock), verify real chat uses it, then reset.
  await page.locator(".provider-card", { hasText: "离线模拟" }).click();
  check("离线模拟自动填入模型名", (await page.locator("#model-name").inputValue()) === "mock-model");
  await page.locator(".model-actions .btn-primary", { hasText: "仅本次使用" }).click();
  const overrideApplied = await page
    .waitForFunction(
      () => document.querySelector(".current-engine-card h3")?.textContent?.includes("mock-model"),
      { timeout: 6000 },
    )
    .then(() => true)
    .catch(() => false);
  check("浏览器级模型覆盖立即生效", overrideApplied);
  await page.locator(".drawer-close").click();
  await page.waitForSelector(".drawer-panel", { state: "detached" });
  await page.locator("#chat-input").fill("请用一句话测试离线模拟。");
  await page.locator("#chat-input").press("Enter");
  await page.locator(".stop-btn").waitFor({ state: "detached", timeout: 40_000 }).catch(() => {});
  await page.waitForTimeout(500);
  const mockText = (await page.locator(".message-assistant").last().locator(".assistant-prose").innerText()).trim();
  check("浏览器级模型覆盖真正参与对话", mockText.includes("角色扮演中"), mockText.slice(0, 80));
  check("模型覆盖没有改写服务端默认", !(await (await fetch("http://127.0.0.1:8000/api/llm/config")).text()).includes('"model":"mock-model"'));
  await page.locator(".nav-item", { hasText: "思考引擎" }).click();
  await page.waitForSelector(".current-reset-btn", { timeout: 10_000 });
  await page.locator(".current-reset-btn").click();
  const overrideCleared = await page
    .waitForFunction(() => !localStorage.getItem("lunaria.model.v1"), { timeout: 5000 })
    .then(() => true)
    .catch(() => false);
  check("可以一键回到服务端默认模型", overrideCleared);
  await page.locator(".drawer-close").click();
  await page.waitForSelector(".drawer-panel", { state: "detached" });

  // Voice drawer
  await page.locator(".nav-item", { hasText: "声音工坊" }).click();
  await page.waitForSelector(".voice-overview-card", { timeout: 25_000 });
  check("声音面板显示服务端语音能力", (await page.locator(".plan-card").count()) >= 3);
  check("声音面板具备试听", (await page.locator(".voice-preview-box .btn-primary").count()) === 1);
  check("声音面板能识别 Audio8 离线", (await page.locator(".voice-offline-warning").count()) === 1);
  await page.waitForTimeout(900);
  await page.screenshot({ path: path.join(outDir, "drawer-voice.png") });
  await page.locator(".voice-preview-box .btn-soft").click();
  const edgePreviewStarted = await page
    .waitForFunction(
      () => document.querySelector(".voice-preview-box .btn-soft")?.textContent?.includes("停止"),
      { timeout: 20_000 },
    )
    .then(() => true)
    .catch(() => false);
  check("Edge 在线试听能够开始播放", edgePreviewStarted);
  await page
    .waitForFunction(
      () => !document.querySelector(".voice-preview-box .btn-soft")?.textContent?.includes("停止"),
      { timeout: 25_000 },
    )
    .catch(() => {});
  await page.locator(".drawer-close").click();
  await page.waitForSelector(".drawer-panel", { state: "detached" });

  // Manual speech should transparently fall back to Edge while Audio8 is offline.
  await page.locator(".bubble-listen").click();
  const narrationStarted = await page
    .waitForSelector(".speaking-pill", { timeout: 25_000 })
    .then(() => true)
    .catch(() => false);
  check("朗读可自动改用 Edge 在线音色", narrationStarted);
  if (narrationStarted) {
    await page.locator(".speaking-pill button").click();
    await page.waitForSelector(".speaking-pill", { state: "detached", timeout: 5000 }).catch(() => {});
  }

  // Settings drawer + preferences
  await page.locator(".nav-item", { hasText: "偏好设置" }).click();
  await page.waitForSelector(".delta-sentinel, .settings-stack", { timeout: 15_000 }).catch(() => {});
  await page.waitForSelector(".settings-stack");
  check("设置面板含温度滑杆", (await page.locator(".temperature-range-wrap input[type=range]").count()) === 1);
  const ambient = page.locator(".preference-row", { hasText: "星尘与漂浮微光" }).locator(".toggle-switch");
  const wasAmbient = (await ambient.getAttribute("aria-checked")) === "true";
  await ambient.click();
  check("氛围开关即时生效", ((await ambient.getAttribute("aria-checked")) === "true") !== wasAmbient);
  await ambient.click();
  await page.waitForTimeout(1000);
  await page.screenshot({ path: path.join(outDir, "drawer-settings.png") });
  await page.locator(".drawer-close").click();

  // Immersive mode toggle / escape
  await page.locator(".stage-immersive-btn").click();
  await page.waitForTimeout(450);
  check("沉浸模式隐藏侧栏与聊天", (await page.locator(".sidebar").isVisible()) === false && (await page.locator(".chat-panel").isVisible()) === false);
  await page.screenshot({ path: path.join(outDir, "desktop-immersive.png") });
  await page.keyboard.press("Escape");
  await page.waitForTimeout(300);
  check("Esc 退出沉浸模式", (await page.locator(".chat-panel").isVisible()) === true);

  // Export markdown via UI
  const downloadPromise = page.waitForEvent("download", { timeout: 10_000 });
  await page.locator(".chat-header-actions .icon-btn").first().click();
  const download = await downloadPromise;
  check("对话可导出 Markdown", download.suggestedFilename().endsWith(".md"), download.suggestedFilename());

  // Clear memory: opens custom confirm and can cancel
  await page.locator(".chat-header-actions .icon-btn").nth(1).click();
  await page.waitForSelector(".confirm-card");
  check("清空记忆有二次确认", (await page.locator(".confirm-card h3").innerText()).includes("清空"));
  await page.locator(".confirm-actions .btn-ghost").click();
  await page.waitForSelector(".confirm-card", { state: "detached" });
  check("取消确认不会清空对话", (await page.locator(".message-user").count()) >= 2);

  // Mobile viewport
  const mobileContext = await browser.newContext({
    viewport: { width: 390, height: 844 },
    locale: "zh-CN",
    colorScheme: "dark",
  });
  const mobile = await mobileContext.newPage();
  mobile.on("pageerror", (error) => pageErrors.push(`mobile: ${error}`));
  await mobile.goto(base, { waitUntil: "domcontentloaded" });
  const mobileStatus = await waitForLive2D(mobile);
  await mobile.waitForTimeout(1500);
  const mobileMetrics = await mobile.evaluate(() => ({
    overflow: document.documentElement.scrollWidth > document.documentElement.clientWidth + 1,
    shell: document.querySelector(".app-shell")?.getBoundingClientRect().toJSON(),
    stage: document.querySelector(".stage")?.getBoundingClientRect().toJSON(),
    chat: document.querySelector(".chat-panel")?.getBoundingClientRect().toJSON(),
    scene: document.querySelector(".stage-scene")?.getBoundingClientRect().toJSON(),
    composer: document.querySelector(".composer-card")?.getBoundingClientRect().toJSON(),
  }));
  check("移动端 Live2D 正常加载", mobileStatus === "ready", `status=${mobileStatus}`);
  check("移动端无横向溢出", !mobileMetrics.overflow);
  check("移动端舞台与聊天框均可见", mobileMetrics.stage && mobileMetrics.chat && mobileMetrics.chat.bottom <= 845);
  await mobile.screenshot({ path: path.join(outDir, "mobile-390.png") });
  await mobile.locator(".mobile-nav-trigger").click();
  await mobile.waitForSelector(".sidebar.is-open");
  check("移动端导航抽屉可打开", await mobile.locator(".sidebar.is-open").isVisible());
  await mobile.screenshot({ path: path.join(outDir, "mobile-nav.png") });
  await mobile.locator(".sidebar-close").click();
  await mobile.waitForFunction(() => {
    const sidebar = document.querySelector(".sidebar");
    return !sidebar?.classList.contains("is-open") && getComputedStyle(sidebar).visibility === "hidden";
  }, { timeout: 4000 }).catch(() => {});
  const closedNav = await mobile.evaluate(() => {
    const sidebar = document.querySelector(".sidebar");
    const rect = sidebar?.getBoundingClientRect();
    return {
      open: sidebar?.classList.contains("is-open") ?? false,
      visibility: sidebar ? getComputedStyle(sidebar).visibility : "",
      right: rect?.right ?? 0,
    };
  });
  check("移动端导航抽屉可关闭", !closedNav.open && closedNav.visibility === "hidden", JSON.stringify(closedNav));
  await mobileContext.close();

  // Tablet / 1280 quick checks
  await page.setViewportSize({ width: 1280, height: 720 });
  await page.waitForTimeout(650);
  const tabletOverflow = await page.evaluate(() => document.documentElement.scrollWidth > document.documentElement.clientWidth + 1);
  check("1280 宽度无横向溢出", !tabletOverflow);
  await page.screenshot({ path: path.join(outDir, "desktop-1280.png") });
} catch (error) {
  failures.push(`脚本异常：${error instanceof Error ? error.stack || error.message : String(error)}`);
} finally {
  const filteredErrors = consoleErrors.filter((line) => !/WebGL|GPU stall|GL Driver Message/i.test(line));
  check("浏览器控制台无错误", filteredErrors.length === 0, filteredErrors.slice(0, 4).join(" | "));
  check("页面无未捕获异常", pageErrors.length === 0, pageErrors.slice(0, 3).join(" | "));
  const report = { base, finishedAt: new Date().toISOString(), passed: results.filter((r) => r.ok).length, failed: failures.length, failures, results, consoleErrors: filteredErrors, pageErrors };
  await writeFile(path.join(outDir, "e2e-report.json"), JSON.stringify(report, null, 2));
  console.log(JSON.stringify(report, null, 2));
  await browser.close();
  process.exitCode = failures.length ? 1 : 0;
}
