import { describe, expect, it } from "vitest";
import {
  DEFAULT_LOOK,
  LIVE2D_MODELS,
  SPINE_ACTIONS,
  SPINE_EMOTION_IDS,
  SPINE_MODELS,
  buildLive2DExpressionViews,
  buildLive2DMotionViews,
  buildSpineMotionViews,
  findLive2DModel,
  findSpineModel,
  live2DModelDetail,
  lookName,
  normalizeLook,
  sameLook,
  spineActionIdsFor,
} from "./model-catalog";

// 这三组清单是 2026-12-17 从 frontend/assets/live2d/wmz/*/*.model3.json 实读出来的
// （Expressions[].Name 与 FileReferences.Motions 的键）。改模型资产时这里要同步改。
const MODEL_314701 = {
  expressions: ["e_idle", "e_yansu", "e_weixiao", "e_nanguo", "e_yihuo", "e_mianju"],
  motions: [
    "b_diantou", "b_idle", "b_liaofa", "b_shanzi", "b_shanzi1", "b_shanzi2", "b_shanzi2_1",
    "b_shanzi2_2", "b_shanzi3", "b_taishou", "b_yaotou", "b_zhelian", "t_bizui", "t_idle",
    "t_mianju", "t_mianju_bizui", "t_nanguo", "t_nanguo_bizui", "t_weixiao", "t_weixiao_bizui",
    "t_yansu", "t_yansu_bizui", "t_yihuo", "t_yihuo_bizui",
  ],
};
const MODEL_314702 = {
  expressions: ["e_nanguo", "e_yihuo", "e_idle", "e_weixiao", "e_mianju", "e_yansu"],
  motions: ["b_feie", ...MODEL_314701.motions],
};
const MODEL_314704 = {
  expressions: ["e_yansu", "e_lengmo", "e_idle", "e_weixiao", "e_nanguo", "e_biyan", "e_yihuo"],
  motions: [
    "b_diantou", "b_feie", "b_fuxiong", "b_gongsheng", "b_huashu", "b_huazhang", "b_idle",
    "b_liaofa", "b_taishou", "b_yaotou", "t_biyan", "t_biyan_bizui", "t_bizui", "t_idle",
    "t_lengmo", "t_lengmo_bizui", "t_nanguo", "t_nanguo_bizui", "t_weixiao", "t_weixiao_bizui",
    "t_yansu", "t_yansu_bizui", "t_yihuo", "t_yihuo_bizui",
  ],
};

describe("造型目录 · Live2D 三套", () => {
  it("三套模型、id 与资源路径互不相同", () => {
    expect(LIVE2D_MODELS.map((m) => m.id)).toEqual(["314701", "314702", "314704"]);
    expect(new Set(LIVE2D_MODELS.map((m) => m.url)).size).toBe(3);
    expect(new Set(LIVE2D_MODELS.map((m) => m.name)).size).toBe(3);
  });

  it("每套的计数与资产实读一致（神情数 / 动作组数）", () => {
    const cases = [
      ["314701", MODEL_314701],
      ["314702", MODEL_314702],
      ["314704", MODEL_314704],
    ] as const;
    for (const [id, model] of cases) {
      const def = findLive2DModel(id);
      expect(def.expressionIds).toEqual(model.expressions);
      expect(def.expressionCount).toBe(model.expressions.length);
      expect(def.motionCount).toBe(model.motions.length);
      expect(def.url.startsWith("/assets/live2d/wmz/")).toBe(true);
    }
  });

  it("神情菜单：默认 314701 仍是旧版的六格与顺序（e2e / a11y 依赖）", () => {
    const views = buildLive2DExpressionViews(MODEL_314701.expressions);
    expect(views.map((v) => v.id)).toEqual([
      "e_idle",
      "e_weixiao",
      "e_nanguo",
      "e_yansu",
      "e_yihuo",
      "e_mianju",
    ]);
    expect(views[1].label).toBe("微笑");
  });

  it("神情菜单：314704 有七格且含独有的冷漠 / 闭眼，不含面具", () => {
    const ids = buildLive2DExpressionViews(MODEL_314704.expressions).map((v) => v.id);
    expect(ids).toHaveLength(7);
    expect(ids).toContain("e_lengmo");
    expect(ids).toContain("e_biyan");
    expect(ids).not.toContain("e_mianju");
    expect(ids[0]).toBe("e_idle"); // 界面顺序固定：e_idle 永远排第一
  });

  it("神情菜单：314702 与 314701 同一组（模型文件里顺序不同，界面结果一致）", () => {
    expect(buildLive2DExpressionViews(MODEL_314702.expressions)).toEqual(
      buildLive2DExpressionViews(MODEL_314701.expressions),
    );
  });

  it("神情菜单：未知的新神情不丢——追加在后并回退用原始 id 作标签", () => {
    const views = buildLive2DExpressionViews(["e_idle", "e_newthing", "e_weixiao"]);
    expect(views.map((v) => v.id)).toEqual(["e_idle", "e_weixiao", "e_newthing"]);
    expect(views[2].label).toBe("e_newthing");
  });

  it("动作菜单：只列真实拥有的招牌动作；314704 多出独有动作且没有扇子", () => {
    const ids314701 = buildLive2DMotionViews(MODEL_314701.motions).map((v) => v.id);
    expect(ids314701).toEqual([
      "b_diantou", "b_liaofa", "b_taishou", "b_yaotou", "b_shanzi", "b_zhelian", "t_weixiao", "t_yihuo",
    ]);
    const ids314702 = buildLive2DMotionViews(MODEL_314702.motions).map((v) => v.id);
    expect(ids314702).toContain("b_feie");
    expect(ids314702).toContain("b_shanzi");
    const ids314704 = buildLive2DMotionViews(MODEL_314704.motions).map((v) => v.id);
    expect(ids314704).toEqual([
      "b_diantou", "b_liaofa", "b_taishou", "b_yaotou", "b_feie", "b_fuxiong", "b_gongsheng",
      "b_huashu", "b_huazhang", "t_weixiao", "t_yihuo",
    ]);
    expect(ids314704).not.toContain("b_shanzi");
    expect(ids314704).not.toContain("b_zhelian");
  });

  it("动作菜单：每个 id 都有中文名，且不为空", () => {
    for (const views of [
      buildLive2DMotionViews(MODEL_314701.motions),
      buildLive2DMotionViews(MODEL_314702.motions),
      buildLive2DMotionViews(MODEL_314704.motions),
    ]) {
      for (const view of views) expect(view.label && view.label !== view.id).toBe(true);
    }
  });

  it("造型卡片用的详情 = 该造型真实神情（314704 七格）", () => {
    expect(live2DModelDetail(findLive2DModel("314704")).expressions).toHaveLength(7);
    expect(live2DModelDetail(findLive2DModel("314701")).expressions).toHaveLength(6);
  });
});

describe("造型目录 · Spine 三只", () => {
  it("三只小人 id 与 .skel / .atlas 一一对应", () => {
    expect(SPINE_MODELS.map((m) => m.id)).toEqual(["314701_s", "314701", "314702"]);
    for (const m of SPINE_MODELS) {
      expect(m.skelUrl).toMatch(/^\/assets\/spine\/.+_room\.skel$/);
      expect(m.atlasUrl).toMatch(/^\/assets\/spine\/.+\.atlas$/);
    }
    const atlases = SPINE_MODELS.map((m) => m.atlasUrl);
    expect(new Set(atlases).size).toBe(3);
  });

  it("简化版只有 idle 时，动作菜单只剩轻触互动与标准待机", () => {
    expect(spineActionIdsFor(["idle"])).toEqual(["click", "idle"]);
  });

  it("完整版（9 段动画）动作菜单按 SPINE_ACTIONS 的固定顺序展开", () => {
    const full = ["click", "hit", "idle", "idle_birthday_loop", "idle_birthday_up", "idle_room", "interact", "sleep", "walk"];
    const ids = spineActionIdsFor(full);
    expect(ids).toEqual(["click", "hit", "walk", "sleep", "idle_room", "idle_birthday_up", "idle_birthday_loop", "idle"]);
    // 菜单顺序 = SPINE_ACTIONS 的顺序（稳定，不随 .skel 名次变化）
    const order = SPINE_ACTIONS.map((a) => a.id);
    expect([...ids].sort((a, b) => order.indexOf(a) - order.indexOf(b))).toEqual(ids);
  });

  it("没有任何动画时只剩 click（RoleplaySpine.click 会回落待机，不会空转）", () => {
    expect(spineActionIdsFor([])).toEqual(["click"]);
  });

  it("buildSpineMotionViews 只保留给定 id，且都带中文名", () => {
    const views = buildSpineMotionViews(["click", "idle", "nope"]);
    expect(views.map((v) => v.id)).toEqual(["click", "idle"]);
    expect(views.every((v) => v.label.length > 0)).toBe(true);
  });

  it("小人的情绪菜单是 15 类里的 7 个，含 neutral 且在首位", () => {
    expect(SPINE_EMOTION_IDS).toHaveLength(7);
    expect(SPINE_EMOTION_IDS[0]).toBe("neutral");
  });
});

describe("造型目录 · 归一与查找", () => {
  it("默认造型是 Live2D 314701（保持既有行为）", () => {
    expect(DEFAULT_LOOK).toEqual({ kind: "live2d", id: "314701" });
    expect(normalizeLook(null)).toEqual(DEFAULT_LOOK);
    expect(normalizeLook(undefined)).toEqual(DEFAULT_LOOK);
  });

  it("合法的造型原样保留（三套 Live2D、三只 Spine）", () => {
    expect(normalizeLook({ kind: "live2d", id: "314704" })).toEqual({ kind: "live2d", id: "314704" });
    expect(normalizeLook({ kind: "spine", id: "314702" })).toEqual({ kind: "spine", id: "314702" });
    expect(normalizeLook({ kind: "spine", id: "314701_s" })).toEqual({ kind: "spine", id: "314701_s" });
  });

  it("脏值/跨类型/不存在的 id 一律回默认", () => {
    expect(normalizeLook("garbage")).toEqual(DEFAULT_LOOK);
    expect(normalizeLook({ kind: "live2d", id: "nope" })).toEqual(DEFAULT_LOOK);
    expect(normalizeLook({ kind: "spine", id: "314704" })).toEqual(DEFAULT_LOOK); // 314704 是 Live2D，不是 Spine
    expect(normalizeLook({ kind: "live2d", id: "314701_s" })).toEqual(DEFAULT_LOOK); // 反之亦然
    expect(normalizeLook({ kind: "video", id: "314701" })).toEqual(DEFAULT_LOOK);
  });

  it("find* 找不到时回落列表首项", () => {
    expect(findLive2DModel("nope").id).toBe("314701");
    expect(findSpineModel("nope").id).toBe("314701_s");
  });

  it("lookName 给出中文显示名", () => {
    expect(lookName({ kind: "live2d", id: "314702" })).toBe("无名·无尽路");
    expect(lookName({ kind: "spine", id: "314701" })).toBe("314701 · 初始皮肤");
  });

  it("sameLook 只有类型与 id 都相同才为真", () => {
    expect(sameLook({ kind: "live2d", id: "314701" }, { kind: "live2d", id: "314701" })).toBe(true);
    expect(sameLook({ kind: "live2d", id: "314701" }, { kind: "live2d", id: "314702" })).toBe(false);
    expect(sameLook({ kind: "live2d", id: "314701" }, { kind: "spine", id: "314701" })).toBe(false);
    expect(sameLook(null, { kind: "live2d", id: "314701" })).toBe(false);
  });
});
