import type { SceneManifest, SceneTheme, SceneWidget } from "../types/scene";

const THEMES: SceneTheme[] = ["archive", "nightrain", "salon", "dossier"];
const WIDGETS: SceneWidget[] = ["chapter", "memory", "retrieval", "follow-ups"];

export const foundationHall: SceneManifest = {
  id: "foundation-hall",
  background: {
    avif: "/v2/scenes/foundation-hall.avif",
    webp: "/v2/scenes/foundation-hall.webp",
    width: 2592,
    height: 1080,
    available: true,
  },
  character: {
    modelId: "314701",
    modelUrl: "/assets/live2d/wmz/314701/v3a7_314701_wmz.model3.json",
    fallbackPortrait: "/assets/spine/314701_wmz.png",
  },
  theme: "archive",
  density: "standard",
  motion: "full",
  widgets: ["chapter", "memory", "retrieval", "follow-ups"],
};

export const sceneManifests: readonly SceneManifest[] = Object.freeze([foundationHall]);

export function validateSceneManifest(value: unknown): SceneManifest {
  if (!value || typeof value !== "object") throw new Error("Invalid scene manifest");
  const scene = value as SceneManifest;
  const path = (input: unknown) => typeof input === "string" && (input.startsWith("/") || input.startsWith("./"));
  if (!scene.id || !scene.background || !scene.character) throw new Error("Invalid scene manifest");
  if (typeof scene.background.available !== "boolean") throw new Error("Invalid background availability");
  if (!path(scene.background.avif) || !path(scene.background.webp)) throw new Error("Invalid scene background");
  if (!Number.isInteger(scene.background.width) || scene.background.width <= 0
    || !Number.isInteger(scene.background.height) || scene.background.height <= 0) throw new Error("Invalid scene dimensions");
  if (!scene.character.modelId || !path(scene.character.modelUrl) || !path(scene.character.fallbackPortrait)) {
    throw new Error("Invalid scene character");
  }
  if (!THEMES.includes(scene.theme) || !["compact", "standard", "roomy"].includes(scene.density)
    || !["full", "calm"].includes(scene.motion)) throw new Error("Invalid scene preferences");
  if (!Array.isArray(scene.widgets) || scene.widgets.some((widget) => !WIDGETS.includes(widget))) {
    throw new Error("Invalid scene widgets");
  }
  if (scene.ambientAudio !== undefined && !path(scene.ambientAudio)) throw new Error("Invalid ambient audio");
  return scene;
}

export function getSceneManifest(id = foundationHall.id): SceneManifest {
  const scene = sceneManifests.find((item) => item.id === id);
  if (!scene) throw new Error(`Unknown scene: ${id}`);
  return validateSceneManifest(scene);
}
