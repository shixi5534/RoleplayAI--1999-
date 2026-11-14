/**
 * domains/chat/chat-text.js —— 纯文本逻辑（无 DOM、无网络、无状态）。
 *
 * 抽出来的理由：这三段是整个聊天域里**唯一能被单独验证**的逻辑，
 * 而它们恰恰是最容易出错的地方（正则剥离指令时吃掉换行 → 分条失效）。
 * 原实现把它们埋在 1375 行 IIFE 里，只能靠肉眼读。
 */

/** 情绪中文名。15 类全链路穿透（后端 emotion 事件 → 芯片 + 数字人）。 */
export const EMOTION_CN = {
  happy: "开心",
  sad: "难过",
  angry: "生气",
  anxious: "焦虑",
  surprise: "惊讶",
  fear: "害怕",
  neutral: "平静",
  love: "爱意",
  grateful: "感激",
  excited: "兴奋",
  disappointed: "失望",
  lonely: "孤独",
  embarrassed: "害羞",
  confused: "困惑",
  sleepy: "困倦",
};

/** 情绪父类分组（芯片着色用）：happy 系 / sad 系 / anxious 系 / neutral 系 */
export const EMOTION_GROUP = {
  love: "happy", grateful: "happy", excited: "happy",
  disappointed: "sad", lonely: "sad",
  embarrassed: "anxious", confused: "anxious", sleepy: "neutral",
};

export const GROUP_CLASS = {
  happy: "emotion-chip-happy",
  sad: "emotion-chip-sad",
  anxious: "emotion-chip-anxious",
  neutral: "emotion-chip-neutral",
};

/** 关键词 → Live2D 动作组（用户发言时即时触发一个手势，让角色反应更活） */
export const GESTURES = {
  谢谢: "b_diantou", 感谢: "b_diantou", 多谢: "b_diantou",
  再见: "b_shanzi", 拜拜: "b_shanzi", 晚安: "b_shanzi",
  你好: "b_taishou", 在吗: "b_taishou", 嗨: "b_taishou",
  笑: "b_liaofa", 开心: "b_liaofa", 喜欢: "t_weixiao", 爱: "t_weixiao",
  难过: "t_nanguo", 伤心: "t_nanguo", 哭: "t_nanguo",
  生气: "b_yaotou", 讨厌: "b_yaotou", 烦: "b_yaotou",
  怕: "b_zhelian", 害怕: "b_zhelian", 吓: "b_zhelian",
  天哪: "t_yihuo", 不敢相信: "t_yihuo", 居然: "t_yihuo", 竟然: "t_yihuo",
  为什么: "b_shanzi", 什么: "b_shanzi", 怎么: "b_shanzi", 如何: "b_shanzi",
};

export const WELCOME = "（面具微微偏了偏）……来了啊。坐吧，想说什么都行，我在这儿听着。";

export const SESSION_KEY = "roleplay_session_id";

/** 每浏览器稳定且唯一的会话 id（localStorage 持久化），实现跨轮次记忆。 */
export function getSessionId() {
  let id = null;
  try { id = localStorage.getItem(SESSION_KEY); } catch { /* 隐私模式 */ }
  if (!id) {
    id =
      (window.crypto && window.crypto.randomUUID && window.crypto.randomUUID()) ||
      "sess-" + Date.now() + "-" + Math.random().toString(16).slice(2);
    try { localStorage.setItem(SESSION_KEY, id); } catch { /* 忽略 */ }
  }
  return id;
}

export function resetSessionId() {
  try { localStorage.removeItem(SESSION_KEY); } catch { /* 忽略 */ }
}

/** 从用户发言里挑出第一个命中的手势关键词，返回动作组名或 null。 */
export function detectGesture(text) {
  const s = String(text || "");
  for (const key in GESTURES) {
    if (s.indexOf(key) !== -1) return GESTURES[key];
  }
  return null;
}

/**
 * 解析文本中的 {动作：动作名} / {动作:动作名} / {action:motion} 指令。
 * 支持全角/半角冒号、中英文关键词，一次可含多个指令。
 *
 * ⚠️ 清理残留空格时**只能用 replace，不能用 trim()**：
 * trim() 会把换行一起吃掉，而后端是逐 token 流式，换行几乎总是独立 chunk。
 * 一旦换行被吃掉，上层「按 \n 分成多条气泡」的逻辑就永远收不到分隔符，
 * 表现为分条失效 + 句子粘连。原实现有这段注释，这里保留同样的实现与理由。
 *
 * @returns {{motions: string[], clean: string}}
 */
export function parseActionCommands(text) {
  const motions = [];
  let clean = String(text == null ? "" : text);
  const re = /\{[ \t]*(?:动作|action|Action)[ \t]*[:：][ \t]*([^}]+?)[ \t]*\}/g;
  clean = clean.replace(re, (_, name) => {
    const m = String(name).trim();
    if (m) motions.push(m);
    return ""; // 从显示文本中剥离指令标记
  });
  clean = clean.replace(/[ \t]{2,}/g, " ").replace(/^[ \t]+|[ \t]+$/g, "");
  return { motions, clean };
}

/** 情绪 → 芯片文案（未知情绪兜底显示原文，不崩）。 */
export function emotionLabel(emotion) {
  return EMOTION_CN[emotion] || emotion || "";
}

/** 情绪 → 芯片 CSS 类。 */
export function emotionChipClass(emotion) {
  const group = EMOTION_GROUP[emotion] || emotion;
  return "emotion-chip " + (GROUP_CLASS[group] || "");
}
