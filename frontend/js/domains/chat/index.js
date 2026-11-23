/**
 * domains/chat/index.js —— 聊天域门面。
 *
 * 公开 API 与重构前 window.RoleplayChat **逐项一致**：
 *   send(text, opts) / getSessionId()
 * 消费方（实测）：pet.js 用 send；chat.js 内部用 getSessionId。
 *
 * ⚠️ 时机约束（本次实测得到，踩过）：
 * chat.js 是**经典脚本**，在解析到就立即执行；本模块是 module，**一定晚于所有
 * 经典脚本**。pet.html 里 pet.js 也在解析时执行，但 pet.js 对 RoleplayChat 的
 * 访问发生在 `send()` **函数体内**（运行时才读 window.RoleplayChat），
 * 且有 `typeof !== "function"` 守卫，因此模块晚执行**不会**造成首屏崩溃。
 * 反过来说：若将来把 pet.js 的读取提到顶层，这里就会坏。
 */

import * as chatPanel from "./chat-panel.js";
import { getSessionId, resetSessionId } from "./chat-text.js";

export const send = (text, opts) => chatPanel.sendMessage(text, opts);
export { getSessionId, resetSessionId };
export const debugState = chatPanel.debugState;

if (typeof window !== "undefined") {
  window.RoleplayChat = { send, getSessionId };
  window.RoleplayChat.__module = true;

  // 自举：原 chat.js 在 IIFE 末尾按 PET_MODE 决定是否做页面级初始化，
  // 模块化后同样在解析完成时自己初始化一次。
  function boot() {
    try {
      chatPanel.init();
    } catch (err) {
      console.warn("[chat] 初始化失败：", err && err.message);
    }
  }
  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", boot, { once: true });
  } else {
    boot();
  }
}
