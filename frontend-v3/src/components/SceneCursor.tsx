import { useEffect, useRef } from "react";

/**
 * Copper "scene cursor" — a dot + thin ring that trails the pointer.
 *
 * Mirrors the custom cursor of the Reference site this theme is based on.
 * Only enabled for fine pointers (mouse/trackpad) and when the visitor has
 * not asked for reduced motion; touch devices keep the native cursor.
 * Purely decorative: `aria-hidden`, no pointer events, never snaps or
 * intercepts clicks (the ring lags slightly behind via rAF easing).
 */
export function SceneCursor({ enabled }: { enabled: boolean }) {
  const rootRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const root = rootRef.current;
    if (!root) return;
    const finePointer = window.matchMedia("(hover: hover) and (pointer: fine)").matches;
    const reducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    if (!finePointer || reducedMotion || !enabled) {
      document.documentElement.classList.remove("has-scene-cursor");
      return;
    }

    document.documentElement.classList.add("has-scene-cursor");
    let targetX = window.innerWidth / 2;
    let targetY = window.innerHeight / 2;
    let ringX = targetX;
    let ringY = targetY;
    let raf = 0;
    let visible = false;
    let overInteractive = false;

    const paint = () => {
      // Dot follows the pointer exactly; the ring eases toward it.
      root.style.transform = `translate3d(${targetX}px, ${targetY}px, 0)`;
      const ring = root.querySelector<HTMLElement>(".scene-cursor-ring");
      if (ring) {
        ringX += (targetX - ringX) * 0.22;
        ringY += (targetY - ringY) * 0.22;
        ring.style.transform = `translate3d(${ringX - targetX}px, ${ringY - targetY}px, 0)`;
      }
      raf = window.requestAnimationFrame(paint);
    };

    const syncHover = (event: PointerEvent) => {
      const el = event.target as Element | null;
      const interactive = !!el?.closest?.(
        'a, button, [role="button"], [role="tab"], [role="menuitem"], [role="switch"], [role="radio"], input, select, textarea, label, summary, [contenteditable="true"]',
      );
      const isText = !!el?.closest?.("input, textarea, [contenteditable='true']");
      if (interactive !== overInteractive) {
        overInteractive = interactive;
        root.classList.toggle("is-hover", interactive);
      }
      root.classList.toggle("is-text", isText);
    };

    const onMove = (event: PointerEvent) => {
      targetX = event.clientX;
      targetY = event.clientY;
      if (!visible) {
        visible = true;
        ringX = targetX;
        ringY = targetY;
        root.classList.add("is-visible");
      }
      syncHover(event);
    };
    const onDown = () => root.classList.add("is-down");
    const onUp = () => root.classList.remove("is-down");
    const onLeave = () => {
      visible = false;
      root.classList.remove("is-visible");
    };
    const onEnter = () => {
      visible = true;
      root.classList.add("is-visible");
    };

    window.addEventListener("pointermove", onMove, { passive: true });
    window.addEventListener("pointerdown", onDown, { passive: true });
    window.addEventListener("pointerup", onUp, { passive: true });
    document.addEventListener("pointerleave", onLeave);
    document.addEventListener("pointerenter", onEnter);
    raf = window.requestAnimationFrame(paint);

    return () => {
      window.cancelAnimationFrame(raf);
      window.removeEventListener("pointermove", onMove);
      window.removeEventListener("pointerdown", onDown);
      window.removeEventListener("pointerup", onUp);
      document.removeEventListener("pointerleave", onLeave);
      document.removeEventListener("pointerenter", onEnter);
      document.documentElement.classList.remove("has-scene-cursor");
    };
  }, [enabled]);

  return (
    <div ref={rootRef} className="scene-cursor" aria-hidden="true">
      <span className="scene-cursor-ring" />
      <span className="scene-cursor-dot" />
    </div>
  );
}
