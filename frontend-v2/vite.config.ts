import { fileURLToPath } from "node:url";
import react from "@vitejs/plugin-react";
import { defineConfig } from "vitest/config";

const backend = "http://127.0.0.1:8000";
const proxy = Object.fromEntries(
  ["/chat", "/api", "/voice", "/assets", "/js"].map((path) => [path, { target: backend, changeOrigin: true }]),
);

export default defineConfig({
  base: "/v2/",
  plugins: [react()],
  server: {
    proxy,
    fs: { allow: [fileURLToPath(new URL("../frontend/assets/live2d", import.meta.url))] },
  },
  test: {
    environment: "node",
    include: ["src/tests/**/*.test.ts"],
    restoreMocks: true,
  },
});
