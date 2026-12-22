import type { Session } from "../types";

export function newId(prefix = "m"): string {
  try {
    return `${prefix}-${crypto.randomUUID()}`;
  } catch {
    return `${prefix}-${Date.now()}-${Math.random().toString(36).slice(2, 9)}`;
  }
}

/** 内联动作指令：`{动作: 微笑}` / `{action: nod}`。限定单行、以 `}` 结束。 */
export const MOTION_DIRECTIVE = /\{[ \t]*(?:动作|action|Action)[ \t]*[:：][ \t]*([^}\n]*?)[ \t]*\}/g;

/**
 * 去掉内联动作指令，其余字符**原样保留**（包括空白）。
 *
 * 流式渲染只能做这一步：分片之间的空白是有意义的（英文词间空格、代码缩进），
 * 逐片压缩空白会把它们吃掉——2026-12-19 之前的实现就是这么损坏英文回复与代码块的。
 */
export function stripMotionDirectives(text: string): { clean: string; motions: string[] } {
  const motions: string[] = [];
  const clean = text.replace(MOTION_DIRECTIVE, (_match, name: string) => {
    const motion = name.trim();
    if (motion) motions.push(motion);
    return "";
  });
  return { clean, motions };
}

/**
 * 把连续空白压成一个空格并去掉首尾空白。只用于朗读、导出这类「整段成文」的场合；
 * **不要**对流式分片调用。
 */
function collapseWhitespace(text: string): string {
  return text.replace(/[ \t]{2,}/g, " ").replace(/^[ \t]+|[ \t]+$/g, "");
}

const EMOTION_CN: Record<string, string> = {
  happy: "愉悦",
  sad: "难过",
  angry: "生气",
  anxious: "不安",
  surprise: "惊讶",
  fear: "害怕",
  neutral: "平静",
  love: "心动",
  grateful: "感激",
  excited: "雀跃",
  disappointed: "失落",
  lonely: "孤独",
  embarrassed: "局促",
  confused: "困惑",
  sleepy: "困倦",
};

export function emotionLabel(emotion?: string): string {
  if (!emotion) return "平静";
  return EMOTION_CN[emotion] ?? emotion;
}

export function primaryName(name: string): string {
  return name.split(/[（(]/)[0].trim() || name;
}

export function secondaryName(name: string): string {
  const match = name.match(/[（(]([^）)]+)[）)]/);
  return match ? match[1] : "";
}

export function relativeTime(timestamp: number, now = Date.now()): string {
  const diff = Math.max(0, now - timestamp);
  if (diff < 60_000) return "刚刚";
  if (diff < 3_600_000) return `${Math.floor(diff / 60_000)} 分钟前`;
  if (diff < 86_400_000) return `${Math.floor(diff / 3_600_000)} 小时前`;
  if (diff < 604_800_000) return `${Math.floor(diff / 86_400_000)} 天前`;
  return new Date(timestamp).toLocaleDateString("zh-CN", { month: "short", day: "numeric" });
}

export function clockTime(timestamp: number): string {
  return new Date(timestamp).toLocaleTimeString("zh-CN", { hour: "2-digit", minute: "2-digit" });
}

export function greetingByHour(now = new Date()): string {
  const hour = now.getHours();
  if (hour < 5) return "夜深了";
  if (hour < 11) return "早上好";
  if (hour < 14) return "午安";
  if (hour < 18) return "下午好";
  return "晚上好";
}

export function deriveTitle(text: string): string {
  const compact = text.replace(/\s+/g, " ").trim();
  if (!compact) return "新的对话";
  return compact.length > 20 ? `${compact.slice(0, 20)}…` : compact;
}

export function formatBytes(bytes: number): string {
  if (!Number.isFinite(bytes) || bytes <= 0) return "0 B";
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / 1024 / 1024).toFixed(1)} MB`;
}

export function formatDate(timestamp: number): string {
  if (!timestamp) return "较早";
  return new Date(timestamp * 1000).toLocaleDateString("zh-CN", {
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
  });
}

/** Remove formatting that should not be read aloud or exported as plain prose. */
export function plainText(markdown: string): string {
  return collapseWhitespace(stripMotionDirectives(markdown).clean)
    .replace(/```[\s\S]*?```/g, "（代码块）")
    .replace(/!\[([^\]]*)\]\([^)]*\)/g, "$1")
    .replace(/\[([^\]]+)\]\([^)]*\)/g, "$1")
    .replace(/[*_`>#~]/g, "")
    .replace(/^\s*[-+]\s+/gm, "")
    .replace(/\n{2,}/g, "。")
    .replace(/\s+/g, " ")
    .trim();
}

export function sessionToMarkdown(session: Session, characterName: string): string {
  const lines: string[] = [
    `# ${session.title}`,
    "",
    `- 角色：${characterName}`,
    `- 开始时间：${new Date(session.createdAt).toLocaleString("zh-CN")}`,
    `- 消息数：${session.messages.length}`,
    "",
    "---",
    "",
  ];
  for (const message of session.messages) {
    if (message.pending || message.error || !message.content.trim()) continue;
    lines.push(`## ${message.role === "user" ? "我" : characterName} · ${clockTime(message.createdAt)}`, "");
    lines.push(message.content.trim(), "");
  }
  lines.push("---", "", "_Exported from Lunaria · 夜航手记_");
  return lines.join("\n");
}

export function friendlyErrorMessage(raw: unknown): string {
  if (typeof raw === "string") return raw;
  if (raw && typeof raw === "object") {
    const record = raw as Record<string, unknown>;
    if (typeof record.detail === "string") return record.detail;
    if (Array.isArray(record.detail)) {
      return record.detail
        .map((item) => (item && typeof item === "object" ? String((item as { msg?: string }).msg ?? "") : String(item)))
        .filter(Boolean)
        .join("；");
    }
    if (typeof record.message === "string") return record.message;
  }
  return "请求没有成功，请稍后再试";
}

export function clamp(value: number, min: number, max: number): number {
  return Math.min(max, Math.max(min, value));
}
