/**
 * domains/chat/chat-dom.js —— 聊天气泡 / 打字机 / typing 指示器。
 *
 * 这一段里有三个「看起来简单但改坏过」的细节，全部原样保留：
 *
 *  1. **滚动跟随**：只有用户仍贴着底部（距底 <80px）时才自动滚动。
 *     原实现是无条件 scrollTop，流式生成期间用户向上翻历史会被强行拽回底部。
 *
 *  2. **打字机 stop() 必须落到当前 activeTyper**：错误/失败/兜底路径若不显式
 *     stop，interval 会空转到回复结束，且向已脱离 DOM 的节点写文本、抢滚动。
 *
 *  3. **换行分条的上限保护**：代码块/列表有几十个换行，逐个拆气泡会刷屏
 *     （实测一段 Python 快排 20 行）。超过上限后保留换行但不拆气泡。
 */

import { emotionLabel, emotionChipClass } from "./chat-text.js";

const MAX_BUBBLES_PER_REPLY = 6;

export function createChatDom({ messagesEl, onSendSuggestion }) {
  // 滚动跟随状态：发送新消息时重置为 true
  const follow = { active: true };

  if (messagesEl) {
    messagesEl.addEventListener(
      "scroll",
      () => {
        const distance =
          messagesEl.scrollHeight - messagesEl.scrollTop - messagesEl.clientHeight;
        follow.active = distance < 80;
      },
      { passive: true }
    );
  }

  function scrollToBottom() {
    if (messagesEl) messagesEl.scrollTop = messagesEl.scrollHeight;
  }

  function appendBubble(role, text) {
    const bubble = document.createElement("div");
    bubble.className = "bubble " + role;
    const span = document.createElement("span");
    span.className = "bubble-text";
    span.textContent = text || "";
    bubble.appendChild(span);
    if (messagesEl) {
      messagesEl.appendChild(bubble);
      scrollToBottom();
    }
    return { bubble, span };
  }

  function appendEmotionChip(bubble, emotion) {
    const chip = document.createElement("span");
    // 按父类分组着色；未知 emotion 兜底显示原文（不崩）
    chip.className = emotionChipClass(emotion);
    chip.textContent = emotionLabel(emotion);
    bubble.appendChild(chip);
  }

  function renderFollowUps(bubble, followUps) {
    const wrap = document.createElement("div");
    wrap.className = "follow-ups";
    followUps.forEach((text) => {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "suggestion-chip";
      btn.textContent = text;
      btn.addEventListener("click", () => onSendSuggestion(text));
      wrap.appendChild(btn);
    });
    bubble.appendChild(wrap);
  }

  function showTyping() {
    const wrap = document.createElement("div");
    wrap.className = "bubble assistant";
    wrap.id = "__typing";
    wrap.innerHTML = '<span class="typing"><span></span><span></span><span></span></span>';
    if (messagesEl) {
      messagesEl.appendChild(wrap);
      scrollToBottom();
    }
  }

  // 当前打字机实例（错误/失败路径需显式 stop，防 interval 空转）
  let activeTyper = null;

  function setActiveTyper(t) {
    activeTyper = t;
  }
  function getActiveTyper() {
    return activeTyper;
  }

  function hideTyping() {
    if (activeTyper && typeof activeTyper.stop === "function") activeTyper.stop();
    activeTyper = null;
    const t = document.getElementById("__typing");
    if (t) t.remove();
  }

  /**
   * 打字机式逐字显现：后端推送整段目标文本，按当前「打字速度」逐字刷新，
   * 这样「打字速度」这个变量才有真实体感（而非一次性吐出）。
   */
  function makeTyper(span, getSpeed) {
    let full = "";
    let shown = 0;
    let timer = null;
    const stepN = () => Math.max(1, Math.round(Number(getSpeed()) || 1));

    function tick() {
      if (shown < full.length) {
        shown = Math.min(full.length, shown + stepN());
        span.textContent = full.slice(0, shown);
        // 仅在用户仍贴着底部时才跟随滚动，否则生成期间无法回看历史
        if (shown < full.length && follow.active) scrollToBottom();
      }
      if (shown >= full.length) {
        clearInterval(timer);
        timer = null;
      }
    }

    return {
      push(text) {
        full += text;
        if (!timer) timer = setInterval(tick, 18);
      },
      stop() {
        if (timer) {
          clearInterval(timer);
          timer = null;
        }
        if (shown < full.length) {
          shown = full.length;
          span.textContent = full;
        }
      },
      /** 当前这条是否已收到内容（换行分条时用于跳过空气泡） */
      hasContent() {
        return full.length > 0;
      },
    };
  }

  return {
    follow,
    appendBubble,
    appendEmotionChip,
    renderFollowUps,
    showTyping,
    hideTyping,
    makeTyper,
    setActiveTyper,
    getActiveTyper,
    scrollToBottom,
    MAX_BUBBLES_PER_REPLY,
  };
}
