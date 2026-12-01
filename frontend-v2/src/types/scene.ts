export type SceneTheme = "archive" | "nightrain" | "salon" | "dossier";
export type SceneDensity = "compact" | "standard" | "roomy";
export type SceneMotion = "full" | "calm";
export type SceneWidget = "chapter" | "memory" | "retrieval" | "follow-ups";

export interface SceneManifest {
  id: string;
  background: {
    avif: string;
    webp: string;
    width: number;
    height: number;
    available: boolean;
  };
  character: {
    modelId: string;
    modelUrl: string;
    fallbackPortrait: string;
  };
  theme: SceneTheme;
  density: SceneDensity;
  motion: SceneMotion;
  ambientAudio?: string;
  widgets: SceneWidget[];
}
