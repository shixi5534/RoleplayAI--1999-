import emotionMapJson from "../../../frontend/assets/live2d/emotion_map.json";
import { EMOTIONS, type Emotion, type Live2DPayload } from "../types/api";

interface EmotionEntry {
  expression: string;
  motion: string;
  priority: number;
}

export interface EmotionMap {
  version: string;
  emotions: Record<string, EmotionEntry>;
  default: EmotionEntry;
  scoreThreshold: number;
}

const PARENT: Record<string, Emotion> = {
  love: "happy", grateful: "happy", excited: "happy",
  disappointed: "sad", lonely: "sad",
  embarrassed: "anxious", confused: "anxious", sleepy: "neutral",
};

function isRecord(value: unknown): value is Record<string, unknown> {
  return !!value && typeof value === "object" && !Array.isArray(value);
}

function parseEntry(value: unknown): EmotionEntry | null {
  if (!isRecord(value) || typeof value.expression !== "string" || typeof value.motion !== "string") return null;
  const priority = Number(value.priority ?? 1);
  return {
    expression: value.expression,
    motion: value.motion,
    priority: Number.isFinite(priority) ? priority : 1,
  };
}

export function normalizeEmotionMap(value: unknown): EmotionMap {
  if (!isRecord(value) || !isRecord(value.emotions)) throw new Error("Invalid emotion map");
  const fallback = parseEntry(value.default);
  if (!fallback) throw new Error("Invalid emotion map default");
  const emotions: Record<string, EmotionEntry> = {};
  for (const [key, entry] of Object.entries(value.emotions)) {
    const parsed = parseEntry(entry);
    if (parsed) emotions[key] = parsed;
  }
  const threshold = Number(value.score_threshold ?? 0.3);
  return {
    version: typeof value.version === "string" ? value.version : "1",
    emotions,
    default: fallback,
    scoreThreshold: Number.isFinite(threshold) ? Math.max(0, Math.min(1, threshold)) : 0.3,
  };
}

export const emotionMap = normalizeEmotionMap(emotionMapJson);

export function normalizeEmotion(value: unknown): Emotion {
  return EMOTIONS.includes(value as Emotion) ? value as Emotion : "neutral";
}

export function resolveEmotion(emotion: unknown, score = 1, map = emotionMap): Live2DPayload | null {
  const numericScore = Number(score);
  const safeScore = Number.isFinite(numericScore) ? numericScore : 0;
  if (safeScore < map.scoreThreshold) return null;
  const key = typeof emotion === "string" ? emotion : "neutral";
  const entry = map.emotions[key] || map.emotions[PARENT[key]] || map.default;
  return { expression: entry.expression, motion: entry.motion, priority: entry.priority };
}
