interface RecorderOptions {
  onClip: (chunks: Blob[]) => Promise<void>;
  onStateChange: (recording: boolean) => void;
  onError: (message: string) => void;
}

export function isRecordingSupported(): boolean {
  return typeof navigator !== "undefined" && !!navigator.mediaDevices?.getUserMedia && typeof MediaRecorder !== "undefined";
}

function pickMimeType(): string {
  for (const type of ["audio/webm;codecs=opus", "audio/webm", "audio/mp4"]) {
    if (MediaRecorder.isTypeSupported(type)) return type;
  }
  return "";
}

export function createVoiceRecorder(options: RecorderOptions) {
  let recorder: MediaRecorder | null = null;
  let stream: MediaStream | null = null;
  let timer: ReturnType<typeof setTimeout> | undefined;
  let starting = false;
  let generation = 0;

  function stop() {
    generation++;
    if (timer) clearTimeout(timer);
    timer = undefined;
    if (recorder?.state === "recording") recorder.stop();
    options.onStateChange(false);
  }

  async function start() {
    if (!isRecordingSupported()) {
      options.onError("浏览器不支持录音");
      return;
    }
    if (starting || recorder?.state === "recording") return;
    starting = true;
    const currentGeneration = ++generation;
    let mediaStream: MediaStream;
    try {
      mediaStream = await navigator.mediaDevices.getUserMedia({ audio: true });
    } catch {
      starting = false;
      options.onError("麦克风权限被拒");
      return;
    }
    if (currentGeneration !== generation) {
      mediaStream.getTracks().forEach((track) => track.stop());
      starting = false;
      return;
    }
    starting = false;
    stream = mediaStream;
    const chunks: Blob[] = [];
    const startedAt = Date.now();
    const mimeType = pickMimeType();
    try {
      recorder = new MediaRecorder(mediaStream, mimeType ? { mimeType } : undefined);
        recorder.ondataavailable = (event) => {
        if (event.data.size) chunks.push(event.data);
      };
      recorder.onstop = async () => {
        mediaStream.getTracks().forEach((track) => track.stop());
        if (stream === mediaStream) stream = null;
        if (Date.now() - startedAt < 300) return;
        try {
          await options.onClip(chunks);
        } catch (error) {
          options.onError(error instanceof Error ? error.message : "语音识别失败");
        }
      };
      recorder.start();
      options.onStateChange(true);
      timer = setTimeout(stop, 60_000);
    } catch {
      mediaStream.getTracks().forEach((track) => track.stop());
      if (stream === mediaStream) stream = null;
      recorder = null;
      options.onStateChange(false);
      options.onError("录音启动失败");
    }
  }

  return {
    start,
    stop,
    isRecording: () => recorder?.state === "recording",
    dispose: stop,
  };
}
