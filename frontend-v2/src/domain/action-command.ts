export interface ParsedActionText {
  motions: string[];
  clean: string;
}

export function parseActionCommands(text: unknown): ParsedActionText {
  const motions: string[] = [];
  let clean = text == null ? "" : String(text);
  clean = clean.replace(/\{[ \t]*(?:动作|action|Action)[ \t]*[:：][ \t]*([^}]+?)[ \t]*\}/g, (_, name: string) => {
    const motion = name.trim();
    if (motion) motions.push(motion);
    return "";
  });
  clean = clean.replace(/[ \t]{2,}/g, " ").replace(/^[ \t]+|[ \t]+$/g, "");
  return { motions, clean };
}

const GESTURES: Record<string, string> = {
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

export function detectGesture(text: string): string | null {
  for (const keyword of Object.keys(GESTURES)) {
    if (text.includes(keyword)) return GESTURES[keyword];
  }
  return null;
}
