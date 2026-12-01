import { EMOTIONS, type DoneEvent, type Emotion, type SessionStatus } from "../types/api";

export interface TurnState {
  currentReply: string;
  emotion: Emotion;
  score: number;
  followUps: string[];
  status: SessionStatus;
  error: string | null;
  completed: boolean;
}

export type TurnAction =
  | { type: "start" }
  | { type: "emotion"; emotion: unknown; score?: unknown }
  | { type: "chunk"; text: string }
  | { type: "done"; payload: DoneEvent | null }
  | { type: "error"; message: string }
  | { type: "stop" };

export const initialTurnState: TurnState = {
  currentReply: "",
  emotion: "neutral",
  score: 0,
  followUps: [],
  status: "idle",
  error: null,
  completed: false,
};

export function normalizeFollowUps(value: unknown): string[] {
  if (!Array.isArray(value)) return [];
  return [...new Set(value.filter((item): item is string => typeof item === "string").map((item) => item.trim()).filter(Boolean))];
}

function isTerminal(state: TurnState): boolean {
  return state.completed || state.status === "error";
}

export function turnReducer(state: TurnState, action: TurnAction): TurnState {
  switch (action.type) {
    case "start":
      return { ...initialTurnState, status: "preparing" };
    case "emotion": {
      if (isTerminal(state)) return state;
      const emotion = EMOTIONS.includes(action.emotion as Emotion) ? action.emotion as Emotion : "neutral";
      const rawScore = Number(action.score ?? 1);
      return { ...state, emotion, score: Number.isFinite(rawScore) ? Math.max(0, Math.min(1, rawScore)) : 0 };
    }
    case "chunk":
      if (isTerminal(state)) return state;
      return { ...state, currentReply: state.currentReply + action.text, status: "streaming" };
    case "done": {
      if (isTerminal(state)) return state;
      return {
        ...state,
        followUps: normalizeFollowUps(action.payload?.follow_ups),
        status: "idle",
        error: null,
        completed: true,
      };
    }
    case "error":
      if (isTerminal(state)) return state;
      return { ...state, status: "error", error: action.message };
    case "stop":
      if (isTerminal(state)) return state;
      return { ...state, status: "idle", error: null, completed: true };
  }
}
