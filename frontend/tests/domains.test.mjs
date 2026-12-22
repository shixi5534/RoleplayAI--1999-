// 域逻辑纯函数单测：Node 原生 ESM，零依赖。
// 覆盖重构中「实际踩到或差点踩到」的坑，防止将来改回去。
import assert from "node:assert/strict";

const store = new Map();
globalThis.localStorage = {
  getItem: (k) => (store.has(k) ? store.get(k) : null),
  setItem: (k, v) => store.set(k, String(v)),
  removeItem: (k) => store.delete(k),
};
globalThis.window = { addEventListener: () => {}, dispatchEvent: () => true, crypto: { randomUUID: () => "uuid-1" } };

const T = await import("../js/domains/chat/chat-text.js");
const KB = await import("../js/domains/knowledge/kb-render.js");
const LLM = await import("../js/domains/llm/llm-model.js");
const DOM = await import("../js/core/dom.js");

let pass = 0, fail = 0;
const t = (name, fn) => {
  try { fn(); pass++; console.log(`  ok  ${name}`); }
  catch (e) { fail++; console.log(`  FAIL ${name}\n       ${e.message}`); }
};

console.log("\n[chat-text]");

t("parseActionCommands 剥离指令", () => {
  const r = T.parseActionCommands("你好呀{动作：b_shanzi}");
  assert.deepEqual(r.motions, ["b_shanzi"]);
  assert.equal(r.clean, "你好呀");
});

t("parseActionCommands 多个指令 + 中英文混用", () => {
  const r = T.parseActionCommands("{action:t_weixiao}很高兴见到你{动作:b_diantou}");
  assert.deepEqual(r.motions, ["t_weixiao", "b_diantou"]);
  assert.equal(r.clean, "很高兴见到你");
});

t("⚠️ parseActionCommands 不能吃掉换行（分条依赖它）", () => {
  // 这是原实现注释里记录的真实事故：用 trim() 会让换行丢失，
  // 上层「按 \n 分成多条气泡」永远收不到分隔符 → 分条失效 + 句子粘连
  const r = T.parseActionCommands("第一句\n第二句");
  assert.equal(r.clean, "第一句\n第二句", "换行必须保留");
  assert.ok(r.clean.includes("\n"));
});

t("parseActionCommands 独立换行 chunk 保留", () => {
  const r = T.parseActionCommands("\n");
  assert.equal(r.clean, "\n");
});

t("parseActionCommands 连续空格合并但不碰换行", () => {
  const r = T.parseActionCommands("a  b\nc   d");
  assert.equal(r.clean, "a b\nc d");
});

t("parseActionCommands 剥离后只剩空格时清理", () => {
  const r = T.parseActionCommands("  {动作:x}  ");
  assert.equal(r.clean, "");
});

t("detectGesture 命中关键词", () => {
  assert.equal(T.detectGesture("谢谢你"), "b_diantou");
  assert.equal(T.detectGesture("今天天气不错"), null);
});

t("emotionLabel 兜底显示原文", () => {
  assert.equal(T.emotionLabel("happy"), "开心");
  assert.equal(T.emotionLabel("unknown_xyz"), "unknown_xyz");
});

t("emotionChipClass 父类分组", () => {
  assert.ok(T.emotionChipClass("love").includes("emotion-chip-happy"));
  assert.ok(T.emotionChipClass("lonely").includes("emotion-chip-sad"));
  assert.ok(T.emotionChipClass("confused").includes("emotion-chip-anxious"));
  assert.ok(T.emotionChipClass("sleepy").includes("emotion-chip-neutral"));
});

t("getSessionId 稳定且持久化", () => {
  const a = T.getSessionId();
  const b = T.getSessionId();
  assert.equal(a, b);
  assert.equal(store.get("roleplay_session_id"), a);
});

t("resetSessionId 清除", () => {
  T.getSessionId();
  T.resetSessionId();
  assert.equal(store.has("roleplay_session_id"), false);
});

console.log("\n[kb-render]");

t("⚠️ EXT_BADGE 键不带点（后端 format 返回 md 不是 .md）", () => {
  assert.equal(KB.badgeFor("md", "a.md"), "MD");
  assert.equal(KB.badgeFor("docx", "a.docx"), "DOCX");
  assert.equal(KB.badgeFor("", "a.pdf"), "PDF", "format 缺失时从文件名兜底");
  assert.equal(KB.badgeFor("", "noext"), "DOC");
});

t("⚠️ NS_PRETTY 五项映射与基线一致", () => {
  assert.equal(KB.NS_PRETTY.docs, "通用资料");
  assert.equal(KB.NS_PRETTY.persona, "人设");
  assert.equal(KB.NS_PRETTY.events, "长期记忆");
  assert.equal(KB.NS_PRETTY.web, "联网");
  assert.equal(KB.NS_PRETTY.episodic, "情节片段");
  assert.equal(Object.keys(KB.NS_PRETTY).length, 5);
});

t("nsLabel 拼接计数", () => {
  assert.equal(KB.nsLabel("docs", { docs: 3 }), "通用资料 · docs（3）");
  assert.equal(KB.nsLabel("custom", { custom: 0 }), "custom（0）");
});

t("highlight 先转义再插 mark（防 XSS）", () => {
  const out = KB.highlight("<script>alert(1)</script>hello", "hello");
  assert.ok(!out.includes("<script>"), "脚本标签必须被转义");
  assert.ok(out.includes("<mark>hello</mark>"));
});

t("highlight 空查询只转义", () => {
  assert.equal(KB.highlight("<b>x</b>", ""), "&lt;b&gt;x&lt;/b&gt;");
});

t("highlight 正则特殊字符不炸", () => {
  const out = KB.highlight("a.b", "a.b");
  assert.ok(typeof out === "string" && out.length > 0);
});

t("scoreClass 分档", () => {
  assert.equal(KB.scoreClass(0.5), "");
  assert.equal(KB.scoreClass(0.2), "mid");
  assert.equal(KB.scoreClass(0.01), "low");
});

t("validExt 白名单", () => {
  assert.equal(KB.validExt("a.md"), true);
  assert.equal(KB.validExt("a.exe"), false);
  assert.equal(KB.validExt("noext"), false);
});

console.log("\n[llm-model]");

t("⚠️ sanitizeState 清除「云端无 key」坏配置", () => {
  // 旧版本残留：configured=true 但 provider=openai 无 key。
  // 不清洗会出现「HUD 显示云端、实际请求不带 key、后端必失败」
  const { state, wasCleaned } = LLM.sanitizeState({
    configured: true, provider: "openai", model: "gpt-4o", api_key: "",
  });
  assert.equal(wasCleaned, true);
  assert.equal(state.configured, false);
  assert.equal(state.provider, "ollama");
});

t("sanitizeState 保留合法配置（并就地剥掉明文 key）", () => {
  // 审查 P1-2：合法配置要保留，但明文 api_key 一律迁移成掩码。
  const { state, wasCleaned } = LLM.sanitizeState({
    configured: true, provider: "deepseek", model: "x", api_key: "sk-1234567890",
  });
  assert.equal(state.provider, "deepseek");
  assert.equal(state.model, "x");
  // 明文 key 已被清除，只剩掩码
  assert.equal(state.api_key, "");
  assert.equal(state.key_masked, "sk-****7890");
  // 发生了清洗（因为剥掉了 key），下次启动会回写干净值
  assert.equal(wasCleaned, true);
});

t("sanitizeState 已迁移配置（只有掩码）不再清洗", () => {
  const { state, wasCleaned } = LLM.sanitizeState({
    configured: true, provider: "deepseek", model: "x", api_key: "", key_masked: "sk-****7890",
  });
  assert.equal(wasCleaned, false);
  assert.equal(state.key_masked, "sk-****7890");
});

t("sanitizeState ollama 无 key 合法", () => {
  const { wasCleaned } = LLM.sanitizeState({
    configured: true, provider: "ollama", model: "qwen2.5:7b", api_key: "",
  });
  assert.equal(wasCleaned, false);
});

t("⚠️ buildOverride 未配置返回 null（走全局）", () => {
  assert.equal(LLM.buildOverride({ configured: false, model: "" }, null), null);
});

t("buildOverride 与全局一致返回 null（复用全局实例）", () => {
  const server = { provider: "openai", model: "gpt-4o", base_url: "https://api.openai.com/v1" };
  const user = { configured: true, provider: "openai", model: "gpt-4o", base_url: "", api_key: "" };
  assert.equal(LLM.buildOverride(user, server), null);
});

t("buildOverride 绝不输出 api_key（审查 P1-2）", () => {
  const server = { provider: "openai", model: "gpt-4o", base_url: "https://api.openai.com/v1" };
  // 即使存量状态里还残留 api_key（sanitize 前），也不能进请求体
  const user = { configured: true, provider: "openai", model: "gpt-4o", base_url: "", api_key: "sk-x" };
  const o = LLM.buildOverride(user, server);
  // 与全局完全一致 → null（复用全局实例，key 由后端 .env 提供）
  assert.equal(o, null);
});

t("buildOverride 不同模型时也不带 api_key", () => {
  const server = { provider: "openai", model: "gpt-4o", base_url: "https://api.openai.com/v1" };
  const user = { configured: true, provider: "openai", model: "gpt-4o-mini", base_url: "", api_key: "sk-x" };
  const o = LLM.buildOverride(user, server);
  assert.ok(o && o.model === "gpt-4o-mini");
  assert.equal("api_key" in o, false);
});

t("buildOverride 不同模型返回 override", () => {
  const server = { provider: "openai", model: "gpt-4o", base_url: "https://api.openai.com/v1" };
  const user = { configured: true, provider: "openai", model: "gpt-4.1", base_url: "", api_key: "" };
  const o = LLM.buildOverride(user, server);
  assert.ok(o && o.model === "gpt-4.1");
});

t("validateForm 云端 key 留空表示沿用后端已保存的 key（审查 P1-2）", () => {
  // 空/纯空格 = 不修改，直接通过（key 在后端 .env 里）
  assert.equal(LLM.validateForm({ provider: "openai", model: "gpt-4o", api_key: "" }), null);
  assert.equal(LLM.validateForm({ provider: "openai", model: "gpt-4o", api_key: "   " }), null);
  // 真要换 key 时校验明显过短的值
  assert.equal(LLM.validateForm({ provider: "openai", model: "gpt-4o", api_key: "sk" }), "API Key 看起来不完整");
  assert.equal(LLM.validateForm({ provider: "openai", model: "gpt-4o", api_key: "sk-1234567890" }), null);
});

t("validateForm 必须选模型", () => {
  assert.equal(LLM.validateForm({ provider: "ollama", model: "", api_key: "" }), "请选择模型");
});

t("modelsFor 优先拉取结果，回退预设", () => {
  const pulled = { ollama: ["a", "b"] };
  assert.deepEqual(LLM.modelsFor("ollama", pulled, null), ["a", "b"]);
  assert.ok(LLM.modelsFor("ollama", {}, null).length > 0, "无拉取结果时回退默认清单");
});

t("displayName 三级回退", () => {
  assert.equal(LLM.displayName({ configured: false }, null), "加载中…");
  assert.equal(LLM.displayName({ configured: false }, { provider: "mock", model: "m" }), "内置模拟 · m");
  assert.equal(LLM.displayName({ configured: true, provider: "ollama", model: "q" }, null), "本地 Ollama · q");
});

console.log("\n[dom]");

t("esc 转义五个危险字符", () => {
  assert.equal(DOM.esc(`<>&"'`), "&lt;&gt;&amp;&quot;&#39;");
});

t("esc 空值返回空串", () => {
  assert.equal(DOM.esc(null), "");
  assert.equal(DOM.esc(undefined), "");
});

t("fmtSize 分档", () => {
  assert.equal(DOM.fmtSize(512), "512 B");
  assert.equal(DOM.fmtSize(2048), "2.0 KB");
  assert.equal(DOM.fmtSize(3 * 1024 * 1024), "3.0 MB");
});

t("fmtTime 秒与毫秒都认", () => {
  const sec = DOM.fmtTime(1700000000);
  const ms = DOM.fmtTime(1700000000000);
  assert.equal(sec, ms, "同一时刻的秒/毫秒表示应产出相同串");
});

t("storage 读写损坏数据不抛", () => {
  store.set("k_bad", "{not json");
  assert.equal(DOM.storage.getJSON("k_bad", "fallback"), "fallback");
});

console.log("\n[voice-status]");

const VS = await import("../js/domains/voice/voice-status.js");

t("fmtMs 毫秒/秒分档", () => {
  assert.equal(VS.fmtMs(0), "0ms");
  assert.equal(VS.fmtMs(420), "420ms");
  assert.equal(VS.fmtMs(1500), "1.5s");
  assert.equal(VS.fmtMs(null), "—");
  assert.equal(VS.fmtMs(-1), "—");
});

t("⚠️ describeQueue 必须说出「排队中 N 条」", () => {
  // 这是整个交付的要求原话："兑现面板能显示排队中 3 条"。
  const r = VS.describeQueue({ depth: 3, inflight: 1, max_depth: 8, avg_queue_wait_ms: 4200 });
  assert.ok(r.text.includes("排队中 3 条"), `实际：${r.text}`);
  assert.ok(r.text.includes("正在合成 1 条"), `实际：${r.text}`);
  assert.ok(r.text.includes("平均等 4.2s"), `实际：${r.text}`);
  assert.equal(r.busy, true);
  assert.equal(r.level, "queued");
});

t("describeQueue 空闲态不能显示排队", () => {
  const r = VS.describeQueue({ depth: 0, inflight: 0, max_depth: 8 });
  assert.equal(r.text.includes("排队中"), false);
  assert.ok(r.text.includes("队列空闲"));
  assert.equal(r.busy, false);
});

t("⚠️ describeQueue 满档判断要与后端 _full() 一致", () => {
  // 后端：inflight >= slots && queued >= max_depth。面板显示"空闲"而实际一点就 429
  // 比不显示更糟，所以 level=full 必须只在 inflight>0 且 depth 到达上限时出现。
  const full = VS.describeQueue({ depth: 8, inflight: 1, max_depth: 8 });
  assert.equal(full.level, "full");
  // 槽位空着但 depth 到上限：不是"满"（下一次请求能立刻执行）
  const notFull = VS.describeQueue({ depth: 8, inflight: 0, max_depth: 8 });
  assert.notEqual(notFull.level, "full");
});

t("describeQueue 字段缺失时降级而不是抛", () => {
  assert.ok(VS.describeQueue(null).text.includes("不可用"));
  assert.ok(VS.describeQueue({}).text.includes("队列空闲"));
});

t("describeRoute 给出引擎与来源", () => {
  const r = VS.describeRoute({
    engine: "audio8",
    rule: "plan-default",
    source: "方案预设(audio8_clone)",
    note: "没有更高优先级的来源时，按方案预设的引擎走。",
    chain: ["audio8", "edge"],
  });
  assert.ok(r.text.includes("audio8"));
  assert.ok(r.text.includes("方案预设"), `实际：${r.text}`);
  // 回退链要显示出来：用户要知道"Audio8 挂了会变成 Edge 音色"
  assert.ok(r.text.includes("edge"), `实际：${r.text}`);
  // note 是"为什么这么定优先级"的原文，必须原样带出供 tooltip 显示
  assert.equal(r.note, "没有更高优先级的来源时，按方案预设的引擎走。");
});

t("describeRoute 无数据不抛", () => {
  assert.ok(VS.describeRoute(null).text.includes("不可用"));
});

t("⚠️ describeTimings 必须区分「没跑过」与「很快」", () => {
  // has_run=false 是"本次启动还没合成过"，不是"快到 0ms"。
  // 混为一谈会让面板显示 0ms 三段，用户以为语音快得离谱。
  const never = VS.describeTimings({ has_run: false });
  assert.equal(never.rows.length, 0);
  assert.ok(never.text.includes("还没合成过"), `实际：${never.text}`);

  const ran = VS.describeTimings({
    has_run: true, chunks: 2, queue_wait_ms: 8000, synth_ms: 3000,
    first_audio_ms: 11000, total_ms: 12000, notes: [],
  });
  assert.equal(ran.rows.length, 3);
  const byKey = Object.fromEntries(ran.rows.map((x) => [x.key, x]));
  assert.equal(byKey.queue_wait_ms.value, "8.0s");
  assert.equal(byKey.synth_ms.value, "3.0s");
  assert.equal(byKey.first_audio_ms.value, "11.0s");
  // 每段都要有"它到底是什么"，否则三个裸数字只是装饰
  for (const row of ran.rows) assert.ok(row.why && row.why.length > 2, row.label);
  assert.ok(ran.text.includes("2 段"));
});

t("describeTimings 叫停/被拒要有字样", () => {
  const r = VS.describeTimings({
    has_run: true, chunks: 1, cancelled: true, refused: false,
    notes: ["用户叫停（排队中放弃）"],
  });
  assert.ok(r.text.includes("已叫停"));
  assert.deepEqual(r.notes, ["用户叫停（排队中放弃）"]);
});

console.log(`\n结果：${pass} passed, ${fail} failed`);
process.exit(fail === 0 ? 0 : 1);

