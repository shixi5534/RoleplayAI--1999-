import type { StateStorage } from "zustand/middleware";
import type { ActivePanel, CharacterState, SessionState, UiState, VoiceState } from "../types/state";

export const PERSIST_VERSION = 2;
export const UI_STORAGE_KEY = "roleplay_ui_state";
export const VOICE_STORAGE_KEY = "roleplay_voice_state";
export const KNOWLEDGE_STORAGE_KEY = "roleplay_knowledge_state";
export const SESSION_STORAGE_KEY = "roleplay_session_id";
export const PERSIST_NAME = "roleplay_app_v2";

export interface StorageLike {
  getItem(key: string): string | null;
  setItem(key: string, value: string): void;
  removeItem(key: string): void;
}

export interface PersistedState {
  session?: Partial<SessionState>;
  character?: Partial<CharacterState>;
  voice?: Partial<VoiceState>;
  ui?: Partial<UiState>;
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return !!value && typeof value === "object" && !Array.isArray(value);
}

function readObject(storage: StorageLike | undefined, key: string): Record<string, unknown> {
  try {
    const parsed: unknown = JSON.parse(storage?.getItem(key) ?? "null");
    return isRecord(parsed) ? parsed : {};
  } catch {
    return {};
  }
}

export function createSafeJsonStorage(storage?: StorageLike): StateStorage {
  return {
    getItem: (name) => {
      try { return storage?.getItem(name) ?? null; } catch { return null; }
    },
    setItem: (name, value) => {
      try { storage?.setItem(name, value); } catch { /* Storage is optional. */ }
    },
    removeItem: (name) => {
      try { storage?.removeItem(name); } catch { /* Storage is optional. */ }
    },
  };
}

function browserStorage(): StorageLike | undefined {
  try { return globalThis.localStorage; } catch { return undefined; }
}

export function readSessionId(storage = browserStorage()): string {
  try {
    const value = storage?.getItem(SESSION_STORAGE_KEY)?.trim();
    return value && value.length <= 128 ? value : "";
  } catch {
    return "";
  }
}

export function getOrCreateSessionId(storage = browserStorage()): string {
  const existing = readSessionId(storage);
  if (existing) return existing;
  const id = globalThis.crypto?.randomUUID?.() ?? `sess-${Date.now()}-${Math.random().toString(16).slice(2)}`;
  try { storage?.setItem(SESSION_STORAGE_KEY, id); } catch { /* Storage is optional. */ }
  return id;
}

export function createLegacyStorage(storage = browserStorage()): StateStorage {
  return {
    getItem: () => {
      try {
        const ui = readObject(storage, UI_STORAGE_KEY);
        const voice = readObject(storage, VOICE_STORAGE_KEY);
        const sessionId = readSessionId(storage);
        if (!Object.keys(ui).length && !Object.keys(voice).length && !sessionId) return null;
        const version = Number(ui.v2_version ?? voice.v2_version ?? 1);
        const state: PersistedState = {
          session: { sessionId, useWeb: boolean(ui.use_web, false) } as SessionState,
          character: {
            modelId: typeof ui.model_id === "string" || typeof ui.model_id === "number" ? String(ui.model_id) : "314701",
          } as CharacterState,
          voice: {
            autoTts: boolean(voice.auto_tts, false),
            volume: voice.tts_volume,
            voiceId: typeof voice.voice_id === "string" ? voice.voice_id : "",
            speed: voice.tts_speed,
            enabled: boolean(voice.voice_enabled, true),
          } as VoiceState,
          ui: {
            theme: ui.v2_theme ?? (ui.theme === "light" ? "dossier" : "archive"),
            density: ui.v2_density ?? "standard",
            reducedMotion: ui.v2_reduced_motion === true,
            activePanel: null,
          } as UiState,
        };
        return JSON.stringify({ state, version: Number.isFinite(version) ? version : 1 });
      } catch {
        return null;
      }
    },
    setItem: (_name, value) => {
      try {
        const envelope = JSON.parse(value) as { state?: Partial<PersistedState> };
        if (!isRecord(envelope.state)) return;
        const state = envelope.state;
        const ui = readObject(storage, UI_STORAGE_KEY);
        const voice = readObject(storage, VOICE_STORAGE_KEY);
        if (state.ui) {
          assignDefined(ui, {
            temperature: state.session?.temperature,
            use_web: state.session?.useWeb,
            theme: state.ui.theme ? state.ui.theme === "archive" ? "dark" : "light" : undefined,
            v2_theme: state.ui.theme,
            v2_density: state.ui.density,
            v2_reduced_motion: state.ui.reducedMotion,
            v2_version: PERSIST_VERSION,
          });
        }
        if (state.character?.modelId !== undefined) ui.model_id = state.character.modelId;
        if (state.voice) {
          assignDefined(voice, {
            voice_enabled: state.voice.enabled,
            auto_tts: state.voice.autoTts,
            voice_id: state.voice.voiceId,
            tts_speed: state.voice.speed,
            tts_volume: state.voice.volume,
          });
        }
        if (Object.keys(ui).length) storage?.setItem(UI_STORAGE_KEY, JSON.stringify(ui));
        if (Object.keys(voice).length) storage?.setItem(VOICE_STORAGE_KEY, JSON.stringify(voice));
        const sessionId = state.session?.sessionId;
        if (typeof sessionId === "string" && sessionId) storage?.setItem(SESSION_STORAGE_KEY, sessionId);
        else storage?.removeItem(SESSION_STORAGE_KEY);
      } catch { /* Storage is optional. */ }
    },
    removeItem: () => {
      try {
        storage?.removeItem(UI_STORAGE_KEY);
        storage?.removeItem(VOICE_STORAGE_KEY);
        storage?.removeItem(SESSION_STORAGE_KEY);
      } catch { /* Storage is optional. */ }
    },
  };
}

function boolean(value: unknown, fallback: boolean): boolean {
  if (typeof value === "boolean") return value;
  if (value === "true" || value === 1) return true;
  if (value === "false" || value === 0) return false;
  return fallback;
}

function number(value: unknown, fallback: number, min: number, max: number): number {
  if ((typeof value !== "number" && typeof value !== "string") || (typeof value === "string" && !value.trim())) return fallback;
  const parsed = Number(value);
  return Number.isFinite(parsed) ? Math.max(min, Math.min(max, parsed)) : fallback;
}

function assignDefined(target: Record<string, unknown>, values: Record<string, unknown>) {
  for (const [key, value] of Object.entries(values)) {
    if (value !== undefined) target[key] = value;
  }
}

function sessionId(value: unknown): string | undefined {
  return typeof value === "string" && value.trim() && value.length <= 128 ? value : undefined;
}

export function normalizePersistedState(value: unknown): Partial<PersistedState> {
  if (!isRecord(value)) return {};
  const result: Partial<PersistedState> = {};
  if (isRecord(value.session)) {
    const session = value.session;
    result.session = {
      sessionId: sessionId(session.sessionId) ?? "",
      useWeb: boolean(session.useWeb, false),
      temperature: number(session.temperature, 0.85, 0, 1.5),
    } as SessionState;
  }
  if (isRecord(value.character)) {
    result.character = {
      modelId: typeof value.character.modelId === "string" && value.character.modelId
        ? value.character.modelId : "314701",
    } as CharacterState;
  }
  if (isRecord(value.voice)) {
    const voice = value.voice;
    result.voice = {
      autoTts: boolean(voice.autoTts, false),
      volume: number(voice.volume, 100, 0, 100),
      voiceId: typeof voice.voiceId === "string" ? voice.voiceId : "",
      speed: number(voice.speed, 1, 0.5, 2),
      enabled: boolean(voice.enabled, true),
    } as VoiceState;
  }
  if (isRecord(value.ui)) {
    const ui = value.ui;
    const themes = ["archive", "nightrain", "salon", "dossier"];
    const panels: ActivePanel[] = ["chat", "character", "history", "voice", "settings", null];
    result.ui = {
      theme: themes.includes(ui.theme as string) ? ui.theme as UiState["theme"] : "archive",
      density: ["compact", "standard", "roomy"].includes(ui.density as string) ? ui.density as UiState["density"] : "standard",
      reducedMotion: boolean(ui.reducedMotion, false),
      activePanel: panels.includes(ui.activePanel as ActivePanel) ? ui.activePanel as ActivePanel : null,
    };
  }
  return result;
}

export function migratePersistedState(value: unknown, version: number): Partial<PersistedState> {
  return normalizePersistedState(version >= 1 ? value : null);
}

export const persistStorage = createLegacyStorage();
