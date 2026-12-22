import { useEffect, useRef } from "react";

interface Props {
  enabled: boolean;
}

/**
 * 羽毛笔尖光标：硬笔尖 + 一小滴墨。只在细指针设备且没开「减少动态」时出现；
 * 不拦截点击（pointer-events:none），输入框内自动恢复文本光标。
 */
export function InkCursor({ enabled }: Props) {
  const dotRef = useRef<HTMLDivElement>(null);
  const ringRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!enabled) return;
    const fine = window.matchMedia?.("(pointer: fine)").matches;
    if (!fine) return;
    const dot = dotRef.current;
    const ring = ringRef.current;
    if (!dot || !ring) return;
    let tx = window.innerWidth / 2;
    let ty = window.innerHeight / 2;
    let rx = tx;
    let ry = ty;
    let raf = 0;
    let typing = false;
    const onMove = (event: PointerEvent) => {
      if (event.pointerType !== "mouse") return;
      tx = event.clientX;
      ty = event.clientY;
      dot.style.transform = `translate3d(${tx}px, ${ty}px, 0)`;
      dot.style.opacity = "1";
      ring.style.opacity = "1";
      const target = event.target as HTMLElement | null;
      const nextTyping = !!target?.closest?.("input, textarea, [contenteditable='true']");
      if (nextTyping !== typing) {
        typing = nextTyping;
        document.documentElement.classList.toggle("is-typing-field", typing);
      }
    };
    const onLeave = () => {
      dot.style.opacity = "0";
      ring.style.opacity = "0";
    };
    const tick = () => {
      rx += (tx - rx) * 0.22;
      ry += (ty - ry) * 0.22;
      ring.style.transform = `translate3d(${rx}px, ${ry}px, 0)`;
      raf = window.requestAnimationFrame(tick);
    };
    window.addEventListener("pointermove", onMove, { passive: true });
    document.documentElement.addEventListener("pointerleave", onLeave);
    raf = window.requestAnimationFrame(tick);
    return () => {
      window.removeEventListener("pointermove", onMove);
      document.documentElement.removeEventListener("pointerleave", onLeave);
      window.cancelAnimationFrame(raf);
      document.documentElement.classList.remove("is-typing-field");
    };
  }, [enabled]);

  if (!enabled) return null;
  return (
    <>
      <div ref={ringRef} className="ink-ring" aria-hidden="true" />
      <div ref={dotRef} className="ink-dot" aria-hidden="true" />
    </>
  );
}
