/**
 * 浮窗手记 v4 的本地状态：全部独立命名空间（f4.*），不读写 v3 的 lunaria.*。
 * 只保存「前端原型」真的用到的：窗口位置、模式、会话、偏好。
 */
import type { Message, Preferences, Session } from "../types";
import { newId } from "./utils";

const SESSION_KEY = "f4.sessions.v1";
const CURRENT_KEY = "f4.current.v1";
const PREFERENCES_KEY = "f4.preferences.v1";
const MODEL_KEY = "f4.model.v1";
const MODEL_SECRET_KEY = "f4.model.key";

export interface StageRect {
  x: number;
  y: number;
  w: number;
  h: number;
}

export const DEFAULT_PREFERENCES: Preferences = {
  temperature: 0.8,
  ambient: true,
  reduceMotion: false,
  autoSpeak: false,
  muted: false,
  defaultWeb: false,
  voice: {
    autoSpeak: false,
    muted: false,
    speed: 1.0,
    voiceId: "",
    edgeVoice: "zh-CN-XiaoxiaoNeural",
  },
};

export function loadSessions(): Session[] {
  try {
    const raw = localStorage.getItem(SESSION_KEY);
    if (!raw) return [];
    const parsed: unknown = JSON.parse(raw);
    if (!Array.isArray(parsed)) return [];
    return parsed
      .filter((item): item is Session => {
        return (
          !!item &&
          typeof item === "object" &&
          typeof (item as Session).id === "string" &&
          Array.isArray((item as Session).messages)
        );
      })
      .map((session) => ({
        ...session,
        messages: session.messages.map((message) => ({ ...message, pending: false })),
      }));
  } catch {
    return [];
  }
}

export function saveSessions(sessions: Session[]): void {
  try {
    const compact = [...sessions].sort((a, b) => b.updatedAt - a.updatedAt).slice(0, 40);
    localStorage.setItem(SESSION_KEY, JSON.stringify(compact));
  } catch {
    /* 存储被禁用或已满：内存里的对话照常进行。 */
  }
}

export function loadCurrentSessionId(): string | null {
  try {
    return localStorage.getItem(CURRENT_KEY);
  } catch {
    return null;
  }
}

export function saveCurrentSessionId(id: string | null): void {
  try {
    if (id) localStorage.setItem(CURRENT_KEY, id);
    else localStorage.removeItem(CURRENT_KEY);
  } catch {
    /* ignore */
  }
}

export function loadPreferences(): Preferences {
  try {
    const raw = localStorage.getItem(PREFERENCES_KEY);
    if (!raw) return structuredClone(DEFAULT_PREFERENCES);
    const parsed = JSON.parse(raw) as Partial<Preferences>;
    return {
      ...DEFAULT_PREFERENCES,
      ...parsed,
      voice: { ...DEFAULT_PREFERENCES.voice, ...(parsed.voice ?? {}) },
    };
  } catch {
    return structuredClone(DEFAULT_PREFERENCES);
  }
}

export function savePreferences(preferences: Preferences): void {
  try {
    localStorage.setItem(PREFERENCES_KEY, JSON.stringify(preferences));
  } catch {
    /* ignore */
  }
}

export interface StoredModelState {
  enabled: boolean;
  provider: "mock" | "openai" | "deepseek" | "ollama";
  model: string;
  base_url: string;
}

export function loadModelState(): StoredModelState | null {
  try {
    const raw = localStorage.getItem(MODEL_KEY);
    if (!raw) return null;
    const parsed = JSON.parse(raw) as StoredModelState;
    if (!parsed?.enabled || !parsed.model) return null;
    return parsed;
  } catch {
    return null;
  }
}

export function saveModelState(state: StoredModelState | null): void {
  try {
    if (state) localStorage.setItem(MODEL_KEY, JSON.stringify(state));
    else localStorage.removeItem(MODEL_KEY);
  } catch {
    /* ignore */
  }
}

export function loadModelSecret(): string {
  try {
    return sessionStorage.getItem(MODEL_SECRET_KEY) ?? "";
  } catch {
    return "";
  }
}

export function saveModelSecret(secret: string): void {
  try {
    if (secret) sessionStorage.setItem(MODEL_SECRET_KEY, secret);
    else sessionStorage.removeItem(MODEL_SECRET_KEY);
  } catch {
    /* ignore */
  }
}

export function makeSession(greeting?: { content: string }): Session {
  const now = Date.now();
  const messages: Message[] = [];
  if (greeting?.content.trim()) {
    messages.push({
      id: newId("greet"),
      role: "assistant",
      content: greeting.content.trim(),
      createdAt: now,
      emotion: "neutral",
      greeting: true,
      followUps: [],
    });
  }
  return {
    id: newId("s"),
    title: "初遇 · 浮窗手记",
    createdAt: now,
    updatedAt: now,
    messages,
  };
}

export function mergeServerHistory(local: Session, history: Array<{ role: string; content: string }>): Session {
  if (!Array.isArray(history) || history.length === 0) return local;
  const greeting = local.messages.find((message) => message.greeting);
  const localReal = local.messages.filter((message) => !message.greeting && !message.pending && !message.error);
  const serverMessages: Message[] = history
    .filter(
      (item): item is { role: "user" | "assistant"; content: string } =>
        (item.role === "user" || item.role === "assistant") && typeof item.content === "string",
    )
    .map((item, index) => ({
      id: newId(item.role),
      role: item.role,
      content: item.content,
      createdAt: local.createdAt + index + 1,
      emotion: item.role === "assistant" ? "neutral" : undefined,
    }));
  if (!serverMessages.length || serverMessages.length <= localReal.length) return local;
  return { ...local, messages: greeting ? [greeting, ...serverMessages] : serverMessages };
}
