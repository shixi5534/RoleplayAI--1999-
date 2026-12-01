import { describe, expect, it } from "vitest";
import { emotionMap, normalizeEmotionMap, resolveEmotion } from "../domain/emotion-mapper";
import { interactionMap } from "../domain/interaction-map";
import { getSceneManifest, foundationHall, validateSceneManifest } from "../domain/scene-manifest";

describe("emotion and scene assets", () => {
  it("uses the existing 15-emotion Live2D map and threshold", () => {
    expect(Object.keys(emotionMap.emotions)).toHaveLength(15);
    expect(emotionMap.scoreThreshold).toBe(0.3);
    expect(resolveEmotion("love", 0.9)).toEqual({ expression: "e_weixiao", motion: "t_weixiao", priority: 3 });
    expect(resolveEmotion("confused", 0.9)).toEqual({ expression: "e_yihuo", motion: "b_shanzi", priority: 2 });
    expect(resolveEmotion("happy", 0.1)).toBeNull();
    expect(resolveEmotion("unknown", 1)).toEqual(emotionMap.default);
  });

  it("rejects malformed emotion maps", () => {
    expect(() => normalizeEmotionMap({ emotions: {}, default: null })).toThrow();
  });

  it("exports and validates the first scene manifest with existing model paths", () => {
    expect(getSceneManifest()).toBe(foundationHall);
    expect(validateSceneManifest(foundationHall)).toMatchObject({
      id: "foundation-hall",
      character: { modelId: "314701", modelUrl: "/assets/live2d/wmz/314701/v3a7_314701_wmz.model3.json" },
    });
    expect(() => getSceneManifest("missing")).toThrow("Unknown scene");
    expect(() => validateSceneManifest({ ...foundationHall, background: { ...foundationHall.background, width: 0 } })).toThrow();
  });

  it("loads all three existing interaction regions and bilingual stages", () => {
    expect(interactionMap.map((region) => region.id)).toEqual(["head", "body", "lower"]);
    expect(interactionMap.every((region) => region.stages.every((stage) => stage.tts && stage.tts_en))).toBe(true);
  });
});
