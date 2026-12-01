export class ApiError extends Error {
  constructor(message: string, readonly status = 0, readonly url = "", readonly payload: unknown = null) {
    super(message);
    this.name = "ApiError";
  }
}

interface RequestOptions {
  method?: string;
  body?: unknown;
  raw?: boolean;
  headers?: Record<string, string>;
  timeoutMs?: number;
  signal?: AbortSignal;
  fetchImpl?: typeof fetch;
}

function errorMessage(payload: unknown, fallback: string): string {
  if (!payload || typeof payload !== "object") return fallback;
  const data = payload as { detail?: unknown; message?: unknown; error?: unknown };
  const detail = data.detail ?? data.message ?? data.error;
  if (typeof detail === "string" && detail) return detail;
  if (detail && typeof detail === "object" && "message" in detail && typeof detail.message === "string") {
    return detail.message;
  }
  return fallback;
}

export async function request(url: string, options: RequestOptions = {}): Promise<Response> {
  const controller = new AbortController();
  const onAbort = () => controller.abort();
  if (options.signal?.aborted) controller.abort();
  else options.signal?.addEventListener("abort", onAbort, { once: true });
  let timedOut = false;
  const timer = options.timeoutMs && options.timeoutMs > 0
    ? setTimeout(() => { timedOut = true; controller.abort(); }, options.timeoutMs)
    : null;
  const fetchImpl = options.fetchImpl ?? fetch;
  try {
    const response = await fetchImpl(url, {
      method: options.method ?? "GET",
      headers: options.headers,
      body: options.raw || typeof options.body === "string" || options.body == null
        ? options.body as BodyInit | null | undefined
        : JSON.stringify(options.body),
      signal: controller.signal,
      credentials: "same-origin",
    });
    if (!response.ok) {
      let payload: unknown = null;
      let text = "";
      try {
        text = await response.text();
        payload = text ? JSON.parse(text) : null;
      } catch { /* Keep the HTTP status for non-JSON errors. */ }
      throw new ApiError(errorMessage(payload, text || `HTTP ${response.status}`), response.status, url, payload);
    }
    return response;
  } catch (error) {
    if (error instanceof ApiError) throw error;
    if (timedOut) throw new ApiError("请求超时，请重试", 0, url);
    if (options.signal?.aborted) throw new ApiError("请求已取消", 0, url);
    throw new ApiError(error instanceof Error ? error.message : "网络请求失败", 0, url);
  } finally {
    if (timer) clearTimeout(timer);
    options.signal?.removeEventListener("abort", onAbort);
  }
}

export async function requestJSON<T = unknown>(url: string, options: RequestOptions = {}): Promise<T> {
  const response = await request(url, options);
  if (response.status === 204) return null as T;
  const text = await response.text();
  if (!text) return null as T;
  try {
    return JSON.parse(text) as T;
  } catch {
    throw new ApiError("响应不是合法 JSON", response.status, url);
  }
}
