/**
 * core/dom.js —— 极小 DOM 工具集。
 *
 * 为什么需要：改造前 `esc()` 在 knowledge.js / pet.js / voice-center.js
 * 各写了一遍（实测 3 处）。三份实现只要有一份漏转义就是 XSS，
 * 而这类重复最容易在「只修了一处」时留下缺口。
 *
 * 刻意不做的：
 *  - 不做选择器引擎/虚拟 DOM。这是原生 JS 项目，`querySelector` 够用。
 *  - 不打包 polyfill。目标浏览器是 Electron 43（Chromium 130+）。
 */

/** HTML 转义。用于把后端返回的任意文本塞进 innerHTML 之前。 */
export function esc(value) {
  if (value === null || value === undefined) return "";
  return String(value)
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

/**
 * ⚠️ 命名陷阱备忘：原各文件里的 `$()` 是**按 id 取元素**的本地 helper
 * （`document.getElementById`），不是 querySelector。
 * 本模块的 `$` 遵循 jQuery 惯例是 querySelector，两者语义不同。
 * 迁移旧代码时一律用 byId()，不要用 $()。这个坑实际踩到过：
 * knowledge.js 的 `$("kb-backdrop")` 迁成 `$("kb-backdrop")`（无 #）后返回 null，
 * 面板静默打不开且无报错。
 */
export const byId = (id) => document.getElementById(id);
export const $ = (sel, root = document) => root.querySelector(sel);
export const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));

/**
 * 建元素。
 * @example el("button", {className:"clear-btn", textContent:"保存", onclick:save})
 */
export function el(tag, props = {}, children = []) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(props)) {
    if (v === null || v === undefined || v === false) continue;
    if (k === "className" || k === "id" || k === "textContent" || k === "value" || k === "type") {
      node[k] = v;
    } else if (k === "dataset") {
      Object.assign(node.dataset, v);
    } else if (k === "style" && typeof v === "object") {
      Object.assign(node.style, v);
    } else if (k.startsWith("on") && typeof v === "function") {
      node.addEventListener(k.slice(2).toLowerCase(), v);
    } else if (k === "attrs") {
      for (const [ak, av] of Object.entries(v)) node.setAttribute(ak, av);
    } else {
      node.setAttribute(k, v);
    }
  }
  for (const child of [].concat(children)) {
    if (child === null || child === undefined || child === false) continue;
    node.appendChild(typeof child === "string" ? document.createTextNode(child) : child);
  }
  return node;
}

/**
 * 防抖。用于输入框 live 校验、尺寸变化等高频事件。
 * 返回的函数带 cancel()，便于在关弹层时取消挂起的调用。
 */
export function debounce(fn, wait = 150) {
  let timer = null;
  const wrapped = (...args) => {
    if (timer) clearTimeout(timer);
    timer = setTimeout(() => {
      timer = null;
      fn(...args);
    }, wait);
  };
  wrapped.cancel = () => {
    if (timer) clearTimeout(timer);
    timer = null;
  };
  return wrapped;
}

/** 毫秒 → "1.4s"。voice 时长、音频片段时长都在用。 */
export function fmtSec(v) {
  const n = Number(v);
  if (!Number.isFinite(n)) return "—";
  if (n < 1) return `${Math.round(n * 1000)}ms`;
  return `${n.toFixed(1)}s`;
}

/** 字节 → "1.2 MB"。知识库文档大小显示。 */
export function fmtSize(bytes) {
  const n = Number(bytes);
  if (!Number.isFinite(n) || n < 0) return "—";
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`;
  return `${(n / 1024 / 1024).toFixed(1)} MB`;
}

/** 时间戳（秒或毫秒）→ 本地时间串。后端 ts 字段单位不统一，做一次归一。 */
export function fmtTime(ts) {
  const n = Number(ts);
  if (!Number.isFinite(n) || n <= 0) return "—";
  const ms = n < 1e12 ? n * 1000 : n; // < 1e12 视为秒
  const d = new Date(ms);
  if (Number.isNaN(d.getTime())) return "—";
  const p = (x) => String(x).padStart(2, "0");
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}`;
}

/**
 * 安全存取 localStorage。
 * 改造前各文件都自己包 try/catch（隐私模式会抛），这里统一。
 */
export const storage = {
  get(key, fallback = null) {
    try {
      const raw = localStorage.getItem(key);
      return raw === null ? fallback : raw;
    } catch {
      return fallback;
    }
  },
  getJSON(key, fallback = null) {
    try {
      const raw = localStorage.getItem(key);
      if (!raw) return fallback;
      const parsed = JSON.parse(raw);
      return parsed ?? fallback;
    } catch {
      return fallback;
    }
  },
  set(key, value) {
    try {
      localStorage.setItem(key, String(value));
      return true;
    } catch {
      return false;
    }
  },
  setJSON(key, value) {
    try {
      localStorage.setItem(key, JSON.stringify(value));
      return true;
    } catch {
      return false;
    }
  },
  remove(key) {
    try {
      localStorage.removeItem(key);
      return true;
    } catch {
      return false;
    }
  },
};
