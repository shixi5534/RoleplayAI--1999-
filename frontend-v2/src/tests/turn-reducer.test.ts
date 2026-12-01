import { describe, expect, it } from "vitest";
import { initialTurnState, turnReducer } from "../domain/turn-reducer";

describe("turnReducer", () => {
  it("moves through preparing, streaming and done", () => {
    let state = turnReducer(initialTurnState, { type: "start" });
    expect(state.status).toBe("preparing");
    state = turnReducer(state, { type: "emotion", emotion: "love", score: 0.8 });
    state = turnReducer(state, { type: "chunk", text: "第一段" });
    state = turnReducer(state, { type: "chunk", text: "第二段" });
    state = turnReducer(state, { type: "done", payload: { type: "done", follow_ups: ["继续", "继续", 3] } });
    expect(state).toMatchObject({ status: "idle", currentReply: "第一段第二段", emotion: "love", score: 0.8, followUps: ["继续"], completed: true });
  });

  it("preserves received text on failure and rejects late chunks", () => {
    let state = turnReducer(initialTurnState, { type: "start" });
    state = turnReducer(state, { type: "chunk", text: "半截回复" });
    state = turnReducer(state, { type: "error", message: "断流" });
    state = turnReducer(state, { type: "chunk", text: "迟到内容" });
    expect(state).toMatchObject({ status: "error", error: "断流", currentReply: "半截回复" });
  });

  it("ignores duplicate done and post-done chunks", () => {
    let state = turnReducer(initialTurnState, { type: "start" });
    state = turnReducer(state, { type: "chunk", text: "完整" });
    state = turnReducer(state, { type: "done", payload: { type: "done", follow_ups: ["第一组"] } });
    state = turnReducer(state, { type: "done", payload: { type: "done", follow_ups: ["第二组"] } });
    state = turnReducer(state, { type: "chunk", text: "多余" });
    expect(state).toMatchObject({ currentReply: "完整", followUps: ["第一组"], completed: true });
  });

  it("normalizes unknown emotions and invalid scores", () => {
    const state = turnReducer(initialTurnState, { type: "emotion", emotion: "unknown", score: Number.NaN });
    expect(state).toMatchObject({ emotion: "neutral", score: 0 });
  });
});
