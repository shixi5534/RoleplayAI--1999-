import { describe, expect, it } from "vitest";
import { createSSEParser, type SSEEvent } from "../services/sse-parser";

describe("createSSEParser", () => {
  it("handles CRLF, split blocks, comments, multiline data and block-local event names", () => {
    const events: SSEEvent[] = [];
    const parser = createSSEParser((event) => events.push(event));
    parser.feed(": heartbeat\r\nevent: emotion\r\ndata: {\"emotion\":\"happy\"}\r\n\r\nevent: chunk\r\ndata: \"你");
    parser.feed("好\"\r\n\r\ndata: {\"score\":1}\r\n\r\nevent: done\r\ndata: {\"follow_ups\":[\r\ndata: \"继续\"]}\r\n\r\n");
    expect(events).toEqual([
      { event: "emotion", data: "{\"emotion\":\"happy\"}" },
      { event: "chunk", data: "\"你好\"" },
      { event: "message", data: "{\"score\":1}" },
      { event: "done", data: "{\"follow_ups\":[\n\"继续\"]}" },
    ]);
  });

  it("flushes a final unterminated block", () => {
    const events: SSEEvent[] = [];
    const parser = createSSEParser((event) => events.push(event));
    parser.feed("event: done\ndata: {}");
    parser.finish();
    expect(events).toEqual([{ event: "done", data: "{}" }]);
  });
});
