/**
 * domains/knowledge/index.js —— 知识库域门面。
 *
 * 公开 API 与重构前 window.KnowledgePanel 完全一致：
 *   open / close / toggle / refresh
 * 注意原全局名是 `KnowledgePanel`（**没有** Roleplay 前缀），
 * 与其它 11 个 Roleplay* 全局不一致。这里保留原名：
 * 改名字会破坏任何外部引用，而收益只是「看起来整齐」。
 */

import * as kbPanel from "./kb-panel.js";

export const open = kbPanel.openPanel;
export const close = kbPanel.closePanel;
export const toggle = kbPanel.togglePanel;
export const refresh = kbPanel.refreshAll;
export const debugState = kbPanel.debugState;

if (typeof window !== "undefined") {
  window.KnowledgePanel = { open, close, toggle, refresh };
  window.KnowledgePanel.__module = true;

  // 自举说明：本文件是 <script type="module">，**一定在所有经典脚本之后**执行，
  // 而经典脚本在解析到就立即执行。原 knowledge.js 是经典脚本，在自己的 IIFE 末尾
  // 直接调 init()；模块化后必须自己在「文档解析完成」时调 init()，
  // 否则 DOM 可能还没建好（例如本模块依赖的 #kb-backdrop 在 body 中）。
  function boot() {
    try {
      kbPanel.init();
    } catch (err) {
      console.warn("[knowledge] 初始化失败：", err && err.message);
    }
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", boot, { once: true });
  } else {
    boot();
  }
}
