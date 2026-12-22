/**
 * 造型目录（2026-12-17）
 * ─────────────────────────────────────────────────────────────
 * 前端 v3 的「多套造型」唯一清单：三套 Live2D 立绘 + 三只 Spine 小人。
 *
 * 数据来源（全部为仓库里的真实资产，勿凭记忆改）：
 *   Live2D：frontend/assets/live2d/wmz/<id>/<file>.model3.json（由 /assets 静态挂载）
 *           · 314701 v3a7_314701_wmz.model3.json  6 神情 / 24 动作组
 *           · 314702 v3a7_314702_wmz.model3.json  6 神情 / 25 动作组（多 b_feie）
 *           · 314704 314704.model3.json           7 神情 / 24 动作组（有 e_lengmo / e_biyan）
 *   Spine ：frontend/assets/spine/<file>.skel + .atlas（legacy spine.js 的 MODELS 同源）
 *           · 314701_s  仅 idle         · 314701  9 段   · 314702  9 段
 *
 * 约定：
 *   · `id` 与 `model3.json` / `.skel` 文件名里的模型号一致，是唯一权威标识。
 *   · 中文「名字」沿用 legacy live2d.js / spine.js 的显示名；`label`（神情/动作的中文名）
 *     是界面用拟名（legacy 注释里已有的照抄，其余按语义取），原始 id 才是契约。
 *   · 本文件纯数据 + 纯函数，无 DOM 依赖，可被 vitest（node 环境）直接跑。
 */

export type LookKind = "live2d" | "spine";

export interface StageLook {
  kind: LookKind;
  id: string;
}

export interface Live2DModelDef {
  id: string;
  /** 显示名（legacy live2d.js 的 name） */
  name: string;
  /** 一句话副题 */
  subtitle: string;
  /** model3.json 的站点路径（/assets 挂载） */
  url: string;
  glyph: string;
  /** 神情数（model3 的 FileReferences.Expressions 长度，实测） */
  expressionCount: number;
  /** 动作组数（model3 的 FileReferences.Motions 键数，实测） */
  motionCount: number;
  /** 真实神情名（model3 的 FileReferences.Expressions[].Name，原样） */
  expressionIds: string[];
  /** 独有之处（短句，给造型间展示用） */
  traits: string[];
}

export interface SpineModelDef {
  id: string;
  name: string;
  subtitle: string;
  skelUrl: string;
  atlasUrl: string;
  glyph: string;
  traits: string[];
}

/** Spine 的动画/情绪映射表（legacy spine.js 的 DEFAULTS 默认值，同源） */
export const SPINE_ANIMATION_MAP_URL = "/assets/spine/animation_map.json";
export const SPINE_EXPRESSION_MAP_URL = "/assets/spine/expression_map.json";

export const LIVE2D_MODELS: readonly Live2DModelDef[] = [
  {
    id: "314701",
    name: "无名·初见",
    subtitle: "第一次见面时的那套白裙与扇",
    url: "/assets/live2d/wmz/314701/v3a7_314701_wmz.model3.json",
    glyph: "初",
    expressionCount: 6,
    motionCount: 24,
    expressionIds: ["e_idle", "e_yansu", "e_weixiao", "e_nanguo", "e_yihuo", "e_mianju"],
    traits: ["专属神情 · 面具 e_mianju", "六种摇扇变体 b_shanzi*"],
  },
  {
    id: "314702",
    name: "无名·无尽路",
    subtitle: "无拘无束，唯一之路",
    url: "/assets/live2d/wmz/314702/v3a7_314702_wmz.model3.json",
    glyph: "路",
    expressionCount: 6,
    motionCount: 25,
    expressionIds: ["e_nanguo", "e_yihuo", "e_idle", "e_weixiao", "e_mianju", "e_yansu"],
    traits: ["独有长动作 · b_feie（约 16 秒）", "六种摇扇变体 b_shanzi*", "神情与「初见」相同"],
  },
  {
    id: "314704",
    name: "无名·沉影探戈",
    subtitle: "沉影探戈 · 另一支舞",
    url: "/assets/live2d/wmz/314704/314704.model3.json",
    glyph: "影",
    expressionCount: 7,
    motionCount: 24,
    expressionIds: ["e_yansu", "e_lengmo", "e_idle", "e_weixiao", "e_nanguo", "e_biyan", "e_yihuo"],
    traits: [
      "独有神情 · 冷漠 e_lengmo、闭眼 e_biyan",
      "独有动作 · 抚胸 / 共生 / 花束 / 花掌 / 飞蛾",
      "没有扇子、遮面与面具动作",
    ],
  },
];

export const SPINE_MODELS: readonly SpineModelDef[] = [
  {
    id: "314701_s",
    name: "314701 · 简化版",
    subtitle: "只有一段 idle 的轻量骨架——画面是打开的手提箱与灯，没有人物",
    skelUrl: "/assets/spine/314701_wmz_s_room.skel",
    atlasUrl: "/assets/spine/314701_wmz_s.atlas",
    glyph: "箱",
    traits: ["骨架动画仅 idle 一段（约 5.3 秒）", "画面上是手箱与灯（不是人形）", "桌面小人默认用它"],
  },
  {
    id: "314701",
    name: "314701 · 初始皮肤",
    subtitle: "完整版 room 骨骼小人",
    skelUrl: "/assets/spine/314701_wmz_room.skel",
    atlasUrl: "/assets/spine/314701_wmz.atlas",
    glyph: "偶",
    traits: ["9 段骨骼动画 · click / hit / idle* / interact / sleep / walk"],
  },
  {
    id: "314702",
    name: "314702 · 无拘无束·唯一之路",
    subtitle: "完整版 room 骨骼小人",
    skelUrl: "/assets/spine/314702_wmz_room.skel",
    atlasUrl: "/assets/spine/314702_wmz.atlas",
    glyph: "偶",
    traits: ["9 段骨骼动画 · 与 314701 完整版同一清单"],
  },
];

export const DEFAULT_LOOK: StageLook = { kind: "live2d", id: "314701" };

/** 舞台运行后向舞台上报的能力（Live2D：神情名/动作组名；Spine：情绪标签/动作 id）。 */
export interface StageCapabilities {
  kind: LookKind;
  modelId: string;
  expressions: string[];
  motions: string[];
}

/** 舞台句柄：Live2DStage 与 SpineStage 暴露同一形状，App / Stage 无差别驱动。 */
export interface StageHandle {
  applyEmotion: (emotion: string, score?: number) => void;
  playExpression: (name: string) => void;
  playMotion: (name: string, priority?: number) => boolean;
  interact: () => void;
}

/** 造型卡片用的神情清单（按界面顺序，来自该造型真实拥有的 expressionIds）。 */
export function live2DModelDetail(model: Live2DModelDef): { expressions: ExpressionView[] } {
  return { expressions: buildLive2DExpressionViews(model.expressionIds) };
}

export function findLive2DModel(id: string | null | undefined): Live2DModelDef {
  return LIVE2D_MODELS.find((item) => item.id === id) ?? LIVE2D_MODELS[0];
}

export function findSpineModel(id: string | null | undefined): SpineModelDef {
  return SPINE_MODELS.find((item) => item.id === id) ?? SPINE_MODELS[0];
}

/** 把任意（localStorage 里的旧值 / 脏值）归一成合法造型；非法一律回默认。 */
export function normalizeLook(value: unknown): StageLook {
  if (value && typeof value === "object") {
    const candidate = value as { kind?: unknown; id?: unknown };
    if (candidate.kind === "live2d" && typeof candidate.id === "string" && LIVE2D_MODELS.some((m) => m.id === candidate.id)) {
      return { kind: "live2d", id: candidate.id };
    }
    if (candidate.kind === "spine" && typeof candidate.id === "string" && SPINE_MODELS.some((m) => m.id === candidate.id)) {
      return { kind: "spine", id: candidate.id };
    }
  }
  return DEFAULT_LOOK;
}

export function lookName(look: StageLook): string {
  return look.kind === "live2d" ? findLive2DModel(look.id).name : findSpineModel(look.id).name;
}

export function sameLook(a: StageLook | null | undefined, b: StageLook | null | undefined): boolean {
  return !!a && !!b && a.kind === b.kind && a.id === b.id;
}

/* ───────────────────── Live2D：神情与动作的界面层 ───────────────────── */

export interface ExpressionView {
  id: string;
  label: string;
  glyph: string;
}

/**
 * 神情：模型真实拥有的（来自 model3.json Expressions，按 name）→ 界面顺序。
 * 顺序沿用旧版 v3 的六格（e_idle → e_weixiao 第二格，e2e/a11y 都按这个顺序点）；
 * 未知的新神情追加在后，绝不凭空造出不存在的按钮。
 */
export const EXPRESSION_INFO: Record<string, { label: string; glyph: string }> = {
  e_idle: { label: "平静", glyph: "静" },
  e_weixiao: { label: "微笑", glyph: "悦" },
  e_nanguo: { label: "难过", glyph: "忧" },
  e_yansu: { label: "严肃", glyph: "肃" },
  e_yihuo: { label: "疑惑", glyph: "疑" },
  e_mianju: { label: "面具", glyph: "面" },
  e_lengmo: { label: "冷漠", glyph: "冷" },
  e_biyan: { label: "闭眼", glyph: "眠" },
};

export const EXPRESSION_ORDER: readonly string[] = [
  "e_idle",
  "e_weixiao",
  "e_nanguo",
  "e_yansu",
  "e_yihuo",
  "e_mianju",
  "e_lengmo",
  "e_biyan",
];

export function buildLive2DExpressionViews(available: readonly string[]): ExpressionView[] {
  const set = new Set(available.map((name) => name.toLowerCase()));
  const views: ExpressionView[] = [];
  for (const id of EXPRESSION_ORDER) {
    if (!set.has(id)) continue;
    const info = EXPRESSION_INFO[id];
    views.push({ id, label: info?.label ?? id, glyph: info?.glyph ?? "·" });
    set.delete(id);
  }
  for (const extra of Array.from(set).sort()) {
    views.push({ id: extra, label: extra, glyph: "·" });
  }
  return views;
}

/** 动作的界面名：id 是 model3.json 的动作组名（唯一权威）；中文名是拟名。 */
export const LIVE2D_MOTION_LABELS: Record<string, string> = {
  b_diantou: "轻轻颔首",
  b_liaofa: "抬袖轻谈",
  b_taishou: "抬手致意",
  b_shanzi: "掩扇一笑",
  b_zhelian: "以手遮面",
  b_feie: "飞蛾掠影",
  b_fuxiong: "轻抚胸口",
  b_gongsheng: "共生",
  b_huashu: "捧起花束",
  b_huazhang: "花掌",
  b_yaotou: "无奈摇头",
  t_weixiao: "垂眸浅笑",
  t_yihuo: "微微一怔",
  t_nanguo: "黯然神伤",
  t_yansu: "正色",
  t_mianju: "覆上面具",
  t_lengmo: "冷眼相看",
  t_biyan: "阖目",
  t_bizui: "抿唇",
  t_idle: "静候",
  b_idle: "待机",
};

export const LIVE2D_MOTION_ORDER: readonly string[] = [
  "b_diantou",
  "b_liaofa",
  "b_taishou",
  "b_yaotou",
  "b_shanzi",
  "b_zhelian",
  "b_feie",
  "b_fuxiong",
  "b_gongsheng",
  "b_huashu",
  "b_huazhang",
  "t_weixiao",
  "t_yihuo",
];

/** 当前模型「招牌动作」菜单：只保留它真实拥有的动作组（按界面顺序）。 */
export function buildLive2DMotionViews(available: readonly string[]): Array<{ id: string; label: string }> {
  const set = new Set(available);
  const views: Array<{ id: string; label: string }> = [];
  for (const id of LIVE2D_MOTION_ORDER) {
    if (!set.has(id)) continue;
    views.push({ id, label: LIVE2D_MOTION_LABELS[id] ?? id });
  }
  return views;
}

/* ───────────────────── Spine 小人：情绪与动作 ───────────────────── */

/** Spine 的「神情」= 15 类情绪里挑 7 个，走 RoleplaySpine.emotion(tag)。 */
export const SPINE_EMOTION_VIEWS: readonly ExpressionView[] = [
  { id: "neutral", label: "平静", glyph: "静" },
  { id: "happy", label: "愉悦", glyph: "悦" },
  { id: "sad", label: "难过", glyph: "忧" },
  { id: "angry", label: "生气", glyph: "怒" },
  { id: "anxious", label: "不安", glyph: "虑" },
  { id: "surprise", label: "惊讶", glyph: "惊" },
  { id: "sleepy", label: "困倦", glyph: "困" },
];

export const SPINE_EMOTION_IDS: readonly string[] = SPINE_EMOTION_VIEWS.map((item) => item.id);

/**
 * Spine 的「动作」菜单 = 语义动作 → RoleplaySpine 的公开方法。
 * `needs` 是 .skel 里必须具备的原始动画名；缺了就不出现在菜单里。
 * click 不需要 needs：RoleplaySpine.click() 在没有 click 动画时会自动回落待机。
 */
export const SPINE_ACTIONS: ReadonlyArray<{ id: string; label: string; needs?: string }> = [
  { id: "click", label: "轻触互动" },
  { id: "hit", label: "受惊", needs: "hit" },
  { id: "walk", label: "踱步", needs: "walk" },
  { id: "sleep", label: "打盹", needs: "sleep" },
  { id: "idle_room", label: "房间待机", needs: "idle_room" },
  { id: "idle_birthday_up", label: "生日 · 起身", needs: "idle_birthday_up" },
  { id: "idle_birthday_loop", label: "生日 · 循环", needs: "idle_birthday_loop" },
  { id: "idle", label: "标准待机", needs: "idle" },
];

/** 给定骨架里实际存在的动画名，返回可用的动作 id（保持菜单顺序）。 */
export function spineActionIdsFor(animations: readonly string[]): string[] {
  const set = new Set(animations);
  return SPINE_ACTIONS.filter((action) => !action.needs || set.has(action.needs)).map((action) => action.id);
}

export function buildSpineMotionViews(ids: readonly string[]): Array<{ id: string; label: string }> {
  const set = new Set(ids);
  return SPINE_ACTIONS.filter((action) => set.has(action.id)).map((action) => ({ id: action.id, label: action.label }));
}

/** Spine 小人被轻触时的台词（取自 interact_map.json 的 body 区，三套 Live2D 共用的那几句）。 */
export const SPINE_INTERACT_LINES: ReadonlyArray<{ text: string; tts: string }> = [
  { text: "……在听。", tts: "在听。" },
  { text: "想说什么都可以。", tts: "想说什么都可以。" },
  { text: "坐近些，也无妨。", tts: "坐近些，也无妨。" },
];

/** 后端 done 事件给的 Live2D 表情名 → Spine 情绪标签（小人没有表情贴图，走情绪动画）。 */
export const SPINE_EXPRESSION_TO_EMOTION: Record<string, string> = {
  e_idle: "neutral",
  e_weixiao: "happy",
  e_nanguo: "sad",
  e_yansu: "angry",
  e_yihuo: "confused",
  e_mianju: "lonely",
  e_lengmo: "neutral",
  e_biyan: "sleepy",
};
