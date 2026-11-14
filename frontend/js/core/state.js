/**
 * core/state.js —— 集中状态容器。
 *
 * 为什么需要它（实测的问题，不是理论洁癖）：
 *  - 改造前「关键变量」（温度/灵敏度/速度/缩放/主题/模型/偏移）散在 chat.js 的
 *    `state` 对象、live2d.js 自己的闭包、以及 DOM 的 textContent 三者之间，
 *    靠 `applyValue()` 手动往三个地方各写一次。漏一处就是状态不一致。
 *  - `roleplay_voice_state` 被 voice.js 与 pet.js **各自独立做读-改-写**
 *    （pet.js:1573 注释：「保持字段兼容」）。两边字段名还不一样
 *    （voice.js 的 `tts_speed` ← pet.js 的 `state.voice_speed`），
 *    任何一边整对象覆盖就会抹掉另一边的字段。
 *  - 语音方案、知识库通道这类「跨弹层共享」的状态，改造前根本没有归属，
 *    只能靠重新 fetch 一遍来「同步」。
 *
 * 设计取舍：
 *  1. **浅合并写入，绝不整对象覆盖**。这是为了兑现 pet.js 已经声明的字段兼容契约。
 *    持久化的既有 localStorage key 全部保持不变，老用户数据不丢。
 *  2. **订阅粒度为 slice + 可选 key**。全量订阅会让温度滑块动一下重绘整个面板。
 *  3. 持久化写盘做 100ms 防抖 —— 拖滑块时每帧写 localStorage 会卡主线程。
 *  4. 持久化失败（隐私模式/配额满）只 warn，不抛。改造前各处都包 try/catch，
 *    这个行为必须保留，否则 Firefox 隐私模式下整个页面白屏。
 */

import { emit } from "./events.js";

const PERSIST_DEBOUNCE_MS = 100;

/**
 * 数值兜底：localStorage 里可能是字符串、NaN、"abc"（旧版本或用户手改）。
 * 改造前 voice.js:44-53 有同样的校验，且注释写明不校验会让
 * `tts_speed.toFixed(1)` 抛 TypeError 导致面板打不开。保留这个防御。
 */
function num(v, fallback, min, max) {
  const n = Number(v);
  if (!Number.isFinite(n)) return fallback;
  if (typeof min === "number" && n < min) return min;
  if (typeof max === "number" && n > max) return max;
  return n;
}

function bool(v, fallback) {
  if (typeof v === "boolean") return v;
  if (v === "true" || v === 1) return true;
  if (v === "false" || v === 0) return false;
  return fallback;
}

function readStorage(key) {
  try {
    const raw = localStorage.getItem(key);
    if (!raw) return null;
    const parsed = JSON.parse(raw);
    return parsed && typeof parsed === "object" ? parsed : null;
  } catch {
    return null; // 损坏的旧数据：当作没有，不抛
  }
}

function writeStorage(key, value) {
  try {
    localStorage.setItem(key, JSON.stringify(value));
    return true;
  } catch (err) {
    // 隐私模式 / 配额满。绝不能让持久化失败冒泡成页面错误。
    console.warn(`[state] 写入 ${key} 失败（已忽略）：`, err && err.message);
    return false;
  }
}

/**
 * 建一个带持久化的状态容器。
 *
 * @param {object} spec
 * @param {string} spec.name       slice 名，用于事件名 state:<name>:changed
 * @param {object} spec.defaults   默认值
 * @param {string} [spec.storageKey] localStorage key；不传则不持久化
 * @param {(raw:object, base:object)=>object} [spec.normalize]
 *        把读出来的脏数据修成合法值。返回完整对象。
 */
export function createStore(spec) {
  const { name, defaults, storageKey = "", normalize = null } = spec;

  // 恢复：以 defaults 为底，用存量数据覆盖 —— 这样新增字段自动有默认值
  const restored = storageKey ? readStorage(storageKey) : null;
  let data = { ...defaults };
  if (restored) {
    Object.assign(data, restored);
    if (normalize) data = normalize(data, defaults);
  }

  const subscribers = new Set(); // { keys: Set|null, fn }
  let persistTimer = null;
  let dirty = false;

  function flush() {
    if (!storageKey || !dirty) return;
    dirty = false;
    writeStorage(storageKey, data);
  }

  function schedulePersist() {
    if (!storageKey) return;
    dirty = true;
    if (persistTimer) return;
    persistTimer = setTimeout(() => {
      persistTimer = null;
      flush();
    }, PERSIST_DEBOUNCE_MS);
  }

  function notify(patch, prev) {
    const changedKeys = Object.keys(patch).filter((k) => prev[k] !== data[k]);
    if (changedKeys.length === 0) return;
    const snapshot = Object.freeze({ ...data });
    for (const sub of Array.from(subscribers)) {
      // key 过滤：只关心自己那几项的订阅者不该被别的变更唤醒
      if (sub.keys && !changedKeys.some((k) => sub.keys.has(k))) continue;
      try {
        sub.fn(snapshot, { patch, changedKeys });
      } catch (err) {
        // 订阅者异常不能打断其他人的通知
        console.error(`[state:${name}] 订阅者抛错：`, err);
      }
    }
    emit(`state:${name}:changed`, { patch, changedKeys, state: snapshot });
  }

  return {
    name,

    /** 取整个快照（只读拷贝）。 */
    get() {
      return { ...data };
    },

    /** 取单个字段。 */
    pick(key) {
      return data[key];
    },

    /**
     * 浅合并写入。只传要改的字段 —— 这是不抹掉并存字段的关键。
     * @param {object} patch
     * @param {{silent?:boolean, persist?:boolean}} [opts]
     */
    set(patch, opts = {}) {
      if (!patch || typeof patch !== "object") return this.get();
      const prev = data;
      // 显式 undefined 视为「不改」，避免 A.b = undefined 把字段清空
      const effective = {};
      for (const [k, v] of Object.entries(patch)) {
        if (v !== undefined) effective[k] = v;
      }
      data = { ...data, ...effective };
      if (normalize) data = normalize(data, defaults);
      if (opts.persist !== false) schedulePersist();
      if (!opts.silent) notify(effective, prev);
      return this.get();
    },

    /** 恢复默认（保留 storageKey 语义：覆盖写盘）。 */
    reset(keys) {
      if (keys && keys.length) {
        const patch = {};
        for (const k of keys) patch[k] = defaults[k];
        return this.set(patch);
      }
      const prev = data;
      data = { ...defaults };
      schedulePersist();
      notify({ ...defaults }, prev);
      return this.get();
    },

    /**
     * 订阅。
     * @param {string[]|string|null} keys 只关心哪些字段（null = 全部）
     * @param {(state,info)=>void} fn
     * @returns {() => void} 取消订阅
     */
    subscribe(keys, fn) {
      let keySet = null;
      let handler = fn;
      if (typeof keys === "function") {
        handler = keys;
      } else if (Array.isArray(keys)) {
        keySet = new Set(keys);
      } else if (typeof keys === "string") {
        keySet = new Set([keys]);
      }
      const sub = { keys: keySet, fn: handler };
      subscribers.add(sub);
      return () => subscribers.delete(sub);
    },

    /** 立刻落盘（页面卸载前调）。 */
    flush,
  };
}

/* ─────────────────────────── 全局 slice ─────────────────────────── */

/**
 * UI / 数字人关键变量。
 * key 沿用 `roleplay_ui_state`，与 chat.js:134 完全一致 —— 老用户的温度、
 * 缩放、模型选择不会因为重构而复位。
 */
export const uiStore = createStore({
  name: "ui",
  storageKey: "roleplay_ui_state",
  defaults: {
    temperature: 0.85,
    emotion_threshold: 0.3,
    typing_speed: 5,
    zoom: 1.0,
    model_visible: true,
    theme: "dark",
    model_id: "314701",
    model_offset: { x: 0, y: 0 },
  },
  normalize(raw, d) {
    return {
      ...raw,
      temperature: num(raw.temperature, d.temperature, 0, 1.5),
      emotion_threshold: num(raw.emotion_threshold, d.emotion_threshold, 0, 1),
      typing_speed: num(raw.typing_speed, d.typing_speed, 1, 10),
      zoom: num(raw.zoom, d.zoom, 0.5, 2.0),
      model_visible: bool(raw.model_visible, d.model_visible),
      theme: raw.theme === "light" ? "light" : "dark",
      model_id: raw.model_id ? String(raw.model_id) : d.model_id,
      model_offset:
        raw.model_offset && typeof raw.model_offset === "object"
          ? { x: num(raw.model_offset.x, 0), y: num(raw.model_offset.y, 0) }
          : { x: 0, y: 0 },
    };
  },
});

/**
 * 语音设置。key 沿用 `roleplay_voice_state`，字段名与 voice.js 一致。
 * ⚠️ pet.js 也写这个 key（读-改-写，字段名 voice_speed → tts_speed），
 * 因此这里**必须**是浅合并语义，绝不能整对象覆盖。
 */
export const voiceStore = createStore({
  name: "voice",
  storageKey: "roleplay_voice_state",
  defaults: {
    voice_enabled: true,
    auto_tts: false,
    voice_id: "",
    tts_speed: 1.0,
    tts_volume: 100,
  },
  normalize(raw, d) {
    return {
      ...raw,
      voice_enabled: bool(raw.voice_enabled, d.voice_enabled),
      auto_tts: bool(raw.auto_tts, d.auto_tts),
      voice_id: typeof raw.voice_id === "string" ? raw.voice_id : d.voice_id,
      tts_speed: num(raw.tts_speed, d.tts_speed, 0.5, 2.0),
      tts_volume: num(raw.tts_volume, d.tts_volume, 0, 100),
    };
  },
});

/**
 * 语音方案（引擎/方案/语言/Edge 回退）。
 * 不持久化到 localStorage：**后端 data/voice/runtime.json 才是唯一真相**。
 * 前端存一份只会在后端被别的客户端改动后变成陈旧副本（这个 bug 很隐蔽）。
 */
export const voiceRuntimeStore = createStore({
  name: "voiceRuntime",
  defaults: {
    engine: "",
    plan: "",
    language: "",
    fallback_edge: false,
    loaded: false, // 是否已从后端拉到过真实值
  },
});

/**
 * 知识库通道。
 * ⚠️ 后端 GET/PUT /api/knowledge/channels 目前**不存在**（实测 knowledge.py
 * 12 条路由无 channels）。因此这里多一个 server_supported 标记，
 * 让 UI 能区分「后端未升级」与「后端说有 0 个通道」，避免显示误导性的空列表。
 */
export const knowledgeStore = createStore({
  name: "knowledge",
  storageKey: "roleplay_knowledge_state",
  defaults: {
    namespace: "",
    channels: [],
    active_channel: "",
    server_supported: null, // null=未探测, true=有端点, false=404 需升级后端
  },
});

/**
 * 当前角色。
 * 不持久化：活动角色由后端 /api/characters/active 决定，本地存会与后端打架。
 */
export const characterStore = createStore({
  name: "character",
  defaults: {
    id: "",
    name: "",
    loaded: false,
  },
});

/** 页面卸载时把防抖中的写入落盘，避免「刚改完就关页面」丢设置。 */
if (typeof window !== "undefined") {
  window.addEventListener("pagehide", () => {
    for (const s of [uiStore, voiceStore, knowledgeStore]) {
      try { s.flush(); } catch { /* 卸载期异常无意义 */ }
    }
  });
}
