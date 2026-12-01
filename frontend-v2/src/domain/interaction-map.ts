import interactMapJson from "../../../frontend/assets/live2d/interact_map.json";

export interface InteractionStage {
  motion: string;
  expression: string;
  text: string;
  tts: string;
  text_en: string;
  tts_en: string;
}

export interface InteractionRegion {
  id: string;
  rect: [number, number, number, number];
  cooldown: number;
  stages: InteractionStage[];
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return !!value && typeof value === "object" && !Array.isArray(value);
}

export function normalizeInteractionMap(value: unknown): InteractionRegion[] {
  if (!isRecord(value) || !Array.isArray(value.regions)) throw new Error("Invalid interaction map");
  return value.regions.map((region: unknown) => {
    if (!isRecord(region) || typeof region.id !== "string" || !Array.isArray(region.rect)
      || region.rect.length !== 4 || region.rect.some((n) => typeof n !== "number" || !Number.isFinite(n))
      || !Array.isArray(region.stages) || !region.stages.length) throw new Error("Invalid interaction region");
    const stages = region.stages.map((stage: unknown) => {
      if (!isRecord(stage)) throw new Error("Invalid interaction stage");
      const text = (key: string) => typeof stage[key] === "string" ? stage[key] as string : "";
      return {
        motion: text("motion"), expression: text("expression"), text: text("text"),
        tts: text("tts"), text_en: text("text_en"), tts_en: text("tts_en"),
      };
    });
    const cooldown = Number(region.cooldown);
    return {
      id: region.id,
      rect: region.rect as [number, number, number, number],
      cooldown: Number.isFinite(cooldown) && cooldown >= 0 ? cooldown : 0,
      stages,
    };
  });
}

export const interactionMap = normalizeInteractionMap(interactMapJson);
