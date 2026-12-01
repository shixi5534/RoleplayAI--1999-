import type { VoiceSettings } from "../types/api";
import type { TtsRequest } from "./voice-api";

interface AudioLike {
  volume: number;
  onended: (() => void) | null;
  onerror: ((event: unknown) => void) | null;
  play(): Promise<void>;
  pause(): void;
}

interface PlayerOptions {
  tts: (payload: TtsRequest, signal?: AbortSignal) => Promise<{ blob: Blob; url: string }>;
  getSettings: () => VoiceSettings;
  onStateChange: (playing: boolean) => void;
  onError: (message: string) => void;
  createAudio?: (url: string) => AudioLike;
  revokeUrl?: (url: string) => void;
}

export function createVoicePlayer(options: PlayerOptions) {
  let current: { audio: AudioLike; url: string; controller: AbortController } | null = null;
  let generation = 0;
  const createAudio = options.createAudio ?? ((url) => new Audio(url) as unknown as AudioLike);
  const revokeUrl = options.revokeUrl ?? ((url) => URL.revokeObjectURL(url));

  function release() {
    if (!current) return;
    const item = current;
    current = null;
    item.audio.onended = null;
    item.audio.onerror = null;
    try { item.audio.pause(); } catch { /* Already released by the browser. */ }
    revokeUrl(item.url);
  }

  async function speak(text: string) {
    if (!text.trim()) return;
    const currentGeneration = ++generation;
    release();
    options.onStateChange(false);
    const settings = options.getSettings();
    const controller = new AbortController();
    try {
      const { url } = await options.tts({
        text,
        voice_id: settings.voiceId,
        speed: settings.speed,
        volume: settings.volume,
        character_id: settings.characterId,
      }, controller.signal);
      if (currentGeneration !== generation) {
        revokeUrl(url);
        return;
      }
      const audio = createAudio(url);
      audio.volume = Math.max(0, Math.min(1, settings.volume / 100));
      current = { audio, url, controller };
      audio.onended = () => {
        if (currentGeneration !== generation) return;
        release();
        options.onStateChange(false);
      };
      audio.onerror = () => {
        if (currentGeneration !== generation) return;
        release();
        options.onStateChange(false);
        options.onError("音频播放失败");
      };
      await audio.play();
      if (currentGeneration !== generation) return;
      options.onStateChange(true);
    } catch (error) {
      if (currentGeneration !== generation) return;
      release();
      options.onStateChange(false);
      options.onError(error instanceof Error ? error.message : "语音播放失败");
    }
  }

  function stop() {
    generation++;
    current?.controller.abort();
    release();
    options.onStateChange(false);
  }

  return { speak, stop, isPlaying: () => !!current };
}
