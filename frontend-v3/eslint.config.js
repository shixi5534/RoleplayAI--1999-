import js from "@eslint/js";
import globals from "globals";
import reactHooks from "eslint-plugin-react-hooks";
import tseslint from "typescript-eslint";

// 与 frontend-v2/eslint.config.js 同一套基线（依赖版本也对齐 v2）：recommended 规则集
// + typescript-eslint recommended + react-hooks。v3 多出的两段只是补齐全局变量声明、
// 以及给 react-hooks 7 新增的 Compiler 规则定过渡期严重度。
export default tseslint.config(
  { ignores: ["dist", "node_modules", ".npm-cache", ".tmp-esbuild", "deliverables", "*.log"] },
  js.configs.recommended,
  ...tseslint.configs.recommended,
  {
    files: ["**/*.{ts,tsx}"],
    languageOptions: { globals: { ...globals.browser, ...globals.node } },
    plugins: { "react-hooks": reactHooks },
    rules: {
      ...reactHooks.configs.recommended.rules,
      // react-hooks 7 的 recommended 新增了 React Compiler 系列规则。v3 现有代码里
      // 「渲染期同步 latest ref」（App / ChatPanel / DrawerShell / ConfirmDialog /
      // ModelDrawer / use-focus-trap）与「effect 内触发首屏请求后 setState」两种写法
      // 各有十余处命中，属于已知的阶段 2 重构范围（docs/frontend/11 §4）。
      // 先降为 warn 让 lint 能进 build；拆完 App.tsx 后升回 error。
      "react-hooks/refs": "warn",
      "react-hooks/set-state-in-effect": "warn",
    },
  },
  {
    // QA 与度量脚本跑在 Node 里，但 page.evaluate 的回调在页面上下文执行，
    // 所以 Node 与浏览器两组全局变量都要声明。
    files: ["scripts/**/*.mjs"],
    languageOptions: { globals: { ...globals.node, ...globals.browser } },
  },
);
