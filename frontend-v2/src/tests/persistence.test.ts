import { describe, expect, it } from "vitest";
import {
  KNOWLEDGE_STORAGE_KEY, PERSIST_NAME, PERSIST_VERSION, SESSION_STORAGE_KEY, UI_STORAGE_KEY, VOICE_STORAGE_KEY,
  createLegacyStorage, createSafeJsonStorage, migratePersistedState, normalizePersistedState,
} from "../state/persistence";
import { MemoryStorage } from "./helpers";

describe("persistence migration", () => {
  it("reads flat legacy settings as version 1 and normalizes invalid values", () => {
    const memory = new MemoryStorage();
    memory.setItem(UI_STORAGE_KEY, JSON.stringify({ temperature: "bad", theme: "light", model_id: "314702", zoom: 1.2 }));
    memory.setItem(VOICE_STORAGE_KEY, JSON.stringify({ auto_tts: "true", tts_volume: "44", tts_speed: "1.4", voice_id: "voice-a" }));
    memory.setItem(SESSION_STORAGE_KEY, "sess-legacy");
    const storage = createLegacyStorage(memory);
    const envelope = JSON.parse(storage.getItem(PERSIST_NAME) as string) as { state: unknown; version: number };
    expect(envelope.version).toBe(1);
    const migrated = migratePersistedState(envelope.state, envelope.version);
    expect(migrated).toMatchObject({
      session: { sessionId: "sess-legacy", temperature: 0.85 },
      character: { modelId: "314702" },
      voice: { autoTts: true, volume: 44, speed: 1.4, voiceId: "voice-a" },
      ui: { theme: "dossier" },
    });
  });

  it("writes back to legacy keys without erasing old frontend, pet or knowledge fields", () => {
    const memory = new MemoryStorage();
    memory.setItem(UI_STORAGE_KEY, JSON.stringify({ emotion_threshold: 0.4, typing_speed: 7, model_offset: { x: 3 }, custom: "keep" }));
    memory.setItem(VOICE_STORAGE_KEY, JSON.stringify({ pet_only: true }));
    memory.setItem(KNOWLEDGE_STORAGE_KEY, JSON.stringify({ namespace: "archive", active_channel: "books" }));
    const storage = createLegacyStorage(memory);
    storage.setItem(PERSIST_NAME, JSON.stringify({
      version: PERSIST_VERSION,
      state: {
        session: { sessionId: "sess-new", useWeb: true, temperature: 1.2 },
        character: { modelId: "314704" },
        voice: { autoTts: true, volume: 55, voiceId: "voice-b", speed: 1.1, enabled: false },
        ui: { theme: "archive", density: "compact", reducedMotion: true, activePanel: null },
      },
    }));
    expect(JSON.parse(memory.getItem(UI_STORAGE_KEY)!)).toEqual({
      emotion_threshold: 0.4, typing_speed: 7, model_offset: { x: 3 }, custom: "keep",
      temperature: 1.2, use_web: true, theme: "dark", v2_theme: "archive", v2_density: "compact",
      v2_reduced_motion: true, v2_version: 2, model_id: "314704",
    });
    expect(JSON.parse(memory.getItem(VOICE_STORAGE_KEY)!)).toEqual({
      pet_only: true, voice_enabled: false, auto_tts: true, voice_id: "voice-b", tts_speed: 1.1, tts_volume: 55,
    });
    expect(JSON.parse(memory.getItem(KNOWLEDGE_STORAGE_KEY)!)).toEqual({ namespace: "archive", active_channel: "books" });
    expect(memory.getItem(SESSION_STORAGE_KEY)).toBe("sess-new");
    expect(JSON.parse(storage.getItem(PERSIST_NAME) as string).version).toBe(2);
  });

  it("treats corrupt JSON and inaccessible storage as empty", () => {
    const memory = new MemoryStorage();
    memory.setItem(UI_STORAGE_KEY, "{broken");
    expect(createLegacyStorage(memory).getItem(PERSIST_NAME)).toBeNull();
    const inaccessible = {
      getItem: () => { throw new Error("denied"); },
      setItem: () => { throw new Error("denied"); },
      removeItem: () => { throw new Error("denied"); },
    };
    const safe = createSafeJsonStorage(inaccessible);
    expect(safe.getItem("key")).toBeNull();
    expect(() => safe.setItem("key", "{}" )).not.toThrow();
    expect(() => safe.removeItem("key")).not.toThrow();
    expect(normalizePersistedState(null)).toEqual({});
    expect(normalizePersistedState({ session: { temperature: null }, voice: { volume: null, speed: null } })).toMatchObject({
      session: { temperature: 0.85 }, voice: { volume: 100, speed: 1 },
    });
  });

  it("clamps migrated numeric settings and rejects unknown enums", () => {
    const result = normalizePersistedState({
      session: { temperature: 99, useWeb: "yes" },
      voice: { volume: -10, speed: 8 },
      ui: { theme: "unknown", density: "unknown", activePanel: "unknown" },
    });
    expect(result).toMatchObject({
      session: { temperature: 1.5, useWeb: false },
      voice: { volume: 0, speed: 2 },
      ui: { theme: "archive", density: "standard", activePanel: null },
    });
  });
});
