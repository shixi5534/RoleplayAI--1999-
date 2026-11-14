/**
 * domains/chat/chat-shortcuts.js —— 键盘快捷键。
 *
 * 单独成文件的原因：这段约 80 行、纯 switch 分派，是 chat-panel 里最独立的一块；
 * 混在装配文件里会让人看不清「谁在响应键盘」。规则本身完全沿用原 chat.js:941-1027。
 *
 * 三条不可破的守卫（都对应真实事故）：
 *  1. 输入框聚焦时除 Ctrl/⌘+K、Ctrl/⌘+Enter、Esc 外一律忽略（输入态豁免）。
 *  2. `if (mod) return;` —— 否则 Ctrl+C（复制）会命中 case "c" 清空对话记忆，
 *     Ctrl+F/T/1/2/=/() 还会劫持浏览器原生快捷键。
 *  3. Shift+方向键才微调位置（普通方向键留给页面滚动）。
 */

export function bindShortcuts(inputEl, ctx) {
  const {
    sendMessage, clearMemory, toggleHelp, closeHelp, switchModel,
    resetModelPos, nudgeModel, adjust, toggleModel, toggleTheme,
    charToggle, charIsOpen, llmIsOpen, llmClose, helpBackdrop, NUDGE_STEP,
  } = ctx;
  document.addEventListener("keydown", (e) => {
    const inInput = e.target === inputEl;
    const mod = e.ctrlKey || e.metaKey;

    // Ctrl/⌘+K：聚焦输入框（即使正在打字也生效）
    if (mod && !e.shiftKey && (e.key === "k" || e.key === "K")) {
      e.preventDefault();
      if (inputEl) inputEl.focus();
      return;
    }
    // Ctrl/⌘+Enter：发送
    if (mod && e.key === "Enter") {
      e.preventDefault();
      sendMessage();
      return;
    }
    // Esc：关闭弹层（模型 > 人设 > 帮助）；否则若正在输入则取消焦点
    if (e.key === "Escape") {
      if (llmIsOpen()) { llmClose(); return; }
      if (charIsOpen()) { charToggle(); return; }
      if (helpBackdrop && helpBackdrop.classList.contains("open")) { closeHelp(); return; }
      if (inInput && inputEl) { inputEl.blur(); return; }
    }

    // 以下快捷键在输入框聚焦时一律忽略（输入态豁免）
    if (inInput) return;
    // 剩余单键不响应 Ctrl/⌘ 组合（否则 Ctrl+C 会清空记忆）
    if (mod) return;

    // Alt+方向键：微调数值（Alt+Shift 档调速度/缩放）
    if (e.altKey) {
      if (!e.shiftKey) {
        switch (e.key) {
          case "ArrowUp": adjust("temperature", +1); e.preventDefault(); return;
          case "ArrowDown": adjust("temperature", -1); e.preventDefault(); return;
          case "ArrowLeft": adjust("emotion_threshold", -1); e.preventDefault(); return;
          case "ArrowRight": adjust("emotion_threshold", +1); e.preventDefault(); return;
        }
      } else {
        switch (e.key) {
          case "ArrowUp": adjust("typing_speed", +1); e.preventDefault(); return;
          case "ArrowDown": adjust("typing_speed", -1); e.preventDefault(); return;
          case "ArrowLeft": adjust("zoom", -1); e.preventDefault(); return;
          case "ArrowRight": adjust("zoom", +1); e.preventDefault(); return;
        }
      }
      return;
    }

    // Shift+方向键：微调数字人位置。普通方向键留给页面滚动，故要求 Shift。
    if (e.shiftKey) {
      switch (e.key) {
        case "ArrowUp": nudgeModel(0, -NUDGE_STEP); e.preventDefault(); return;
        case "ArrowDown": nudgeModel(0, +NUDGE_STEP); e.preventDefault(); return;
        case "ArrowLeft": nudgeModel(-NUDGE_STEP, 0); e.preventDefault(); return;
        case "ArrowRight": nudgeModel(+NUDGE_STEP, 0); e.preventDefault(); return;
      }
    }

    switch (e.key) {
      case "-": case "_": adjust("temperature", -1); return;
      case "=": case "+": adjust("temperature", +1); return;
      case "[": adjust("emotion_threshold", -1); return;
      case "]": adjust("emotion_threshold", +1); return;
      case ",": case "<": adjust("typing_speed", -1); return;
      case ".": case ">": adjust("typing_speed", +1); return;
      case "(": adjust("zoom", -1); return;
      case ")": adjust("zoom", +1); return;
      case "1": switchModel("314701"); return;
      case "2": switchModel("314702"); return;
      case "3": switchModel("314704"); return;
      case "f": case "F": resetModelPos(); return;
      case "r": case "R": if (e.shiftKey) { resetModelPos(); return; } break;
      case "m": case "M": toggleModel(); return;
      case "t": case "T": toggleTheme(); return;
      case "c": case "C": clearMemory(); return;
      case "h": case "H": case "?": toggleHelp(); return;
    }
  });
}


