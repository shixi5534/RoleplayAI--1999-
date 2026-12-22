/**
 * domains/chat/chat-stream.js —— POST /chat/stream 的 SSE 长连接核心。
 *
 * 这是 index.html 与 pet.html **共用**的对话核心（pet.js 通过
 * window.RoleplayChat.send 调用），因此它的行为契约最不能变：
 *   - 事件名：chunk / emotion / done / error（后端定义，不可改）
 *   - 回调集合：onStart/onFirstChunk/onChunk/onMotion/onEmotion/onDone/
 *                onError/onComplete/onFail
 *   - 返回值：{ fullReply, sawChunk }
 *
 * 原实现已修过的三个坑，全部原样保留：
 *  1. **空闲超时 + 总超时双保险**：后端建立连接后不再发数据时，读循环永不结束，
 *     导致发送按钮永久禁用、typing 气泡永驻（60s 无数据 / 120s 总时长）。
 *  2. **event 是块级状态，每块重置**：否则某块只有 data: 没有 event: 时会沿用
 *     上一块的 event 名，把 emotion 数据当 chunk 吞掉。
 *  3. **畸形 chunk 跳过而不中断整条流**：网络截断产生的半截 JSON 不该毁掉整轮回复。
 *
 * 为什么不用 core/api.js 的 createSSEParser：
 * 这里的解析粒度与它一致，但本文件还需要「空闲计时复位」与「畸形块告警」两个
 * 与原实现逐字对齐的细节，且这是最高风险的路径。**刻意不共用**，以保证行为
 * 与重构前完全一致；createSSEParser 留给新代码使用。
 */

import { parseActionCommands } from "./chat-text.js";

const IDLE_MS = 60 * 1000;
// 总超时只作兜底（审查 P1-3）：流式接口只要持续有数据就说明后端还在正常生成，
// 整次超时没有存在的必要。原值 120s 会把本地小模型的长回复拦腰截断
// （7B 量化模型 1000 字以上约需 2–4 分钟），后端并不知道、会继续生成到结束白占显存，
// 用户只看到半句话。这里放宽到 10 分钟兜底，真正的保护交给 IDLE_MS。
const TOTAL_MS = 10 * 60 * 1000;

/**
 * @param {string} text 用户发言
 * @param {object} opts 见文件头
 * @param {object} deps { getSessionId, getTemperature, getUseWeb, getLlmOverride }
 * @returns {Promise<{fullReply:string, sawChunk:boolean}>}
 */
export async function streamChat(text, opts, deps) {
  opts = opts || {};
  const bodyObj = {
    session_id: opts.sessionId || deps.getSessionId(),
    message: text,
    temperature: opts.temperature != null ? opts.temperature : deps.getTemperature(),
    use_web: opts.useWeb != null ? opts.useWeb : deps.getUseWeb(),
  };

  if (opts.llmOverride) {
    bodyObj.llm = opts.llmOverride;
  } else {
    const override = deps.getLlmOverride ? deps.getLlmOverride() : null;
    if (override) bodyObj.llm = override;
  }

  if (opts.buildBody) opts.buildBody(bodyObj);

  if (opts.onStart) opts.onStart();

  let fullReply = "";
  let sawChunk = false;
  let firstChunkFired = false;

  const controller = new AbortController();
  let idleTimer = null;
  const armIdle = () => {
    if (idleTimer) clearTimeout(idleTimer);
    idleTimer = setTimeout(() => controller.abort("idle-timeout"), IDLE_MS);
  };
  armIdle();
  const totalTimer = setTimeout(() => controller.abort("total-timeout"), TOTAL_MS);

  try {
    const resp = await fetch("/chat/stream", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(bodyObj),
      signal: controller.signal,
    });

    if (!resp.ok) {
      // 后端统一错误结构 {error:{message}} 或 {detail}
      let detail = "HTTP " + resp.status;
      try {
        const errJson = await resp.json();
        const err = errJson && errJson.error;
        if (err && err.message) detail = err.message;
        else if (errJson && errJson.detail) detail = errJson.detail;
      } catch { /* 非 JSON 错误体，保留 HTTP 状态 */ }
      throw new Error(detail);
    }

    const reader = resp.body.getReader();
    const decoder = new TextDecoder();
    let buf = "";

    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      if (value && value.byteLength) armIdle(); // 收到数据即刷新空闲计时
      buf += decoder.decode(value, { stream: true });
      const blocks = buf.split("\n\n");
      buf = blocks.pop();
      for (const block of blocks) {
        let dataLine = null;
        // event 是块级状态：每块解析前重置，避免「某块只含 data: 无 event:」时
        // 沿用上一块的 event 名被误解析（例如把 emotion 数据当 chunk 吞掉）
        let event = "";
        for (const line of block.split("\n")) {
          if (line.startsWith("event:")) event = line.slice(6).trim();
          else if (line.startsWith("data:")) dataLine = line.slice(5).trim();
        }
        if (!dataLine) continue;

        if (event === "chunk") {
          sawChunk = true;
          if (!firstChunkFired) {
            firstChunkFired = true;
            if (opts.onFirstChunk) opts.onFirstChunk();
          }
          let piece;
          try {
            piece = JSON.parse(dataLine);
          } catch {
            // 畸形 chunk：跳过，不中断整条流
            console.warn("[chat] 畸形 chunk 跳过:", String(dataLine).slice(0, 80));
            continue;
          }
          // 剥离 {动作：xxx} 指令：显示文本干净，动作单独回调
          const parsed = parseActionCommands(piece);
          if (parsed.motions.length && opts.onMotion) opts.onMotion(parsed.motions);
          if (opts.onChunk) opts.onChunk(parsed.clean);
          fullReply += parsed.clean;
        } else if (event === "emotion") {
          let d;
          try {
            d = JSON.parse(dataLine);
          } catch {
            console.warn("[chat] 畸形 emotion 跳过:", String(dataLine).slice(0, 80));
            continue;
          }
          if (opts.onEmotion) opts.onEmotion(d);
        } else if (event === "done") {
          let payload;
          try {
            payload = JSON.parse(dataLine);
          } catch {
            payload = null;
          }
          if (opts.onDone) opts.onDone(payload);
        } else if (event === "error") {
          // 后端 SSE 中途异常：显示具体错误，而非永久卡在「生成中」
          let payload;
          try {
            payload = JSON.parse(dataLine);
          } catch {
            payload = null;
          }
          if (payload && opts.onError) opts.onError(payload.detail || "生成失败，请稍后重试");
        }
      }
    }

    if (opts.onComplete) opts.onComplete(fullReply, sawChunk);
  } catch (e) {
    // AbortError 要映射成可读提示，保证 UI（按钮/typing）一定能恢复。
    // 区分中断原因（审查 P1-3）：让用户知道回复是被截断的，而不是「一切正常」。
    if (e && e.name === "AbortError") {
      const reason = controller.signal.reason;
      const msg =
        reason === "total-timeout"
          ? "生成超时（已超过 10 分钟），回复已中断（已收到的部分保留）"
          : "服务长时间无响应，回复已中断（已收到的部分保留）";
      if (opts.onFail) opts.onFail(msg);
    } else if (opts.onFail) {
      opts.onFail(e && e.message ? e.message : String(e));
    }
  } finally {
    if (idleTimer) clearTimeout(idleTimer);
    clearTimeout(totalTimer);
  }

  return { fullReply, sawChunk };
}
