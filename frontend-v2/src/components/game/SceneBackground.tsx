import { useEffect, useState } from "react";
import { foundationHall } from "../../domain/scene-manifest";

export function SceneBackground() {
  const scene = foundationHall;
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    if (!scene.background.available) return;
    const image = new Image();
    image.onload = () => setFailed(false);
    image.onerror = () => setFailed(true);
    image.src = scene.background.webp;
  }, [scene]);

  return (
    <div className={`scene-background${failed ? " is-fallback" : ""}`} data-scene={scene.id} aria-hidden="true">
      {scene.background.available && !failed && (
        <picture>
          <source srcSet={scene.background.avif} type="image/avif" />
          <img src={scene.background.webp} alt="" width={scene.background.width} height={scene.background.height} />
        </picture>
      )}
      <div className="scene-architecture">
        <div className="scene-glass scene-glass-left" />
        <div className="scene-glass scene-glass-right" />
        <div className="scene-arch" />
        <div className="scene-lamp scene-lamp-one" />
        <div className="scene-lamp scene-lamp-two" />
        <div className="scene-foliage scene-foliage-left" />
        <div className="scene-foliage scene-foliage-right" />
        <div className="scene-cabinet" />
      </div>
      <div className="scene-vignette" />
      <div className="scene-grain" />
    </div>
  );
}
