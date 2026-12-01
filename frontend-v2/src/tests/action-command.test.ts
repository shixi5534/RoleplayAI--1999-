import { describe, expect, it } from "vitest";
import { detectGesture, parseActionCommands } from "../domain/action-command";

describe("action commands", () => {
  it("strips Chinese, English and full-width commands without removing newlines", () => {
    const result = parseActionCommands("第一行{动作：b_diantou}\n第二行 {action:t_weixiao} 结尾{Action： b_yaotou}");
    expect(result).toEqual({ motions: ["b_diantou", "t_weixiao", "b_yaotou"], clean: "第一行\n第二行 结尾" });
  });

  it("preserves standalone streamed newlines and ignores incomplete commands", () => {
    expect(parseActionCommands("\n")).toEqual({ motions: [], clean: "\n" });
    expect(parseActionCommands("{动作：b_diantou")).toEqual({ motions: [], clean: "{动作：b_diantou" });
    expect(parseActionCommands(null)).toEqual({ motions: [], clean: "" });
  });

  it("detects legacy user gestures", () => {
    expect(detectGesture("真的很谢谢你")).toBe("b_diantou");
    expect(detectGesture("晚安")).toBe("b_shanzi");
    expect(detectGesture("没有关键词")).toBeNull();
  });
});
