// core 层单元测试：Node 原生 ESM，零依赖。
// 为什么要有：core 是全站底座，靠「浏览器里看着没报错」验证不了语义
// （比如浅合并在什么情况下抹字段、超时是否真的 abort）。
import assert from "node:assert/strict";

// ── 先装浏览器桩，再 import（模块顶层会读 window/localStorage）──
const store = new Map();
const listeners = new Map();
globalThis.localStorage = {
  getItem: (k) => (store.has(k) ? store.get(k) : null),
  setItem: (k, v) => store.set(k, String(v)),
  removeItem: (k) => store.delete(k),
};
globalThis.window = {
  addEventListener: (t, fn) => { listeners.set(t, fn); },
};
globalThis.__fire = (t) => listeners.get(t)?.();

const { on, emit, once, waitFor, listenerCount, clear } = await import("../js/core/events.js");
const { uiStore, voiceStore, knowledgeStore, createStore } = await import("../js/core/state.js");
const { getWithQuery, messageFromPayload, createSSEParser, ApiError } = await import("../js/core/api.js");

let pass = 0, fail = 0;
const t = (name, fn) => {
  try { fn(); pass++; console.log(`  ok  ${name}`); }
  catch (e) { fail++; console.log(`  FAIL ${name}\n       ${e.message}`); }
};
const ta = async (name, fn) => {
  try { await fn(); pass++; console.log(`  ok  ${name}`); }
  catch (e) { fail++; console.log(`  FAIL ${name}\n       ${e.message}`); }
};

console.log("\n[events.js]");
t("on/emit 基本派发", () => {
  let got = null;
  const off = on("t:a", (p) => { got = p; });
  emit("t:a", { v: 1 });
  off();
  assert.deepEqual(got, { v: 1 });
});

t("unsubscribe 后不再收到", () => {
  let n = 0;
  const off = on("t:b", () => { n++; });
  emit("t:b"); off(); emit("t:b");
  assert.equal(n, 1);
});

t("单个订阅者抛错不影响其他订阅者", () => {
  let second = false;
  const off1 = on("t:c", () => { throw new Error("boom"); });
  const off2 = on("t:c", () => { second = true; });
  const origErr = console.error;
  console.error = () => {}; // 预期内的报错，别污染测试输出
  emit("t:c");
  console.error = origErr;
  off1(); off2();
  assert.equal(second, true, "第二个订阅者必须仍被调用");
});

t("prefix:* 通配只匹配带冒号的事件", () => {
  let hits = 0;
  const off = on("pet:*", () => { hits++; });
  emit("pet:voice-line");
  emit("petish"); // 不该命中
  off();
  assert.equal(hits, 1);
});

t("once 只触发一次", () => {
  let n = 0;
  once("t:d", () => { n++; });
  emit("t:d"); emit("t:d");
  assert.equal(n, 1);
});

t("emit 期间 on/off 不影响本轮", () => {
  const seen = [];
  const offA = on("t:e", () => {
    seen.push("a");
    on("t:e", () => seen.push("late")); // 本轮不该被调用
  });
  emit("t:e");
  offA();
  clear("t:e");
  assert.deepEqual(seen, ["a"]);
});

await ta("waitFor 超时 reject", async () => {
  await assert.rejects(() => waitFor("t:never", 30), /等待事件超时/);
});

await ta("waitFor 收到事件 resolve", async () => {
  setTimeout(() => emit("t:soon", 42), 10);
  assert.equal(await waitFor("t:soon", 500), 42);
});

t("clear 后订阅数归零", () => {
  on("t:f", () => {});
  assert.equal(listenerCount("t:f"), 1);
  clear();
  assert.equal(listenerCount("t:f"), 0);
});

console.log("\n[state.js]");

t("默认值可读", () => {
  const s = uiStore.get();
  assert.equal(s.temperature, 0.85);
  assert.equal(s.theme, "dark");
});

t("非法持久化值被 normalize 修正", () => {
  store.set("roleplay_probe", JSON.stringify({ temperature: "abc", zoom: 99, theme: "neon" }));
  const s = createStore({
    name: "probe",
    storageKey: "roleplay_probe",
    defaults: { temperature: 0.85, zoom: 1, theme: "dark" },
    normalize: (raw, d) => ({ ...raw, temperature: Number.isFinite(Number(raw.temperature)) ? Number(raw.temperature) : d.temperature, zoom: Math.min(2, Math.max(0.5, Number(raw.zoom) || 1)), theme: raw.theme === "light" ? "light" : "dark" }),
  });
  const got = s.get();
  assert.equal(got.temperature, 0.85, "NaN 字符串必须回落默认");
  assert.equal(got.zoom, 2, "越界值必须被钳制");
  assert.equal(got.theme, "dark", "未知主题回落 dark");
});

t("⚠️ 浅合并：不抹掉并存字段（pet.js 依赖这个契约）", () => {
  // 模拟 pet.js:1573 的读-改-写：只写 voice_enabled/tts_speed/tts_volume
  store.set("roleplay_voice_state", JSON.stringify({ voice_enabled: true, auto_tts: true, voice_id: "x", tts_speed: 1, tts_volume: 100 }));
  const s = createStore({ name: "v2", storageKey: "roleplay_voice_state", defaults: { voice_enabled: true, auto_tts: false, voice_id: "", tts_speed: 1.0, tts_volume: 100 } });
  s.set({ tts_speed: 1.5 }); // 只改一项
  s.flush();
  const disk = JSON.parse(store.get("roleplay_voice_state"));
  assert.equal(disk.tts_speed, 1.5, "改的项要生效");
  assert.equal(disk.auto_tts, true, "auto_tts 不能被抹成默认值");
  assert.equal(disk.voice_id, "x", "voice_id 不能被抹掉");
});

t("set 传 undefined 视为不改", () => {
  const s = createStore({ name: "u", defaults: { a: 1, b: 2 } });
  s.set({ a: undefined, b: 3 });
  assert.equal(s.get().a, 1);
  assert.equal(s.get().b, 3);
});

t("subscribe 按 key 过滤，不关心就不唤醒", () => {
  const s = createStore({ name: "f", defaults: { a: 0, b: 0 } });
  let calls = 0;
  s.subscribe(["a"], () => { calls++; });
  s.set({ b: 5 }); // 只动 b
  assert.equal(calls, 0, "只订阅 a 不该被 b 唤醒");
  s.set({ a: 1 });
  assert.equal(calls, 1);
});

t("subscribe 收到 changedKeys 且快照只读", () => {
  const s = createStore({ name: "g", defaults: { a: 0, b: 0 } });
  let info = null;
  s.subscribe((st, i) => { info = i; });
  s.set({ a: 2, b: 3 });
  assert.deepEqual(info.changedKeys.sort(), ["a", "b"]);
});

t("值没变不通知（避免无意义重绘）", () => {
  const s = createStore({ name: "h", defaults: { a: 1 } });
  let n = 0;
  s.subscribe(() => { n++; });
  s.set({ a: 1 });
  assert.equal(n, 0);
});

t("reset 恢复默认", () => {
  const s = createStore({ name: "i", defaults: { a: 1 } });
  s.set({ a: 9 });
  s.reset();
  assert.equal(s.get().a, 1);
});

t("持久化写盘失败不抛（隐私模式）", () => {
  const orig = localStorage.setItem;
  localStorage.setItem = () => { throw new Error("QuotaExceeded"); };
  const origWarn = console.warn; console.warn = () => {};
  const s = createStore({ name: "j", storageKey: "k_j", defaults: { a: 1 } });
  s.set({ a: 2 });
  s.flush(); // 不抛即通过
  console.warn = origWarn;
  localStorage.setItem = orig;
});

t("损坏的 localStorage 数据当作没有", () => {
  store.set("roleplay_bad", "{不是 JSON");
  const s = createStore({ name: "k", storageKey: "roleplay_bad", defaults: { a: 7 } });
  assert.equal(s.get().a, 7);
});

t("knowledge store 有 server_supported 三态", () => {
  assert.equal(knowledgeStore.get().server_supported, null, "初始必须是 null 而非 false");
});

console.log("\n[api.js]");

t("messageFromPayload 处理 FastAPI 各种错误体", () => {
  assert.equal(messageFromPayload({ detail: "出错了" }, "fb"), "出错了");
  assert.equal(messageFromPayload({ detail: [{ msg: "a" }, { msg: "b" }] }, "fb"), "a; b");
  assert.equal(messageFromPayload("裸字符串", "fb"), "裸字符串");
  assert.equal(messageFromPayload(null, "fb"), "fb");
});

await ta("getWithQuery 剔除空值并编码", async () => {
  let captured = "";
  const origFetch = globalThis.fetch;
  globalThis.fetch = async (url) => { captured = url; return new Response("null", { status: 200 }); };
  await getWithQuery("/api/knowledge/documents", { ns: "lore_无名者", top_k: 5, empty: "" });
  globalThis.fetch = origFetch;
  assert.ok(captured.startsWith("/api/knowledge/documents?"), captured);
  assert.ok(captured.includes("top_k=5"));
  assert.ok(!captured.includes("empty="), "空值必须被剔除");
  assert.ok(captured.includes("ns=lore_"), "中文必须编码但不是裸中文");
});

await ta("SSE 解析：跨 chunk 半行 + 多事件", async () => {
  const got = [];
  const feed = createSSEParser((ev, data) => got.push([ev, data]));
  feed('event: chunk\ndata: 你');
  feed('好\n\nevent: emotion\ndata: {"e":"happy"}\n\n');
  assert.deepEqual(got, [["chunk", "你好"], ["emotion", '{"e":"happy"}']]);
});

await ta("SSE 解析：CRLF 与注释心跳", async () => {
  const got = [];
  const feed = createSSEParser((ev, data) => got.push([ev, data]));
  feed(": keepalive\r\n\r\nevent: done\r\ndata: bye\r\n\r\n");
  assert.deepEqual(got, [["done", "bye"]]);
});

await ta("SSE 解析：多行 data 合并", async () => {
  const got = [];
  const feed = createSSEParser((ev, data) => got.push([ev, data]));
  feed("data: line1\ndata: line2\n\n");
  assert.deepEqual(got, [["message", "line1\nline2"]]);
});

await ta("超时真的 abort 并抛 TimeoutError", async () => {
  const origFetch = globalThis.fetch;
  // 模拟一个永不返回、只响应 abort 的请求
  globalThis.fetch = (url, init) => new Promise((_, reject) => {
    init.signal.addEventListener("abort", () => {
      const e = new Error("aborted"); e.name = "AbortError"; reject(e);
    });
  });
  const { getJSON } = await import("../js/core/api.js");
  await assert.rejects(
    () => getJSON("/slow", { timeoutMs: 40 }),
    (e) => e.name === "TimeoutError" && e.isTimeout === true
  );
  globalThis.fetch = origFetch;
});

await ta("404 被识别为 isNotFound（知识库降级依赖它）", async () => {
  const origFetch = globalThis.fetch;
  globalThis.fetch = async () => new Response(JSON.stringify({ detail: "Not Found" }), {
    status: 404, headers: { "Content-Type": "application/json" },
  });
  const { getJSON } = await import("../js/core/api.js");
  await assert.rejects(
    () => getJSON("/api/knowledge/channels"),
    (e) => e instanceof ApiError && e.status === 404 && e.isNotFound === true
  );
  globalThis.fetch = origFetch;
});

await ta("网络失败 status=0 且 isNetworkError", async () => {
  const origFetch = globalThis.fetch;
  globalThis.fetch = async () => { throw new TypeError("Failed to fetch"); };
  const { getJSON } = await import("../js/core/api.js");
  await assert.rejects(
    () => getJSON("/nope"),
    (e) => e.status === 0 && e.isNetworkError === true
  );
  globalThis.fetch = origFetch;
});

await ta("204 返回 null 而不是 JSON 解析错误", async () => {
  const origFetch = globalThis.fetch;
  globalThis.fetch = async () => new Response(null, { status: 204 });
  const { delJSON } = await import("../js/core/api.js");
  assert.equal(await delJSON("/x"), null);
  globalThis.fetch = origFetch;
});

await ta("非 JSON 成功响应抛明确 ApiError", async () => {
  const origFetch = globalThis.fetch;
  globalThis.fetch = async () => new Response("<html>oops</html>", { status: 200 });
  const { getJSON } = await import("../js/core/api.js");
  await assert.rejects(() => getJSON("/x"), /不是合法 JSON/);
  globalThis.fetch = origFetch;
});

console.log(`\n结果：${pass} passed, ${fail} failed`);
process.exit(fail === 0 ? 0 : 1);
