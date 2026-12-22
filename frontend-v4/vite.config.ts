import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// 与 frontend-v3 同一后端。开发与预览都把接口和 /assets（Live2D 运行时与模型）代理到 8000。
const backend = "http://127.0.0.1:8000";
const proxy = {
  "/chat": backend,
  "/api": backend,
  "/voice": backend,
  "/health": backend,
  "/assets": backend,
};

const REACT_PACKAGES = new Set(["react", "react-dom", "scheduler", "loose-envify", "js-tokens", "use-sync-external-store"]);
const MARKDOWN_RE =
  /^(react-markdown|remark(?:-[a-z0-9-]+)?|rehype-[a-z0-9-]+|micromark(?:-[a-z0-9-]+)?|mdast-util-[a-z0-9-]+|mdast-[a-z0-9-]+|hast-util-[a-z0-9-]+|unified|unist-util-[a-z0-9-]+|unist-[a-z0-9-]+|vfile(?:-[a-z0-9-]+)?|property-information|space-separated-tokens|comma-separated-tokens|decode-named-character-reference|character-entities(?:-[a-z0-9-]+)?|character-reference-invalid|ccount|escape-string-regexp|markdown-table|mdurl|parse-entities|stringify-entities|html-url-attributes|style-to-object|inline-style-parser|estree-util-[a-z0-9-]+|trim-lines|trough|bail|extend|is-plain-obj|is-alphabetical|is-alphanumerical|is-decimal|is-hexadecimal|dequal|devlop|debug|ms|zwitch|longest-streak|@ungap\/structured-clone)$/;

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
  if (!pkg) return undefined;
  if (REACT_PACKAGES.has(pkg)) return "react";
  if (MARKDOWN_RE.test(pkg)) return "markdown";
  if (pkg === "lucide-react") return "icons";
  if (pkg.startsWith("@fontsource")) return undefined;
  return "vendor";
}

export default defineConfig({
  plugins: [react()],
  base: "./",
  build: {
    outDir: "dist",
    assetsDir: "static",
    sourcemap: false,
    chunkSizeWarningLimit: 600,
    rollupOptions: { output: { manualChunks } },
  },
  server: { proxy },
  preview: { proxy },
  test: {
    environment: "node",
    include: ["src/**/*.test.ts"],
  },
});
