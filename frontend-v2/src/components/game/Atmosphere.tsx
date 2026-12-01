import { useEffect, useRef } from "react";

export function Atmosphere({ calm, rain }: { calm: boolean; rain: boolean }) {
  const canvasRef = useRef<HTMLCanvasElement>(null);
  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas || calm) return;
    const context = canvas.getContext("2d");
    if (!context) return;
    let frame = 0;
    let width = 0;
    let height = 0;
    const particles = Array.from({ length: 90 }, (_, index) => ({
      x: ((index * 73) % 101) / 101,
      y: ((index * 37) % 97) / 97,
      radius: 0.4 + (index % 4) * 0.25,
      speed: 0.000025 + (index % 5) * 0.000008,
      alpha: 0.12 + (index % 6) * 0.035,
    }));
    const resize = () => {
      width = canvas.clientWidth;
      height = canvas.clientHeight;
      const ratio = Math.min(window.devicePixelRatio || 1, 1.5);
      canvas.width = width * ratio;
      canvas.height = height * ratio;
      context.setTransform(ratio, 0, 0, ratio, 0, 0);
    };
    const draw = (time: number) => {
      context.clearRect(0, 0, width, height);
      for (const particle of particles) {
        const y = (particle.y + time * particle.speed) % 1;
        context.beginPath();
        context.fillStyle = `rgba(233, 220, 205, ${particle.alpha})`;
        context.arc(particle.x * width, y * height, particle.radius, 0, Math.PI * 2);
        context.fill();
      }
      frame = requestAnimationFrame(draw);
    };
    resize();
    window.addEventListener("resize", resize);
    frame = requestAnimationFrame(draw);
    return () => {
      cancelAnimationFrame(frame);
      window.removeEventListener("resize", resize);
    };
  }, [calm]);

  return (
    <div className="atmosphere" aria-hidden="true">
      <div className="ambient-light" />
      {!calm && rain && <div className="rain-lines" />}
      <canvas ref={canvasRef} className="particle-canvas" />
    </div>
  );
}
