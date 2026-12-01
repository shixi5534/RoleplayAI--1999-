import { useEffect, useRef, useState } from "react";
import { foundationHall } from "../../domain/scene-manifest";
import { selectExpression, selectModelId, selectMotion } from "../../state/selectors";
import { useAppStore } from "../../state/use-app-store";

type Live2DApi = {
  init(options: { containerId: string; modelUrl: string; mapUrl: string }): Promise<boolean>;
  switchModel(value: string): Promise<boolean>;
  playExpression(value: string): boolean;
  playGesture(value: string, priority?: number): boolean;
  destroy(): void;
};

declare global {
  interface Window {
    RoleplayLive2D?: Live2DApi;
  }
}

const SCRIPTS = [
  "/assets/lib/live2dcubismcore.min.js",
  "/assets/lib/pixi.min.js",
  "/assets/lib/pixi-live2d-display-cubism4.min.js",
  "/js/live2d.js",
];
const MODEL_URLS: Record<string, string> = {
  "314701": "/assets/live2d/wmz/314701/v3a7_314701_wmz.model3.json",
  "314702": "/assets/live2d/wmz/314702/v3a7_314702_wmz.model3.json",
  "314704": "/assets/live2d/wmz/314704/314704.model3.json",
};
let runtimePromise: Promise<Live2DApi> | null = null;

function loadScript(src: string) {
  return new Promise<void>((resolve, reject) => {
    const existing = document.querySelector<HTMLScriptElement>(`script[src="${src}"]`);
    if (existing) {
      existing.addEventListener("load", () => resolve(), { once: true });
      existing.addEventListener("error", () => reject(new Error(`无法加载 ${src}`)), { once: true });
      if (existing.dataset.loaded === "true") resolve();
      return;
    }
    const script = document.createElement("script");
    script.src = src;
    script.async = false;
    script.onload = () => { script.dataset.loaded = "true"; resolve(); };
    script.onerror = () => reject(new Error(`无法加载 ${src}`));
    document.head.appendChild(script);
  });
}

function loadRuntime() {
  if (!runtimePromise) {
    runtimePromise = (async () => {
      for (const src of SCRIPTS) await loadScript(src);
      const api = window.RoleplayLive2D;
      if (!api) throw new Error("Live2D 运行时不可用");
      return api;
    })().catch((error) => {
      runtimePromise = null;
      throw error;
    });
  }
  return runtimePromise;
}

export function Live2DStage() {
  const hostRef = useRef<HTMLDivElement>(null);
  const loadedModelRef = useRef("");
  const apiRef = useRef<Live2DApi | null>(null);
  const mountedRef = useRef(true);
  const modelId = useAppStore(selectModelId);
  const expression = useAppStore(selectExpression);
  const motion = useAppStore(selectMotion);
  const initialModelRef = useRef(modelId);
  const [status, setStatus] = useState<"loading" | "ready" | "error">("loading");
  const [error, setError] = useState("");

  useEffect(() => {
    mountedRef.current = true;
    let cancelled = false;
    const setProgress = useAppStore.getState().setSceneProgress;
    setProgress(12);
    loadRuntime().then(async (api) => {
      if (cancelled || !hostRef.current) return;
      apiRef.current = api;
      setProgress(58);
      const ready = await api.init({
        containerId: "v2-live2d-stage",
        modelUrl: MODEL_URLS[initialModelRef.current] || foundationHall.character.modelUrl,
        mapUrl: "/assets/live2d/emotion_map.json",
      });
      if (cancelled) return;
      if (!ready) throw new Error("数字人初始化失败");
      setProgress(100);
      loadedModelRef.current = initialModelRef.current;
      setStatus("ready");
      useAppStore.getState().setSceneStatus("ready");
    }).catch((reason) => {
      if (cancelled) return;
      const message = reason instanceof Error ? reason.message : "数字人加载失败";
      setError(message);
      setStatus("error");
      useAppStore.getState().setSceneStatus("ready");
    });
    return () => {
      cancelled = true;
      mountedRef.current = false;
      apiRef.current?.destroy();
      apiRef.current = null;
    };
  }, []);

  useEffect(() => {
    const api = apiRef.current;
    const requested = MODEL_URLS[modelId];
    if (!api || status !== "ready" || !requested || loadedModelRef.current === modelId) return;
    loadedModelRef.current = modelId;
    void api.switchModel(requested);
  }, [modelId, status]);

  useEffect(() => {
    if (status !== "ready") return;
    apiRef.current?.playExpression(expression);
  }, [expression, status]);

  useEffect(() => {
    if (status !== "ready" || !motion) return;
    apiRef.current?.playGesture(motion, 2);
  }, [motion, status]);

  return (
    <div className={`live2d-stage is-${status}`} aria-label="无名者数字人舞台">
      <div id="v2-live2d-stage" ref={hostRef} className="live2d-canvas" />
      {status !== "ready" && (
        <div className="character-fallback" role="status">
          <div className="character-silhouette" aria-hidden="true"><span>無</span></div>
          <p>{status === "loading" ? "正在唤醒无名者…" : "数字人暂未就绪"}</p>
          {status === "error" && <small>{error}；文字对话仍可继续。</small>}
        </div>
      )}
      <div className="character-floor" aria-hidden="true" />
    </div>
  );
}
