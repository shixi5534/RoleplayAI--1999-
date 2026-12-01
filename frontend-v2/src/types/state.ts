import type { ChatMessage, Emotion, SessionStatus } from "./api";
import type { SceneDensity, SceneTheme } from "./scene";

export type ActivePanel = "chat" | "character" | "history" | "voice" | "settings" | null;
export type SceneStatus = "idle" | "loading" | "ready" | "error";

export interface SessionState {
  sessionId: string;
  draft: string;
  history: ChatMessage[];
  currentReply: string;
  emotion: Emotion;
  score: number;
  followUps: string[];
  status: SessionStatus;
  error: string | null;
  useWeb: boolean;
  temperature: number;
}

export interface CharacterState {
  characterId: string;
  modelId: string;
  emotion: Emotion;
  expression: string;
  motion: string;
  speaking: boolean;
}

export interface VoiceState {
  recording: boolean;
  playing: boolean;
  autoTts: boolean;
  volume: number;
  voiceId: string;
  speed: number;
  enabled: boolean;
  error: string | null;
}

export interface UiState {
  activePanel: ActivePanel;
  theme: SceneTheme;
  density: SceneDensity;
  reducedMotion: boolean;
}

export interface SceneState {
  progress: number;
  status: SceneStatus;
  error: string | null;
}

export interface AppState {
  session: SessionState;
  character: CharacterState;
  voice: VoiceState;
  ui: UiState;
  scene: SceneState;
}
