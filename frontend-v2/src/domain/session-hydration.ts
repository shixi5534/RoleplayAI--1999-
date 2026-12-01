import type { ChatMessage } from "../types/api";
import { parseActionCommands } from "./action-command";

export function normalizeHistory(payload: unknown): ChatMessage[] {
  const source = payload && typeof payload === "object" && "history" in payload
    ? (payload as { history?: unknown }).history
    : null;
  if (!Array.isArray(source)) return [];
  return source.flatMap((item): ChatMessage[] => {
    if (!item || typeof item !== "object") return [];
    const { role, content } = item as { role?: unknown; content?: unknown };
    if ((role !== "user" && role !== "assistant") || typeof content !== "string" || !content.trim()) return [];
    const visible = role === "assistant" ? parseActionCommands(content).clean.trim() : content.trim();
    return visible ? [{ role, content: visible }] : [];
  });
}
