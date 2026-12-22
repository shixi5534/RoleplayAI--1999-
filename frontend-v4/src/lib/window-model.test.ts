import { describe, expect, it } from "vitest";
import { buildDanmaku, CHAT_MODES, focusIndex, itemScale, splitDanmaku, wheelStepper } from "./window-model";
import type { Message } from "../types";

describe("splitDanmaku · 一句话是一弹", () => {
  it("按句末标点断句，保留收尾引号，去掉 Markdown 记号", () => {
    expect(splitDanmaku("**早上好。**她抬眼*看了看窗外*，说：「今天有雾。」", false)).toEqual([
      "早上好。",
      "她抬眼看了看窗外，说：「今天有雾。」",
    ]);
  });

  it("流式中半句还短就先不弹；写完或够长才亮成正在写的一弹", () => {
    expect(splitDanmaku("第一句已经写完。第二句还", true)).toEqual(["第一句已经写完。"]);
    expect(splitDanmaku("第一句已经写完。第二句还", false)).toEqual(["第一句已经写完。", "第二句还"]);
    expect(splitDanmaku("第一句已经写完。第二句已经写得足够长了但没有标点", true)).toEqual([
      "第一句已经写完。",
      "第二句已经写得足够长了但没有标点",
    ]);
  });

  it("超过上限的句子硬切；省略号和「。」」不会断在引号外", () => {
    const pieces = splitDanmaku("这".repeat(80) + "。", false);
    expect(pieces.length).toBeGreaterThanOrEqual(3);
    expect(pieces.every((p) => p.length <= 34)).toBe(true);
    expect(splitDanmaku("她说：「等等……」然后又笑了。", false)).toEqual(["她说：「等等……」", "然后又笑了。"]);
  });

  it("换行也断句；空串返回空", () => {
    expect(splitDanmaku("第一行\n第二行", false)).toEqual(["第一行", "第二行"]);
    expect(splitDanmaku("   ", false)).toEqual([]);
  });
});

describe("buildDanmaku · 会话到弹幕流", () => {
  const msg = (id: string, role: "user" | "assistant", content: string, extra: Partial<Message> = {}): Message => ({
    id,
    role,
    content,
    createdAt: 1,
    ...extra,
  });

  it("跳过报错消息与纯空白，保留问候", () => {
    const items = buildDanmaku([
      msg("g", "assistant", "你好。", { greeting: true }),
      msg("e", "assistant", "坏了", { error: "x" }),
      msg("u", "user", "   "),
      msg("a", "assistant", "这一句已经完整。下一句也写完了。"),
    ]);
    expect(items.map((i) => i.text)).toEqual(["你好。", "这一句已经完整。", "下一句也写完了。"]);
    expect(items.every((i) => i.messageId !== "e")).toBe(true);
  });

  it("流式中最后一弹带 live 标记；完成后不再 live", () => {
    const streaming = buildDanmaku([msg("a", "assistant", "写完了。还在写", { pending: true })]);
    expect(streaming.length).toBe(1);
    expect(streaming[0].live).toBe(true);
    const done = buildDanmaku([msg("a", "assistant", "写完了。写完了。")]);
    expect(done.length).toBe(2);
    expect(done.every((i) => !i.live)).toBe(true);
  });

  it("key 稳定：前面句子不因为追加而变", () => {
    const before = buildDanmaku([msg("a", "assistant", "第一句。", { pending: true })]);
    const after = buildDanmaku([msg("a", "assistant", "第一句。第二句完整的。", { pending: true })]);
    expect(after[0].key).toBe(before[0].key);
  });

  it("三种形态都有中文名", () => {
    expect(CHAT_MODES.map((m) => m.label)).toEqual(["弹幕", "书页", "打字机"]);
  });
});

describe("抽屉滚动与放大", () => {
  it("轻滑不动，越过阈值才走一格", () => {
    expect(wheelStepper(2, 6, 20, 48)).toEqual({ index: 2, moved: 0 });
    expect(wheelStepper(2, 6, 50, 48)).toEqual({ index: 3, moved: 1 });
    expect(wheelStepper(2, 6, -50, 48)).toEqual({ index: 1, moved: -1 });
  });

  it("快速连滚封顶 maxStep，并且不越界", () => {
    expect(wheelStepper(0, 6, 500, 48, 3)).toEqual({ index: 3, moved: 3 });
    expect(wheelStepper(5, 6, 200, 48, 3)).toEqual({ index: 5, moved: 0 });
    expect(wheelStepper(1, 6, -400, 48, 3)).toEqual({ index: 0, moved: -1 });
    expect(wheelStepper(0, 0, 100)).toEqual({ index: 0, moved: 0 });
  });

  it("点同一条目再点一次取消放大；放大项 1、其余变小", () => {
    expect(focusIndex(null, 3)).toBe(3);
    expect(focusIndex(3, 3)).toBeNull();
    expect(focusIndex(3, 1)).toBe(1);
    expect(itemScale(2, 2)).toBe(1);
    expect(itemScale(1, 2)).toBeLessThan(1);
    expect(itemScale(1, null)).toBe(1);
  });
});
