import { defineConfig } from "vite";
import type { UserConfig } from "vite";
import type { InlineConfig } from "vitest";
import react from "@vitejs/plugin-react";

// `test` 字段的类型在这里显式声明，而不是用 `vitest/config` 的 defineConfig：
// vitest 2.1 内嵌的是 vite 5，那份 defineConfig 用的是内嵌 vite 5 的 Plugin 类型，与顶层
// vite 6 + @vitejs/plugin-react 对不上；它对 vite `UserConfig` 的模块扩充也落不到顶层类型上。
type ViteConfig = UserConfig & { test?: InlineConfig };

const backend = "http://127.0.0.1:8000";

/**
 * 构建产物分包策略（仅按 node_modules 包名分组，应用源码不参与）：
 *
 *  - react   : React 运行时全家桶（react / react-dom / scheduler 及它们的
 *              CJS 辅助包）。必须放在同一个 chunk 里——react-dom/client 与
 *              react 的 jsx-runtime、scheduler 之间有严格的初始化顺序，
 *              拆开会产生 "Circular dependency" 或 TDZ/undefined 运行时错误。
 *  - markdown: react-markdown + remark-gfm 及其整条 unified/micromark/mdast/
 *              hast 语法依赖闭包。只被 Markdown 组件使用，与其他 vendor 无耦合。
 *  - icons   : lucide-react。它是 ESM + "sideEffects: false"，Rollup 会在
 *              manualChunks 之前先做 tree-shaking，因此这里只会落入真正被
 *              import 的图标（不是整包）。
 *  - vendor  : 兜底：其余 node_modules 三方依赖放一个 chunk，避免散落。
 *
 * 应用源码（src/**）一律返回 undefined，交给 Rollup 按入口/动态 import 自动
 * 切分：lead 对 drawers（CharacterDrawer / KnowledgeDrawer / ModelDrawer /
 * VoiceDrawer / SettingsDrawer）做 dynamic import 后，它们会各自成为独立的
 * 懒加载 chunk，不会被并进上面的任何 vendor 组。
 */
const REACT_PACKAGES = new Set([
  "react",
  "react-dom",
  "scheduler",
  // react / react-dom 的 CJS 产物依赖的极小辅助包：
  "loose-envify",
  "js-tokens",
  // 若 react-dom 的某版本引入 use-sync-external-store，也归入 react 组。
  "use-sync-external-store",
]);

const MARKDOWN_RE =
  /^(react-markdown|remark(?:-[a-z0-9-]+)?|rehype-[a-z0-9-]+|micromark(?:-[a-z0-9-]+)?|mdast-util-[a-z0-9-]+|mdast-[a-z0-9-]+|hast-util-[a-z0-9-]+|unified|unist-util-[a-z0-9-]+|unist-[a-z0-9-]+|vfile(?:-[a-z0-9-]+)?|property-information|space-separated-tokens|comma-separated-tokens|decode-named-character-reference|character-entities(?:-[a-z0-9-]+)?|character-reference-invalid|ccount|escape-string-regexp|markdown-table|mdurl|parse-entities|stringify-entities|html-url-attributes|style-to-object|inline-style-parser|estree-util-[a-z0-9-]+|trim-lines|trough|bail|extend|is-plain-obj|is-alphabetical|is-alphanumerical|is-decimal|is-hexadecimal|dequal|devlop|debug|ms|zwitch|longest-streak|@ungap\/structured-clone)$/;

const ICONS_RE = /^lucide-react$/;

/** 从 Rollup 的模块 id 里取出 npm 包名（含 scope），非 node_modules 返回 null。 */
function npmPackageName(id: string): string | null {
  const normalized = id.replace(/\\/g, "/");
  const marker = "/node_modules/";
  const idx = normalized.lastIndexOf(marker);
  if (idx === -1) return null;
  const rest = normalized.slice(idx + marker.length).split("/");
  if (rest[0].startsWith("@") && rest.length > 1) return `${rest[0]}/${rest[1]}`;
  return rest[0] || null;
}

function manualChunks(id: string): string | undefined {
  const pkg = npmPackageName(id);
  if (!pkg) return undefined; // 应用源码：交给 Rollup 按动态 import 自动切分
  if (REACT_PACKAGES.has(pkg)) return "react";
  if (MARKDOWN_RE.test(pkg)) return "markdown";
  if (ICONS_RE.test(pkg)) return "icons";
  if (pkg.startsWith("@fontsource")) return undefined; // 字体只产出 css/资源
  return "vendor";
}

const config: ViteConfig = {
  plugins: [react()],
  base: "/",
  build: {
    outDir: "dist",
    assetsDir: "static",
    sourcemap: false,
    // 分 chunk 后最大的 chunk（react ~140KB raw）仍远低于此值；从默认 500 调到
    // 600 只是避免后续 vendor 增长时误报，并不掩盖真正的超大 chunk。
    chunkSizeWarningLimit: 600,
    rollupOptions: {
      output: {
        manualChunks,
      },
    },
  },
  server: {
    proxy: {
      "/chat": backend,
      "/api": backend,
      "/voice": backend,
      "/health": backend,
      "/assets": backend,
      "/legacy": backend,
    },
  },
  test: {
    environment: "node",
    include: ["src/**/*.test.ts"],
  },
};

export default defineConfig(config);
