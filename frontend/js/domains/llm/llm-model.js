/**
 * domains/llm/llm-model.js —— 模型切换的纯状态与决策逻辑（无 DOM、无网络）。
 *
 * 为什么单独抽出来：原 llm-switch.js 里「是否要与全局配置走同一个实例」的判断
 * （buildOverride）和「已保存的配置是否属于坏配置」的清洗逻辑混在 715 行 IIFE 中，
 * 没有任何测试。这两处判断一旦错，表现是「HUD 显示云端、实际请求没带 key」
 * 这类**静默失败**——用户只会觉得模型没反应。抽成纯函数后才能被单测覆盖。
 *
 * 持久化 key 全部沿用原实现（roleplay_llm_state / roleplay_llm_pulled_models），
 * 老用户配置不受影响。
 */

import { storage } from "../../core/dom.js";

export const DEFAULT_BASE_URLS = {
  openai: "https://api.openai.com/v1",
  deepseek: "https://api.deepseek.com/v1",
  ollama: "http://localhost:11434/v1",
};
export const OLLAMA_DEFAULT_URL = "http://localhost:11434";
export const DEFAULT_OLLAMA_MODELS = [
  "qwen2.5:1.5b", "qwen2.5:7b", "qwen2.5:14b", "llama3.1:8b", "deepseek-r1:7b",
];

export const PROVIDER_LABELS = {
  ollama: "本地 Ollama",
  openai: "OpenAI",
  deepseek: "DeepSeek",
  mock: "内置模拟",
};

export const STATE_KEY = "roleplay_llm_state";
export const PULLED_MODELS_KEY = "roleplay_llm_pulled_models";

export const DEFAULT_LLM_STATE = {
  configured: false, // 用户是否显式配置过（false 时聊天请求不带 llm 字段，走全局配置）
  provider: "ollama",
  model: "",
  base_url: "",
  // 审查 P1-2：**浏览器不再保存 api_key**。后端 /api/llm/config（切换）已把 key
  // 写进本机 .env，浏览器这份副本只在「网页配置与全局不同」时才需要——而那正好
  // 是本项要消除的行为。字段保留为空串仅为兼容存量配置与表单回填逻辑。
  api_key: "",
  // 仅用于展示的掩码（如 sk-****abcd）：不含明文，泄露也拿不到可用 key。
  key_masked: "",
};

/** 生成展示用掩码：保留前 3 位与后 4 位，中间固定星号。 */
export function maskKey(key) {
  const s = String(key || "");
  if (!s) return "";
  if (s.length <= 7) return "****";
  return s.slice(0, 3) + "****" + s.slice(-4);
}

/**
 * 存量配置清洗。
 *
 * 云端的 provider 没有 api_key 属于坏配置：旧版本没有「云端必填 key」的校验，
 * 会残留 configured=true 但 key 为空的记录。这种记录会让 HUD 显示云端，
 * 而 buildOverride 发出不带 key 的 override，后端必然失败。
 * 一律视为未配置（走全局），并且**立刻回写干净值**——否则每次刷新都要重新
 * 清洗一遍，未来逻辑变更后坏值还会重新生效。
 *
 * 审查 P1-2 补充：任何存量记录里残留的 api_key **一律剥掉**（迁移到纯掩码）。
 * 旧版本把 key 明文存在 localStorage 里，现在必须就地清除，否则修了代码
 * 老用户的 key 还留在浏览器里。
 *
 * @returns {{state: object, wasCleaned: boolean}}
 */
export function sanitizeState(raw, defaults = DEFAULT_LLM_STATE) {
  const st = Object.assign({}, defaults, raw || {});
  let wasCleaned = false;
  // ① 清掉明文 key：迁移到 key_masked 展示
  if (st.api_key) {
    st.key_masked = maskKey(st.api_key);
    st.api_key = "";
    wasCleaned = true;
  }
  // ② 云端无 key（且没有已保存掩码）视为坏配置
  if (st.configured && st.provider !== "ollama" && !st.key_masked) {
    return { state: Object.assign({}, defaults), wasCleaned: true };
  }
  return { state: st, wasCleaned };
}

export function loadState() {
  const raw = storage.getJSON(STATE_KEY, null);
  const { state, wasCleaned } = sanitizeState(raw);
  if (wasCleaned) {
    storage.setJSON(STATE_KEY, state); // 根治坏值残留
  }
  return state;
}

export function saveState(state) {
  storage.setJSON(STATE_KEY, state);
}

export function loadPulledModels() {
  const parsed = storage.getJSON(PULLED_MODELS_KEY, null);
  return parsed && typeof parsed === "object" && !Array.isArray(parsed) ? parsed : {};
}

export function savePulledModels(pulled) {
  storage.setJSON(PULLED_MODELS_KEY, pulled);
}

/**
 * 当前 provider 的候选模型来源：优先真实拉取结果，没有才回退静态预设。
 *
 * 为什么必须持久化拉取结果：`open()` 每次都会走 populateProviders →
 * onProviderChange。若那里直接用静态预设，用户点「拉取模型列表」拿到的真实列表
 * 会被预设冲掉，表现为「明明拉到了，再打开就没了」。
 */
export function modelsFor(provider, pulled = {}, serverConfig = null) {
  const got = pulled[provider];
  if (Array.isArray(got) && got.length) return got;
  return defaultModelsFor(provider, serverConfig);
}

export function defaultModelsFor(provider, serverConfig = null) {
  const presets = (serverConfig && serverConfig.cloud_presets) || {};
  const preset = presets[provider];
  if (preset && Array.isArray(preset.models) && preset.models.length) return preset.models;
  if (provider === "ollama") return DEFAULT_OLLAMA_MODELS;
  return [];
}

export function defaultBaseUrlFor(provider, serverConfig = null) {
  if (serverConfig && serverConfig.provider === provider && serverConfig.base_url) {
    return serverConfig.base_url;
  }
  const presets = (serverConfig && serverConfig.cloud_presets) || {};
  const preset = presets[provider];
  if (preset && preset.base_url) return preset.base_url;
  return DEFAULT_BASE_URLS[provider] || "";
}

export function labelOf(provider) {
  return PROVIDER_LABELS[provider] || provider || "未知";
}

/** HUD 显示名：自定义配置优先，否则显示后端全局配置。 */
export function displayName(state, serverConfig) {
  if (state.configured && state.model) {
    return labelOf(state.provider) + " · " + state.model;
  }
  if (serverConfig) {
    const p = serverConfig.provider || "mock";
    const m = serverConfig.model || "";
    if (p === "mock") return "内置模拟 · " + m;
    return labelOf(p) + " · " + m;
  }
  return "加载中…";
}

/**
 * 生成聊天请求的 llm 覆盖字段。
 *  - 未配置过 → null（走全局配置，零开销）。
 *  - 与全局完全一致（provider/model/base_url 均同）→ null（复用全局实例）。
 *  - 否则返回 { provider, model, base_url? }，后端按请求级 override 构建客户端。
 *
 * 审查 P1-2：**不再输出 api_key**。key 由后端 `/api/llm/config`（切换）写入本机
 * `.env`，全局实例自然带上；浏览器持有副本只会扩大泄露面（当前虽无 XSS 注入点，
 * 但后端 CSP 的 script-src 带 'unsafe-eval'，一旦某处出现注入 key 直接可读），
 * 并且每次带 override 会绕过全局实例，让「切换热重载不生效」更难被发现。
 */
export function buildOverride(state, serverConfig) {
  if (!state.configured || !state.model) return null;
  const effectiveServerBase =
    (serverConfig && serverConfig.base_url) ||
    DEFAULT_BASE_URLS[(serverConfig && serverConfig.provider) || ""] || "";
  const effectiveUserBase = state.base_url || DEFAULT_BASE_URLS[state.provider] || "";
  // 与全局一致就连 override 都不发（含「只填了 key」的情形——现在也没有 key 可填了）
  if (
    serverConfig &&
    state.provider === serverConfig.provider &&
    state.model === serverConfig.model &&
    effectiveUserBase === effectiveServerBase
  ) {
    return null;
  }
  const o = { provider: state.provider, model: state.model };
  if (effectiveUserBase) o.base_url = effectiveUserBase;
  return o;
}

/** 保存前的表单校验。返回 null 表示通过，否则返回要提示的文案。 */
export function validateForm(form) {
  if (!form.model) return "请选择模型";
  // 审查 P1-2：云端不再要求前端持有 key（后端 .env 已有）。
  // 只在「用户明确要换 key」时校验格式：留空表示不修改。
  const key = String(form.api_key || "").trim();
  if (key && form.provider !== "ollama" && key.length < 8) {
    return "API Key 看起来不完整";
  }
  return null;
}
