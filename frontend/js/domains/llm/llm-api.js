/**
 * domains/llm/llm-api.js —— 模型切换的 5 个端点封装。
 *
 * 端点与请求/响应形状逐字沿用原 llm-switch.js（路径一个字都没改）：
 *   GET  /api/llm/config            全局配置（脱敏）
 *   GET  /api/llm/ollama/models     本地 Ollama 模型（Ollama 原生 /api/tags）
 *   POST /api/llm/models            GET {base_url}/models（OpenAI 兼容端点通用）
 *   POST /api/llm/test              连通性测试（api_key 仅本次请求）
 *   POST /api/llm/switch            写 .env + 热重载
 *
 * 与原文的唯一差别：错误处理从「三处各写一遍内联 try/catch + 手拼 detail」
 * 收敛到 core/api.js。原文那三段分支都在读 `errJson.error.message`（全局处理器
 * 的信封）或 `errJson.detail`（voice/llm 自己的信封），api.js 的
 * messageFromPayload 同时覆盖这两种，因此文案不会退化。
 */

import { getJSON, postJSON, requestJSON } from "../../core/api.js";

/** 后端全局配置。失败返回 null —— 原文也是「拿不到就当作没有」，不阻塞面板。 */
export async function fetchServerConfig() {
  try {
    return await getJSON("/api/llm/config", { timeoutMs: 8000 });
  } catch {
    return null;
  }
}

/**
 * 本地 Ollama 模型列表。
 * 返回 { models: string[], error?: string }；models 可能为空数组（未装模型），
 * 这不是错误，原文会提示「Ollama 无模型」而不是「无法连接」。
 */
export async function fetchOllamaModels() {
  const data = await getJSON("/api/llm/ollama/models", { timeoutMs: 8000 });
  return {
    models: (data && data.models) || [],
    error: (data && data.error) || "",
  };
}

/**
 * 拉取任意 OpenAI 兼容端点的模型列表。
 * 返回 { models, is_local }；端点没返回模型时抛错（原文同样视作失败）。
 */
export async function fetchCloudModels({ provider, base_url, api_key }) {
  const data = await postJSON(
    "/api/llm/models",
    { provider, base_url, api_key },
    { timeoutMs: 20000 } // 云端列模型可能慢，给足时间
  );
  if (!data || !data.ok || !(data.models || []).length) {
    const err = new Error((data && data.detail) || "端点未返回模型");
    err.payload = data;
    throw err;
  }
  return { models: data.models, is_local: !!data.is_local };
}

/** 连通性测试。返回后端的 { ok, detail }，不抛错 —— 调用方要按 ok 上色。 */
export async function testConnection(payload) {
  try {
    const data = await postJSON("/api/llm/test", payload, { timeoutMs: 30000 });
    return data || { ok: false, detail: "空响应" };
  } catch (err) {
    return { ok: false, detail: err.message };
  }
}

/** 保存并应用（写本机 .env + 热重载，QQ 渠道同步生效）。 */
export async function switchModel(form) {
  const data = await requestJSON("/api/llm/switch", {
    method: "POST",
    body: form,
    timeoutMs: 20000,
  });
  return data || { ok: false, detail: "空响应" };
}
