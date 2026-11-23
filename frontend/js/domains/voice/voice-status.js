/**
 * domains/voice/voice-status.js —— 语音面板的「为什么慢」区块。
 *
 * 解决什么问题：
 * 用户唯一能感知的语音故障是"点了没声音 / 等了很久才有声音"，但改造前面板上
 * 看不到任何能解释它的东西。而实际原因分散在三处、且**互不可见**：
 *   1. 排队（单卡串行，6GB 显存一次只能跑一条；连点 5 次就是 5 条排队）
 *   2. 推理（0.6B 模型首句 10~30s 是正常的，不是卡死）
 *   3. 路由（同一句话可能被规则表送去 audio8 或 edge，取决于方案/配置/档案）
 * 所以这里把「排队中 N 条 / 当前引擎 / 命中的规则理由 / 三段耗时」摆出来。
 *
 * 数据来源（全部来自既有 GET /voice/capabilities，不新增请求）：
 *   capabilities.queue        → depth / inflight / max_depth / avg_queue_wait_ms
 *   capabilities.route        → engine / rule / note / source（当前命中的规则与理由）
 *   capabilities.last_stats   → queue_wait_ms / synth_ms / first_audio_ms（上一次 speak）
 *   capabilities.plans/plan   → 面板已用于方案下拉
 *
 * 为什么三段耗时要说清各自含义，而不是并排三个数字：
 * "排队 8000ms / 推理 3000ms / 首音频 11000ms" 对用户是天书。每段后面必须跟
 * 一句人话（"等显存" / "模型在算" / "你等了多久"），否则这三个数字只是仪表盘装饰。
 *
 * 格式化的纯函数全部导出：前端单测（frontend/tests/domains.test.mjs）直接跑它们，
 * 不需要 DOM。这类"数字 → 人话"的映射最容易在改动时静默错位（单位、除零、
 * 未跑过 vs 快到 0ms），而界面上看起来都"有个数字"。
 */

import { esc } from "../../core/dom.js";
import * as voiceApi from "./voice-api.js";

/**
 * 毫秒 → 人话。
 *
 * ⚠️ 必须先判 null/undefined 再 Number()：`Number(null) === 0`，
 * 所以只写 `Number.isFinite(Number(v))` 会把**缺失值**显示成 "0ms"。
 * 这不是小事——面板上 "0ms" 的意思是"快到测不出来"，而缺失值的意思是
 * "没这个数据"，两者被混成同一个显示之后，用户看到的一切数字都不可信了。
 */
export function fmtMs(v) {
  if (v === null || v === undefined || v === "") return "—";
  const n = Number(v);
  if (!Number.isFinite(n) || n < 0) return "—";
  if (n < 1000) return `${Math.round(n)}ms`;
  return `${(n / 1000).toFixed(1)}s`;
}

/**
 * 排队一行的文案。核心是让「排队中 3 条」这句话真的出现。
 *
 * @param {object|null} queue capabilities.queue
 * @returns {{text: string, busy: boolean, level: "idle"|"queued"|"full"}}
 */
export function describeQueue(queue) {
  if (!queue || typeof queue !== "object") {
    return { text: "队列状态不可用", busy: false, level: "idle" };
  }
  const depth = Number(queue.depth) || 0;
  const inflight = Number(queue.inflight) || 0;
  const maxDepth = Number(queue.max_depth);
  const refused = Number(queue.refused_full) || 0;

  // 满 = 正在跑且排队已到上限：下一次点会立刻 429。
  // 这个判断必须与后端 SynthesisQueue._full() 一致，否则面板显示"空闲"
  // 而实际一点就被拒——比不显示更让人困惑。
  const atCap = Number.isFinite(maxDepth) && depth >= maxDepth && inflight > 0;

  const parts = [];
  if (inflight > 0) {
    parts.push(`排队中 ${depth} 条`);
    parts.push(`正在合成 ${inflight} 条`);
  } else if (depth > 0) {
    parts.push(`排队中 ${depth} 条`);
  } else {
    parts.push("队列空闲");
  }
  if (Number.isFinite(maxDepth)) parts.push(`上限 ${maxDepth}`);

  const avg = Number(queue.avg_queue_wait_ms) || 0;
  if (avg > 0) parts.push(`平均等 ${fmtMs(avg)}`);
  if (refused > 0) parts.push(`已拒绝 ${refused} 次`);

  return {
    text: parts.join(" · "),
    busy: inflight > 0 || depth > 0,
    level: atCap ? "full" : inflight > 0 || depth > 0 ? "queued" : "idle",
  };
}

/**
 * 当前引擎 + 命中规则的理由。
 *
 * `note` 是 router.ROUTE_RULES 里的原文，也就是"当初为什么这么定优先级"。
 * 这是本项目最贵的资产之一（规则可改，"为什么"不能丢），所以面板要显示它，
 * 而不是只显示一个引擎名让用户猜。
 */
export function describeRoute(route) {
  if (!route || typeof route !== "object") {
    return { engine: "", rule: "", text: "路由信息不可用", chain: [] };
  }
  const engine = String(route.engine || "") || "—";
  const rule = String(route.rule || "");
  const source = String(route.source || "");
  const note = String(route.note || "");
  const chain = Array.isArray(route.chain) ? route.chain : [];
  const fallback = chain.length > 1 ? `（可回退 ${chain.slice(1).join("→")}）` : "";

  const head = `当前引擎 ${engine}${fallback}`;
  const why = source || rule;
  return {
    engine,
    rule,
    chain,
    // 理由优先用 "来源"，它比规则名更贴近用户能理解的东西
    // （"方案预设(audio8_clone)" vs "plan-default"）。
    text: why ? `${head} · ${why}` : head,
    note,
  };
}

/**
 * 三段耗时。每一项都带一句"它到底是什么"，否则三个数字只让人更困惑。
 *
 * 空值语义要分清：`has_run === false` 表示"这个进程还没合成过"，
 * 而不是"很快"。混为一谈会让用户以为语音快得离谱。
 */
export function describeTimings(stats) {
  if (!stats || typeof stats !== "object" || stats.has_run === false) {
    return { rows: [], text: "本次启动还没合成过（数字为空不是「很快」）" };
  }
  const rows = [
    { key: "queue_wait_ms", label: "等显存", value: fmtMs(stats.queue_wait_ms), why: "排队等单卡空出来" },
    { key: "synth_ms", label: "推理", value: fmtMs(stats.synth_ms), why: "模型真正在算" },
    { key: "first_audio_ms", label: "首音频", value: fmtMs(stats.first_audio_ms), why: "你实际等了多久" },
  ];
  const bits = [];
  const chunks = Number(stats.chunks) || 0;
  if (chunks > 0) bits.push(`${chunks} 段`);
  if (Number(stats.clip_hits) > 0) bits.push(`原声 ${stats.clip_hits} 段`);
  if (stats.cancelled) bits.push("已叫停");
  if (stats.refused) bits.push("被队列拒绝");
  return {
    rows,
    notes: Array.isArray(stats.notes) ? stats.notes.filter(Boolean) : [],
    text: bits.join(" · "),
    totalMs: Number(stats.total_ms) || 0,
  };
}

/**
 * 建状态区块并挂到面板上。
 *
 * 为什么自己拉 capabilities 而不复用 voice-switch 的那次请求：
 * 两者的刷新时机不同——方案切换是"用户操作后刷新一次"，状态是"面板打开时 +
 * 定时轮询"。合成一次要十几秒，状态必须能自己更新，否则用户盯着面板
 * 永远看不到"排队中"。
 *
 * 轮询间隔是 2s 而不是更长：实测把间隔放到 5s 时，用户连点几次试听后队列已经
 * 积压到 4 条，面板却还显示上一次的"队列空闲"——**这比不显示更糟**，
 * 因为它给出的是一个确定但错误的状态。排队本身只有几秒到几十秒，
 * 采样窗口必须明显短于它，否则永远抓不到。
 *
 * @param {object} opts
 * @param {HTMLElement} opts.mount 挂载点
 * @param {number} [opts.pollMs] 轮询间隔；0 表示不轮询（测试用）
 */
export function createVoiceStatus({ mount, pollMs = 2000 } = {}) {
  const wrap = document.createElement("div");
  wrap.className = "voice-status";
  wrap.id = "voice-status";

  // 三段耗时用固定结构，避免 innerHTML 整块重建导致文字选中被打断
  wrap.innerHTML = `
    <div class="voice-status-row" id="voice-status-route">当前引擎读取中…</div>
    <div class="voice-status-row" id="voice-status-queue">队列状态读取中…</div>
    <div class="voice-status-timings" id="voice-status-timings"></div>
  `;
  mount.appendChild(wrap);

  let timer = null;
  let disposed = false;

  function render(data) {
    if (disposed) return;
    const routeEl = wrap.querySelector("#voice-status-route");
    const queueEl = wrap.querySelector("#voice-status-queue");
    const timingEl = wrap.querySelector("#voice-status-timings");
    if (!routeEl || !queueEl || !timingEl) return;

    const route = describeRoute(data && data.route);
    routeEl.textContent = route.text;
    // 理由挂 title：面板窄，长理由是"为什么这么路由"的完整解释，
    // 塞进正文会把排队数字挤没。悬停能看到全文即可。
    routeEl.title = route.note || "";

    const queue = describeQueue(data && data.queue);
    queueEl.textContent = queue.text;
    queueEl.dataset.level = queue.level;
    const text = (data && data.queue && data.queue.current_text_preview) || "";
    queueEl.title = text ? `正在合成：${text}` : "";

    const timings = describeTimings(data && data.last_stats);
    timingEl.innerHTML = "";
    if (timings.rows.length) {
      for (const row of timings.rows) {
        const line = document.createElement("div");
        line.className = "voice-status-timing";
        line.innerHTML =
          `<span class="voice-status-timing-label">${esc(row.label)}</span>` +
          `<span class="voice-status-timing-value">${esc(row.value)}</span>` +
          `<span class="voice-status-timing-why">${esc(row.why)}</span>`;
        timingEl.appendChild(line);
      }
      const meta = document.createElement("div");
      meta.className = "voice-status-meta";
      meta.textContent = [timings.text, timings.notes.join("；")].filter(Boolean).join(" · ");
      if (meta.textContent) timingEl.appendChild(meta);
    } else {
      const empty = document.createElement("div");
      empty.className = "voice-status-meta";
      empty.textContent = timings.text;
      timingEl.appendChild(empty);
    }
  }

  async function refresh() {
    const caps = await voiceApi.capabilities();
    render(caps);
    return caps;
  }

  function stop() {
    disposed = true;
    if (timer) {
      clearInterval(timer);
      timer = null;
    }
  }

  function start() {
    if (timer || disposed || !pollMs) return;
    timer = setInterval(() => {
      // 面板关着就不轮询：capabilities 会做一次静态判定的整装，
      // 对隐藏面板空转没有收益（这也是本域"高频轮询端点不挂限流"的前提）。
      if (wrap.offsetParent === null) return;
      refresh().catch(() => {});
    }, pollMs);
  }

  return {
    element: wrap,
    render,
    refresh,
    start,
    stop,
    get polling() {
      return timer !== null;
    },
  };
}
