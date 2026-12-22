import { parseActionCommands } from "../domain/action-command";
import type { ChatRequest, ChatStreamEvent, DoneEvent, EmotionEvent } from "../types/api";
import { ApiError } from "./http-client";
import { createSSEParser } from "./sse-parser";

export const IDLE_TIMEOUT_MS = 60_000;
// 总超时只作兜底（审查 P1-3）：流式只要持续有数据就说明后端在正常生成，
// 原 120s 会把本地小模型的长回复截断（1000 字以上约需 2–4 分钟）。
// 真正的保护是 IDLE_TIMEOUT_MS，总超时放宽到 10 分钟避免误伤。
export const TOTAL_TIMEOUT_MS = 10 * 60_000;

export type StopReason = "user" | "idle" | "total" | "error" | null;

export interface ChatStreamResult {
  fullReply: string;
  sawChunk: boolean;
  stopReason: StopReason;
}

export interface ChatStreamOptions {
  signal?: AbortSignal;
  idleTimeoutMs?: number;
  totalTimeoutMs?: number;
  fetchImpl?: typeof fetch;
  onStart?: () => void;
  onEvent?: (event: ChatStreamEvent) => void;
  onMotion?: (motions: string[]) => void;
  onMalformed?: (event: string) => void;
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return !!value && typeof value === "object" && !Array.isArray(value);
}

function parseEvent(name: string, data: string): ChatStreamEvent | null {
  let value: unknown;
  try {
    value = JSON.parse(data);
  } catch {
    return null;
  }
  if (name === "chunk" && typeof value === "string") return { type: "chunk", text: value };
  if (name === "emotion" && isRecord(value) && typeof value.emotion === "string") {
    const score = Number(value.score ?? 0);
    const event: EmotionEvent = { type: "emotion", emotion: value.emotion, score: Number.isFinite(score) ? score : 0 };
    return event;
  }
  if (name === "done") {
    const payload = isRecord(value) ? value : {};
    let live2d: DoneEvent["live2d"] = null;
    if (isRecord(payload.live2d)) {
      const source = payload.live2d;
      live2d = {
        model_id: typeof source.model_id === "string" ? source.model_id : null,
        expression: typeof source.expression === "string" ? source.expression : null,
        motion: typeof source.motion === "string" ? source.motion : null,
        priority: typeof source.priority === "number" ? source.priority : null,
      };
    }
    return { type: "done", follow_ups: payload.follow_ups, live2d };
  }
  if (name === "error" && isRecord(value)) {
    return { type: "error", detail: typeof value.detail === "string" ? value.detail : "生成失败，请稍后重试" };
  }
  return null;
}

export async function streamChat(body: ChatRequest, options: ChatStreamOptions = {}): Promise<ChatStreamResult> {
  const controller = new AbortController();
  const onAbort = () => controller.abort();
  if (options.signal?.aborted) controller.abort();
  else options.signal?.addEventListener("abort", onAbort, { once: true });
  const idleMs = options.idleTimeoutMs ?? IDLE_TIMEOUT_MS;
  const totalMs = options.totalTimeoutMs ?? TOTAL_TIMEOUT_MS;
  let idleTimer: ReturnType<typeof setTimeout> | undefined;
  let stopReason: StopReason = options.signal?.aborted ? "user" : null;
  let fullReply = "";
  let sawChunk = false;
  let terminal = false;
  let reader: ReadableStreamDefaultReader<Uint8Array> | undefined;

  const armIdle = () => {
    if (idleTimer) clearTimeout(idleTimer);
    idleTimer = setTimeout(() => { stopReason = "idle"; controller.abort(); }, idleMs);
  };
  armIdle();
  const totalTimer = setTimeout(() => { stopReason = "total"; controller.abort(); }, totalMs);
  options.onStart?.();

  const parser = createSSEParser(({ event, data }) => {
    if (terminal) return;
    const parsed = parseEvent(event, data);
    if (!parsed) {
      options.onMalformed?.(event);
      if (event === "done") {
        terminal = true;
        options.onEvent?.({ type: "done" });
      } else if (event === "error") {
        terminal = true;
        stopReason = "error";
        options.onEvent?.({ type: "error", detail: "生成失败，请稍后重试" });
      }
      return;
    }
    if (parsed.type === "chunk") {
      sawChunk = true;
      const { motions, clean } = parseActionCommands(parsed.text);
      if (motions.length) options.onMotion?.(motions);
      options.onEvent?.({ type: "chunk", text: clean });
      fullReply += clean;
    } else {
      options.onEvent?.(parsed);
      if (parsed.type === "done" || parsed.type === "error") {
        terminal = true;
        if (parsed.type === "error") stopReason = "error";
      }
    }
  });

  try {
    const response = await (options.fetchImpl ?? fetch)("/chat/stream", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
      signal: controller.signal,
      credentials: "same-origin",
    });
    if (!response.ok) {
      let message = `HTTP ${response.status}`;
      try {
        const payload = await response.json() as { detail?: unknown; error?: { message?: unknown } };
        if (typeof payload.detail === "string") message = payload.detail;
        else if (typeof payload.error?.message === "string") message = payload.error.message;
      } catch { /* Non-JSON error body. */ }
      throw new ApiError(message, response.status, "/chat/stream");
    }
    if (!response.body) throw new ApiError("响应流不可用", response.status, "/chat/stream");
    reader = response.body.getReader();
    const decoder = new TextDecoder();
    while (!terminal) {
      const { done, value } = await reader.read();
      if (done) break;
      if (value?.byteLength) armIdle();
      parser.feed(decoder.decode(value, { stream: true }));
    }
    parser.feed(decoder.decode());
    parser.finish();
  } catch (error) {
    if (error instanceof ApiError) throw error;
    if (error instanceof DOMException && error.name === "AbortError" || error instanceof Error && error.name === "AbortError") {
      if (!stopReason) stopReason = options.signal?.aborted ? "user" : "idle";
    } else {
      throw new ApiError(error instanceof Error ? error.message : "连接失败", 0, "/chat/stream");
    }
  } finally {
    if (idleTimer) clearTimeout(idleTimer);
    clearTimeout(totalTimer);
    options.signal?.removeEventListener("abort", onAbort);
    if (terminal && reader) void reader.cancel().catch(() => {});
  }
  return { fullReply, sawChunk, stopReason };
}
