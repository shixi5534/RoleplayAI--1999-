import type {
  CharacterCard,
  CharacterForm,
  CharacterSummary,
  KnowledgeChannel,
  KnowledgeDocument,
  LLMConfig,
  LLMOverride,
  SearchHit,
  VoiceCapabilities,
  Live2DResult,
} from "../types";
import { createStreamSanitizer } from "./stream-sanitizer";
import { friendlyErrorMessage } from "./utils";

export class ApiError extends Error {
  status: number;
  endpoint: string;

  constructor(message: string, status = 0, endpoint = "") {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.endpoint = endpoint;
  }
}

async function readError(response: Response): Promise<string> {
  const text = await response.text().catch(() => "");
  if (!text) return `HTTP ${response.status}`;
  // A proxy/HTML error page is not something a visitor should read verbatim.
  if (text.trimStart().startsWith("<")) return `HTTP ${response.status}`;
  try {
    return friendlyErrorMessage(JSON.parse(text));
  } catch {
    return text.length > 240 ? `${text.slice(0, 240)}…` : text;
  }
}

/** Error raised when a 200 response cannot be decoded as the promised JSON. */
function badPayload(path: string, status: number): ApiError {
  return new ApiError("服务返回了无法解析的数据，请稍后重试。", status, path);
}

export async function api<T>(path: string, init: RequestInit = {}): Promise<T> {
  let response: Response;
  try {
    response = await fetch(path, {
      credentials: "same-origin",
      ...init,
      headers: {
        ...(init.body instanceof FormData ? {} : { "Content-Type": "application/json" }),
        ...(init.headers ?? {}),
      },
    });
  } catch (error) {
    if (error instanceof DOMException && error.name === "AbortError") throw error;
    throw new ApiError("无法连接到本地服务，请确认后端已启动。", 0, path);
  }
  if (!response.ok) {
    throw new ApiError(await readError(response), response.status, path);
  }
  if (response.status === 204) return undefined as T;
  const contentType = response.headers.get("content-type") ?? "";
  if (contentType.includes("application/json")) {
    try {
      return (await response.json()) as T;
    } catch {
      // Truncated body or a proxy returning JSON-looking garbage: never leak a
      // raw SyntaxError to the visitor.
      throw badPayload(path, response.status);
    }
  }
  // Every endpoint this client calls returns JSON; a text/html body on a 200
  // means the request never reached the API (e.g. SPA fallback).
  throw badPayload(path, response.status);
}

function jsonBody(value: unknown): RequestInit {
  return { method: "POST", body: JSON.stringify(value) };
}

// ── Characters ──────────────────────────────────────────────

export async function fetchCharacters(): Promise<{ characters: CharacterSummary[]; active_id: string | null }> {
  return api("/api/characters");
}

export async function fetchCharacter(id: string): Promise<{ id: string; card: CharacterCard }> {
  return api(`/api/characters/${encodeURIComponent(id)}`);
}

export async function createCharacter(payload: CharacterForm): Promise<{ id: string; ok: boolean }> {
  return api("/api/characters", jsonBody(payload));
}

export async function updateCharacter(id: string, payload: CharacterForm): Promise<{ ok: boolean }> {
  return api(`/api/characters/${encodeURIComponent(id)}`, {
    method: "PUT",
    body: JSON.stringify(payload),
  });
}

export async function activateCharacter(id: string): Promise<{ ok: boolean; active_id: string }> {
  return api(`/api/characters/${encodeURIComponent(id)}/activate`, { method: "POST" });
}

export async function deleteCharacter(id: string): Promise<{ ok: boolean; active_id: string }> {
  return api(`/api/characters/${encodeURIComponent(id)}`, { method: "DELETE" });
}

// ── Chat & history ──────────────────────────────────────────

export async function clearServerMemory(sessionId: string): Promise<{ cleared: number }> {
  return api("/chat/clear", jsonBody({ session_id: sessionId }));
}

export async function fetchHistory(sessionId: string): Promise<{
  session_id: string;
  history: Array<{ role: string; content: string }>;
}> {
  return api(`/api/sessions/${encodeURIComponent(sessionId)}/history`);
}

export interface ChatBody {
  session_id: string;
  message: string;
  character_id?: string;
  temperature?: number;
  use_web?: boolean;
  llm?: LLMOverride;
}

export interface StreamCallbacks {
  onChunk?: (text: string) => void;
  onEmotion?: (emotion: string, score: number) => void;
  onMotion?: (motion: string) => void;
  onDone?: (payload: { follow_ups?: string[]; live2d?: Live2DResult | null }) => void;
}

export interface StreamOutcome {
  fullText: string;
  userAborted: boolean;
  timedOut: boolean;
  receivedDone: boolean;
}

function parseSseBlock(block: string): { event: string; data: string } | null {
  let event = "message";
  const data: string[] = [];
  for (const rawLine of block.split(/\r?\n/)) {
    if (!rawLine || rawLine.startsWith(":")) continue;
    const colon = rawLine.indexOf(":");
    const field = colon === -1 ? rawLine : rawLine.slice(0, colon);
    let value = colon === -1 ? "" : rawLine.slice(colon + 1);
    if (value.startsWith(" ")) value = value.slice(1);
    if (field === "event") event = value;
    else if (field === "data") data.push(value);
  }
  if (!data.length) return null;
  return { event, data: data.join("\n") };
}

export async function streamChat(
  body: ChatBody,
  callbacks: StreamCallbacks,
  externalSignal?: AbortSignal,
): Promise<StreamOutcome> {
  const controller = new AbortController();
  let userAborted = false;
  let timedOut = false;
  let idleTimer: ReturnType<typeof setTimeout> | undefined;
  const IDLE_LIMIT = 90_000;
  const armIdle = () => {
    if (idleTimer) clearTimeout(idleTimer);
    idleTimer = setTimeout(() => {
      timedOut = true;
      controller.abort();
    }, IDLE_LIMIT);
  };
  const onExternalAbort = () => {
    userAborted = true;
    controller.abort();
  };
  if (externalSignal?.aborted) onExternalAbort();
  else externalSignal?.addEventListener("abort", onExternalAbort, { once: true });
  armIdle();

    let fullText = "";
    let receivedDone = false;
    // Tokens arrive verbatim from the model: whitespace between them is
    // meaningful and motion directives may be cut in half, so only the
    // sanitizer decides what is safe to show (see stream-sanitizer.ts).
    // Declared outside the try: the abort path below still needs to flush it.
    const sanitizer = createStreamSanitizer();
    const emit = (text: string) => {
      if (!text) return;
      fullText += text;
      callbacks.onChunk?.(text);
    };
    const flushTail = () => emit(sanitizer.flush());
    try {
    let response: Response;
    try {
      response = await fetch("/chat/stream", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
        credentials: "same-origin",
        signal: controller.signal,
      });
    } catch {
      // Either the visitor stopped the reply or the idle limit fired; the
      // caller learns which from the flags below. Anything else is a network
      // failure.
      if (controller.signal.aborted) {
        return { fullText, userAborted, timedOut, receivedDone };
      }
      throw new ApiError("无法连接到对话服务，请确认后端正在运行。", 0, "/chat/stream");
    }
    if (!response.ok) {
      let message = `HTTP ${response.status}`;
      try {
        message = friendlyErrorMessage(JSON.parse(await response.text()));
      } catch {
        /* Non-JSON response. */
      }
      throw new ApiError(message, response.status, "/chat/stream");
    }
    if (!response.body) throw new ApiError("浏览器未收到可读取的响应流。", 0, "/chat/stream");

    const reader = response.body.getReader();
    const decoder = new TextDecoder("utf-8");
    let buffer = "";
    const consumeBlock = (block: string) => {
      const parsed = parseSseBlock(block);
      if (!parsed) return;
      armIdle();
      if (parsed.event === "chunk") {
        let text: unknown;
        try {
          text = JSON.parse(parsed.data);
        } catch {
          text = parsed.data;
        }
        if (typeof text !== "string") return;
        emit(sanitizer.push(text));
        for (const motion of sanitizer.takeMotions()) callbacks.onMotion?.(motion);
      } else if (parsed.event === "emotion") {
        try {
          const payload = JSON.parse(parsed.data) as { emotion?: unknown; score?: unknown };
          if (typeof payload.emotion === "string") {
            callbacks.onEmotion?.(payload.emotion, Number(payload.score) || 0);
          }
        } catch {
          /* Malformed emotion event; ignore so the text stream survives. */
        }
      } else if (parsed.event === "done") {
        receivedDone = true;
        // Whatever the sanitizer was still holding belongs to the reply.
        flushTail();
        let payload: { follow_ups?: string[]; live2d?: Live2DResult | null } = {};
        try {
          payload = JSON.parse(parsed.data) as typeof payload;
        } catch {
          /* Done without payload is still terminal. */
        }
        callbacks.onDone?.(payload);
      } else if (parsed.event === "error") {
        let detail = "生成回复时出现问题，请重试。";
        try {
          detail = friendlyErrorMessage(JSON.parse(parsed.data));
        } catch {
          /* Keep the generic detail. */
        }
        throw new ApiError(detail, 200, "/chat/stream");
      }
    };

    const EVENT_BOUNDARY = /\r?\n\r?\n/;
    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      armIdle();
      buffer += decoder.decode(value, { stream: true });
      let boundary = EVENT_BOUNDARY.exec(buffer);
      while (boundary) {
        const block = buffer.slice(0, boundary.index);
        // Step past exactly what the pattern matched (2, 3 or 4 characters):
        // "\n\n", "\r\n\r\n" and the mixed "\n\r\n" / "\r\n\n" are all valid.
        buffer = buffer.slice(boundary.index + boundary[0].length);
        consumeBlock(block);
        if (receivedDone) break;
        boundary = EVENT_BOUNDARY.exec(buffer);
      }
      // `done` is the last event by contract. Do not wait for the server to
      // close the socket: its post-reply cleanup could otherwise outlive the
      // idle limit and turn a complete reply into a timeout.
      if (receivedDone) {
        buffer = "";
        await reader.cancel().catch(() => undefined);
        break;
      }
    }
    buffer += decoder.decode();
    if (!receivedDone && buffer.trim()) consumeBlock(buffer);
    flushTail();
    if (!receivedDone && fullText.length === 0) {
      throw new ApiError("服务提前结束了本次回复，请检查后端日志后重试。", 0, "/chat/stream");
    }
    return { fullText, userAborted, timedOut, receivedDone };
  } catch (error) {
    if (controller.signal.aborted) {
      // Whatever the sanitizer still holds is part of the reply the visitor keeps.
      flushTail();
      return { fullText, userAborted, timedOut, receivedDone };
    }
    throw error;
  } finally {
    if (idleTimer) clearTimeout(idleTimer);
    externalSignal?.removeEventListener("abort", onExternalAbort);
  }
}

// ── Models ──────────────────────────────────────────────────

export async function fetchLlmConfig(): Promise<LLMConfig> {
  return api("/api/llm/config");
}

export async function fetchOllamaModels(): Promise<{ models: string[]; error: string }> {
  return api("/api/llm/ollama/models");
}

export async function fetchLlmModels(payload: {
  provider: string;
  base_url: string;
  api_key: string;
}): Promise<{ ok: boolean; models: string[]; is_local: boolean; detail: string }> {
  return api("/api/llm/models", jsonBody(payload));
}

export async function testLlm(payload: {
  provider: string;
  model: string;
  base_url: string;
  api_key: string;
}): Promise<{ ok: boolean; detail: string }> {
  return api("/api/llm/test", jsonBody(payload));
}

export async function switchLlm(payload: {
  provider: string;
  model: string;
  base_url: string;
  api_key: string;
}): Promise<{ ok: boolean; detail: string }> {
  return api("/api/llm/switch", jsonBody(payload));
}

// ── Knowledge ───────────────────────────────────────────────

export async function fetchKnowledgeStats(): Promise<{ counts: Record<string, number> }> {
  return api("/api/knowledge/stats");
}

export async function fetchChannels(): Promise<{ channels: KnowledgeChannel[]; active: string[] }> {
  return api("/api/knowledge/channels");
}

export async function saveChannels(enabled: string[]): Promise<{ channels: KnowledgeChannel[]; active: string[] }> {
  return api("/api/knowledge/channels", {
    method: "PUT",
    body: JSON.stringify({ enabled }),
  });
}

export async function fetchDocuments(ns: string): Promise<{ namespace: string; documents: KnowledgeDocument[] }> {
  return api(`/api/knowledge/documents?ns=${encodeURIComponent(ns)}`);
}

export async function fetchChunks(
  ns: string,
  docId: string,
  signal?: AbortSignal,
): Promise<{ title: string; chunks: Array<{ text: string; meta?: Record<string, unknown> }> }> {
  return api(
    `/api/knowledge/chunks?ns=${encodeURIComponent(ns)}&doc_id=${encodeURIComponent(docId)}`,
    signal ? { signal } : undefined,
  );
}

export async function removeDocument(ns: string, docId: string): Promise<{ removed: number }> {
  return api(
    `/api/knowledge/documents/${encodeURIComponent(docId)}?ns=${encodeURIComponent(ns)}`,
    { method: "DELETE" },
  );
}

export async function uploadDocument(
  file: File,
  ns: string,
): Promise<{ doc_id: string; title: string; stored: number; namespace: string }> {
  const body = new FormData();
  body.append("file", file);
  body.append("ns", ns);
  return api("/api/knowledge/upload", { method: "POST", body });
}

export async function searchKnowledge(
  query: string,
  ns: string,
  topK = 5,
): Promise<{ results: SearchHit[] }> {
  const params = new URLSearchParams({ q: query, top_k: String(topK) });
  if (ns) params.set("ns", ns);
  return api(`/api/knowledge/search?${params.toString()}`);
}

export async function webIngest(
  query: string,
  maxResults = 5,
): Promise<{ stored: number; sources: Array<Record<string, unknown>> }> {
  return api("/api/knowledge/web-ingest", jsonBody({ query, max_results: maxResults }));
}

// ── Voice ───────────────────────────────────────────────────

export async function fetchVoiceCapabilities(): Promise<VoiceCapabilities> {
  return api("/voice/capabilities");
}

export async function fetchAudio8Status(): Promise<{
  probe?: { online?: boolean; detail?: string };
  process?: { running?: boolean };
}> {
  return api("/voice/engines/audio8/status");
}

export async function updateVoiceRuntime(payload: Record<string, unknown>): Promise<Record<string, unknown>> {
  return api("/voice/runtime", { method: "PUT", body: JSON.stringify(payload) });
}

export async function synthesizeVoice(params: {
  text: string;
  characterId?: string;
  voiceId?: string;
  speed?: number;
  pitch?: number;
  volume?: number;
  engine?: string;
  /** Aborting it cancels the request, so a reply the visitor stopped is not synthesized in vain. */
  signal?: AbortSignal;
}): Promise<{ blob: Blob; engine: string }> {
  const form = new FormData();
  form.append("text", params.text);
  if (params.characterId) form.append("character_id", params.characterId);
  if (params.voiceId) form.append("voice_id", params.voiceId);
  if (params.speed !== undefined) form.append("speed", String(params.speed));
  if (params.pitch !== undefined) form.append("pitch", String(params.pitch));
  if (params.volume !== undefined) form.append("volume", String(params.volume));
  if (params.engine) form.append("engine", params.engine);
  let response: Response;
  try {
    response = await fetch("/voice/tts", {
      method: "POST",
      body: form,
      credentials: "same-origin",
      signal: params.signal,
    });
  } catch (error) {
    if (error instanceof DOMException && error.name === "AbortError") throw error;
    throw new ApiError("语音服务暂时无法连接。", 0, "/voice/tts");
  }
  if (!response.ok) {
    let detail = `语音合成失败（HTTP ${response.status}）`;
    try {
      detail = friendlyErrorMessage(JSON.parse(await response.text()));
    } catch {
      /* Keep generic message. */
    }
    throw new ApiError(detail, response.status, "/voice/tts");
  }
  const blob = await response.blob();
  if (!blob.size) throw new ApiError("语音服务返回了空音频。", 0, "/voice/tts");
  return { blob, engine: response.headers.get("X-Voice-Engine") ?? "" };
}

export async function previewVoice(params: {
  text: string;
  characterId?: string;
  engine?: string;
  language?: string;
  profileId?: string;
  overrides?: Record<string, unknown>;
  signal?: AbortSignal;
}): Promise<Blob> {
  let response: Response;
  try {
    response = await fetch("/voice/preview", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        text: params.text,
        character_id: params.characterId ?? "",
        engine: params.engine ?? "",
        language: params.language ?? "",
        profile_id: params.profileId ?? "",
        overrides: params.overrides ?? {},
      }),
      credentials: "same-origin",
      signal: params.signal,
    });
  } catch (error) {
    if (error instanceof DOMException && error.name === "AbortError") throw error;
    throw new ApiError("语音服务暂时无法连接。", 0, "/voice/preview");
  }
  if (!response.ok) {
    let detail = `试听失败（HTTP ${response.status}）`;
    try {
      detail = friendlyErrorMessage(JSON.parse(await response.text()));
    } catch {
      /* Keep generic message. */
    }
    throw new ApiError(detail, response.status, "/voice/preview");
  }
  const blob = await response.blob();
  if (!blob.size) throw new ApiError("语音服务返回了空音频。", 0, "/voice/preview");
  return blob;
}

/**
 * Explicit Edge fallback. `/voice/tts` obeys the persisted plan; this endpoint
 * lets the frontend recover when the configured local Audio8 process is not
 * running, without mutating the user's saved voice plan.
 */
export async function synthesizeEdgeFallback(params: {
  text: string;
  characterId?: string;
  voiceId: string;
  speed?: number;
  signal?: AbortSignal;
}): Promise<Blob> {
  let response: Response;
  try {
    response = await fetch("/voice/synthesize", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      credentials: "same-origin",
      signal: params.signal,
      body: JSON.stringify({
        text: params.text,
        character_id: params.characterId ?? "",
        engine: "edge",
        overrides: {
          voice_id: params.voiceId,
          ...(params.speed !== undefined ? { speed: params.speed } : {}),
        },
        use_cache: true,
      }),
    });
  } catch (error) {
    if (error instanceof DOMException && error.name === "AbortError") throw error;
    throw new ApiError("在线语音回退也无法连接。", 0, "/voice/synthesize");
  }
  if (!response.ok) {
    let detail = `在线语音回退失败（HTTP ${response.status}）`;
    try {
      detail = friendlyErrorMessage(JSON.parse(await response.text()));
    } catch {
      /* Keep generic message. */
    }
    throw new ApiError(detail, response.status, "/voice/synthesize");
  }
  const blob = await response.blob();
  if (!blob.size) throw new ApiError("在线语音回退返回了空音频。", 0, "/voice/synthesize");
  return blob;
}

export async function transcribeAudio(blob: Blob): Promise<{ text: string }> {
  const form = new FormData();
  const ext = blob.type.includes("wav") ? "wav" : blob.type.includes("ogg") ? "ogg" : "webm";
  form.append("audio", blob, `voice-input.${ext}`);
  return api("/voice/stt", { method: "POST", body: form });
}

export async function stopVoiceSynthesis(): Promise<void> {
  try {
    await api("/voice/stop", { method: "POST" });
  } catch {
    /* Stopping is best-effort; local audio is stopped by the caller. */
  }
}
