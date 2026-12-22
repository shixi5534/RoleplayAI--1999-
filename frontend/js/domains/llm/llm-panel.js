/**
 * domains/llm/llm-panel.js —— 模型切换弹层的 DOM 与交互。
 *
 * 拆分理由：原 llm-switch.js 715 行，其中约 350 行是纯 DOM 构建与表单状态机，
 * 与「什么是坏配置」「要不要走 override」这类判断混在一起。判断已移到
 * llm-llmModel.js（可单测），端点已移到 llm-llmApi.js，本文件只负责「把状态画出来、
 * 把用户操作翻译成调用」。
 *
 * 行为契约（全部沿用原文，未做「优化」）：
 *  - provider 真的换了才清空模型名；重开面板保留输入框原值（否则「打开就变空」）。
 *  - base_url 用户改过（dataset.touched）就不再自动覆盖。
 *  - 云端 provider 的模型下拉绝不能被本地 Ollama 列表污染（每次 fetch 回来都复查 provider）。
 *  - 拉取结果必须持久化，否则下次打开被静态预设冲掉。
 */

import { toast } from "../../ui/toast.js";
import { emit, on } from "../../core/events.js";
import * as llmModel from "./llm-model.js";
import * as llmApi from "./llm-api.js";

let backdrop = null;
let providerSel = null;
let modelSel = null;
let modelListEl = null;
let baseUrlInput = null;
let apiKeyInput = null;
let testBtn = null;
let testResultEl = null;
let refreshBtnEl = null;
let saveBtn = null;
let resetBtn = null;
let initialized = false;

let state = null;          // 用户配置（持久化）
let pulledModels = null;   // 拉取到的模型缓存（持久化）
let serverConfig = null;   // 后端全局配置（脱敏）
let lastProvider = null;   // 判断「是否真的换了接入方式」

// ⚠️ 必须在模块求值时就同步恢复状态，不能等到 init()。
// 原因（浏览器实测踩到过）：原 llm-switch.js 在 IIFE 顶层就执行了
// `const state = loadState()`，因此 window.RoleplayLLM 一出现，
// buildOverride()/getDisplayName() 就是可用的。chat.js 的首屏 renderHUD()
// 会在 init() 之前调用 getDisplayName()——若此时 state 还是 null，
// 会抛 "Cannot read properties of null (reading 'configured')" 并中断首屏初始化。
state = llmModel.loadState();
pulledModels = llmModel.loadPulledModels();

export function isOpen() {
  return !!(backdrop && !backdrop.hidden && backdrop.classList.contains("open"));
}

export function getDisplayName() {
  return llmModel.displayName(state, serverConfig);
}

export function buildOverride() {
  return llmModel.buildOverride(state, serverConfig);
}

export function close() {
  if (!backdrop || backdrop.hidden) return;
  backdrop.classList.remove("open");
  setTimeout(() => { backdrop.hidden = true; }, 200);
}

function clearTestResult() {
  if (testResultEl) testResultEl.textContent = "";
}

function makeField(labelText, control, hint) {
  const label = document.createElement("label");
  label.className = "llm-field";
  const span = document.createElement("span");
  span.textContent = labelText;
  label.appendChild(span);
  label.appendChild(control);
  if (hint) {
    const em = document.createElement("em");
    em.textContent = hint;
    label.appendChild(em);
  }
  return label;
}

function buildPanel() {
  if (backdrop) return;
  backdrop = document.createElement("div");
  backdrop.className = "modal-backdrop";
  backdrop.id = "llm-backdrop";
  backdrop.hidden = true;

  const panel = document.createElement("div");
  panel.className = "modal-panel";
  panel.style.width = "min(520px, 94vw)";
  panel.setAttribute("role", "dialog");
  panel.setAttribute("aria-modal", "true");
  panel.setAttribute("aria-label", "模型切换");

  const closeX = document.createElement("button");
  closeX.className = "close-x";
  closeX.type = "button";
  closeX.title = "关闭 (Esc)";
  closeX.textContent = "×";
  closeX.addEventListener("click", close);

  const h2 = document.createElement("h2");
  h2.textContent = "🤖 模型切换";
  const sub = document.createElement("p");
  sub.className = "sub";
  sub.textContent =
    "在本地 Ollama 与云端模型之间切换；点「保存并应用」会写入本机 .env，API Key 不进日志、不发往第三方。";

  providerSel = document.createElement("select");
  providerSel.id = "llm-provider";
  providerSel.addEventListener("change", () => onProviderChange(true));
  const providerWrap = makeField("接入方式", providerSel, "本地 Ollama：完全离线，免 Key；云端：需填入对应 API Key");

  // 模型：可自由输入的文本框 + datalist 预设建议。
  // 不同网关/中转的模型命名规则各不相同（如 cn:glm-5.3、自定义别名），
  // 固定下拉无法覆盖，故「可手填、预设仅作候选」。
  modelSel = document.createElement("input");
  modelSel.id = "llm-model";
  modelSel.type = "text";
  modelSel.setAttribute("autocomplete", "off");
  modelSel.placeholder = "模型名，可直接手填（如 cn:glm-5.3 / gpt-4o）";
  modelListEl = document.createElement("datalist");
  modelListEl.id = "llm-model-options";
  modelSel.setAttribute("list", "llm-model-options");
  modelSel.addEventListener("input", clearTestResult);
  const modelWrap = makeField("模型", modelSel, "可直接手填任意模型名；下拉候选来自当前接入方式的预设");
  modelWrap.appendChild(modelListEl);

  baseUrlInput = document.createElement("input");
  baseUrlInput.id = "llm-base-url";
  baseUrlInput.type = "text";
  baseUrlInput.placeholder = llmModel.DEFAULT_BASE_URLS.ollama;
  baseUrlInput.addEventListener("input", clearTestResult);
  // 手填过 base_url 打标记，切 provider 时不再自动填充覆盖。
  // 必须在 buildPanel 里绑定：panel 未构建时没人调用它，绑在 init 会被守卫跳过。
  baseUrlInput.addEventListener("input", () => { baseUrlInput.dataset.touched = "1"; });
  const baseUrlWrap = makeField("Base URL", baseUrlInput, "OpenAI 兼容地址，切换预设时自动填充");

  apiKeyInput = document.createElement("input");
  apiKeyInput.id = "llm-api-key";
  apiKeyInput.type = "password";
  apiKeyInput.placeholder = "sk-…（云端必填，本地 Ollama 可留空）";
  apiKeyInput.addEventListener("input", clearTestResult);
  const apiKeyWrap = makeField("API Key", apiKeyInput, "点「保存并应用」后写入本机 .env（仅本地文件，不被 git 跟踪）；日志中始终脱敏");

  const actions1 = document.createElement("div");
  actions1.className = "llm-actions";
  const refreshBtn = document.createElement("button");
  refreshBtn.type = "button";
  refreshBtn.className = "clear-btn";
  refreshBtn.textContent = "🔄 拉取模型列表";
  refreshBtn.title = "按当前 Base URL / API Key 拉取可用模型，结果填入上方候选";
  refreshBtn.addEventListener("click", () => refreshModels(true));
  refreshBtnEl = refreshBtn;
  // 填完 Base URL / API Key 就自动拉一次：change 只在失焦后触发，不随每次按键发请求，
  // 避免对计费端点造成无谓调用。
  const autoFetch = () => {
    if (providerSel && providerSel.value !== "ollama") refreshModels(false);
  };
  baseUrlInput.addEventListener("change", autoFetch);
  apiKeyInput.addEventListener("change", autoFetch);

  testBtn = document.createElement("button");
  testBtn.type = "button";
  testBtn.className = "clear-btn";
  testBtn.textContent = "🧪 测试连通";
  testBtn.addEventListener("click", runTest);
  testResultEl = document.createElement("span");
  testResultEl.className = "llm-test-result";
  testResultEl.textContent = "";
  actions1.appendChild(refreshBtn);
  actions1.appendChild(testBtn);
  actions1.appendChild(testResultEl);

  const actions2 = document.createElement("div");
  actions2.className = "llm-actions";
  actions2.style.justifyContent = "flex-end";
  resetBtn = document.createElement("button");
  resetBtn.type = "button";
  resetBtn.className = "clear-btn";
  resetBtn.textContent = "恢复默认";
  resetBtn.title = "取消自定义模型，恢复使用后端全局配置";
  resetBtn.addEventListener("click", resetOverride);
  saveBtn = document.createElement("button");
  saveBtn.type = "button";
  saveBtn.className = "send-btn";
  saveBtn.textContent = "保存并应用";
  saveBtn.addEventListener("click", saveConfig);
  actions2.appendChild(resetBtn);
  actions2.appendChild(saveBtn);

  panel.appendChild(closeX);
  panel.appendChild(h2);
  panel.appendChild(sub);
  panel.appendChild(providerWrap);
  panel.appendChild(modelWrap);
  panel.appendChild(baseUrlWrap);
  panel.appendChild(apiKeyWrap);
  panel.appendChild(actions1);
  panel.appendChild(actions2);
  backdrop.appendChild(panel);

  backdrop.addEventListener("click", (e) => {
    if (e.target === backdrop) close();
  });
  document.body.appendChild(backdrop);
}

function populateProviders() {
  providerSel.innerHTML = "";
  const addOpt = (value, text) => {
    const opt = document.createElement("option");
    opt.value = value;
    opt.textContent = text;
    providerSel.appendChild(opt);
  };
  addOpt("ollama", "🖥️ " + llmModel.PROVIDER_LABELS.ollama);
  const presets = (serverConfig && serverConfig.cloud_presets) || {};
  Object.keys(presets).forEach((key) => {
    const p = presets[key];
    addOpt(key, "☁️ " + ((p && p.label) || key));
  });
  // 全局 provider 不在候选里（如 mock）时仍要显示，避免表单状态丢失
  if (!["ollama"].concat(Object.keys(presets)).includes(state.provider)) {
    addOpt(state.provider, llmModel.labelOf(state.provider));
  }
  providerSel.value = state.provider;
  onProviderChange(false);
  // 审查 P1-2：浏览器不再持有明文 key，输入框只显示掩码占位。
  // 留空 = 不修改（后端 .env 里已有 key）。
  if (apiKeyInput) {
    apiKeyInput.value = "";
    apiKeyInput.type = "password";
    if (state.configured && state.provider === providerSel.value && state.key_masked) {
      apiKeyInput.placeholder = state.key_masked + "（留空表示不修改）";
    }
  }
}

async function onProviderChange(autoFetchModels) {
  const provider = providerSel.value;
  // 只有真的换了接入方式才清空模型名，否则旧 provider 的模型名会串到新 provider；
  // 重开面板（provider 未变）时保留原值，避免「打开就变空」。
  if (lastProvider !== null && lastProvider !== provider) {
    modelSel.value = "";
  }
  lastProvider = provider;

  const presetBase = llmModel.defaultBaseUrlFor(provider, serverConfig);
  if (!baseUrlInput.dataset.touched) baseUrlInput.value = presetBase;

  apiKeyInput.placeholder =
    provider === "ollama" ? "本地 Ollama 可留空" : "sk-…（留空表示沿用后端已保存的 key）";
  // 审查 P1-2：不回填明文 key。只在该 provider 有已保存掩码时用占位提示。
  if (apiKeyInput) {
    apiKeyInput.value = "";
    apiKeyInput.type = "password";
    if (state.configured && state.provider === provider && state.key_masked) {
      apiKeyInput.placeholder = state.key_masked + "（留空表示不修改）";
    }
  }

  const models = llmModel.modelsFor(provider, pulledModels, serverConfig);
  const currentModel =
    (state.configured && state.provider === provider && state.model) ||
    (serverConfig && serverConfig.provider === provider && serverConfig.model) || "";
  const preferred = currentModel || (provider === "ollama" ? models[0] || "" : "");
  fillModelOptions(models, preferred);

  if (provider === "ollama" && autoFetchModels !== false) {
    await refreshOllamaModels(false);
  }
}

/**
 * 重建 datalist 候选。
 * preferred 为空时**不清空输入框**——保留用户已手填/已保存的模型名，
 * 避免「打开面板模型名就消失」。换 provider 时的清空由 onProviderChange 显式处理。
 */
function fillModelOptions(models, preferred) {
  if (!modelListEl) return;
  modelListEl.innerHTML = "";
  (models || []).forEach((m) => {
    const opt = document.createElement("option");
    opt.value = m;
    modelListEl.appendChild(opt);
  });
  if (preferred) modelSel.value = preferred;
}

async function refreshModels(announce) {
  if (!providerSel) return;
  if (providerSel.value === "ollama") return refreshOllamaModels(announce);

  const provider = providerSel.value;
  const base_url = baseUrlInput.value.trim();
  const api_key = apiKeyInput.value.trim();
  if (!base_url) {
    if (announce) toast("⚠️", "请先填 Base URL");
    return;
  }
  const typed = modelSel ? modelSel.value : "";
  if (refreshBtnEl) {
    refreshBtnEl.disabled = true;
    refreshBtnEl.textContent = "⏳ 拉取中…";
  }
  try {
    const { models: list, is_local } = await llmApi.fetchCloudModels({ provider, base_url, api_key });
    // 拉取期间用户可能已切走 provider：复查后再改写候选
    if (!providerSel || providerSel.value !== provider) return;
    pulledModels[provider] = list;
    llmModel.savePulledModels(pulledModels);
    fillModelOptions(list, typed);
    if (announce) {
      toast("🔄", is_local ? "已拉取本地模型" : "已拉取云端模型", list.length + " 个");
    }
  } catch (e) {
    if (announce) toast("⚠️", "拉取模型失败", e.message);
  } finally {
    if (refreshBtnEl) {
      refreshBtnEl.disabled = false;
      refreshBtnEl.textContent = "🔄 拉取模型列表";
    }
  }
}

/**
 * 拉取本地 Ollama 模型列表；失败回退默认清单并提示，不阻塞 UI。
 * 守卫：仅当前 provider 为 ollama 时才允许刷新，防止云端面板被本地模型名
 * （如 nomic-embed-text）污染。
 */
async function refreshOllamaModels(announce) {
  if (!providerSel || providerSel.value !== "ollama") return;
  try {
    const { models: list, error } = await llmApi.fetchOllamaModels();
    // 检查只在 fetch 前做是防不住的：回来时用户可能已切到云端，必须复查
    if (!providerSel || providerSel.value !== "ollama") return;
    if (!list.length) {
      if (announce) toast("⚠️", "Ollama 无模型", error || "未安装模型");
      return;
    }
    const keep = modelSel ? modelSel.value : "";
    pulledModels.ollama = list;
    llmModel.savePulledModels(pulledModels);
    modelListEl.innerHTML = "";
    list.forEach((m) => {
      const opt = document.createElement("option");
      opt.value = m;
      modelListEl.appendChild(opt);
    });
    // 当前选中 > 用户已保存 > 后端全局 > 第一个
    if (keep && list.includes(keep)) modelSel.value = keep;
    else if (state.configured && state.provider === "ollama" && list.includes(state.model)) modelSel.value = state.model;
    else if (serverConfig && serverConfig.provider === "ollama" && list.includes(serverConfig.model)) modelSel.value = serverConfig.model;
    else modelSel.value = list[0];
    if (announce) toast("🔄", "已刷新本地模型", list.length + " 个");
  } catch (e) {
    if (announce) toast("⚠️", "无法连接 Ollama", e.message);
  }
}

function collectForm() {
  return {
    provider: providerSel.value,
    model: modelSel.value,
    base_url: baseUrlInput.value.trim(),
    api_key: apiKeyInput.value.trim(),
  };
}

async function runTest() {
  const payload = collectForm();
  if (!payload.model) {
    toast("⚠️", "请先选择模型");
    return;
  }
  testBtn.disabled = true;
  testBtn.textContent = "⏳ 测试中…";
  testResultEl.textContent = "";
  testResultEl.classList.remove("ok", "fail");
  try {
    const data = await llmApi.testConnection(payload);
    if (data.ok) {
      testResultEl.textContent = "✅ 连通成功：" + (data.detail || "ok");
      testResultEl.classList.add("ok");
    } else {
      testResultEl.textContent = "❌ " + (data.detail || "连接失败");
      testResultEl.classList.add("fail");
    }
  } finally {
    testBtn.disabled = false;
    testBtn.textContent = "🧪 测试连通";
  }
}

async function saveConfig() {
  const form = collectForm();
  const problem = llmModel.validateForm(form);
  if (problem) {
    toast("⚠️", problem);
    return;
  }
  const wasConfigured = state.configured;
  const btnText = saveBtn ? saveBtn.textContent : "";
  if (saveBtn) {
    saveBtn.disabled = true;
    saveBtn.textContent = "⏳ 应用中…";
  }
  try {
    const data = await llmApi.switchModel(form);
    if (data && data.ok) {
      // 审查 P1-2：**不把 key 写进 localStorage**，只留展示用掩码。
      // key 已由后端写入本机 .env，浏览器无需副本；聊天请求也不再带 api_key。
      state = Object.assign({}, state, {
        configured: true,
        provider: form.provider,
        model: form.model,
        base_url: form.base_url,
        api_key: "",
        key_masked: form.api_key
          ? llmModel.maskKey(form.api_key)
          : state.key_masked || "",
      });
      llmModel.saveState(state);
      // 清空输入框：明文 key 不再停留在 DOM 里
      if (apiKeyInput) apiKeyInput.value = "";
      close();
      emitChanged();
      toast("🤖", "已切换模型（全局+QQ生效）", getDisplayName());
    } else {
      toast("⚠️", "切换失败", (data && data.detail) || "未知错误");
    }
  } catch (e) {
    toast("⚠️", "切换失败", e.message);
  } finally {
    if (saveBtn) {
      saveBtn.disabled = false;
      saveBtn.textContent = btnText;
    }
  }
  void wasConfigured; // 保留字段语义：未来可用于「首次配置」提示
}

function resetOverride() {
  state = Object.assign({}, llmModel.DEFAULT_LLM_STATE);
  llmModel.saveState(state);
  close();
  emitChanged();
  toast("♻️", "已恢复默认", serverConfig ? getDisplayName() : "全局配置");
}

/**
 * 通知订阅者（原 chat.js 用 onChanged 回调刷新 HUD）。
 * 走事件总线，同时保留 onChanged 的直接订阅入口以兼容既有调用方。
 */
function emitChanged() {
  emit("llm:changed", { displayName: getDisplayName(), state: Object.assign({}, state) });
}

export function onChanged(cb) {
  if (typeof cb !== "function") return () => {};
  return on("llm:changed", () => {
    try { cb(); } catch { /* 订阅方异常不该影响面板 */ }
  });
}

export function open() {
  buildPanel();
  backdrop.hidden = false;
  void backdrop.offsetWidth; // 强制回流，触发过渡
  backdrop.classList.add("open");
  populateProviders();
  // 仅本地 Ollama 模式才拉本地模型列表；云端预设绝不能被 Ollama 列表污染
  if (providerSel && providerSel.value === "ollama") {
    refreshOllamaModels(false);
  }
  clearTestResult();
}

export function toggle() {
  if (isOpen()) close();
  else open();
}

export async function init() {
  if (initialized) return;
  initialized = true;
  // 状态与模型缓存已在模块求值时同步恢复（见文件上方说明），这里只拉网络配置。
  serverConfig = await llmApi.fetchServerConfig();
  const btn = document.getElementById("btn-llm");
  if (btn) btn.addEventListener("click", toggle);
  // 首屏让 chat.js 刷新 HUD（此时 serverConfig 已就绪）
  emitChanged();
}

/** 供测试与调试读取当前状态（只读拷贝）。 */
export function _debugState() {
  return {
    state: state ? Object.assign({}, state) : null,
    serverConfig,
    pulledModels: Object.assign({}, pulledModels),
    displayName: state ? getDisplayName() : "(未 init)",
  };
}
