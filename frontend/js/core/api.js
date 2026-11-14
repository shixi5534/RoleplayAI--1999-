/**
 * core/api.js —— 统一 HTTP 客户端。
 *
 * 为什么需要它：改造前有 3 套互不兼容的 fetch 包装（voice-center.js 的 apiJSON、
 * knowledge.js 的裸 fetch、chat.js 手写 SSE），错误形状各不相同——有的把 status
 * 挂在 Error 上，有的只取 detail。调用方要么重复处理，要么干脆不处理。
 *
 * 设计取舍：
 *  1. baseURL 默认空串（同源）。这是硬约束：main.py 把 frontend/ 挂在 /，
 *     前端所有请求都是同源，绝不能把端点改成绝对地址。
 *  2. 超时用 AbortController 而不是 Promise.race —— race 只是停止等待，
 *     底层连接还活着；abort 才真的释放。
 *  3. 业务错误统一成 ApiError，保留 status 与解析后的 payload，
 *     让「404 说明后端未升级」这类分支能可靠判断（知识库 channels 依赖它）。
 *  4. 不吞异常。改造前的 knowledge.js 在 !resp.ok 时只抛 detail 文本，
 *     丢了 status，导致无法区分「404 没有这个端点」和「500 服务炸了」。
 */

// 同源。留成变量是为了让桌面壳将来注入不同 origin 时只改一处。
export const BASE_URL = "";

/**
 * 统一的 HTTP 错误。tolerant 分支靠 status 判断，不靠 message 字符串匹配
 * （message 会被后端改文案，字符串匹配迟早失效）。
 */
export class ApiError extends Error {
  constructor(message, { status = 0, payload = null, url = "", cause = null } = {}) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.payload = payload;
    this.url = url;
    this.cause = cause;
  }

  /** 后端没有这个端点（知识库 channels 在后端未实现时就是这个）。 */
  get isNotFound() {
    return this.status === 404;
  }

  /** 请求没到后端：网络断、超时、被 CSP 拦。与 5xx 区别对待。 */
  get isNetworkError() {
    return this.status === 0;
  }

  get isTimeout() {
    return this.name === "TimeoutError" || this.code === "TIMEOUT";
  }
}

export class TimeoutError extends ApiError {
  constructor(url, timeoutMs) {
    super(`请求超时（${timeoutMs}ms）：${url}`, { url });
    this.name = "TimeoutError";
    this.code = "TIMEOUT";
  }
}

/** 从后端各种错误体形状里榨出一句人话。FastAPI 常见 {detail: "..."} 或 {detail:[...]}。 */
export function messageFromPayload(payload, fallback) {
  if (!payload) return fallback;
  if (typeof payload === "string") return payload;
  const detail = payload.detail ?? payload.message ?? payload.error;
  if (typeof detail === "string") return detail;
  if (Array.isArray(detail)) {
    // Pydantic 校验错误：每项有 loc/msg
    const parts = detail
      .map((d) => (typeof d === "string" ? d : d && (d.msg || d.message)))
      .filter(Boolean);
    if (parts.length) return parts.join("; ");
  }
  if (detail && typeof detail === "object") {
    // 知识库 channels 之类的结构化错误，尽量给出可读串
    try { return JSON.stringify(detail).slice(0, 200); } catch { return fallback; }
  }
  return fallback;
}

function joinUrl(url) {
  if (/^https?:\/\//i.test(url)) return url; // 显式外部地址（如 127.0.0.1 桌面端）
  if (!BASE_URL) return url;
  return BASE_URL.replace(/\/$/, "") + (url.startsWith("/") ? url : "/" + url);
}

/**
 * 底层请求。
 * @returns {Promise<Response>} 已确认 resp.ok 的原始 Response（给需要流/二进制的调用方）
 */
export async function request(url, opts = {}) {
  const {
    method = "GET",
    body,
    headers = {},
    timeoutMs = 15000,
    signal: outerSignal,
    credentials = "same-origin",
    raw = false,
  } = opts;

  const finalUrl = joinUrl(url);
  const controller = new AbortController();
  // 合并外部 signal：调用方想取消（如用户关弹层）和超时都要能中断
  let onOuterAbort = null;
  if (outerSignal) {
    if (outerSignal.aborted) controller.abort();
    else {
      onOuterAbort = () => controller.abort();
      outerSignal.addEventListener("abort", onOuterAbort, { once: true });
    }
  }

  let timedOut = false;
  const timer = timeoutMs > 0
    ? setTimeout(() => { timedOut = true; controller.abort(); }, timeoutMs)
    : null;

  const init = { method, headers: { ...headers }, credentials, signal: controller.signal };

  if (body !== undefined && body !== null) {
    if (raw) {
      init.body = body; // FormData / Blob / ReadableStream，由调用方定 Content-Type
    } else if (typeof body === "string") {
      init.body = body;
    } else {
      init.body = JSON.stringify(body);
      if (!init.headers["Content-Type"]) init.headers["Content-Type"] = "application/json";
    }
  }

  try {
    const resp = await fetch(finalUrl, init);
    if (!resp.ok) {
      // 先尽力读错误体；读失败不能盖掉原始 status
      let payload = null;
      let text = "";
      try {
        text = await resp.text();
        payload = text ? JSON.parse(text) : null;
      } catch { /* 非 JSON 错误体（HTML 错误页）属正常，忽略 */ }
      const msg = messageFromPayload(payload, text && text.length < 300 ? text : `HTTP ${resp.status}`);
      throw new ApiError(msg || `HTTP ${resp.status}`, {
        status: resp.status, payload, url: finalUrl,
      });
    }
    return resp;
  } catch (err) {
    if (err instanceof ApiError) throw err;
    if (timedOut) throw new TimeoutError(finalUrl, timeoutMs);
    // AbortError：区分「外部主动取消」和「超时」
    if (err && err.name === "AbortError") {
      if (outerSignal && outerSignal.aborted) {
        const e = new ApiError("请求已取消", { url: finalUrl });
        e.name = "AbortError";
        throw e;
      }
      throw new TimeoutError(finalUrl, timeoutMs);
    }
    // TypeError: Failed to fetch —— 网络断、CSP 拦、服务未启动
    throw new ApiError(`网络请求失败：${finalUrl}`, { url: finalUrl, cause: err });
  } finally {
    if (timer) clearTimeout(timer);
    if (outerSignal && onOuterAbort) outerSignal.removeEventListener("abort", onOuterAbort);
  }
}

/** 请求并解析 JSON。204/空响应返回 null 而不是抛「Unexpected end of JSON」。 */
export async function requestJSON(url, opts = {}) {
  const resp = await request(url, opts);
  if (resp.status === 204) return null;
  const text = await resp.text();
  if (!text) return null;
  try {
    return JSON.parse(text);
  } catch (err) {
    throw new ApiError(`响应不是合法 JSON：${url}`, { status: resp.status, url, cause: err });
  }
}

export const getJSON = (url, opts) => requestJSON(url, { ...opts, method: "GET" });
export const postJSON = (url, body, opts) => requestJSON(url, { ...opts, method: "POST", body });
export const putJSON = (url, body, opts) => requestJSON(url, { ...opts, method: "PUT", body });
export const delJSON = (url, opts) => requestJSON(url, { ...opts, method: "DELETE" });

/**
 * 带查询参数的 GET。值统一 encodeURIComponent，避免 ns=中文 之类的编码 bug。
 * 空值/undefined 的键自动剔除（"不传 = 保持后端默认"是本项目的既有语义）。
 */
export function getWithQuery(url, params = {}, opts = {}) {
  const q = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) {
    if (v === undefined || v === null || v === "") continue;
    q.set(k, String(v));
  }
  const qs = q.toString();
  return requestJSON(qs ? `${url}?${qs}` : url, { ...opts, method: "GET" });
}

/**
 * SSE 流式读取。chat.js 原本自己手写解析，这里只做「把 text/event-stream 拆成事件」，
 * 不理解业务事件名——事件语义留在 chat 域。
 *
 * 为什么值得抽出来：手写 SSE 有两个坑（跨 chunk 的半行、CRLF），
 * 三处各写一遍就三处各踩一遍。
 *
 * @param {ReadableStreamDefaultReader} 由调用方从 resp.body 取，便于中途 abort
 * @param {(event: string, data: string) => void} onEvent
 */
export function createSSEParser(onEvent) {
  let buffer = "";
  return function feed(chunkText) {
    buffer += chunkText;
    // SSE 用空行分隔事件块；\r\n 与 \n 都要认
    let sep;
    while ((sep = buffer.search(/\r?\n\r?\n/)) !== -1) {
      const block = buffer.slice(0, sep);
      buffer = buffer.slice(sep + (buffer[sep] === "\r" ? 4 : 2));
      let event = "message";
      const dataLines = [];
      for (const line of block.split(/\r?\n/)) {
        if (!line || line.startsWith(":")) continue; // 注释行/心跳
        if (line.startsWith("event:")) event = line.slice(6).trim();
        else if (line.startsWith("data:")) dataLines.push(line.slice(5).replace(/^ /, ""));
      }
      if (dataLines.length) onEvent(event, dataLines.join("\n"));
    }
  };
}

/** 探活：桌面宠物与 pet.js 都用过 /health。失败不抛，返回布尔更方便调用方。 */
export async function ping(path = "/health", timeoutMs = 3000) {
  try {
    await request(path, { timeoutMs });
    return true;
  } catch {
    return false;
  }
}
