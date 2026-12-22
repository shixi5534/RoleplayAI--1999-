import { afterEach, describe, expect, it, vi } from "vitest";
import { streamChat, TOTAL_TIMEOUT_MS } from "../services/chat-stream";
import type { ChatStreamEvent } from "../types/api";
import { sseResponse } from "./helpers";

const request = { session_id: "sess-test", message: "你好", temperature: 0.85, use_web: false };

afterEach(() => {
  vi.useRealTimers();
});

describe("streamChat", () => {
  it("parses the backend contract, skips malformed chunks and ignores duplicate done", async () => {
    const text = [
      'event: emotion\r\ndata: {"emotion":"happy","score":0.9}\r\n\r\n',
      'event: chunk\r\ndata: {broken\r\n\r\n',
      'event: chunk\r\ndata: "你好{动作：b_diantou}"\r\n\r\n',
      'event: chunk\r\ndata: "，世界"\r\n\r\n',
      'event: done\r\ndata: {"follow_ups":["继续"],"live2d":{"motion":"t_weixiao"}}\r\n\r\n',
      'event: done\r\ndata: {"follow_ups":["不应覆盖"]}\r\n\r\n',
    ].join("");
    const events: ChatStreamEvent[] = [];
    const onMotion = vi.fn();
    const onMalformed = vi.fn();
    const fetchImpl = vi.fn<typeof fetch>().mockResolvedValue(sseResponse(text));
    const result = await streamChat(request, { fetchImpl, onEvent: (event) => events.push(event), onMotion, onMalformed });
    expect(result).toEqual({ fullReply: "你好，世界", sawChunk: true, stopReason: null });
    expect(events.map((event) => event.type)).toEqual(["emotion", "chunk", "chunk", "done"]);
    expect(onMotion).toHaveBeenCalledWith(["b_diantou"]);
    expect(onMalformed).toHaveBeenCalledWith("chunk");
    expect(events.at(-1)).toMatchObject({ follow_ups: ["继续"], live2d: { motion: "t_weixiao" } });
    expect(fetchImpl).toHaveBeenCalledWith("/chat/stream", expect.objectContaining({ method: "POST", body: JSON.stringify(request) }));
  });

  it("keeps partial text on an error event and treats it as terminal", async () => {
    const events: ChatStreamEvent[] = [];
    const result = await streamChat(request, {
      fetchImpl: vi.fn<typeof fetch>().mockResolvedValue(sseResponse(
        'event: chunk\ndata: "已收到"\n\nevent: error\ndata: {"detail":"模型中断"}\n\nevent: chunk\ndata: "丢弃"\n\n',
      )),
      onEvent: (event) => events.push(event),
    });
    expect(result.stopReason).toBe("error");
    expect(result.fullReply).toBe("已收到");
    expect(events).toEqual([{ type: "chunk", text: "已收到" }, { type: "error", detail: "模型中断" }]);
  });

  it("aborts after 60 seconds without data", async () => {
    vi.useFakeTimers();
    const fetchImpl = vi.fn<typeof fetch>().mockImplementation((_url, init) => new Promise<Response>((_resolve, reject) => {
      init?.signal?.addEventListener("abort", () => reject(new DOMException("Aborted", "AbortError")));
    }));
    const pending = streamChat(request, { fetchImpl });
    await vi.advanceTimersByTimeAsync(60_000);
    await expect(pending).resolves.toMatchObject({ stopReason: "idle" });
  });

  it("does NOT abort at 120s while heartbeat bytes keep arriving (审查 P1-3)", async () => {
    // 旧行为：120 秒整次超时会把本地小模型的长回复拦腰截断。
    // 新行为：只要还有数据就继续等；真正的保护是 60s 空闲超时。
    vi.useFakeTimers();
    const fetchImpl = vi.fn<typeof fetch>().mockImplementation((_url, init) => Promise.resolve(new Response(
      new ReadableStream<Uint8Array>({
        start(controller) {
          const timer = setInterval(() => controller.enqueue(new TextEncoder().encode(": ping\n\n")), 1_000);
          init?.signal?.addEventListener("abort", () => {
            clearInterval(timer);
            controller.error(new DOMException("Aborted", "AbortError"));
          });
        },
      }),
    )));
    const pending = streamChat(request, { fetchImpl });
    let settled = false;
    void pending.then(() => { settled = true; });

    // 跨过旧的 120s 阈值：不应中断
    await vi.advanceTimersByTimeAsync(180_000);
    expect(settled).toBe(false);

    // 继续到新的兜底阈值（10 分钟）才以 total 结束
    await vi.advanceTimersByTimeAsync(TOTAL_TIMEOUT_MS - 180_000);
    await expect(pending).resolves.toMatchObject({ stopReason: "total" });
  });

  it("distinguishes a user abort", async () => {
    const controller = new AbortController();
    const fetchImpl = vi.fn<typeof fetch>().mockImplementation((_url, init) => new Promise<Response>((_resolve, reject) => {
      init?.signal?.addEventListener("abort", () => reject(new DOMException("Aborted", "AbortError")));
    }));
    const pending = streamChat(request, { fetchImpl, signal: controller.signal });
    controller.abort();
    await expect(pending).resolves.toMatchObject({ stopReason: "user" });
  });

  it("surfaces backend HTTP error details", async () => {
    const fetchImpl = vi.fn<typeof fetch>().mockResolvedValue(new Response(JSON.stringify({ detail: "消息过长" }), { status: 400 }));
    await expect(streamChat(request, { fetchImpl })).rejects.toThrow("消息过长");
  });
});
