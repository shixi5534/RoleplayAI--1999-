import { create } from "zustand";
import { createJSONStorage, persist } from "zustand/middleware";
import { detectGesture } from "../domain/action-command";
import { emotionMap, normalizeEmotion, resolveEmotion } from "../domain/emotion-mapper";
import { turnReducer, type TurnAction } from "../domain/turn-reducer";
import { getActiveCharacter } from "../services/character-api";
import { clearSession, getHistory } from "../services/chat-api";
import { streamChat } from "../services/chat-stream";
import { synthesize, transcribe } from "../services/voice-api";
import { createVoicePlayer } from "../services/voice-player";
import { createVoiceRecorder } from "../services/voice-recorder";
import type { DoneEvent, Emotion } from "../types/api";
import type { ActivePanel, AppState, SceneStatus } from "../types/state";
import type { SceneDensity, SceneTheme } from "../types/scene";
import {
  PERSIST_NAME, PERSIST_VERSION, getOrCreateSessionId, migratePersistedState,
  normalizePersistedState, persistStorage,
} from "./persistence";

export const WELCOME = "（面具微微偏了偏）……来了啊。坐吧，想说什么都行，我在这儿听着。";

export interface AppActions {
  send(text?: string): Promise<void>;
  stop(): void;
  retry(): Promise<void>;
  clear(): Promise<void>;
  restore(sessionId?: string): Promise<void>;
  setDraft(draft: string): void;
  setUseWeb(useWeb: boolean): void;
  setTemperature(temperature: number): void;
  setEmotion(emotion: Emotion | string, score?: number): void;
  applyDone(payload: DoneEvent | null): void;
  setActivePanel(panel: ActivePanel): void;
  setTheme(theme: SceneTheme): void;
  setDensity(density: SceneDensity): void;
  setReducedMotion(reducedMotion: boolean): void;
  setRecording(recording: boolean): void;
  setPlaying(playing: boolean): void;
  setAutoTts(autoTts: boolean): void;
  setVolume(volume: number): void;
  setVoiceId(voiceId: string): void;
  setVoiceSpeed(speed: number): void;
  setVoiceEnabled(enabled: boolean): void;
  clearVoiceError(): void;
  setCharacterId(characterId: string): void;
  setModelId(modelId: string): void;
  startRecording(): Promise<void>;
  stopRecording(): void;
  speak(text: string): Promise<void>;
  stopSpeaking(): void;
  setSceneProgress(progress: number): void;
  setSceneStatus(status: SceneStatus, error?: string | null): void;
}

export type AppStore = AppState & AppActions;

function createInitialState(): AppState {
  return {
    session: {
      sessionId: getOrCreateSessionId(),
      draft: "",
      history: [],
      currentReply: WELCOME,
      emotion: "neutral",
      score: 0,
      followUps: [],
      status: "idle",
      error: null,
      useWeb: false,
      temperature: 0.85,
    },
    character: {
      characterId: "",
      modelId: "314701",
      emotion: "neutral",
      expression: emotionMap.default.expression,
      motion: emotionMap.default.motion,
      speaking: false,
    },
    voice: {
      recording: false,
      playing: false,
      autoTts: false,
      volume: 100,
      voiceId: "",
      speed: 1,
      enabled: true,
      error: null,
    },
    ui: { activePanel: "chat", theme: "archive", density: "standard", reducedMotion: false },
    scene: { progress: 0, status: "idle", error: null },
  };
}

let activeController: AbortController | null = null;
let operationGeneration = 0;
let turnCompleted = false;
let recorder: ReturnType<typeof createVoiceRecorder> | null = null;
let player: ReturnType<typeof createVoicePlayer> | null = null;

function commitTurn(action: TurnAction, generation?: number) {
  if (generation !== undefined && generation !== operationGeneration) return;
  const state = useAppStore.getState();
  const next = turnReducer({
    currentReply: state.session.currentReply,
    emotion: state.session.emotion,
    score: state.session.score,
    followUps: state.session.followUps,
    status: state.session.status,
    error: state.session.error,
    completed: turnCompleted,
  }, action);
  turnCompleted = next.completed;
  useAppStore.setState((current) => {
    const speaking = next.status === "streaming" || current.voice.playing;
    return {
      session: {
        ...current.session,
        currentReply: next.currentReply,
        emotion: next.emotion,
        score: next.score,
        followUps: next.followUps,
        status: next.status,
        error: next.error,
      },
      character: current.character.speaking === speaking ? current.character : { ...current.character, speaking },
    };
  });
}

function applyEmotion(emotion: unknown, score: unknown, generation?: number) {
  if (generation !== undefined && generation !== operationGeneration) return;
  commitTurn({ type: "emotion", emotion, score }, generation);
  const mapped = resolveEmotion(emotion, Number(score ?? 1));
  if (!mapped) return;
  useAppStore.setState((current) => ({
    character: {
      ...current.character,
      emotion: normalizeEmotion(emotion),
      expression: mapped.expression ?? current.character.expression,
      motion: mapped.motion ?? current.character.motion,
    },
  }));
}

function applyDone(payload: DoneEvent | null, generation?: number) {
  if (turnCompleted || generation !== undefined && generation !== operationGeneration) return;
  commitTurn({ type: "done", payload }, generation);
  if (!payload?.live2d) return;
  const live2d = payload.live2d;
  useAppStore.setState((current) => ({
    character: {
      ...current.character,
      expression: live2d.expression ?? current.character.expression,
      motion: live2d.motion ?? current.character.motion,
    },
  }));
}

async function performSend(text: string, appendUser: boolean, clearDraft: boolean) {
  const state = useAppStore.getState();
  if (state.session.status === "preparing" || state.session.status === "streaming") return;
  const message = text.trim();
  if (!message) return;
  const sessionId = state.session.sessionId || getOrCreateSessionId();
  const generation = ++operationGeneration;
  turnCompleted = false;
  const controller = new AbortController();
  activeController = controller;
  commitTurn({ type: "start" }, generation);
  const gesture = detectGesture(message);
  useAppStore.setState((current) => ({
    session: {
      ...current.session,
      sessionId,
      draft: clearDraft ? "" : current.session.draft,
      history: appendUser ? [...current.session.history, { role: "user", content: message }] : current.session.history,
    },
    character: gesture ? { ...current.character, motion: gesture } : current.character,
  }));

  try {
    const result = await streamChat({
      session_id: sessionId,
      message,
      temperature: state.session.temperature,
      use_web: state.session.useWeb,
      character_id: state.character.characterId || undefined,
    }, {
      signal: controller.signal,
      onEvent: (event) => {
        if (generation !== operationGeneration) return;
        if (event.type === "emotion") applyEmotion(event.emotion, event.score, generation);
        else if (event.type === "chunk") commitTurn({ type: "chunk", text: event.text }, generation);
        else if (event.type === "done") applyDone(event, generation);
        else if (event.type === "error") commitTurn({ type: "error", message: event.detail ?? "生成失败，请重试" }, generation);
      },
      onMotion: (motions) => {
        if (generation !== operationGeneration || !motions.length) return;
        useAppStore.setState((current) => ({ character: { ...current.character, motion: motions[motions.length - 1] } }));
      },
    });
    if (generation !== operationGeneration) return;
    if (result.stopReason === "user") commitTurn({ type: "stop" }, generation);
    else if (result.stopReason === "idle") {
      // 区分两种超时，让用户知道回复是被截断的还是服务失联（审查 P1-3）。
      commitTurn(
        { type: "error", message: "服务长时间无响应，回复已中断（已收到的部分保留）" },
        generation,
      );
    } else if (result.stopReason === "total") {
      commitTurn(
        { type: "error", message: "生成超时（已超过 10 分钟），回复已中断（已收到的部分保留）" },
        generation,
      );
    } else if (result.stopReason === "error") {
      commitTurn({ type: "error", message: "生成失败，请重试" }, generation);
    } else if (!turnCompleted) {
      applyDone(null, generation);
    }

    const reply = useAppStore.getState().session.currentReply;
    const shouldSpeak = !result.stopReason && !!reply.trim();
    if (shouldSpeak) {
      useAppStore.setState((current) => ({
        session: {
          ...current.session,
          history: [...current.session.history, { role: "assistant", content: reply }],
        },
      }));
      const voice = useAppStore.getState().voice;
      if (voice.autoTts && voice.enabled) await useAppStore.getState().speak(reply);
    }
  } catch (error) {
    if (generation === operationGeneration) {
      commitTurn({ type: "error", message: error instanceof Error ? error.message : "连接失败，请重试" }, generation);
    }
  } finally {
    if (activeController === controller) activeController = null;
  }
}

export const useAppStore = create<AppStore>()(persist((set, get) => ({
  ...createInitialState(),
  send: async (text) => {
    const draft = get().session.draft;
    await performSend(text ?? draft, true, text === undefined);
  },
  stop: () => {
    if (get().session.status === "preparing" || get().session.status === "streaming") {
      operationGeneration++;
      activeController?.abort();
      activeController = null;
      commitTurn({ type: "stop" });
    } else {
      get().stopSpeaking();
    }
  },
  retry: async () => {
    const history = get().session.history;
    for (let index = history.length - 1; index >= 0; index--) {
      if (history[index].role === "user") {
        await performSend(history[index].content, history[history.length - 1].role !== "user", false);
        return;
      }
    }
  },
  clear: async () => {
    const sessionId = get().session.sessionId;
    operationGeneration++;
    activeController?.abort();
    activeController = null;
    turnCompleted = false;
    get().stopSpeaking();
    set((current) => ({
      session: { ...current.session, sessionId: "", draft: "", history: [], currentReply: WELCOME, emotion: "neutral", score: 0, followUps: [], status: "idle", error: null },
      character: { ...current.character, emotion: "neutral", expression: emotionMap.default.expression, motion: emotionMap.default.motion, speaking: false },
    }));
    if (sessionId) {
      try { await clearSession(sessionId); } catch { /* Local clearing still succeeds offline. */ }
    }
  },
  restore: async (requestedId) => {
    const sessionId = requestedId ?? get().session.sessionId;
    if (!sessionId) return;
    const generation = operationGeneration;
    try {
      const history = await getHistory(sessionId);
      if (generation !== operationGeneration) return;
      const lastAssistant = [...history].reverse().find((message) => message.role === "assistant");
      set((current) => ({
        session: {
          ...current.session,
          sessionId,
          history,
          currentReply: lastAssistant?.content ?? WELCOME,
          emotion: "neutral",
          score: 0,
          followUps: [],
          status: "idle",
          error: null,
        },
      }));
    } catch {
      if (generation === operationGeneration && !get().session.history.length) {
        set((current) => ({ session: { ...current.session, currentReply: WELCOME, status: "idle", error: null } }));
      }
    }
  },
  setDraft: (draft) => set((current) => ({ session: { ...current.session, draft } })),
  setUseWeb: (useWeb) => set((current) => ({ session: { ...current.session, useWeb } })),
  setTemperature: (temperature) => set((current) => ({ session: { ...current.session, temperature: Math.max(0, Math.min(1.5, Number(temperature) || 0)) } })),
  setEmotion: (emotion, score = 1) => applyEmotion(emotion, score),
  applyDone: (payload) => applyDone(payload),
  setActivePanel: (activePanel) => set((current) => ({ ui: { ...current.ui, activePanel } })),
  setTheme: (theme) => set((current) => ({ ui: { ...current.ui, theme } })),
  setDensity: (density) => set((current) => ({ ui: { ...current.ui, density } })),
  setReducedMotion: (reducedMotion) => set((current) => ({ ui: { ...current.ui, reducedMotion } })),
  setRecording: (recording) => set((current) => ({ voice: { ...current.voice, recording } })),
  setPlaying: (playing) => set((current) => ({
    voice: { ...current.voice, playing },
    character: { ...current.character, speaking: playing || current.session.status === "streaming" },
  })),
  setAutoTts: (autoTts) => set((current) => ({ voice: { ...current.voice, autoTts } })),
  setVolume: (volume) => set((current) => ({ voice: { ...current.voice, volume: Math.max(0, Math.min(100, Number(volume) || 0)) } })),
  setVoiceId: (voiceId) => set((current) => ({ voice: { ...current.voice, voiceId } })),
  setVoiceSpeed: (speed) => set((current) => ({ voice: { ...current.voice, speed: Math.max(0.5, Math.min(2, Number(speed) || 1)) } })),
  setVoiceEnabled: (enabled) => set((current) => ({ voice: { ...current.voice, enabled } })),
  clearVoiceError: () => set((current) => ({ voice: { ...current.voice, error: null } })),
  setCharacterId: (characterId) => set((current) => ({ character: { ...current.character, characterId } })),
  setModelId: (modelId) => set((current) => ({ character: { ...current.character, modelId } })),
  startRecording: async () => { await recorder?.start(); },
  stopRecording: () => recorder?.stop(),
  speak: async (text) => { await player?.speak(text); },
  stopSpeaking: () => player?.stop(),
  setSceneProgress: (progress) => set((current) => ({ scene: { ...current.scene, progress: Math.max(0, Math.min(100, Number(progress) || 0)) } })),
  setSceneStatus: (status, error = null) => set((current) => ({ scene: { ...current.scene, status, error: status === "error" ? error ?? "场景加载失败" : null } })),
}), {
  name: PERSIST_NAME,
  version: PERSIST_VERSION,
  storage: createJSONStorage(() => persistStorage),
  partialize: (state) => ({
    session: {
      sessionId: state.session.sessionId,
      useWeb: state.session.useWeb,
      temperature: state.session.temperature,
    },
    character: { modelId: state.character.modelId },
    voice: {
      autoTts: state.voice.autoTts,
      volume: state.voice.volume,
      voiceId: state.voice.voiceId,
      speed: state.voice.speed,
      enabled: state.voice.enabled,
    },
    ui: state.ui,
  }),
  migrate: migratePersistedState,
  merge: (persisted, current) => {
    const restored = normalizePersistedState(persisted);
    return {
      ...current,
      session: { ...current.session, ...restored.session },
      character: { ...current.character, ...restored.character },
      voice: { ...current.voice, ...restored.voice },
      ui: { ...current.ui, ...restored.ui },
    };
  },
}));

recorder = createVoiceRecorder({
  onClip: async (chunks) => {
    const text = await transcribe(chunks);
    if (!text) return;
    useAppStore.setState((current) => {
      const draft = current.session.draft.trim();
      return { session: { ...current.session, draft: draft ? `${draft} ${text}` : text } };
    });
  },
  onStateChange: (recording) => useAppStore.getState().setRecording(recording),
  onError: (message) => useAppStore.setState((current) => ({ voice: { ...current.voice, error: message } })),
});

player = createVoicePlayer({
  tts: synthesize,
  getSettings: () => {
    const state = useAppStore.getState();
    return {
      voiceId: state.voice.voiceId,
      speed: state.voice.speed,
      volume: state.voice.volume,
      characterId: state.character.characterId,
    };
  },
  onStateChange: (playing) => useAppStore.getState().setPlaying(playing),
  onError: (message) => useAppStore.setState((current) => ({ voice: { ...current.voice, error: message } })),
});

if (typeof window !== "undefined") {
  window.addEventListener("pagehide", () => {
    recorder?.dispose();
    player?.stop();
  });
}

/**
 * 启动时把「当前激活角色」同步进 store。
 *
 * ## 为什么需要这一步（2026-12-09 修的真实缺陷）
 *
 * v2 前端从不调用 `/api/characters/*`，`character.characterId` 恒为初始值 `""`。
 * 而 `createVoicePlayer` 的 `getSettings()` 把 `characterId` 原样作为 TTS 请求的
 * `character_id` 发出。后端 `_profile_for("")` 直接返回 `(None, None)`
 * → 角色声音绑定（「无名者 · 英配克隆」，参考音频 en/08）**从未生效**。
 *
 * 用户侧表现就是「音色不对」：明明配好了克隆档案，听到的却是 Audio8 默认音色。
 * 实测同一句话：不传 character_id → 258 KB / 2.93 s；
 * 传 character_id → 213 KB / 2.41 s，音频 sha256 不同。
 *
 * 这一行同时修好了第二个症状：SSE 请求里的 `character_id` 也是从这里取的，
 * 之前同样为空，等于对话一直在用"默认角色"而不是激活角色。
 *
 * 失败不抛出：取不到就保持空值，退化成全局默认音色（与改造前一致）。
 */
export function syncActiveCharacter(): Promise<void> {
  return getActiveCharacter()
    .then((character) => {
      if (!character) return;
      useAppStore.setState((current) => ({
        character: { ...current.character, characterId: character.id },
      }));
    })
    .catch(() => {
      /* 角色同步是增强项，失败不影响对话与朗读主链路。 */
    });
}

if (typeof window !== "undefined") {
  // 不 await：角色同步与首屏渲染并行，慢一点也没关系。
  void syncActiveCharacter();
}

export function resetStoreForTests() {
  operationGeneration++;
  activeController?.abort();
  activeController = null;
  turnCompleted = false;
  useAppStore.setState(createInitialState());
}

