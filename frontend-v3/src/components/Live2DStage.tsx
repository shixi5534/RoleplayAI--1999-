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

/**
 * Pixi / Cubism 的最小结构类型：只声明本文件真正用到的成员，运行时对象来自
 * `/assets/lib/` 下的经典脚本（没有 d.ts）。
 */
interface PixiApp {
  view: HTMLCanvasElement;
  screen: { width: number; height: number };
  stage: { addChild(child: Live2DModel): void };
  resize(): void;
  destroy(removeView?: boolean, options?: { children?: boolean; texture?: boolean; baseTexture?: boolean }): void;
}

interface Live2DModel {
  x: number;
  y: number;
  width: number;
  height: number;
  scale: { x: number; set(value: number): void };
  internalModel: {
    width: number;
    height: number;
    coreModel: {
      getDrawableCount(): number;
      getDrawableOpacity(index: number): number | null | undefined;
    };
    getDrawableVertices(index: number): number[] | undefined;
  };
  motion(group: string, index?: number, priority?: number): unknown;
  expression(index: number | string): unknown;
  destroy(): void;
}

interface PixiGlobal {
  Application: new (options: Record<string, unknown>) => PixiApp;
  live2d?: { Live2DModel: { from(url: string, options: Record<string, unknown>): Promise<Live2DModel> } };
}

interface Props {
  /** 要加载的 model3.json（来自 model-catalog 的 Live2DModelDef.url） */
  model: Live2DModelDef;
  onInteract?: (stage: InteractStage) => void;
  onReadyChange?: (ready: boolean, error?: string) => void;
  /** 模型加载完成后上报它**真实拥有**的神情名 / 动作组名（界面菜单据此生成） */
  onCapabilities?: (caps: StageCapabilities) => void;
  className?: string;
}

const SCRIPTS = [
  "/assets/lib/live2dcubismcore.min.js",
  "/assets/lib/pixi.min.js",
  "/assets/lib/pixi-live2d-display-cubism4.min.js",
];
const EMOTION_URL = "/assets/live2d/emotion_map.json";
const INTERACT_URL = "/assets/live2d/interact_map.json";
/** 模型本体（moc3 + 贴图）的加载上限；超时按失败处理并允许重试，而不是永远转圈。 */
const MODEL_TIMEOUT_MS = 30_000;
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
      const pixi = (window as unknown as { PIXI?: PixiGlobal }).PIXI;
      if (!pixi?.live2d) throw new Error("Live2D 运行时没有正确加载");
      // 与 cubism4 运行时握手：入口挂在 pixi-live2d-display 上，不在我方结构类型里。
      (pixi.live2d as unknown as { startUpCubism4?: () => void }).startUpCubism4?.();
    })().catch((error) => {
      // 失败后清掉缓存的 Promise：「重新唤醒」才会真的再加载一次。
      runtimePromise = null;
      throw error;
    });
  }
  return runtimePromise;
}

export const Live2DStage = forwardRef<Live2DHandle, Props>(function Live2DStage(
  { model: modelDef, onInteract, onReadyChange, onCapabilities, className = "" },
  ref,
) {
  const hostRef = useRef<HTMLDivElement>(null);
  const [status, setStatus] = useState<"loading" | "ready" | "error">("loading");
  const [error, setError] = useState("");
  const [attempt, setAttempt] = useState(0);
  const runtimeRef = useRef<{
    app: PixiApp;
    model: Live2DModel;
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

  const fitModel = useCallback(() => {
    const rt = runtimeRef.current;
    const host = hostRef.current;
    if (!rt?.app || !rt.model || !host) return;
    const w = rt.app.screen.width || host.clientWidth || 500;
    const h = rt.app.screen.height || host.clientHeight || 640;
    const box = rt.content;
    if (!box.w || !box.h) return;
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
    // `app` 与 `model` 放在 effect 作用域，而不是藏在 boot() 里：模型加载失败、超时、
    // 卸载这几条出口都必须经过同一个 destroyApp()，否则 WebGL 上下文与 ticker 会随
    // 每一次「重新唤醒」累积泄漏（2026-12-19 之前只有「加载成功」这一条路会销毁）。
    let app: PixiApp | null = null;
    const destroyApp = () => {
      const rt = runtimeRef.current;
      runtimeRef.current = null;
      if (rt?.holdTimer) clearTimeout(rt.holdTimer);
      if (rt?.resizeObserver) rt.resizeObserver.disconnect();
      if (rt?.onResize) window.removeEventListener("resize", rt.onResize);
      const current = app;
      app = null;
      if (!current) return;
      try {
        current.destroy(true, { children: true, texture: true, baseTexture: true });
      } catch {
        /* Ignore cleanup race with renderer teardown. */
      }
      // 让回退界面不被一张已失效的空白画布盖住。
      hostRef.current?.replaceChildren();
    };
    setStatus("loading");
    setError("");
    callbacksRef.current.onReadyChange?.(false);

    const boot = async () => {
      await loadRuntime();
      const host = hostRef.current;
      if (disposed || !host) return;
      const PIXI = (window as unknown as { PIXI: PixiGlobal }).PIXI;
      if (!PIXI?.live2d) throw new Error("Live2D 运行时没有正确加载");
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

      const created = new PIXI.Application({
        width: host.clientWidth || 500,
        height: host.clientHeight || 640,
        backgroundAlpha: 0,
        antialias: true,
        autoDensity: true,
        resolution: Math.min(window.devicePixelRatio || 1, 1.75),
        resizeTo: host,
      });
      app = created;
      host.replaceChildren(created.view);
      created.view.style.display = "block";
      created.view.style.width = "100%";
      created.view.style.height = "100%";
      created.view.setAttribute("aria-hidden", "true");

      const loaded = await new Promise<Live2DModel>((resolve, reject) => {
        let settled = false;
        const timer = setTimeout(() => {
          if (settled) return;
          settled = true;
          reject(new Error(`等待 ${modelDef.name} 超时，请点「重新唤醒」再试一次`));
        }, MODEL_TIMEOUT_MS);
        PIXI.live2d!.Live2DModel.from(modelUrl, { autoInteract: true }).then(
          (next) => {
            clearTimeout(timer);
            if (settled) {
              // Already timed out: nobody will adopt this model, so free it here.
              try {
                next.destroy();
              } catch {
                /* Best-effort cleanup. */
              }
              return;
            }
            settled = true;
            resolve(next);
          },
          (reason: unknown) => {
            clearTimeout(timer);
            if (settled) return;
            settled = true;
            reject(reason instanceof Error ? reason : new Error(String(reason)));
          },
        );
      });
      if (disposed) {
        // Unmounted while loading: destroyApp() already ran; the late model is ours to free.
        try {
          loaded.destroy();
        } catch {
          /* Best-effort cleanup. */
        }
        return;
      }
      created.stage.addChild(loaded);

      // Measure the actual visible drawables. Cubism's layout box is much larger
      // than the character and would make the model appear small and off-center.
      let minX = Infinity;
      let minY = Infinity;
      let maxX = -Infinity;
      let maxY = -Infinity;
      try {
        const im = loaded.internalModel;
        const core = im.coreModel;
        const count = core.getDrawableCount();
        for (let i = 0; i < count; i += 1) {
          let opacity: number | null | undefined = 1;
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
      const im = loaded.internalModel;
      const validBox = Number.isFinite(minX) && maxX > minX && maxY > minY;
      const content = validBox
        ? { x: minX, y: minY, w: maxX - minX, h: maxY - minY }
        : { x: 0, y: 0, w: im?.width || loaded.width || 1024, h: im?.height || loaded.height || 1024 };

      runtimeRef.current = {
        app: created,
        model: loaded,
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
          created.resize();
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
        loaded.motion("b_idle", 0, 1);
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
      // 失败也是一条出口：先回收已经创建的 app，再显示回退界面。
      destroyApp();
      if (disposed) return;
      const message = reason instanceof Error ? reason.message : "Live2D 加载失败";
      setStatus("error");
      setError(message);
      callbacksRef.current.onReadyChange?.(false, message);
    });

    return () => {
      disposed = true;
      destroyApp();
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
          <p>正在唤醒{modelDef.name}</p>
          <small>{modelDef.subtitle}，请稍候</small>
        </div>
      )}
      {status === "error" && (
        <div className="l2d-fallback is-error" role="alert">
          <span className="l2d-fallback-glyph" aria-hidden="true">無</span>
          <p>数字人暂未醒来</p>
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
            <RotateCw size={14} /> 重新唤醒
          </button>
        </div>
      )}
    </div>
  );
});
