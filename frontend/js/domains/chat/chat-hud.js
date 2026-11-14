/**
 * domains/chat/chat-hud.js —— 关键变量 HUD、主题、Toast、状态变更下发。
 *
 * 这一段是「温度/灵敏度/速度/缩放/主题/显隐」六个常调参数的唯一写入口。
 * 原实现里 state 对象被三处同时读写（chat.js 的 state、live2d.js 的闭包、
 * DOM 的 textContent），靠 applyValue() 手动往三处各写一次，漏一处就不一致。
 * 现在改为：**写 uiStore → store 通知 → HUD/live2d/主题各自响应**。
 *
 * 持久化 key 仍是 roleplay_ui_state，字段名不变，老用户设置不丢。
 */

import { uiStore } from "../../core/state.js";
import { on } from "../../core/events.js";
import { toast as toastUtil } from "../../ui/toast.js";

export const STEP = { temperature: 0.05, emotion_threshold: 0.05, typing_speed: 1, zoom: 0.1 };
export const RANGE = {
  temperature: [0, 1.5],
  emotion_threshold: [0, 1],
  typing_speed: [1, 10],
  zoom: [0.5, 2.0],
};

/** 数字人位置微调步长（像素）。轻推一下的量级，连按可累积。 */
export const NUDGE_STEP = 12;

function hudEls() {
  return {
    temp: document.getElementById("hud-temp"),
    sens: document.getElementById("hud-sens"),
    speed: document.getElementById("hud-speed"),
    zoom: document.getElementById("hud-zoom"),
    model: document.getElementById("hud-model"),
    theme: document.getElementById("hud-theme"),
    modelName: document.getElementById("hud-model-name"),
    pos: document.getElementById("hud-pos"),
    llm: document.getElementById("hud-llm"),
  };
}

/** 取值 → 显示串。model_name 需要问 live2d 要当前模型的名字。 */
export function fmt(key, state, getModels) {
  switch (key) {
    case "temperature": return Number(state.temperature).toFixed(2);
    case "emotion_threshold": return Number(state.emotion_threshold).toFixed(2);
    case "typing_speed": return state.typing_speed + "×";
    case "zoom": return Math.round(Number(state.zoom) * 100) + "%";
    case "model_visible": return state.model_visible ? "显示" : "隐藏";
    case "theme": return state.theme === "dark" ? "暗" : "亮";
    case "model_name": {
      const ms = (getModels && getModels()) || [];
      const cur = ms.find((m) => m.id === state.model_id) || {};
      return cur.name || state.model_id;
    }
    case "position":
      return state.model_offset.x === 0 && state.model_offset.y === 0 ? "居中" : "自定义";
    default: return "";
  }
}

export function renderHUD(getModels, getLLMDisplayName) {
  const h = hudEls();
  const s = uiStore.get();
  if (h.temp) h.temp.textContent = fmt("temperature", s, getModels);
  if (h.sens) h.sens.textContent = fmt("emotion_threshold", s, getModels);
  if (h.speed) h.speed.textContent = fmt("typing_speed", s, getModels);
  if (h.zoom) h.zoom.textContent = fmt("zoom", s, getModels);
  if (h.model) h.model.textContent = fmt("model_visible", s, getModels);
  if (h.theme) h.theme.textContent = fmt("theme", s, getModels);
  if (h.modelName) h.modelName.textContent = fmt("model_name", s, getModels);
  if (h.pos) h.pos.textContent = fmt("position", s, getModels);
  // LLM 当前生效模型：优先问 llm 域，拿不到保留原值
  if (h.llm && typeof getLLMDisplayName === "function") {
    const name = getLLMDisplayName();
    if (name) h.llm.textContent = name;
  }
}

export function flashHud(key) {
  const el = hudEls()[key];
  if (!el) return;
  const chip = el.closest(".hud-chip");
  if (!chip) return;
  chip.classList.add("flash");
  setTimeout(() => chip.classList.remove("flash"), 420);
}

/**
 * 组装控制台。返回 { adjust, toggleModel, toggleTheme, applyValue, renderHUD }。
 *
 * @param {object} deps
 * @param {()=>Array} deps.getModels        live2d 模型列表
 * @param {(k:string)=>any} deps.live2dCall 调用 live2d 的某个 setter
 * @param {(msg:string)=>void} [deps.toast]
 */
export function createHudControls(deps) {
  const { getModels, live2dCall, toast = toastUtil, getLLMDisplayName } = deps;

  function render() {
    renderHUD(getModels, getLLMDisplayName);
  }

  /**
   * 把 state 的某个字段变化下发到副作用目标。
   * 原实现是 applyValue() 里一串 if，现在仍在同一处集中处理 —— 因为「哪些字段有
   * 副作用」本身就是需要人读的领域知识，散到 store 订阅里反而更难追。
   */
  function applyValue(key, announce) {
    const s = uiStore.get();
    render();
    flashHud(key);
    if (key === "zoom") live2dCall("setZoom", s.zoom);
    if (key === "model_visible") live2dCall("setVisible", s.model_visible);
    if (key === "emotion_threshold") live2dCall("setEmotionThreshold", s.emotion_threshold);
    if (key === "theme") document.body.dataset.theme = s.theme;
    if (announce) toast(announce.icon, announce.label, announce.value);
  }

  function adjust(key, dir) {
    const step = STEP[key] || 1;
    const s = uiStore.get();
    let v = (s[key] != null ? s[key] : 0) + dir * step;
    const [lo, hi] = RANGE[key] || [-Infinity, Infinity];
    // 先按步长取整，避免 0.85+0.05 这类累积浮点误差；再夹到值域
    v = Math.round(v / step) * step;
    v = Math.max(lo, Math.min(hi, v));
    uiStore.set({ [key]: v });
    const meta = {
      temperature: { icon: dir > 0 ? "🌡️▲" : "🌡️▼", label: "温度", value: fmt("temperature", uiStore.get(), getModels) },
      emotion_threshold: { icon: dir > 0 ? "💡▲" : "💡▼", label: "情绪灵敏度", value: fmt("emotion_threshold", uiStore.get(), getModels) },
      typing_speed: { icon: dir > 0 ? "⚡▲" : "⚡▼", label: "打字速度", value: fmt("typing_speed", uiStore.get(), getModels) },
      zoom: { icon: dir > 0 ? "🔍▲" : "🔍▼", label: "缩放", value: fmt("zoom", uiStore.get(), getModels) },
    }[key];
    applyValue(key, meta);
  }

  function toggleModel() {
    const next = !uiStore.pick("model_visible");
    uiStore.set({ model_visible: next });
    applyValue("model_visible", {
      icon: next ? "🧍" : "🚫",
      label: "数字人",
      value: fmt("model_visible", uiStore.get(), getModels),
    });
  }

  function toggleTheme() {
    const next = uiStore.pick("theme") === "dark" ? "light" : "dark";
    uiStore.set({ theme: next });
    const icon = document.getElementById("btn-theme-icon");
    if (icon) icon.textContent = next === "dark" ? "暗" : "亮";
    applyValue("theme", {
      icon: next === "dark" ? "暗" : "亮",
      label: "主题",
      value: fmt("theme", uiStore.get(), getModels),
    });
  }

  return { applyValue, adjust, toggleModel, toggleTheme, renderHUD: render };
}

/** 首屏把主题与 HUD 刷一遍。 */
export function applyThemeOnBoot(getModels, getLLMDisplayName) {
  const theme = uiStore.pick("theme");
  document.body.dataset.theme = theme;
  const themeIcon = document.getElementById("btn-theme-icon");
  if (themeIcon) themeIcon.textContent = theme === "dark" ? "暗" : "亮";
  renderHUD(getModels, getLLMDisplayName);
}

/** 订阅 live2d 回传的位置/模型变化（拖拽、切换后同步回 store + HUD）。 */
export function bindLive2DSync(getModels, getLLMDisplayName) {
  window.addEventListener("live2d:offset", (e) => {
    const d = (e && e.detail) || {};
    uiStore.set({ model_offset: { x: Number(d.x) || 0, y: Number(d.y) || 0 } });
    renderHUD(getModels, getLLMDisplayName);
  });
  window.addEventListener("live2d:model-changed", (e) => {
    const d = (e && e.detail) || {};
    if (d.id) uiStore.set({ model_id: d.id });
    renderHUD(getModels, getLLMDisplayName);
  });
}

export { on };
