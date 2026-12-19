import { chromium } from "playwright-core";
import { mkdir, writeFile } from "node:fs/promises";
import path from "node:path";
import { fileURLToPath } from "node:url";

const dir = path.dirname(fileURLToPath(import.meta.url));
const outDir = path.resolve(dir, "../../deliverables/frontend-v3");
await mkdir(outDir, { recursive: true });
const edge = "C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe";
const base = process.env.QA_URL ?? "http://127.0.0.1:8000/";
const apiBase = new URL(base).origin;
const testCharacterName = "QA 夜航测试员";
const testDocTitle = "lunaria-ui-qa";
const results = [];
const failures = [];
const errors = [];

function check(name, ok, detail = "") {
  results.push({ name, ok: !!ok, detail });
  if (!ok) failures.push(`${name}${detail ? ` — ${detail}` : ""}`);
}

const browser = await chromium.launch({
  executablePath: edge,
  headless: true,
  args: ["--enable-webgl", "--ignore-gpu-blocklist", "--use-angle=swiftshader"],
});
const context = await browser.newContext({ viewport: { width: 1440, height: 900 }, locale: "zh-CN", colorScheme: "dark" });
const page = await context.newPage();
page.on("pageerror", (error) => errors.push(String(error)));

try {
  await page.goto(base, { waitUntil: "domcontentloaded" });
  await page.waitForSelector(".app-shell", { timeout: 40_000 });
  await page.waitForFunction(
    () => ["ready", "error"].includes(document.querySelector(".l2d-stage")?.getAttribute("data-status") || ""),
    { timeout: 40_000 },
  );

  // ── Character create / update / delete ─────────────────────
  await page.locator(".nav-item", { hasText: "角色档案" }).click();
  await page.waitForSelector(".profile-cover", { timeout: 20_000 });
  const initialCharacters = await page.locator(".character-list-item").count();
  await page.locator(".character-add-btn").click();
  await page.locator("#character-name").fill(testCharacterName);
  await page.locator("#character-description").fill("Lunaria 前端验收临时角色，可以安全删除。");
  await page.locator("#character-first_mes").fill("这是一场只持续几分钟的相遇。");
  await page.locator(".editor-actions .btn-primary").click();
  const created = await page
    .waitForFunction(
      (name) => document.querySelector(".profile-name-block h3")?.textContent?.includes(name),
      testCharacterName,
      { timeout: 80_000 },
    )
    .then(() => true)
    .catch(() => false);
  check("角色档案可新建并立即显示", created);
  check("角色列表增加一位住客", (await page.locator(".character-list-item").count()) === initialCharacters + 1);
  check("新角色展开开场白", (await page.locator(".profile-greeting").innerText()).includes("几分钟"));

  await page.locator(".profile-actions-row .btn-soft", { hasText: "编辑档案" }).click();
  await page.locator("#character-description").fill("更新后的测试设定：她只在自动化验收里出现。");
  await page.locator(".editor-actions .btn-primary").click();
  const edited = await page
    .waitForFunction(
      () => [...document.querySelectorAll(".profile-section p")].some((n) => n.textContent?.includes("更新后的测试设定")),
      { timeout: 40_000 },
    )
    .then(() => true)
    .catch(() => false);
  check("角色档案编辑后可保存", edited);

  const deleteButton = page.locator(".profile-actions-row .btn-danger");
  await deleteButton.click();
  check("角色删除需要二次确认", (await deleteButton.innerText()).includes("再点一次"));
  await deleteButton.click();
  const deleted = await page
    .waitForFunction((count) => document.querySelectorAll(".character-list-item").length === count, initialCharacters, {
      timeout: 40_000,
    })
    .then(() => true)
    .catch(() => false);
  check("临时角色可删除并恢复列表", deleted);
  const leftCharacters = await (await fetch(`${apiBase}/api/characters`)).json();
  check("删除后服务端不再有临时角色", !leftCharacters.characters.some((c) => c.name.includes(testCharacterName)));
  await page.locator(".drawer-close").click();
  await page.waitForSelector(".drawer-panel", { state: "detached" });

  // ── Knowledge upload / delete ──────────────────────────────
  await page.locator(".nav-item", { hasText: "记忆与书库" }).click();
  await page.waitForSelector(".doc-row", { timeout: 25_000 });
  const initialDocs = await page.locator(".doc-row").count();
  await page.locator(".upload-zone input[type=file]").setInputFiles({
    name: `${testDocTitle}.txt`,
    mimeType: "text/plain",
    buffer: Buffer.from(
      "Lunaria UI 自动化验收临时文档。月下的沙龙在这一页安静地亮着一盏灯。这是用于验证上传、命名与删除流程的内容，验收结束后会被移除。",
      "utf-8",
    ),
  });
  const uploadedRow = page.locator(".doc-wrap", { hasText: testDocTitle });
  const uploaded = await uploadedRow
    .waitFor({ state: "visible", timeout: 90_000 })
    .then(() => true)
    .catch(() => false);
  check("资料可通过文件选择上传并显示原名", uploaded);
  if (uploaded) {
    await page.waitForTimeout(350);
    check("上传文档显示知识片段数", (await uploadedRow.locator(".doc-copy small").innerText()).includes("片段"));
    await page.screenshot({ path: path.join(outDir, "knowledge-uploaded.png") });
    const del = uploadedRow.locator(".doc-delete");
    await del.click();
    check("文档删除需要二次确认", (await del.innerText()).includes("确认删除"));
    await del.click();
    const removed = await uploadedRow
      .waitFor({ state: "detached", timeout: 45_000 })
      .then(() => true)
      .catch(() => false);
    check("临时上传文档可删除", removed);
    await page.waitForTimeout(400);
    check("删除后文档数回到原值", (await page.locator(".doc-row").count()) === initialDocs);
  }

  // ── Web ingest through the UI ──────────────────────────────
  await page.locator(".tab-bar button", { hasText: "联网采集" }).click();
  await page.locator("#web-ingest-query").fill("Python official tutorial");
  await page.locator(".web-form-card .btn-primary").click();
  const resultAppeared = await page
    .locator(".web-result")
    .waitFor({ state: "visible", timeout: 120_000 })
    .then(() => true)
    .catch(() => false);
  if (!resultAppeared) {
    const toast = await page.locator(".toast").allInnerTexts().catch(() => []);
    check("联网采集返回来源与片段", false, toast.join(" | ").slice(0, 200));
  } else {
    await page.waitForTimeout(350);
    await page.screenshot({ path: path.join(outDir, "drawer-knowledge-web-result.png") });
    const webHeading = (await page.locator(".web-result h4").innerText()).trim();
    check("联网采集返回来源与片段", webHeading.includes("知识片段") || webHeading.includes("片段"), webHeading);
    check("联网采集列出真实来源", (await page.locator(".source-item").count()) > 0);
    await page.locator(".web-result .btn-soft", { hasText: "去看看" }).click();
    check("采集结果可跳到联网书库", (await page.locator(".namespace-select select").inputValue()) === "web");
    await page.waitForSelector(".doc-list-header", { timeout: 20_000 });
  }
} catch (error) {
  failures.push(`脚本异常：${error instanceof Error ? error.stack || error.message : String(error)}`);
} finally {
  // Best-effort cleanup of any QA residue if a UI step failed mid-way.
  try {
    const characters = await (await fetch(`${apiBase}/api/characters`)).json();
    for (const character of characters.characters ?? []) {
      if (character.name?.includes(testCharacterName)) {
        await fetch(`${apiBase}/api/characters/${encodeURIComponent(character.id)}`, { method: "DELETE" });
      }
    }
    const docs = await (await fetch(`${apiBase}/api/knowledge/documents?ns=lore_wu_ming_zhe`)).json();
    for (const doc of docs.documents ?? []) {
      if (doc.title === testDocTitle) {
        await fetch(
          `${apiBase}/api/knowledge/documents/${encodeURIComponent(doc.doc_id)}?ns=lore_wu_ming_zhe`,
          { method: "DELETE" },
        );
      }
    }
  } catch {
    /* Cleanup is best effort; the report above records the functional checks. */
  }
  check("浏览器无未捕获异常", errors.length === 0, errors.slice(0, 2).join(" | "));
  const report = {
    base,
    finishedAt: new Date().toISOString(),
    passed: results.filter((r) => r.ok).length,
    failed: failures.length,
    failures,
    results,
    pageErrors: errors,
  };
  await writeFile(path.join(outDir, "write-ops-report.json"), JSON.stringify(report, null, 2));
  console.log(JSON.stringify(report, null, 2));
  await browser.close();
  process.exitCode = failures.length ? 1 : 0;
}
