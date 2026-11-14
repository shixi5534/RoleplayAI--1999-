/**
 * domains/chat/chat-send.js —— 发送一轮对话并驱动渲染。
 *
 * 从 chat-panel 抽出（原 chat.js:697-848）。这是整个前端最长的一条函数，
 * 但它是一个完整的状态机（typing → 首块 → 逐块分条 → 完成/错误/失败），
 * 拆碎反而更难保证「每条退出路径都收束打字机」。所以整块保留，只搬文件。
 *
 * 依赖通过参数注入，避免与 chat-panel 形成循环 import。
 *
 * 三条必须保留的正确性约束：
 *  1. onError 置 aborted —— error 事件不中断读循环，EOF 后仍会走 onComplete，
 *     不拦住就会把半截回复念出来。
 *  2. onComplete 里用完整原文解析 murmur 指令 —— 半截 JSON 永远不合法。
 *  3. 每条退出路径都要 stop 打字机，否则 interval 空转并抢滚动。
 */

import { toast } from "../../ui/toast.js";
import { uiStore, voiceStore } from "../../core/state.js";
import { streamChat } from "./chat-stream.js";
import { detectGesture, getSessionId } from "./chat-text.js";
import { renderHUD } from "./chat-hud.js";

export async function createSender(ctx) {
  const {
    dom, live2dCall, getModels, getLLMDisplayName,
    llmOverride, charActiveId,
  } = ctx;

  return async function sendMessage(textOverride) {
    const inputEl = document.getElementById("message-input");
    const sendBtn = document.getElementById("send-btn");
    const text = (textOverride != null ? String(textOverride) : (inputEl ? inputEl.value : "")).trim();
    if (!text) return;
    if (sendBtn && sendBtn.disabled) return;

    if (textOverride == null && inputEl) inputEl.value = "";
    dom.appendBubble("user", text);
    dom.showTyping();
    if (sendBtn) sendBtn.disabled = true;
    dom.follow.active = true; // 新一轮恢复底部跟随

    const st = { aborted: false, bubbleCount: 1 };

    // 用户发言即时触发一个手势，让角色反应更鲜活
    const gesture = detectGesture(text);
    if (gesture) live2dCall("playGesture", gesture);
    live2dCall("notifyUserInteract");

    let aiBubble = null;
    let typer = null;
    let pendingEmotion = null;
    // murmur 显示的过滤：模型若输出 ```murmur 块，用户不该看到裸 JSON
    const M = window.RoleplayMurmur;
    const murmurFilter = M && typeof M.createDisplayFilter === "function" ? M.createDisplayFilter() : null;
    if (M && typeof M.beginReply === "function") M.beginReply();

    await streamChat(
      text,
      {
        onFirstChunk() {
          dom.hideTyping();
          aiBubble = dom.appendBubble("assistant", "");
          typer = dom.makeTyper(aiBubble.span, () => uiStore.pick("typing_speed"));
          dom.setActiveTyper(typer); // 登记，供错误路径 stop
          if (pendingEmotion) {
            dom.appendEmotionChip(aiBubble.bubble, pendingEmotion.emotion);
            pendingEmotion = null;
          }
        },
        onMotion(names) {
          names.forEach((m) => live2dCall("playGesture", m, 3));
        },
        onChunk(clean) {
          if (!typer) return;
          // 先过 murmur 过滤器：指令块要从显示文本里扣掉，否则会露出裸 JSON
          const visible = murmurFilter ? murmurFilter.push(clean) : clean;
          if (!visible) return;

          // 换行 = 换一条：角色按「一条一行」输出多条短回复，逐条开新气泡，
          // 还原真人连发几条消息的观感。上限保护避免代码块刷屏。
          const parts = String(visible).split("\n");
          for (let i = 0; i < parts.length; i++) {
            if (i > 0) {
              // 当前条为空说明是连续换行，跳过，避免产生空气泡
              if (!typer.hasContent()) continue;
              if (st.bubbleCount >= dom.MAX_BUBBLES_PER_REPLY) {
                // 已达上限：不再开新气泡，换行与内容一起塞回当前条（pre-wrap 渲染）。
                // 换行必须无条件保留：独立 chunk 就是 "\n" 时 parts=["",""]，
                // 若按「末尾空 part」跳过，换行会丢失、代码行粘连。
                typer.push("\n");
                if (parts[i]) typer.push(parts[i]);
                continue;
              }
              typer.stop();
              aiBubble = dom.appendBubble("assistant", "");
              typer = dom.makeTyper(aiBubble.span, () => uiStore.pick("typing_speed"));
              dom.setActiveTyper(typer);
              st.bubbleCount++;
            }
            if (parts[i]) typer.push(parts[i]);
          }
        },
        onEmotion(d) {
          // 情绪通常先于首个文本分片到达：气泡未就绪则暂存，就绪时补挂
          if (aiBubble) dom.appendEmotionChip(aiBubble.bubble, d.emotion);
          else pendingEmotion = d;
          live2dCall("onEmotionEvent", d);
        },
        onDone(payload) {
          const followUps = (payload && payload.follow_ups) || [];
          if (followUps.length && aiBubble) dom.renderFollowUps(aiBubble.bubble, followUps);
        },
        onError(detail) {
          // 标记中止：error 事件不中断读循环，EOF 后仍会走 onComplete，
          // 不拦住的话自动朗读会把这条被中断的半截回复念出来
          st.aborted = true;
          if (typer && typeof typer.stop === "function") typer.stop();
          typer = null;
          dom.hideTyping();
          dom.appendBubble("assistant", "⚠️ " + detail);
        },
        onComplete(fullReply, sawChunk) {
          // 过滤器可能还压着一段安全文字（流在普通文字中间结束），先吐出来
          if (murmurFilter && typer && typeof murmurFilter.flush === "function") {
            const tail = murmurFilter.flush();
            if (tail) typer.push(tail);
          }
          const active = dom.getActiveTyper();
          if (active && typeof active.stop === "function") active.stop();
          dom.setActiveTyper(null);
          typer = null;
          // 裁掉尾部空行（分条时为保证换行不丢失是无条件 push 的）
          if (aiBubble && aiBubble.span) {
            aiBubble.span.textContent = aiBubble.span.textContent.replace(/\s+$/, "");
          }
          // murmur 指令用完整原文解析并播放（半截 JSON 永远不合法，必须聚合）
          const Mm = window.RoleplayMurmur;
          if (Mm && fullReply && !st.aborted && typeof Mm.handleReply === "function") {
            try { Mm.handleReply(fullReply); } catch { /* 装饰性动画失败就算了 */ }
          }
          // 自动朗读：带 character_id，后端据此套用「角色声音绑定」
          const V = window.RoleplayVoice;
          if (fullReply && !st.aborted && V) {
            const vs = voiceStore.get();
            if (vs.auto_tts && vs.voice_enabled) {
              V.speak(fullReply, { character_id: charActiveId() || "" });
            }
          }
          // typing 残留清理：后端只返回 emotion+done（空回复）或直接 EOF 时，
          // hideTyping 不会在任何分支被调用，这里兜底
          if (!sawChunk) dom.hideTyping();
        },
        onFail(message) {
          st.aborted = true;
          const active = dom.getActiveTyper();
          if (active && typeof active.stop === "function") active.stop();
          dom.setActiveTyper(null);
          typer = null;
          dom.hideTyping();
          dom.appendBubble("assistant", "（连接失败：" + message + "）");
        },
      },
      {
        getSessionId,
        getTemperature: () => uiStore.pick("temperature"),
        getUseWeb: () => {
          const t = document.getElementById("web-toggle");
          return !!(t && t.checked);
        },
        getLlmOverride: llmOverride,
      }
    );

    if (sendBtn) sendBtn.disabled = false;
    const ie = document.getElementById("message-input");
    if (ie) ie.focus();
  };
}
