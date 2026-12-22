import { afterEach, describe, expect, it, vi } from "vitest";
import { ApiError, streamChat, type StreamCallbacks } from "./api";

const encoder = new TextEncoder();

function chunkEvent(text: string): string {
  return `event: chunk\ndata: ${JSON.stringify(text)}\n\n`;
}

/**
 * Fake `/chat/stream`: replays the given frames as the response body. The
 * stream honours the request's AbortSignal (so an abort rejects the pending
 * read, like a real socket) and records whether the client cancelled it.
 */
function installSse(frames: Array<string | Uint8Array>, options: { close?: boolean } = {}) {
  let cancelled = false;
  let source: ReadableStreamDefaultController<Uint8Array> | null = null;
  const stream = new ReadableStream<Uint8Array>({
    start(controller) {
      source = controller;
      for (const frame of frames) {
        controller.enqueue(typeof frame === "string" ? encoder.encode(frame) : frame);
      }
      if (options.close !== false) controller.close();
    },
    cancel() {
      cancelled = true;
    },
  });
  const fetchMock = vi.fn(async (_url: string, init?: RequestInit) => {
    init?.signal?.addEventListener("abort", () => {
      try {
        source?.error(new DOMException("Aborted", "AbortError"));
      } catch {
        /* Stream already closed. */
      }
    });
    return new Response(stream, { status: 200, headers: { "Content-Type": "text/event-stream" } });
  });
  vi.stubGlobal("fetch", fetchMock);
  return { wasCancelled: () => cancelled };
}

function collector() {
  const chunks: string[] = [];
  const motions: string[] = [];
  const done: unknown[] = [];
  const callbacks: StreamCallbacks = {
    onChunk: (text) => chunks.push(text),
    onMotion: (motion) => motions.push(motion),
    onDone: (payload) => done.push(payload),
  };
  return { callbacks, chunks, motions, done };
}

const body = { session_id: "s1", message: "hi" };

afterEach(() => {
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

describe("streamChat · text integrity", () => {
  it("keeps the whitespace between tokens (English words, indentation)", async () => {
    installSse([chunkEvent("Hello"), chunkEvent(" world"), chunkEvent("\n\n    indented code"), chunkEvent("  ")]);
    const seen = collector();
    const outcome = await streamChat(body, seen.callbacks);
    expect(outcome.fullText).toBe("Hello world\n\n    indented code  ");
    expect(seen.chunks).toEqual(["Hello", " world", "\n\n    indented code", "  "]);
  });

  it("decodes a multi-byte character split across network chunks", async () => {
    const bytes = encoder.encode(chunkEvent("你好"));
    // "你" occupies the first three bytes after the 13-byte "event: chunk\nda" prefix.
    const cut = "event: chunk\ndata: ".length + 2;
    installSse([bytes.slice(0, cut), bytes.slice(cut)]);
    const outcome = await streamChat(body, collector().callbacks);
    expect(outcome.fullText).toBe("你好");
  });

  it("emits a non-JSON chunk payload as plain text", async () => {
    installSse(["event: chunk\ndata: hello\n\n"]);
    const outcome = await streamChat(body, collector().callbacks);
    expect(outcome.fullText).toBe("hello");
  });
});

describe("streamChat · SSE framing", () => {
  it("accepts CRLF event separators and ignores comment lines", async () => {
    installSse([': keep-alive\r\n\r\nevent: chunk\r\ndata: "a"\r\n\r\n']);
    const outcome = await streamChat(body, collector().callbacks);
    expect(outcome.fullText).toBe("a");
  });

  it("consumes the final event even without a trailing blank line", async () => {
    installSse([`event: chunk\ndata: "tail"`]);
    const outcome = await streamChat(body, collector().callbacks);
    expect(outcome.fullText).toBe("tail");
  });

  it("does not drop the next event after a mixed line ending", async () => {
    installSse(['event: chunk\ndata: "a"\r\n\nevent: chunk\ndata: "b"\n\n']);
    const outcome = await streamChat(body, collector().callbacks);
    expect(outcome.fullText).toBe("ab");
  });
});

describe("streamChat · motion directives", () => {
  it("strips a directive cut in half by the tokenizer and reports it once", async () => {
    installSse([chunkEvent("好的，{动"), chunkEvent("作：微笑}。")]);
    const seen = collector();
    const outcome = await streamChat(body, seen.callbacks);
    expect(outcome.fullText).toBe("好的，。");
    expect(seen.motions).toEqual(["微笑"]);
  });

  it("releases an unfinished brace tail when the reply ends", async () => {
    installSse([chunkEvent("值是 {x"), "event: done\ndata: {}\n\n"]);
    const outcome = await streamChat(body, collector().callbacks);
    expect(outcome.fullText).toBe("值是 {x");
  });
});

describe("streamChat · termination", () => {
  it("stops reading after `done` instead of waiting for the socket to close", async () => {
    const server = installSse([chunkEvent("hi"), 'event: done\ndata: {"follow_ups":["接下来呢"]}\n\n'], {
      close: false,
    });
    const seen = collector();
    const outcome = await streamChat(body, seen.callbacks);
    expect(outcome).toMatchObject({ fullText: "hi", receivedDone: true, userAborted: false, timedOut: false });
    expect(seen.done).toEqual([{ follow_ups: ["接下来呢"] }]);
    expect(server.wasCancelled()).toBe(true);
  });

  it("rejects with the server's detail on an `error` event", async () => {
    installSse([chunkEvent("部分"), 'event: error\ndata: {"detail":"模型网关超时"}\n\n']);
    await expect(streamChat(body, collector().callbacks)).rejects.toMatchObject({
      name: "ApiError",
      message: "模型网关超时",
      status: 200,
    });
  });

  it("returns the partial reply when the visitor aborts", async () => {
    installSse([chunkEvent("部分回复")], { close: false });
    const seen = collector();
    const controller = new AbortController();
    const promise = streamChat(body, seen.callbacks, controller.signal);
    await new Promise((resolve) => setTimeout(resolve, 0));
    controller.abort();
    const outcome = await promise;
    expect(outcome).toMatchObject({ fullText: "部分回复", userAborted: true, timedOut: false, receivedDone: false });
  });

  it("flags an idle timeout when no event arrives for 90 s", async () => {
    vi.useFakeTimers();
    installSse([chunkEvent("开头")], { close: false });
    const promise = streamChat(body, collector().callbacks);
    await vi.advanceTimersByTimeAsync(90_001);
    const outcome = await promise;
    expect(outcome).toMatchObject({ fullText: "开头", timedOut: true, userAborted: false, receivedDone: false });
  });

  it("throws when the stream ends before any text or `done`", async () => {
    installSse([]);
    const failure = await streamChat(body, collector().callbacks).catch((error: unknown) => error);
    expect(failure).toBeInstanceOf(ApiError);
    expect((failure as ApiError).message).toContain("服务提前结束");
  });
});
