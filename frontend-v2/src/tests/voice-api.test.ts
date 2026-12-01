import { afterEach, describe, expect, it, vi } from "vitest";
import { synthesize, transcribe } from "../services/voice-api";
import { createVoicePlayer } from "../services/voice-player";

afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

describe("voice API", () => {
  it("uploads STT with the legacy multipart filename contract", async () => {
    const fetchImpl = vi.fn<typeof fetch>().mockResolvedValue(new Response(JSON.stringify({ text: "  你好  " }), { status: 200 }));
    await expect(transcribe([new Blob(["audio"], { type: "audio/webm" })], { fetchImpl })).resolves.toBe("你好");
    const [url, init] = fetchImpl.mock.calls[0];
    expect(url).toBe("/voice/stt");
    const file = (init?.body as FormData).get("audio") as File;
    expect(file.name).toBe("recording.webm");
  });

  it("uses mp4 for Safari recordings", async () => {
    const fetchImpl = vi.fn<typeof fetch>().mockResolvedValue(new Response(JSON.stringify({ text: "" })));
    await transcribe([new Blob(["audio"], { type: "audio/mp4" })], { fetchImpl });
    const file = (fetchImpl.mock.calls[0][1]?.body as FormData).get("audio") as File;
    expect(file.name).toBe("recording.mp4");
  });

  it("posts the existing TTS form fields and returns a blob URL", async () => {
    vi.spyOn(URL, "createObjectURL").mockReturnValue("blob:tts");
    const fetchImpl = vi.fn<typeof fetch>().mockResolvedValue(new Response(new Blob(["mp3"], { type: "audio/mpeg" })));
    const result = await synthesize({ text: "你好", voice_id: "v1", speed: 1.2, volume: 80, character_id: "char-a" }, undefined, fetchImpl);
    const [url, init] = fetchImpl.mock.calls[0];
    expect(url).toBe("/voice/tts");
    expect(Object.fromEntries((init?.body as FormData).entries())).toEqual({
      text: "你好", character_id: "char-a", voice_id: "v1", speed: "1.2", volume: "80",
    });
    expect(result.url).toBe("blob:tts");
  });

  it("reports TTS failure without entering playing state", async () => {
    const onStateChange = vi.fn();
    const onError = vi.fn();
    const player = createVoicePlayer({
      tts: vi.fn().mockRejectedValue(new Error("TTS unavailable")),
      getSettings: () => ({ voiceId: "", speed: 1, volume: 100, characterId: "" }),
      onStateChange,
      onError,
    });
    await player.speak("你好");
    expect(player.isPlaying()).toBe(false);
    expect(onStateChange).toHaveBeenCalledWith(false);
    expect(onError).toHaveBeenCalledWith("TTS unavailable");
  });

  it("cancels stale synthesis and revokes its URL after stop", async () => {
    let resolveTts: ((value: { blob: Blob; url: string }) => void) | undefined;
    const revokeUrl = vi.fn();
    const player = createVoicePlayer({
      tts: () => new Promise((resolve) => { resolveTts = resolve; }),
      getSettings: () => ({ voiceId: "", speed: 1, volume: 100, characterId: "" }),
      onStateChange: vi.fn(),
      onError: vi.fn(),
      revokeUrl,
    });
    const pending = player.speak("旧文本");
    player.stop();
    resolveTts?.({ blob: new Blob(), url: "blob:stale" });
    await pending;
    expect(revokeUrl).toHaveBeenCalledWith("blob:stale");
    expect(player.isPlaying()).toBe(false);
  });
});
