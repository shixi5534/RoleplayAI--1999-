import { useEffect } from "react";

/**
 * 液态玻璃的「受光」：鼠标移动时，把指针坐标写进每块 .glass 的 --mx / --my，
 * 面板里的高光层据此在指针处泛出一团柔光（像玻璃表面被光扫过）。
 * 仅指针设备 + 未开「减少动态」；rAF 节流。
 */
export function GlassLight({ enabled }: { enabled: boolean }) {
  useEffect(() => {
    if (!enabled) return;
    if (!window.matchMedia?.("(pointer: fine)").matches) return;
    let raf = 0;
    let lx = 0;
    let ly = 0;
    const apply = () => {
      raf = 0;
      document.querySelectorAll<HTMLElement>(".glass").forEach((el) => {
        const r = el.getBoundingClientRect();
        el.style.setProperty("--mx", `${Math.round(lx - r.left)}px`);
        el.style.setProperty("--my", `${Math.round(ly - r.top)}px`);
      });
    };
    const onMove = (event: PointerEvent) => {
      if (event.pointerType !== "mouse") return;
      lx = event.clientX;
      ly = event.clientY;
      if (!raf) raf = window.requestAnimationFrame(apply);
    };
    window.addEventListener("pointermove", onMove, { passive: true });
    return () => {
      window.removeEventListener("pointermove", onMove);
      if (raf) window.cancelAnimationFrame(raf);
    };
  }, [enabled]);
  return null;
}
