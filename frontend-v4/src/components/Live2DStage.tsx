import {
  forwardRef,
  useCallback,
  useEffect,
  useImperativeHandle,
  useRef,
  useState,
} from "react";
import { RotateCw } from "lucide-react";
import { loadClassicScript } from "../lib/load-script";
import type { Live2DModelDef, StageCapabilities, StageHandle } from "../lib/model-catalog";

interface InteractStage {
  motion?: string;
  expression?: string;
  text?: string;
  tts?: string;
}

interface InteractRegion {
  id: string;
  rect: [number, number, number, number];
  cooldown?: number;
  stages: InteractStage[];
}

interface EmotionMap {
  emotions: Record<string, { expression?: string; motion?: string; priority?: number }>;
  default?: { expression?: string; motion?: string; priority?: number };
  score_threshold?: number;
}

/** 舞台句柄（与 SpineStage 同一形状，界面据此无差别驱动两种渲染器）。 */
export type Live2DHandle = StageHandle;

interface Props {
  /** 要加载的 model3.json（来自 model-catalog 的 Live2DModelDef.url） */
  model: Live2DModelDef;
  onInteract?: (stage: InteractStage) => void;
  onReadyChange?: (ready: boolean, error?: string) => void;
  /** 模型加载完成后上报它**真实拥有**的神情名 / 动作组名（界面菜单据此生成） */
  onCapabilities?: (caps: StageCapabilities) => void;
  className?: string;
  /** cover=true：铺满容器高度（下摆略裁），用于宽而矮的浮窗；默认 contain。 */
  cover?: boolean;
}

const SCRIPTS = [
  "/assets/lib/live2dcubismcore.min.js",
  "/assets/lib/pixi.min.js",
  "/assets/lib/pixi-live2d-display-cubism4.min.js",
];
const EMOTION_URL = "/assets/live2d/emotion_map.json";
const INTERACT_URL = "/assets/live2d/interact_map.json";
const EMOTION_PARENT: Record<string, string> = {
  love: "happy",
  grateful: "happy",
  excited: "happy",
  disappointed: "sad",
  lonely: "sad",
  embarrassed: "anxious",
  confused: "anxious",
  sleepy: "neutral",
};

let runtimePromise: Promise<void> | null = null;
function loadRuntime(): Promise<void> {
  if (!runtimePromise) {
    runtimePromise = (async () => {
      for (const src of SCRIPTS) await loadClassicScript(src, "Live2D 运行时");
      const pixi = (window as unknown as { PIXI?: { live2d?: { startUpCubism4?: () => void } } }).PIXI;
      if (!pixi?.live2d) throw new Error("Live2D 运行时未正确加载");
      pixi.live2d.startUpCubism4?.();
    })().catch((error) => {
      runtimePromise = null;
      throw error;
    });
  }
  return runtimePromise;
}

export const Live2DStage = forwardRef<Live2DHandle, Props>(function Live2DStage(
  { model: modelDef, onInteract, onReadyChange, onCapabilities, className = "", cover = false },
  ref,
) {
  const hostRef = useRef<HTMLDivElement>(null);
  const [status, setStatus] = useState<"loading" | "ready" | "error">("loading");
  const [error, setError] = useState("");
  const [attempt, setAttempt] = useState(0);
  const runtimeRef = useRef<{
    app: any;
    model: any;
    expressionIndex: Record<string, number>;
    motionNames: Set<string>;
    emotionMap: EmotionMap | null;
    regions: InteractRegion[];
    content: { x: number; y: number; w: number; h: number };
    resizeObserver?: ResizeObserver;
    onResize?: () => void;
    holdTimer?: ReturnType<typeof setTimeout>;
    regionCounts: Record<string, number>;
    regionLast: Record<string, number>;
    currentEmotion: string | null;
    stageIndex: number;
  } | null>(null);
  const callbacksRef = useRef({ onInteract, onReadyChange, onCapabilities });
  callbacksRef.current = { onInteract, onReadyChange, onCapabilities };
  const coverRef = useRef(cover);
  coverRef.current = cover;

  const fitModel = useCallback(() => {
    const rt = runtimeRef.current;
    const host = hostRef.current;
    if (!rt?.app || !rt.model || !host) return;
    const w = rt.app.screen.width || host.clientWidth || 500;
    const h = rt.app.screen.height || host.clientHeight || 640;
    const box = rt.content;
    if (!box.w || !box.h) return;
    // 浮窗模式（cover）：人物放大到「只露出上面 2/3」——按 1.5 倍容器高放大、顶边贴住容器顶部，
    // 膝盖以下自然裁出画面（像半身/七分身立绘）；宽度不够时退回按宽适配。默认模式沿用 v3。
    if (coverRef.current) {
      const scale = Math.min((h * 1.5) / box.h, (w * 0.98) / box.w);
      rt.model.scale.set(scale);
      rt.model.x = w * 0.5 - (box.x + box.w / 2) * scale;
      rt.model.y = h * 0.01 - box.y * scale;
      return;
    }
    // A slightly cropped lower hem makes the character feel present without
    // losing the face or hat. Wide/short containers fall back to a whole fit.
    const whole = Math.min((w * 0.9) / box.w, (h * 0.95) / box.h);
    const isPortrait = h > w * 1.05;
    const scale = whole * (isPortrait ? 1.1 : 1);
    rt.model.scale.set(scale);
    const modelX = w / 2 - (box.x + box.w / 2) * scale;
    const modelY = isPortrait ? Math.max(8, h * 0.025) - box.y * scale : h / 2 - (box.y + box.h / 2) * scale;
    rt.model.x = modelX;
    rt.model.y = modelY;
  }, []);

  useEffect(() => {
    let disposed = false;
    const modelUrl = modelDef.url;
    setStatus("loading");
    setError("");
    callbacksRef.current.onReadyChange?.(false);

    const boot = async () => {
      await loadRuntime();
      const host = hostRef.current;
      if (disposed || !host) return;
      const PIXI = (window as unknown as { PIXI: any }).PIXI;
      const [emotionMap, interactMap, modelJson] = await Promise.all([
        fetch(EMOTION_URL).then((r) => (r.ok ? r.json() : null)).catch(() => null) as Promise<EmotionMap | null>,
        fetch(INTERACT_URL).then((r) => (r.ok ? r.json() : null)).catch(() => null) as Promise<{
          regions?: InteractRegion[];
        } | null>,
        fetch(modelUrl).then((r) => r.json()).catch(() => null),
      ]);
      if (disposed || !host) return;

      // 神情索引：按 model3.json 的 Expressions 顺序（三套模型顺序各不同，动态读取）。
      // 同时保留原始名（大小写原样）供界面菜单展示。
      const expressionIndex: Record<string, number> = {};
      const expressionNames: string[] = [];
      for (const item of modelJson?.FileReferences?.Expressions ?? []) {
        if (!item?.Name) continue;
        const name = String(item.Name);
        const key = name.toLowerCase();
        if (key in expressionIndex) continue;
        expressionIndex[key] = expressionNames.length;
        expressionNames.push(name);
      }
      const motionNames = new Set<string>(Object.keys(modelJson?.FileReferences?.Motions ?? {}));

      const app = new PIXI.Application({
        width: host.clientWidth || 500,
        height: host.clientHeight || 640,
        backgroundAlpha: 0,
        antialias: true,
        autoDensity: true,
        resolution: Math.min(window.devicePixelRatio || 1, 1.75),
        resizeTo: host,
      });
      host.replaceChildren(app.view);
      app.view.style.display = "block";
      app.view.style.width = "100%";
      app.view.style.height = "100%";
      app.view.setAttribute("aria-hidden", "true");

      const model = await PIXI.live2d.Live2DModel.from(modelUrl, { autoInteract: true });
      if (disposed) {
        try {
          app.destroy(true, { children: true, texture: true, baseTexture: true });
        } catch {
          /* Best-effort cleanup. */
        }
        return;
      }
      app.stage.addChild(model);

      // Measure the actual visible drawables. Cubism's layout box is much larger
      // than the character and would make the model appear small and off-center.
      let minX = Infinity;
      let minY = Infinity;
      let maxX = -Infinity;
      let maxY = -Infinity;
      try {
        const im = model.internalModel;
        const core = im.coreModel;
        const count = core.getDrawableCount();
        for (let i = 0; i < count; i += 1) {
          let opacity = 1;
          try {
            opacity = core.getDrawableOpacity(i);
          } catch {
            /* Treat unknown opacity as visible. */
          }
          if (opacity != null && opacity < 0.5) continue;
          const vertices: number[] = im.getDrawableVertices(i) || [];
          for (let j = 0; j < vertices.length; j += 2) {
            const x = vertices[j];
            const y = vertices[j + 1];
            if (!Number.isFinite(x) || !Number.isFinite(y)) continue;
            minX = Math.min(minX, x);
            minY = Math.min(minY, y);
            maxX = Math.max(maxX, x);
            maxY = Math.max(maxY, y);
          }
        }
      } catch (measureError) {
        console.warn("[Lunaria] Live2D 内容边界无法精确测量，使用布局框。", measureError);
      }
      const im = model.internalModel;
      const validBox = Number.isFinite(minX) && maxX > minX && maxY > minY;
      const content = validBox
        ? { x: minX, y: minY, w: maxX - minX, h: maxY - minY }
        : { x: 0, y: 0, w: im?.width || model.width || 1024, h: im?.height || model.height || 1024 };

      runtimeRef.current = {
        app,
        model,
        expressionIndex,
        motionNames,
        emotionMap,
        regions: interactMap?.regions ?? [],
        content,
        regionCounts: {},
        regionLast: {},
        currentEmotion: null,
        stageIndex: 0,
      };
      fitModel();

      const onResize = () => {
        try {
          app.resize();
        } catch {
          /* Older Pixi versions may not expose resize(). */
        }
        fitModel();
      };
      runtimeRef.current.onResize = onResize;
      window.addEventListener("resize", onResize);
      if (typeof ResizeObserver !== "undefined") {
        const observer = new ResizeObserver(onResize);
        observer.observe(host);
        runtimeRef.current.resizeObserver = observer;
      }
      // Trigger a first idle gesture once the model is alive.
      try {
        model.motion("b_idle", 0, 1);
      } catch {
        /* Idle gesture is optional. */
      }
      if (!disposed) {
        setStatus("ready");
        callbacksRef.current.onReadyChange?.(true);
        callbacksRef.current.onCapabilities?.({
          kind: "live2d",
          modelId: modelDef.id,
          expressions: expressionNames,
          motions: Array.from(motionNames),
        });
      }
    };

    boot().catch((reason) => {
      if (disposed) return;
      const message = reason instanceof Error ? reason.message : "Live2D 加载失败";
      setStatus("error");
      setError(message);
      callbacksRef.current.onReadyChange?.(false, message);
    });

    return () => {
      disposed = true;
      const rt = runtimeRef.current;
      runtimeRef.current = null;
      if (!rt) return;
      if (rt.holdTimer) clearTimeout(rt.holdTimer);
      if (rt.resizeObserver) rt.resizeObserver.disconnect();
      if (rt.onResize) window.removeEventListener("resize", rt.onResize);
      try {
        rt.app.destroy(true, { children: true, texture: true, baseTexture: true });
      } catch {
        /* Ignore cleanup race with renderer teardown. */
      }
    };
  }, [attempt, fitModel, modelDef]);

  const playExpression = useCallback((name: string) => {
    const rt = runtimeRef.current;
    if (!rt) return;
    const idx = rt.expressionIndex[name.toLowerCase()];
    if (idx !== undefined) {
      try {
        rt.model.expression(idx);
      } catch {
        /* Expression failure should never break the conversation. */
      }
    }
  }, []);

  const playMotion = useCallback((name: string, priority = 2): boolean => {
    const rt = runtimeRef.current;
    if (!rt || !rt.motionNames.has(name)) return false;
    try {
      rt.model.motion(name, 0, priority);
      return true;
    } catch {
      return false;
    }
  }, []);

  const applyEmotion = useCallback(
    (emotion: string, score = 1) => {
      const rt = runtimeRef.current;
      if (!rt) return;
      const map = rt.emotionMap;
      const threshold = map?.score_threshold ?? 0.3;
      if (emotion !== "neutral" && score < threshold) return;
      if (rt.currentEmotion === emotion) return;
      const entry =
        map?.emotions?.[emotion] ||
        map?.emotions?.[EMOTION_PARENT[emotion] ?? ""] ||
        map?.default || { expression: "e_idle", motion: "b_idle" };
      rt.currentEmotion = emotion;
      if (entry.expression) playExpression(entry.expression);
      if (entry.motion) playMotion(entry.motion, entry.priority ?? 2);
      if (rt.holdTimer) clearTimeout(rt.holdTimer);
      rt.holdTimer = setTimeout(() => {
        const latest = runtimeRef.current;
        if (latest && latest.currentEmotion === emotion) {
          latest.currentEmotion = null;
          playExpression("e_idle");
        }
      }, 12_000);
    },
    [playExpression, playMotion],
  );

  const interact = useCallback(() => {
    const rt = runtimeRef.current;
    if (!rt) return;
    // Use the progressive click interactions authored for the model. Pick the
    // body region for the toolbar's "interact" shortcut so it feels natural.
    const region = rt.regions.find((item) => item.id === "body") ?? rt.regions[0];
    let stage: InteractStage | undefined;
    if (region) {
      const idx = (rt.regionCounts[region.id] ?? 0) % region.stages.length;
      rt.regionCounts[region.id] = idx + 1;
      stage = region.stages[idx];
    } else {
      stage = { motion: "b_diantou", expression: "e_weixiao", text: "……嗯，我在听。" };
    }
    if (!stage) return;
    if (stage.expression) playExpression(stage.expression);
    if (stage.motion) playMotion(stage.motion, 3);
    callbacksRef.current.onInteract?.(stage);
  }, [playExpression, playMotion]);

  useImperativeHandle(ref, () => ({ applyEmotion, playExpression, playMotion, interact }), [
    applyEmotion,
    playExpression,
    playMotion,
    interact,
  ]);

  const handlePointerDown = (event: React.PointerEvent<HTMLDivElement>) => {
    const rt = runtimeRef.current;
    const host = hostRef.current;
    if (!rt || !host || status !== "ready") return;
    const bounds = host.getBoundingClientRect();
    const w = rt.app.screen.width || host.clientWidth;
    const h = rt.app.screen.height || host.clientHeight;
    const scaleX = w / bounds.width;
    const scaleY = h / bounds.height;
    const px = (event.clientX - bounds.left) * scaleX;
    const py = (event.clientY - bounds.top) * scaleY;
    const s = rt.model.scale.x || 1;
    const nx = (px - rt.model.x) / s / rt.content.w - rt.content.x / rt.content.w;
    const ny = (py - rt.model.y) / s / rt.content.h - rt.content.y / rt.content.h;
    if (nx < 0 || nx > 1 || ny < 0 || ny > 1) return;
    const now = Date.now();
    const region = rt.regions.find((item) => {
      const [x, y, rw, rh] = item.rect;
      return nx >= x && nx <= x + rw && ny >= y && ny <= y + rh;
    });
    if (!region) return;
    if (now - (rt.regionLast[region.id] ?? 0) < (region.cooldown ?? 2500)) return;
    rt.regionLast[region.id] = now;
    const idx = (rt.regionCounts[region.id] ?? 0) % region.stages.length;
    rt.regionCounts[region.id] = idx + 1;
    const stage = region.stages[idx];
    if (!stage) return;
    if (stage.expression) playExpression(stage.expression);
    if (stage.motion) playMotion(stage.motion, 3);
    callbacksRef.current.onInteract?.(stage);
  };

  // 键盘等价物：Enter / Space 触发与「互动一下」相同的 interact()。
  // 仅 ready 时响应；loading / error 不处理（error 态的重试按钮有自己的键盘行为）。
  const handleKeyDown = (event: React.KeyboardEvent<HTMLDivElement>) => {
    if (event.key !== "Enter" && event.key !== " ") return;
    if (status !== "ready") return;
    event.preventDefault(); // 阻止 Space 滚动页面
    interact();
  };

  return (
    <div
      className={`l2d-stage ${className}`}
      data-status={status}
      data-model={modelDef.id}
      role="button"
      tabIndex={0}
      onPointerDown={handlePointerDown}
      onKeyDown={handleKeyDown}
      aria-label={`${modelDef.name} Live2D 舞台，可点击人物互动`}
    >
      <div ref={hostRef} className="l2d-canvas" />
      {status === "loading" && (
        <div className="l2d-fallback is-loading" role="status">
          <span className="l2d-orbit" aria-hidden="true" />
          <span className="l2d-fallback-glyph" aria-hidden="true">無</span>
          <p>正在唤醒「{modelDef.name}」</p>
          <small>{modelDef.subtitle}，请稍候</small>
        </div>
      )}
      {status === "error" && (
        <div className="l2d-fallback is-error" role="alert">
          <span className="l2d-fallback-glyph" aria-hidden="true">無</span>
          <p>Live2D 暂未醒来</p>
          <small>{error || "Live2D 资源加载失败"}；文字对话仍然可用。</small>
          <button
            type="button"
            className="btn-ghost btn-sm"
            onPointerDown={(event) => event.stopPropagation()}
            onClick={(event) => {
              event.stopPropagation();
              setAttempt((value) => value + 1);
            }}
          >
            <RotateCw size={14} /> 重新加载
          </button>
        </div>
      )}
    </div>
  );
});
