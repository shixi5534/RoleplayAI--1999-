/**
 * Frame coalescer for high-frequency stream callbacks.
 *
 * The SSE stream delivers one `chunk` event per token. Applying every chunk to
 * React state re-renders the whole conversation tree and re-runs Markdown
 * parsing dozens of times per second. Coalescing keeps at most one state flush
 * per animation frame while the accumulated text is still preserved by the
 * caller's buffer.
 *
 * The scheduler is injectable so the behaviour is unit-testable in Node
 * (no `requestAnimationFrame` dependency).
 */
export type ScheduleFrame = (callback: () => void) => number;
export type CancelFrame = (handle: number) => void;

export interface FrameCoalescer {
  /** Mark state dirty and ask for one flush on the next frame. */
  notify: () => void;
  /** Run a pending flush synchronously, right now (e.g. when the stream ends). */
  flushNow: () => void;
  /** Drop a scheduled flush without running it. */
  cancel: () => void;
  /** Whether a flush is scheduled but has not run yet. */
  readonly isPending: () => boolean;
}

const defaultSchedule: ScheduleFrame = (callback) => {
  const raf = (globalThis as { requestAnimationFrame?: (cb: FrameRequestCallback) => number })
    .requestAnimationFrame;
  if (typeof raf === "function") return raf(() => callback());
  return setTimeout(callback, 16) as unknown as number;
};

const defaultCancel: CancelFrame = (handle) => {
  const caf = (globalThis as { cancelAnimationFrame?: (id: number) => void }).cancelAnimationFrame;
  if (typeof caf === "function") caf(handle);
  else clearTimeout(handle as unknown as ReturnType<typeof setTimeout>);
};

export function createFrameCoalescer(
  flush: () => void,
  schedule: ScheduleFrame = defaultSchedule,
  cancel: CancelFrame = defaultCancel,
): FrameCoalescer {
  let handle: number | null = null;
  let disposed = false;

  const run = () => {
    handle = null;
    if (disposed) return;
    flush();
  };

  return {
    notify() {
      if (disposed || handle !== null) return;
      handle = schedule(run);
    },
    flushNow() {
      if (disposed) return;
      if (handle !== null) {
        cancel(handle);
        handle = null;
      }
      flush();
    },
    cancel() {
      disposed = true;
      if (handle !== null) {
        cancel(handle);
        handle = null;
      }
    },
    isPending() {
      return handle !== null;
    },
  };
}
