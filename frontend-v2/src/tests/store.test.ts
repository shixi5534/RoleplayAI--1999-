import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { resetStoreForTests, useAppStore, WELCOME } from "../state/use-app-store";
import { selectCharacter, selectCurrentReply } from "../state/selectors";
import { sseResponse } from "./helpers";

beforeEach(() => {
  resetStoreForTests();
});

afterEach(() => {
  resetStoreForTests();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

describe("useAppStore", () => {
  it("orchestrates emotion, clean chunks, done, history and non-blocking TTS failure", async () => {
    useAppStore.setState((state) => ({ voice: { ...state.voice, autoTts: true } }));
    const fetchImpl = vi.fn<typeof fetch>().mockImplementation((url) => {
      if (url === "/chat/stream") return Promise.resolve(sseResponse(
        'event: emotion\ndata: {"emotion":"happy","score":0.9}\n\n'
        + 'event: chunk\ndata: "你好{动作：b_diantou}"\n\n'
        + 'event: done\ndata: {"follow_ups":["继续"],"live2d":{"motion":"t_weixiao"}}\n\n',
      ));
      return Promise.resolve(new Response(JSON.stringify({ detail: "TTS unavailable" }), { status: 503 }));
    });
    vi.stubGlobal("fetch", fetchImpl);
    await useAppStore.getState().send("测试");
    const state = useAppStore.getState();
    expect(state.session).toMatchObject({
      draft: "", currentReply: "你好", emotion: "happy", score: 0.9, followUps: ["继续"], status: "idle", error: null,
      history: [{ role: "user", content: "测试" }, { role: "assistant", content: "你好" }],
    });
    expect(state.character).toMatchObject({ emotion: "happy", motion: "t_weixiao", speaking: false });
    expect(state.voice).toMatchObject({ playing: false, error: "TTS unavailable" });
    expect(fetchImpl.mock.calls.map(([url]) => url)).toEqual(["/chat/stream", "/voice/tts"]);
  });

  it("distinguishes stop from failure and preserves an already received reply", async () => {
    const fetchImpl = vi.fn<typeof fetch>().mockImplementation((_url, init) => new Promise<Response>((_resolve, reject) => {
      init?.signal?.addEventListener("abort", () => reject(new DOMException("Aborted", "AbortError")));
    }));
    vi.stubGlobal("fetch", fetchImpl);
    const pending = useAppStore.getState().send("停止我");
    expect(useAppStore.getState().session.status).toBe("preparing");
    useAppStore.getState().stop();
    await pending;
    expect(useAppStore.getState().session).toMatchObject({ status: "idle", error: null });
  });

  it("keeps partial text on network failure and retries without duplicating the user turn", async () => {
    let attempt = 0;
    const fetchImpl = vi.fn<typeof fetch>().mockImplementation(() => {
      attempt++;
      if (attempt === 1) return Promise.resolve(new Response(new ReadableStream<Uint8Array>({
        start(controller) {
          controller.enqueue(new TextEncoder().encode('event: chunk\ndata: "半截回复"\n\n'));
          setTimeout(() => controller.error(new TypeError("network lost")), 0);
        },
      })));
      return Promise.resolve(sseResponse('event: chunk\ndata: "完整回复"\n\nevent: done\ndata: {}\n\n'));
    });
    vi.stubGlobal("fetch", fetchImpl);
    await useAppStore.getState().send("重试这条");
    expect(useAppStore.getState().session).toMatchObject({ status: "error", currentReply: "半截回复" });
    await useAppStore.getState().retry();
    expect(useAppStore.getState().session).toMatchObject({
      status: "idle", error: null, currentReply: "完整回复",
      history: [{ role: "user", content: "重试这条" }, { role: "assistant", content: "完整回复" }],
    });
  });

  it("restores backend history but does not overwrite a send that wins the race", async () => {
    let resolveHistory: ((response: Response) => void) | undefined;
    const fetchImpl = vi.fn<typeof fetch>().mockImplementation((url) => {
      if (String(url).endsWith("/history")) return new Promise<Response>((resolve) => { resolveHistory = resolve; });
      return Promise.resolve(sseResponse('event: chunk\ndata: "新回复"\n\nevent: done\ndata: {}\n\n'));
    });
    vi.stubGlobal("fetch", fetchImpl);
    const restoring = useAppStore.getState().restore();
    await useAppStore.getState().send("新消息");
    resolveHistory?.(new Response(JSON.stringify({ history: [{ role: "assistant", content: "旧回复" }] })));
    await restoring;
    expect(useAppStore.getState().session.currentReply).toBe("新回复");
    expect(useAppStore.getState().session.history).toEqual([
      { role: "user", content: "新消息" }, { role: "assistant", content: "新回复" },
    ]);
  });

  it("clears local state and calls the existing clear endpoint even offline", async () => {
    const sessionId = useAppStore.getState().session.sessionId;
    const fetchImpl = vi.fn<typeof fetch>().mockRejectedValue(new TypeError("offline"));
    vi.stubGlobal("fetch", fetchImpl);
    await useAppStore.getState().clear();
    expect(fetchImpl).toHaveBeenCalledWith("/chat/clear", expect.objectContaining({ body: JSON.stringify({ session_id: sessionId }) }));
    expect(useAppStore.getState().session).toMatchObject({ sessionId: "", history: [], currentReply: WELCOME, status: "idle" });
  });

  it("keeps the character slice reference stable when only subtitles change", () => {
    const character = selectCharacter(useAppStore.getState());
    useAppStore.getState().setDraft("字幕输入");
    expect(selectCharacter(useAppStore.getState())).toBe(character);
    expect(selectCurrentReply(useAppStore.getState())).toBe(WELCOME);
  });

  it("keeps Live2D selectors stable across subsequent subtitle chunks", async () => {
    let streamController: ReadableStreamDefaultController<Uint8Array> | undefined;
    vi.stubGlobal("fetch", vi.fn<typeof fetch>().mockResolvedValue(new Response(new ReadableStream<Uint8Array>({
      start(controller) { streamController = controller; },
    }))));
    const pending = useAppStore.getState().send("流式测试");
    await vi.waitFor(() => expect(streamController).toBeDefined());
    streamController!.enqueue(new TextEncoder().encode('event: chunk\ndata: "第一段"\n\n'));
    await vi.waitFor(() => expect(useAppStore.getState().session.currentReply).toBe("第一段"));
    const character = selectCharacter(useAppStore.getState());
    streamController!.enqueue(new TextEncoder().encode('event: chunk\ndata: "第二段"\n\n'));
    await vi.waitFor(() => expect(useAppStore.getState().session.currentReply).toBe("第一段第二段"));
    expect(selectCharacter(useAppStore.getState())).toBe(character);
    streamController!.enqueue(new TextEncoder().encode('event: done\ndata: {}\n\n'));
    streamController!.close();
    await pending;
  });

  it("writes STT results into the draft", async () => {
    class FakeMediaRecorder {
      static isTypeSupported() { return true; }
      state = "inactive";
      ondataavailable: ((event: { data: Blob }) => void) | null = null;
      onstop: (() => void) | null = null;
      start() { this.state = "recording"; }
      stop() {
        this.state = "inactive";
        this.ondataavailable?.({ data: new Blob(["audio"], { type: "audio/webm" }) });
        this.onstop?.();
      }
    }
    vi.stubGlobal("MediaRecorder", FakeMediaRecorder);
    vi.stubGlobal("navigator", { mediaDevices: { getUserMedia: vi.fn().mockResolvedValue({ getTracks: () => [{ stop: vi.fn() }] }) } });
    vi.stubGlobal("fetch", vi.fn<typeof fetch>().mockResolvedValue(new Response(JSON.stringify({ text: "语音内容" }))));
    useAppStore.getState().setDraft("已有");
    let now = 1_000;
    const dateSpy = vi.spyOn(Date, "now").mockImplementation(() => now);
    await useAppStore.getState().startRecording();
    expect(useAppStore.getState().voice.recording).toBe(true);
    now += 400;
    useAppStore.getState().stopRecording();
    dateSpy.mockRestore();
    await vi.waitFor(() => expect(useAppStore.getState().session.draft).toBe("已有 语音内容"));
    expect(useAppStore.getState().voice.recording).toBe(false);
  });
});
