import { forwardRef, useCallback, useEffect, useId, useImperativeHandle, useRef, useState } from "react";
import { RotateCw } from "lucide-react";
import { loadClassicScript } from "../lib/load-script";
import {
  SPINE_ANIMATION_MAP_URL,
  SPINE_EXPRESSION_MAP_URL,
  SPINE_EXPRESSION_TO_EMOTION,
  spineActionIdsFor,
  type SpineModelDef,
  type StageCapabilities,
} from "../lib/model-catalog";

/** window.RoleplaySpine 的最小类型（legacy frontend/js/spine.js 挂出来的单例）。 */
interface SpineAdapter {
  init(opts: Record<string, unknown>): Promise<boolean>;
  destroy(): void;
  enter(): void;
  idle(): void;
  click(name?: string): void;
  walk(direction?: string): void;
  stopWalk(): void;
  emotion(tag: string): void;
  playMotion(name: string): unknown;
  setZoom(mult: number): void;
  setVisible(v: boolean): void;
  getModels?(): Array<{ id: string; name: string }>;
  ready?: boolean;
  _skeleton?: { data?: { animations?: Array<{ name: string }> } } | null;
}

export interface SpineHandle {
  applyEmotion: (emotion: string, score?: number) => void;
  playExpression: (name: string) => void;
  playMotion: (name: string, priority?: number) => boolean;
  interact: () => void;
}

interface Props {
  model: SpineModelDef;
  onInteract?: (stage: { text?: string; tts?: string }) => void;
  onReadyChange?: (ready: boolean, error?: string) => void;
  onCapabilities?: (caps: StageCapabilities) => void;
  /** 被轻触时轮流说的台词（来自 interact_map 的 body 区） */
  lines?: ReadonlyArray<{ text: string; tts: string }>;
  className?: string;
}

const SPINE_SCRIPTS = ["/assets/lib/spine-player.js", "/js/spine.js"];
const INIT_TIMEOUT_MS = 25_000;
const INTERACT_LINES = [
  { text: "……在听。", tts: "在听。" },
  { text: "想说什么都可以。", tts: "想说什么都可以。" },
  { text: "坐近些，也无妨。", tts: "坐近些，也无妨。" },
];

let runtimePromise: Promise<void> | null = null;
function loadSpineRuntime(): Promise<void> {
  if (!runtimePromise) {
    runtimePromise = (async () => {
      for (const src of SPINE_SCRIPTS) await loadClassicScript(src, "Spine 运行时");
      const w = window as unknown as { spine?: { SpineCanvas?: unknown }; RoleplaySpine?: SpineAdapter };
      if (!w.spine?.SpineCanvas || !w.RoleplaySpine) throw new Error("Spine 运行时没有正确加载");
    })().catch((error) => {
      runtimePromise = null;
      throw error;
    });
  }
  return runtimePromise;
}

function readSpineAnimations(adapter: SpineAdapter): string[] {
  try {
    const animations = adapter._skeleton?.data?.animations ?? [];
    return animations.map((item) => String(item.name)).filter(Boolean);
  } catch {
    return [];
  }
}

/**
 * Spine 小人舞台：复用 legacy 的 RoleplaySpine 单例（frontend/js/spine.js）渲染
 * .skel 骨骼动画。与 Live2DStage 暴露同一个 handle 形状，Stage 可以无差别驱动。
 */
export const SpineStage = forwardRef<SpineHandle, Props>(function SpineStage(
  { model, onInteract, onReadyChange, onCapabilities, lines = INTERACT_LINES, className = "" },
  ref,
) {
  const containerId = `spine-stage-${useId().replace(/[^a-zA-Z0-9_-]/g, "")}`;
  const hostRef = useRef<HTMLDivElement>(null);
  const [status, setStatus] = useState<"loading" | "ready" | "error">("loading");
  const [error, setError] = useState("");
  const [attempt, setAttempt] = useState(0);
  const adapterRef = useRef<SpineAdapter | null>(null);
  const lineIndexRef = useRef(0);
  const callbacksRef = useRef({ onInteract, onReadyChange, onCapabilities });
  callbacksRef.current = { onInteract, onReadyChange, onCapabilities };
  const linesRef = useRef(lines);
  linesRef.current = lines;

  useEffect(() => {
    let disposed = false;
    let timer: ReturnType<typeof setTimeout> | null = null;
    // `spine:init-done` 由 legacy 单例在 window 上广播。监听器要由本 effect 持有才能在
    // 卸载 / 重试时摘掉：旧实现把它定义在 boot() 里，且 `disposed` 分支先 return、走不到
    // removeEventListener，于是卸载后若 init 才完成，监听器就永久留在 window 上。
    let detach: (() => void) | null = null;
    setStatus("loading");
    setError("");
    callbacksRef.current.onReadyChange?.(false);

    const boot = async () => {
      await loadSpineRuntime();
      const host = hostRef.current;
      if (disposed || !host) return;
      // legacy spine.js 按 id 找容器；同一页面挂载时保证唯一。
      host.id = containerId;
      const adapter = (window as unknown as { RoleplaySpine: SpineAdapter }).RoleplaySpine;
      adapterRef.current = adapter;

      const onInitDone = (event: Event) => {
        // Detach first, unconditionally; only then decide whether we still care.
        detach?.();
        detach = null;
        if (timer) clearTimeout(timer);
        timer = null;
        if (disposed) return;
        const detail = (event as CustomEvent<{ ok?: boolean; error?: string }>).detail ?? {};
        if (detail.ok) {
          setStatus("ready");
          callbacksRef.current.onReadyChange?.(true);
          const animations = readSpineAnimations(adapter);
          callbacksRef.current.onCapabilities?.({
            kind: "spine",
            modelId: model.id,
            expressions: ["neutral", "happy", "sad", "angry", "anxious", "surprise", "sleepy"],
            motions: spineActionIdsFor(animations),
          });
        } else {
          const message = detail.error || "Spine 小人加载失败";
          setStatus("error");
          setError(message);
          callbacksRef.current.onReadyChange?.(false, message);
        }
      };
      window.addEventListener("spine:init-done", onInitDone);
      detach = () => window.removeEventListener("spine:init-done", onInitDone);
      timer = setTimeout(() => {
        if (disposed) return;
        detach?.();
        detach = null;
        timer = null;
        if (adapter.ready) return; // 迟到的成功不再判超时
        setStatus("error");
        setError("等待 Spine 小人超时");
        callbacksRef.current.onReadyChange?.(false, "等待 Spine 小人超时");
      }, INIT_TIMEOUT_MS);

      const ok = await adapter.init({
        containerId,
        modelId: model.id,
        skelUrl: model.skelUrl,
        atlasUrl: model.atlasUrl,
        animationMapUrl: SPINE_ANIMATION_MAP_URL,
        expressionMapUrl: SPINE_EXPRESSION_MAP_URL,
      });
      if (!ok && !disposed) {
        if (timer) clearTimeout(timer);
        timer = null;
        detach?.();
        detach = null;
        setStatus("error");
        setError("Spine 渲染器未能启动");
        callbacksRef.current.onReadyChange?.(false, "Spine 渲染器未能启动");
      }
    };

    boot().catch((reason) => {
      if (disposed) return;
      const message = reason instanceof Error ? reason.message : "Spine 小人加载失败";
      setStatus("error");
      setError(message);
      callbacksRef.current.onReadyChange?.(false, message);
    });

    return () => {
      disposed = true;
      if (timer) clearTimeout(timer);
      detach?.();
      detach = null;
      // destroy() 递增 legacy 的会话号：还在等映射表的 init 会在 await 之后自行退出，
      // 不会再建出一个没人回收的 SpineCanvas。
      const adapter = adapterRef.current;
      adapterRef.current = null;
      try {
        adapter?.destroy();
      } catch {
        /* Best-effort cleanup. */
      }
    };
  }, [attempt, containerId, model]);

  const applyEmotion = useCallback((emotion: string) => {
    try {
      adapterRef.current?.emotion(emotion);
    } catch {
      /* Spine 情绪失败不应打断对话。 */
    }
  }, []);

  const playExpression = useCallback((name: string) => {
    // 后端 / 菜单给的是 Live2D 神情名（e_weixiao…）；小人没有表情贴图，映射到情绪动画。
    const emotion = SPINE_EXPRESSION_TO_EMOTION[name] ?? (name.startsWith("e_") ? null : name);
    if (emotion) applyEmotion(emotion);
  }, [applyEmotion]);

  const playMotion = useCallback((name: string): boolean => {
    const adapter = adapterRef.current;
    if (!adapter || status !== "ready") return false;
    try {
      adapter.playMotion(name);
      return true;
    } catch {
      return false;
    }
  }, [status]);

  const interact = useCallback(() => {
    const adapter = adapterRef.current;
    if (!adapter) return;
    try {
      adapter.click();
    } catch {
      /* ignore */
    }
    const pool = linesRef.current.length ? linesRef.current : INTERACT_LINES;
    const line = pool[lineIndexRef.current % pool.length];
    lineIndexRef.current += 1;
    callbacksRef.current.onInteract?.(line);
  }, []);

  useImperativeHandle(ref, () => ({ applyEmotion, playExpression, playMotion, interact }), [
    applyEmotion,
    playExpression,
    playMotion,
    interact,
  ]);

  const handleKeyDown = (event: React.KeyboardEvent<HTMLDivElement>) => {
    if (event.key !== "Enter" && event.key !== " ") return;
    if (status !== "ready") return;
    event.preventDefault();
    interact();
  };

  return (
    <div
      className={`l2d-stage spine-stage ${className}`}
      data-status={status}
      data-model={model.id}
      data-kind="spine"
      role="button"
      tabIndex={0}
      onClick={() => {
        if (status === "ready") interact();
      }}
      onKeyDown={handleKeyDown}
      aria-label={`${model.name} Spine 小人舞台，可点击互动`}
    >
      <div ref={hostRef} className="l2d-canvas spine-canvas" />
      {status === "loading" && (
        <div className="l2d-fallback is-loading" role="status">
          <span className="l2d-orbit" aria-hidden="true" />
          <span className="l2d-fallback-glyph" aria-hidden="true">偶</span>
          <p>正在唤醒 {model.name}</p>
          <small>{model.subtitle}，请稍候</small>
        </div>
      )}
      {status === "error" && (
        <div className="l2d-fallback is-error" role="alert">
          <span className="l2d-fallback-glyph" aria-hidden="true">偶</span>
          <p>小人暂未醒来</p>
          <small>{error || "Spine 资源加载失败"}；文字对话仍然可用。</small>
          <button
            type="button"
            className="btn-ghost btn-sm"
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
