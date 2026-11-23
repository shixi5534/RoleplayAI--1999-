/**
 * domains/chat/chat-panel.js —— 聊天页装配：发送流程、快捷键、弹层、首屏初始化。
 *
 * 本文件只做「编排」：把 chat-stream（SSE）、chat-dom（气泡/打字机）、
 * chat-hud（关键变量）、character-panel（角色）串起来，并接管快捷键。
 *
 * 与原 chat.js 的行为契约（逐项核对）：
 *  - PET_MODE 判定：body[data-mode=pet] 或缺少 #send-btn 时，跳过全部页面级绑定，
 *    只暴露对话核心（pet.html 复用）。这条不能丢——原注释记录过，无条件
 *    addEventListener 在宠物页会抛 TypeError，中断整个 IIFE，
 *    window.RoleplayChat 永不暴露，宠物对话全链路失效。
 *  - 换行分条 + 上限保护（代码块不刷屏）
 *  - 情绪芯片先到先暂存、气泡就绪再补挂
 *  - onError 置 _aborted，阻止自动朗读把半截回复念出来
 *  - murmur 指令在 onComplete 用完整原文解析（半截 JSON 永远不合法）
 */

import { toast } from "../../ui/toast.js";
import { uiStore, voiceStore } from "../../core/state.js";
import { emit, on } from "../../core/events.js";
import { streamChat } from "./chat-stream.js";
import { createChatDom } from "./chat-dom.js";
import {
  getSessionId, resetSessionId, detectGesture, WELCOME,
} from "./chat-text.js";
import {
  createHudControls, applyThemeOnBoot, bindLive2DSync, NUDGE_STEP, renderHUD,
} from "./chat-hud.js";
import { bindShortcuts } from "./chat-shortcuts.js";
import { createSender } from "./chat-send.js";
import * as characterPanel from "./character-panel.js";

let dom = null;
let helpBackdrop = null;
let helpCloseTimer = null;
let modelSwitchGen = 0;
let pendingEmotion = null;
let petMode = true;
let initialized = false;

/* ───────────── 可选依赖：Live2D / Voice / LLM / Murmur（全部做存在性判断） ───────────── */

function L2D() {
  return window.RoleplayLive2D || null;
}
function Voice() {
  return window.RoleplayVoice || null;
}
function LLM() {
  return window.RoleplayLLM || null;
}
function Murmur() {
  return window.RoleplayMurmur || null;
}

function getModels() {
  const L = L2D();
  return (L && typeof L.getModels === "function" && L.getModels()) || [];
}

function live2dCall(name, ...args) {
  const L = L2D();
  if (L && typeof L[name] === "function") return L[name](...args);
  return undefined;
}

function getLLMDisplayName() {
  const L = LLM();
  if (L && typeof L.getDisplayName === "function") {
    try { return L.getDisplayName(); } catch { return null; }
  }
  return null;
}

const hudCtl = {
  adjust: () => {}, toggleModel: () => {}, toggleTheme: () => {},
};

/* ───────────── 模型切换 ───────────── */

async function switchModel(id) {
  const L = L2D();
  if (!L) return;
  const ms = L.getModels() || [];
  const cur = ms.find((m) => m.id === String(id));
  if (!cur) return;
  // 代际号：快速连按 1/2 时，慢的旧请求后完成会覆盖用户最后意图，只认最后一次
  const gen = ++modelSwitchGen;
  const ok = await L.switchModel(cur.id);
  if (gen !== modelSwitchGen) return; // 期间又有新切换，本次结果作废
  if (!ok) {
    toast("⚠️", "切换失败", cur.name);
    return;
  }
  // 成功：model_id / HUD / tabs 由 live2d:model-changed 事件统一刷新，
  // 此处不提前写 state，避免切换失败时记录到未能加载的模型
  toast("🔄", "已切换到", cur.name);
}

function updateModelTabs() {
  const cur = uiStore.pick("model_id");
  document.querySelectorAll(".model-tab").forEach((t) => {
    const sel = t.getAttribute("data-model") === cur;
    t.setAttribute("aria-selected", sel ? "true" : "false");
    // roving tabindex：只有选中项可 Tab 聚焦，其余用方向键进入
    t.setAttribute("tabindex", sel ? "0" : "-1");
    t.classList.toggle("active", sel);
  });
}

/**
 * 让 role=tab 真正可用：方向键在 tabs 间移动并激活，Home/End 跳首尾。
 * 只声明 role=tab / aria-selected 而没有键盘导航，屏幕阅读器会进入一个
 * 「按了方向键也不动」的坏状态，比不声明 role 更糟。
 */
function bindModelTabKeys() {
  const list = document.querySelector(".model-tabs");
  if (!list) return;
  list.addEventListener("keydown", (e) => {
    const tabs = Array.from(list.querySelectorAll(".model-tab"));
    if (tabs.length === 0) return;
    const i = tabs.indexOf(document.activeElement);
    if (i === -1) return;
    let next = -1;
    if (e.key === "ArrowRight" || e.key === "ArrowDown") next = (i + 1) % tabs.length;
    else if (e.key === "ArrowLeft" || e.key === "ArrowUp") next = (i - 1 + tabs.length) % tabs.length;
    else if (e.key === "Home") next = 0;
    else if (e.key === "End") next = tabs.length - 1;
    if (next === -1) return;
    e.preventDefault();
    tabs[next].focus();
    tabs[next].click();
  });
}

function resetModelPos() {
  uiStore.set({ model_offset: { x: 0, y: 0 } });
  live2dCall("resetPosition");
  renderHUD(getModels, getLLMDisplayName);
  toast("📍", "位置已重置", "居中");
}

function nudgeModel(dx, dy) {
  const L = L2D();
  if (!L || typeof L.nudge !== "function") return;
  const off = L.nudge(dx, dy);
  if (!off) return;
  uiStore.set({ model_offset: { x: Math.round(off.x), y: Math.round(off.y) } });
  renderHUD(getModels, getLLMDisplayName);
  const dir = dy < 0 ? "上" : dy > 0 ? "下" : dx < 0 ? "左" : "右";
  toast("🎯", "位置微调", dir + " (" + Math.round(off.x) + ", " + Math.round(off.y) + ")");
}

/* ───────────── 帮助弹层 ───────────── */

function openHelp() {
  if (!helpBackdrop) return;
  if (helpCloseTimer) { clearTimeout(helpCloseTimer); helpCloseTimer = null; }
  helpBackdrop.hidden = false;
  void helpBackdrop.offsetWidth; // 强制回流以触发过渡
  helpBackdrop.classList.add("open");
}
function closeHelp() {
  if (!helpBackdrop) return;
  helpBackdrop.classList.remove("open");
  if (helpCloseTimer) clearTimeout(helpCloseTimer);
  helpCloseTimer = setTimeout(() => {
    if (helpBackdrop) helpBackdrop.hidden = true;
    helpCloseTimer = null;
  }, 200);
}
function toggleHelp() {
  if (!helpBackdrop) return;
  if (helpBackdrop.classList.contains("open")) closeHelp();
  else openHelp();
}

/* ───────────── 清空记忆 ───────────── */

async function clearMemory() {
  const sid = getSessionId();
  try {
    await fetch("/chat/clear", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ session_id: sid }),
    });
  } catch { /* 后端不可达也要清本地视图 */ }
  resetSessionId();
  // 先收束打字机：否则旧 tick 会继续向已脱离 DOM 的节点写文本并抢滚动
  dom.hideTyping();
  const messagesEl = document.getElementById("messages");
  if (messagesEl) messagesEl.innerHTML = "";
  dom.appendBubble("assistant", WELCOME);
  toast("🧹", "已清空记忆");
}

/* ───────────── 发送流程（实现在 chat-send.js） ───────────── */

/**
 * 绑定真实发送函数。由 init() 在 dom 就绪后构造，因为发送函数需要 dom 实例。
 * 用可替换引用而不是 let 声明在模块顶部，避免 init 之前被误调用时拿到 undefined
 * 却看不出原因。
 */
let sendMessage = () => {
  console.warn("[chat] 发送函数尚未就绪");
};

/* ───────────── Live2D 初始化 ───────────── */

async function initLive2D() {
  const L = L2D();
  try {
    if (L) {
      const ms = L.getModels() || [];
      const curId = uiStore.pick("model_id");
      const cur = ms.find((m) => m.id === curId) || ms[0];
      await L.init({
        containerId: "live2d-canvas",
        modelUrl: cur.url,
        mapUrl: "./assets/live2d/emotion_map.json",
      });
      // 首屏把当前 UI 状态同步给数字人
      const s = uiStore.get();
      if (typeof L.setEmotionThreshold === "function") L.setEmotionThreshold(s.emotion_threshold);
      if (typeof L.setZoom === "function") L.setZoom(s.zoom);
      if (typeof L.setVisible === "function") L.setVisible(s.model_visible);
      if (typeof L.setOffset === "function") L.setOffset(s.model_offset.x, s.model_offset.y);
      updateModelTabs();
    }
  } catch (e) {
    console.warn("[chat] Live2D 初始化异常", e);
  } finally {
    const loading = document.getElementById("live2d-loading");
    if (loading) loading.classList.add("hidden");
  }
}

/* ───────────── 事件绑定（仅聊天页） ───────────── */

function bindChatPage() {
  const inputEl = document.getElementById("message-input");
  const sendBtn = document.getElementById("send-btn");
  helpBackdrop = document.getElementById("help-backdrop");

  if (sendBtn) sendBtn.addEventListener("click", () => sendMessage());
  if (inputEl) {
    inputEl.addEventListener("keydown", (e) => {
      if (e.key === "Enter" && !e.shiftKey && !e.ctrlKey && !e.metaKey) sendMessage();
    });
  }

  const bind = (id, fn) => {
    const e = document.getElementById(id);
    if (e) e.addEventListener("click", fn);
  };
  bind("btn-help", toggleHelp);
  bind("btn-theme", () => hudCtl.toggleTheme());
  bind("btn-clear", clearMemory);
  bind("clear-btn", clearMemory);
  bind("help-close", closeHelp);
  bind("reset-pos-btn", resetModelPos);

  if (helpBackdrop) {
    helpBackdrop.addEventListener("click", (e) => {
      if (e.target === helpBackdrop) closeHelp();
    });
  }

  // 模型切换 tabs
  document.querySelectorAll(".model-tab").forEach((t) => {
    t.addEventListener("click", () => switchModel(t.getAttribute("data-model")));
  });
  bindModelTabKeys();

  // Live2D 反向事件：拖拽/切换后把状态同步回 store + HUD
  bindLive2DSync(getModels, getLLMDisplayName);
  window.addEventListener("live2d:model-changed", () => updateModelTabs());

  // 点击交换（区域互动）：live2d 命中头/身/下摆后广播，这里显示气泡 + 原声/TTS
  let lastClickVoiceAt = 0;
  window.addEventListener("pet:voice-line", (e) => {
    const d = (e && e.detail) || {};
    // 仅「用户主动点击」(slot=click) 注入气泡；happy/sad 等姿态槽由聊天驱动，注入会刷屏
    if (!d || d.slot !== "click") return;
    const sub = d.subtitle || (d.clip && { zh: d.clip.text || "", en: d.clip.text || "" }) || null;
    if (!sub) return;
    const pv = window.RoleplayPetVoice;
    const lang = (pv && pv.getLang && pv.getLang()) || "zh";
    const text = sub[lang] || sub.zh || sub.en || "";
    if (!text) return;
    lastClickVoiceAt = Date.now();
    dom.appendBubble("assistant", text);
  });
  window.addEventListener("live2d:interact", (e) => {
    const d = (e && e.detail) || {};
    const pv = window.RoleplayPetVoice;
    const stt = pv && pv.getState ? pv.getState() : null;
    // 原声正在接管发声 → 跳过 canned bubble+TTS，避免音画不一致
    const voiceJustTook =
      !!(stt && (stt.phase === "playing" || stt.phase === "loading")) ||
      (Date.now() - lastClickVoiceAt < 1500);
    // 双语：气泡与 TTS 都跟随当前配音语言，缺英文回落中文
    const lang = (pv && pv.getLang && pv.getLang()) || "zh";
    const bubbleText = (lang === "en" ? d.text_en || d.text : d.text) || "";
    const ttsText = (lang === "en" ? d.tts_en || d.tts : d.tts) || "";
    if (!voiceJustTook && bubbleText) dom.appendBubble("assistant", bubbleText);
    if (!voiceJustTook && ttsText) {
      const V = Voice();
      if (V) {
        const vs = voiceStore.get();
        if (vs.voice_enabled) V.speak(ttsText, { character_id: characterPanel.getActiveId() || "" });
      }
    }
  });

  bindShortcuts(inputEl, {
    sendMessage,
    clearMemory,
    toggleHelp,
    closeHelp,
    switchModel,
    resetModelPos,
    nudgeModel,
    adjust: hudCtl.adjust,
    toggleModel: hudCtl.toggleModel,
    toggleTheme: hudCtl.toggleTheme,
    charToggle: characterPanel.togglePanel,
    charIsOpen: characterPanel.isOpen,
    llmIsOpen: () => {
      const L = LLM();
      return !!(L && typeof L.isOpen === "function" && L.isOpen());
    },
    llmClose: () => {
      const L = LLM();
      if (L && typeof L.close === "function") L.close();
    },
    helpBackdrop,
    NUDGE_STEP,
  });
}


/* ───────────── 历史恢复 ───────────── */

async function restoreHistory() {
  const messagesEl = document.getElementById("messages");
  if (!messagesEl) return;
  const sid = getSessionId();
  try {
    const { getHistory } = await import("./character-api.js");
    const data = await getHistory(sid);
    const hist = (data && data.history) || [];
    if (hist.length) {
      // 竞态守卫：await 期间用户可能已发送首条消息，此时不能清空重建，
      // 否则刚发的消息会从界面消失（后端已收到）
      if (messagesEl.childElementCount === 0) {
        messagesEl.innerHTML = "";
        hist.forEach((m) => dom.appendBubble(m.role === "user" ? "user" : "assistant", m.content || ""));
      }
      return;
    }
  } catch { /* 历史读不到就显示欢迎语 */ }
  if (messagesEl.childElementCount === 0) {
    dom.appendBubble("assistant", WELCOME);
  }
}

/* ───────────── 初始化 ───────────── */

export async function init() {
  if (initialized) return;
  initialized = true;

  const messagesEl = document.getElementById("messages");
  // PET_MODE：宠物页（data-mode=pet）或缺少 #send-btn。此时只暴露对话核心。
  petMode = document.body.dataset.mode === "pet" || !document.getElementById("send-btn");

  dom = createChatDom({
    messagesEl,
    onSendSuggestion: (text) => sendMessage(text),
  });

  const controls = createHudControls({ getModels, live2dCall, getLLMDisplayName });
  hudCtl.adjust = controls.adjust;
  hudCtl.toggleModel = controls.toggleModel;
  hudCtl.toggleTheme = controls.toggleTheme;

  // 构造真正的发送函数（需要 dom 与 llm 覆盖能力，故在 init 里组装）
  sendMessage = await createSender({
    dom,
    live2dCall,
    getModels,
    getLLMDisplayName,
    llmOverride: () => {
      const L = LLM();
      if (L && typeof L.buildOverride === "function") {
        try { return L.buildOverride(); } catch { return null; }
      }
      return null;
    },
    charActiveId: () => characterPanel.getActiveId(),
  });

  characterPanel.init();

  if (petMode) return; // 宠物页：不做页面级绑定

  bindChatPage();

  // 首屏初始化
  applyThemeOnBoot(getModels, getLLMDisplayName);
  characterPanel.bootstrap();
  restoreHistory();
  initLive2D();

  // LLM 配置变化后刷新 HUD 与顶栏
  const L = LLM();
  if (L && typeof L.onChanged === "function") {
    L.onChanged(() => {
      renderHUD(getModels, getLLMDisplayName);
      const btn = document.getElementById("btn-llm-name");
      if (btn) btn.textContent = L.getDisplayName();
    });
  }
  if (L && typeof L.init === "function") L.init();
}

export function debugState() {
  return {
    petMode,
    sessionId: getSessionId(),
    hasDom: !!dom,
    ui: uiStore.get(),
    character: characterPanel.debugState(),
  };
}

export { sendMessage };

