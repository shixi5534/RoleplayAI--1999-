import { request } from "./http-client";

export interface TranscribeOptions {
  signal?: AbortSignal;
  fetchImpl?: typeof fetch;
}

export async function transcribe(chunks: Blob[], options: TranscribeOptions = {}): Promise<string> {
  const blob = new Blob(chunks, { type: chunks[0]?.type || "audio/webm" });
  const form = new FormData();
  const extension = blob.type.includes("mp4") ? "mp4" : "webm";
  form.append("audio", blob, `recording.${extension}`);
  const response = await request("/voice/stt", {
    method: "POST",
    body: form,
    raw: true,
    timeoutMs: 60_000,
    signal: options.signal,
    fetchImpl: options.fetchImpl,
  });
  const payload = await response.json() as { text?: unknown };
  return typeof payload.text === "string" ? payload.text.trim() : "";
}

export interface TtsRequest {
  text: string;
  voice_id?: string;
  speed?: number;
  volume?: number;
  character_id?: string;
}

export async function synthesize(payload: TtsRequest, signal?: AbortSignal, fetchImpl?: typeof fetch): Promise<{ blob: Blob; url: string }> {
  const form = new FormData();
  form.append("text", payload.text);
  if (payload.character_id) form.append("character_id", payload.character_id);
  if (payload.voice_id) form.append("voice_id", payload.voice_id);
  if (payload.speed != null) form.append("speed", String(payload.speed));
  form.append("volume", String(payload.volume ?? 100));
  const response = await request("/voice/tts", {
    method: "POST",
    body: form,
    raw: true,
    timeoutMs: 60_000,
    signal,
    fetchImpl,
  });
  const blob = await response.blob();
  return { blob, url: URL.createObjectURL(blob) };
}
