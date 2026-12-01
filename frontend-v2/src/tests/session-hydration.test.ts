import { describe, expect, it } from "vitest";
import { normalizeHistory } from "../domain/session-hydration";

describe("history normalization", () => {
  it("accepts only backend user/assistant string messages", () => {
    expect(normalizeHistory({ history: [
      { role: "user", content: " 你好 " },
      { role: "assistant", content: "听见了" },
      { role: "system", content: "忽略" },
      { role: "assistant", content: 42 },
      { role: "user", content: "   " },
      null,
      "bad",
    ] })).toEqual([
      { role: "user", content: "你好" },
      { role: "assistant", content: "听见了" },
    ]);
  });

  it("removes assistant action commands from restored display text", () => {
    expect(normalizeHistory({ history: [
      { role: "assistant", content: "欢迎{动作：b_diantou}\n回来" },
      { role: "user", content: "{动作：字面文本}" },
    ] })).toEqual([
      { role: "assistant", content: "欢迎\n回来" },
      { role: "user", content: "{动作：字面文本}" },
    ]);
  });

  it("falls back safely for malformed payloads", () => {
    expect(normalizeHistory(null)).toEqual([]);
    expect(normalizeHistory({ history: {} })).toEqual([]);
    expect(normalizeHistory({ history: "bad" })).toEqual([]);
  });
});
