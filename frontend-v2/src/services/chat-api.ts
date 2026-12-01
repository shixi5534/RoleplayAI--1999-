import type { ChatMessage } from "../types/api";
import { normalizeHistory } from "../domain/session-hydration";
import { requestJSON } from "./http-client";

export async function getHistory(sessionId: string, signal?: AbortSignal): Promise<ChatMessage[]> {
  const payload = await requestJSON(`/api/sessions/${encodeURIComponent(sessionId)}/history`, {
    timeoutMs: 15_000,
    signal,
  });
  return normalizeHistory(payload);
}

export async function clearSession(sessionId: string): Promise<{ cleared?: boolean }> {
  return requestJSON("/chat/clear", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ session_id: sessionId }),
    timeoutMs: 15_000,
  });
}
