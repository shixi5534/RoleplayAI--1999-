export const EMOTIONS = [
  "happy", "sad", "angry", "anxious", "surprise", "fear", "neutral",
  "love", "grateful", "excited", "disappointed", "lonely", "embarrassed", "confused", "sleepy",
] as const;

export type Emotion = (typeof EMOTIONS)[number];
export type MessageRole = "user" | "assistant";
export type SessionStatus = "idle" | "preparing" | "streaming" | "error";

export interface ChatMessage {
  role: MessageRole;
  content: string;
}

export interface LLMOverride {
  provider?: "mock" | "openai" | "deepseek" | "ollama";
  model?: string;
  base_url?: string;
  api_key?: string;
  timeout?: number;
}

export interface ChatRequest {
  session_id: string;
  message: string;
  temperature?: number;
  use_web?: boolean;
  character_id?: string;
  llm?: LLMOverride;
}

export interface EmotionEvent {
  type: "emotion";
  emotion: string;
  score: number;
}

export interface Live2DPayload {
  model_id?: string | null;
  expression?: string | null;
  motion?: string | null;
  priority?: number | null;
}

export interface DoneEvent {
  type: "done";
  follow_ups?: unknown;
  live2d?: Live2DPayload | null;
}

export interface ErrorEvent {
  type: "error";
  detail?: string;
}

export interface ChunkEvent {
  type: "chunk";
  text: string;
}

export type ChatStreamEvent = EmotionEvent | ChunkEvent | DoneEvent | ErrorEvent;

export interface VoiceSettings {
  voiceId: string;
  speed: number;
  volume: number;
  characterId: string;
}
