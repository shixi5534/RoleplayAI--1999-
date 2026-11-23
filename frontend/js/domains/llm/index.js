/**
 * domains/llm/index.js —— 模型切换域的对外门面（ES module 入口）。
 *
 * ## 为什么需要「load 时自举」而不是让 chat.js 调 init()
 *
 * 这是本次模块化**实测得到**的关键约束（不是猜测）：
 *
 *   经典脚本 vs 模块的执行时序
 *   - 普通 <script>（无 defer）在**解析到就立即执行**。
 *   - <script type="module"> 一律**延迟到文档解析完成后**再执行，与它写在第几行无关。
 *
 * 实测证据（.agent_tmp/frontend-smoke/probe-order.mjs）：
 *   a-classic-defer → b-module → c-classic-defer → d-module
 *   即便 module 写在两个 classic 之间，它仍然排在两者之后（defer 与 module 同队列）。
 *
 * 后果：chat.js（经典脚本）里的
 *   `if (window.RoleplayLLM) { window.RoleplayLLM.onChanged(...); window.RoleplayLLM.init(); }`
 * 在 chat.js 被解析时求值，此刻本模块**尚未执行**，于是整个 if 分支被静默跳过——
 * 不报错，只是 llm 永不 init、HUD 永远停在「加载中…」。
 * 这是「静默降级」型回归，靠看控制台是发现不了的，必须对比 HUD 文案才看得出。
 * （我确实踩到了：基线 HUD 是「OpenAI · cn:deepseek-v4.1-flash」，改后是「加载中…」。）
 *
 * 解决方案：既然模块一定在 load 之前执行完，就让模块**自己在 load 时自举**，
 * 并自己把 HUD 文案写上，不依赖 chat.js 那个被跳过的分支。
 * chat.js 的 guard 保持"无害跳过"，将来 chat.js 模块化后这段自举可以删掉。
 *
 * 公开 API 与重构前 llm-switch.js **逐项一致**：
 *   init / toggle / open / close / isOpen / buildOverride / getDisplayName / onChanged
 */

import * as llmPanel from "./llm-panel.js";

export const init = llmPanel.init;
export const toggle = llmPanel.toggle;
export const open = llmPanel.open;
export const close = llmPanel.close;
export const isOpen = llmPanel.isOpen;
export const buildOverride = llmPanel.buildOverride;
export const getDisplayName = llmPanel.getDisplayName;
export const onChanged = llmPanel.onChanged;

/** 调试入口，便于在控制台核对状态而不污染正式 API。 */
export const debugState = llmPanel._debugState;

const GLOBAL = {
  init, toggle, open, close, isOpen, buildOverride, getDisplayName, onChanged,
};

if (typeof window !== "undefined") {
  window.RoleplayLLM = GLOBAL;
  // 标记来源，便于排障时区分「经典脚本版」与「模块版」
  window.RoleplayLLM.__module = true;

  /**
   * 过渡期自举：写 HUD 与顶栏模型名。
   *
   * 为什么直接写 DOM 而不是发事件让 chat.js 画：
   * chat.js 的 onChanged 订阅在被跳过的那段分支里，此刻不存在订阅者。
   * 这里复现的正是 chat.js 原本的两处行为（实测自 chat.js:1366-1372 与 renderHUD）：
   *   - renderHUD():  hud.llm.textContent = RoleplayLLM.getDisplayName()
   *   - onChanged():  hud 刷新 + btn-llm-name.textContent = getDisplayName()
   * 数据源同为 getDisplayName()，因此显示结果与重构前一致。
   * 同时仍派发 llm:changed，供将来已模块化的订阅者使用。
   */
  function syncHud() {
    const name = getDisplayName();
    const hudLlm = document.getElementById("hud-llm");
    if (hudLlm) hudLlm.textContent = name;
  }

  function syncTopbar() {
    const btnName = document.getElementById("btn-llm-name");
    if (btnName) btnName.textContent = getDisplayName();
  }

  async function bootstrap() {
    try {
      await init();
    } catch (err) {
      // 面板不可用不能影响聊天主流程
      console.warn("[llm] 初始化失败：", err && err.message);
    }
    // 首屏：复现 chat.js 原本「onChanged 回调 + renderHUD」两处写入。
    // 必须在 init() **之后**写：init 内部会 await 拉 serverConfig，
    // 之前 getDisplayName() 还是「加载中…」。
    syncHud();
    syncTopbar();
    // 后续配置变化继续同步（等价于 chat.js 原本的 onChanged 回调）
    onChanged(() => {
      syncHud();
      syncTopbar();
    });
  }

  if (document.readyState === "complete") {
    // 极端情况：模块被动态注入且文档已加载完
    bootstrap();
  } else {
    window.addEventListener("load", bootstrap, { once: true });
  }
}
