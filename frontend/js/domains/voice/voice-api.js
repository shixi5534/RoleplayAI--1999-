/**
 * domains/voice/voice-api.js —— 语音端点封装。
 *
 * 端点逐字沿用原 voice.js / voice-center.js（路径一个都没改）：
 *   POST /voice/stt          multipart: audio → { text }
 *   POST /voice/tts          multipart: text/voice_id/speed/volume/character_id → audio blob
 *   GET  /voice/capabilities 引擎能力 + 方案列表
 *   GET  /voice/runtime      当前运行时（engine/plan/language/fallback_edge）
 *   PUT  /voice/runtime      切换方案（只写 data/voice/runtime.json，不改 .env、不重启）
 *
 * 为什么 STT/TTS 保留原始 fetch 而不走 core/api 的 requestJSON：
 *   - 两者都是 multipart 上传 + 二进制/文本响应，不是 JSON 语义。
 *   - 但超时与取消仍要统一，故走 core/api 的 request(url, {raw:true})。
 *   TTS 返回 audio/mpeg，必须用 res.blob()，若被当成 JSON 解析会直接炸。
 */

import { request, requestJSON, getJSON } from "../../core/api.js";

/** 上传录音做识别。返回识别文本（可能为空串，不代表失败）。 */
export async function stt(chunks) {
  const blob = new Blob(chunks, { type: (chunks[0] && chunks[0].type) || "audio/webm" });
  const formData = new FormData();
  // 文件名后缀帮后端（Ollama Whisper 侧）判断容器格式
  const ext = (blob.type || "").includes("mp4") ? "mp4" : "webm";
  formData.append("audio", blob, "recording." + ext);

  // STT 可能较慢（要等本地模型推理），给 60s；这与录音上限一致
  const resp = await request("/voice/stt", {
    method: "POST",
    body: formData,
    raw: true,
    timeoutMs: 60000,
  });
  const data = await resp.json();
  return (data && data.text ? String(data.text) : "").trim();
}

/**
 * 合成语音，返回 audio blob 与它的 objectURL。
 * 调用方负责 revoke —— 这里不能 revoke，否则返回的 url 立刻失效。
 *
 * @returns {{blob: Blob, url: string}}
 */
export async function tts({ text, voice_id, speed, volume, character_id }) {
  const formData = new FormData();
  formData.append("text", text);
  if (character_id) formData.append("character_id", String(character_id));
  if (voice_id) formData.append("voice_id", voice_id);
  if (speed != null) formData.append("speed", String(speed));
  formData.append("volume", String(volume));

  const resp = await request("/voice/tts", {
    method: "POST",
    body: formData,
    raw: true,
    timeoutMs: 60000,
  });
  const blob = await resp.blob();
  return { blob, url: URL.createObjectURL(blob) };
}

/** 引擎能力 + 方案列表。失败返回 null（面板降级为只读提示）。 */
export async function capabilities() {
  try {
    return await getJSON("/voice/capabilities", { timeoutMs: 12000 });
  } catch {
    return null;
  }
}

/** 当前运行时配置。 */
export async function getRuntime() {
  return getJSON("/voice/runtime", { timeoutMs: 8000 });
}

/**
 * 切换语音方案。
 *
 * 后端 RuntimePayload 只接受 4 个字段（引擎/方案/语言/Edge 回退），
 * 传未定义字段会被忽略但也别传 —— 显式只发这 4 个。
 * 只写 data/voice/runtime.json，不改 .env、不重启，因此可高频切换。
 */
export async function putRuntime(payload) {
  const body = {};
  for (const k of ["engine", "plan", "language", "fallback_edge"]) {
    if (payload[k] !== undefined && payload[k] !== null) body[k] = payload[k];
  }
  return requestJSON("/voice/runtime", { method: "PUT", body, timeoutMs: 10000 });
}
