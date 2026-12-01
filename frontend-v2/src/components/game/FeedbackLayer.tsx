import { useEffect, useRef, useState } from "react";
import { selectSceneError, selectSceneProgress, selectSceneStatus } from "../../state/selectors";
import { useAppStore } from "../../state/use-app-store";

export function LoadingScreen() {
  const progress = useAppStore(selectSceneProgress);
  const status = useAppStore(selectSceneStatus);
  const error = useAppStore(selectSceneError);
  const [visible, setVisible] = useState(true);
  useEffect(() => {
    if (status !== "ready") return;
    const timer = window.setTimeout(() => setVisible(false), 650);
    return () => window.clearTimeout(timer);
  }, [status]);
  if (!visible) return null;
  return (
    <div className={`loading-screen${status === "ready" ? " is-ready" : ""}`} role="status" aria-live="polite">
      <div className="loading-emblem" aria-hidden="true"><span>R</span></div>
      <p className="eyebrow">ST. PAVLOV FOUNDATION</p>
      <h1>无名者</h1>
      <div className="loading-track" role="progressbar" aria-valuemin={0} aria-valuemax={100} aria-valuenow={progress} aria-label="场景加载进度">
        <span style={{ width: `${progress}%` }} />
      </div>
      <p className="loading-caption">{error ? "场景以简化模式呈现" : status === "ready" ? "档案已开启" : "正在唤醒档案…"}</p>
    </div>
  );
}

export function ToastHost() {
  const voiceError = useAppStore((state) => state.voice.error);
  const timer = useRef<number | undefined>(undefined);
  useEffect(() => {
    if (!voiceError) return;
    window.clearTimeout(timer.current);
    timer.current = window.setTimeout(() => useAppStore.getState().clearVoiceError(), 5000);
    return () => window.clearTimeout(timer.current);
  }, [voiceError]);
  if (!voiceError) return null;
  return <div className="toast" role="alert"><span>{voiceError}</span><button type="button" aria-label="关闭提示" onClick={() => useAppStore.getState().clearVoiceError()}>×</button></div>;
}

export function SceneTransition({ children }: { children: React.ReactNode }) {
  return <div className="scene-transition">{children}<div className="transition-thread" aria-hidden="true" /></div>;
}
