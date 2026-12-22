import { describe, expect, it } from "vitest";
import { createStreamSanitizer } from "./stream-sanitizer";
import { plainText, stripMotionDirectives } from "./utils";

function feed(chunks: string[]): { text: string; motions: string[] } {
  const sanitizer = createStreamSanitizer();
  let text = "";
  for (const chunk of chunks) text += sanitizer.push(chunk);
  text += sanitizer.flush();
  return { text, motions: sanitizer.takeMotions() };
}

describe("createStreamSanitizer", () => {
  it("passes token-leading whitespace through (English words stay apart)", () => {
    const sanitizer = createStreamSanitizer();
    expect(sanitizer.push("Hello")).toBe("Hello");
    expect(sanitizer.push(" world")).toBe(" world");
    expect(sanitizer.push("!")).toBe("!");
  });

  it("keeps indentation and whitespace-only chunks (code blocks, nested lists)", () => {
    const sanitizer = createStreamSanitizer();
    expect(sanitizer.push("\n")).toBe("\n");
    expect(sanitizer.push("    ")).toBe("    ");
    expect(sanitizer.push("return x;\n")).toBe("return x;\n");
    expect(sanitizer.push("  ")).toBe("  ");
  });

  it("never loses or alters characters when no directive is present", () => {
    const sample =
      "```python\n def f():\n     return {\"a\": 1}\n```\n\n- 一级\n  - 二级\n\nHello   world  \n";
    expect(feed([sample]).text).toBe(sample);
    expect(feed(Array.from(sample).map((ch) => ch)).text).toBe(sample);
  });

  it("strips a complete directive inside one chunk and reports the motion", () => {
    const sanitizer = createStreamSanitizer();
    expect(sanitizer.push("好的{动作：微笑}。")).toBe("好的。");
    expect(sanitizer.flush()).toBe("");
    expect(sanitizer.takeMotions()).toEqual(["微笑"]);
  });

  it("strips a directive split across chunks", () => {
    const sanitizer = createStreamSanitizer();
    expect(sanitizer.push("好的，{动")).toBe("好的，");
    expect(sanitizer.push("作：微笑}今天")).toBe("今天");
    expect(sanitizer.takeMotions()).toEqual(["微笑"]);
  });

  it("accepts the English directive spellings", () => {
    expect(feed(["{action: nod}Hi {Action: wave}there"])).toEqual({
      text: "Hi there",
      motions: ["nod", "wave"],
    });
  });

  it("releases an unclosed brace tail on flush", () => {
    const sanitizer = createStreamSanitizer();
    expect(sanitizer.push("值是 {x")).toBe("值是 ");
    expect(sanitizer.flush()).toBe("{x");
  });

  it("does not hold a brace tail that contains a line break", () => {
    expect(createStreamSanitizer().push("{\n")).toBe("{\n");
  });

  it("does not hold an over-long brace tail", () => {
    const chunk = `{${"a".repeat(200)}`;
    expect(createStreamSanitizer().push(chunk)).toBe(chunk);
  });

  it("does not hold braces that are already closed", () => {
    const chunk = "foo({ a: 1 }) 返回";
    expect(createStreamSanitizer().push(chunk)).toBe(chunk);
  });
});

describe("plainText / stripMotionDirectives", () => {
  it("plainText still normalises whitespace because it sees the whole text", () => {
    expect(plainText("Hello    world  ")).toBe("Hello world");
  });

  it("stripMotionDirectives keeps whitespace for callers that stream", () => {
    expect(stripMotionDirectives("    return").clean).toBe("    return");
  });
});
