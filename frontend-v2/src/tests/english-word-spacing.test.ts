import { readFileSync, readdirSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it } from "vitest";
import { turnReducer, initialTurnState } from "../domain/turn-reducer";

/**
 * ## 这些测试防的是什么（2026-12-09 实测的真实缺陷）
 *
 * 英文回复在页面上**整段粘连**，词间空格全部消失：
 *
 *   后端实际发出： "I'm not much for pep talks. I usually just sit nearby and wait."
 *   页面显示为：   "I' mnotmuchforpeptalks.Iusuallyjustsitnearbyandwait."
 *
 * 排查结论（逐层排除）：
 * - 后端 SSE chunk 带空格：`"Rain"`、`" makes"`、`" a"`、`" decent"` ✅
 * - 会话文件里存的是正确文本（含空格与弯引号） ✅
 * - `sse-parser` / `chat-stream` / `turn-reducer` / `SubtitleBox` 全是原样拼接 ✅
 * - 真正的元凶是 CSS：`.subtitle-text { overflow-wrap: anywhere }`
 *
 * `overflow-wrap: anywhere` 会把**空格本身**也视为可断点，并在断行处压成零宽。
 * 中文词间没有空格，所以这个问题**在中文场景完全看不出来**——
 * 它只会在英文（以及任何以空格分词的文字）上暴露。
 *
 * 这类"只在某种语言下才现形"的缺陷最容易漏测，所以这里同时守两层：
 * 1. 数据层：任意切分方式的 chunk 拼接后必须逐字节等于原句；
 * 2. 样式层：对话/历史文本不得再用 `overflow-wrap: anywhere`。
 */

// ═══════════════ 1) 数据层：chunk 拼接必须保真 ═══════════════
describe("English chunk reassembly", () => {
  /** 后端真实发出的 chunk 序列（实测抓包）。 */
  const REAL_CHUNKS = ["Rain", " makes", " a", " decent", " excuse", " to", " stay", " in."];

  it("concatenating real chunks preserves every space", () => {
    const reply = REAL_CHUNKS.reduce((acc, chunk) => acc + chunk, "");
    expect(reply).toBe("Rain makes a decent excuse to stay in.");
    // 8 个词 → 7 个词间空格。把空格单独数出来，
    // 因为"拼接后文字看起来对、空格却少了"正是这次 bug 的形态。
    expect((reply.match(/ /g) ?? []).length).toBe(7);
  });

  it("reassembles through turnReducer without losing spaces", () => {
    let state = turnReducer(initialTurnState, { type: "start" });
    for (const text of REAL_CHUNKS) state = turnReducer(state, { type: "chunk", text });
    expect(state.currentReply).toBe("Rain makes a decent excuse to stay in.");
  });

  it("handles the curly apostrophe the model actually emits", () => {
    // 实测模型用的是 U+2019 而不是 ASCII 撇号，不能因为"看着像引号"就被过滤。
    const chunks = ["I", "’m", " not", " much", " for", " pep", " talks."];
    const reply = chunks.reduce((acc, c) => acc + c, "");
    expect(reply).toBe("I’m not much for pep talks.");
  });

  it("single-character chunks (worst case streaming) still round-trip", () => {
    const sentence = "It works better than it should, if you don't mind the quiet.";
    let state = turnReducer(initialTurnState, { type: "start" });
    for (const ch of sentence) state = turnReducer(state, { type: "chunk", text: ch });
    expect(state.currentReply).toBe(sentence);
  });

  it("does not collapse multiple spaces the model intentionally emits", () => {
    let state = turnReducer(initialTurnState, { type: "start" });
    for (const text of ["a", "  ", "b"]) state = turnReducer(state, { type: "chunk", text });
    expect(state.currentReply).toBe("a  b");
  });
});

// ═══════════════ 2) 样式层：禁止再出现 overflow-wrap: anywhere ═══════════════
describe("subtitle CSS keeps word spacing", () => {
  const stylesDir = join(process.cwd(), "src", "styles");

  /**
   * 为什么这条断言值得存在：
   * `overflow-wrap: anywhere` 是个**看起来更"保险"的写法**（长单词也能断），
   * 所以很容易被后来的人"顺手统一"回去。没有这条守卫，这个 bug 会复发，
   * 而且仍然只在英文下才显形——中文测试永远发现不了。
   */
  it("no stylesheet uses overflow-wrap: anywhere", () => {
    const offenders: string[] = [];
    for (const file of readdirSync(stylesDir).filter((f) => f.endsWith(".css"))) {
      const source = readFileSync(join(stylesDir, file), "utf8");
      // 跳过注释行：注释里会出现这个词用于说明原因
      const codeLines = source
        .split("\n")
        .filter((line) => !line.trim().startsWith("/*") && !line.trim().startsWith("*"));
      codeLines.forEach((line, index) => {
        if (/overflow-wrap:\s*anywhere/.test(line)) {
          offenders.push(`${file}:${index + 1}`);
        }
      });
    }
    expect(offenders).toEqual([]);
  });

  it("the subtitle text rule uses break-word and keeps pre-wrap", () => {
    const css = readFileSync(join(stylesDir, "dialogue.css"), "utf8");
    const rule = css.match(/\.subtitle-text\s*\{[^}]*\}/)?.[0] ?? "";
    expect(rule).toContain("overflow-wrap: break-word");
    // pre-wrap 必须保留：后端 chunk 里的换行要照实呈现
    expect(rule).toContain("white-space: pre-wrap");
    expect(rule).not.toContain("word-break: break-all");
  });

  /**
   * 中文字距会把英文缩写拆开：`letter-spacing: 0.055em` 在撇号两侧都加空隙，
   * "don't" 于是渲染成 "don' t"。中文字距是刻意的排版节奏，不能全局删掉，
   * 所以必须有 `.is-latin` 这条归零规则，并由 SubtitleBox 按内容语种切换。
   */
  it("latin text zeroes the CJK letter-spacing", () => {
    const css = readFileSync(join(stylesDir, "dialogue.css"), "utf8");
    expect(css).toMatch(/\.subtitle-text\.is-latin\s*\{[^}]*letter-spacing:\s*0/);
  });
});

// ═══════════════ 3) 语种判据：CJK 检测必须覆盖真实回复 ═══════════════
describe("CJK detection used by the subtitle", () => {
  // 与 SubtitleBox.tsx 内联的正则保持同源逻辑。
  const isCjk = (text: string) => /[\u3400-\u9fff\u3040-\u30ff\uac00-\ud7af]/.test(text);

  it("detects Chinese replies", () => {
    expect(isCjk("这么个嗯法……（点点头）行，那我就往下问了。")).toBe(true);
  });

  it("treats pure English as latin", () => {
    expect(isCjk("I'm not much for pep talks. I usually just sit nearby.")).toBe(false);
  });

  it("treats English with curly apostrophes as latin", () => {
    // U+2019 不在 CJK 区间内，不会被误判成中文——这是模型实际输出的形态。
    expect(isCjk("It works better than it should, if you don’t mind the quiet.")).toBe(false);
  });

  it("treats mixed CJK+English as CJK (keep CJK spacing)", () => {
    // 中英混排时按中文排版走：字距对中文是必要的，英文段落会被挤一点但可读。
    expect(isCjk("他说 don't mind the quiet。")).toBe(true);
  });

  it("treats an empty reply as latin (no spacing shift on placeholder)", () => {
    expect(isCjk("")).toBe(false);
  });
});
