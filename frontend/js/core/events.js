/**
 * core/events.js —— 极小的发布/订阅总线。
 *
 * 为什么需要它（不是为了「架构好看」，是实测的耦合）：
 *  - voice.js:252 直接调 window.RoleplayPet.onVoiceInput()，让语音域反向知道宠物域。
 *    正确形态是语音只广播 voice:stt-result，谁关心谁订阅。
 *  - pet-subtitle.js 已经在用 document 自定义事件（pet:voice-line 等），
 *    证明「事件通信」在这个项目里已被验证可行，本文件只是把它收敛成统一 API。
 *  - chat.js 用 setTimeout 轮询等 LLM 就绪（1366 行附近），换成事件后可以删掉定时器。
 *
 * 设计取舍：
 *  1. 同步派发。异步派发会让「改完状态马上读」的代码看到旧值，调试代价极高。
 *     需要异步的订阅方自己 await，不要把复杂度塞给总线。
 *  2. 一个订阅者抛错不能影响其他订阅者 —— 逐个 try/catch。
 *     否则一次 UI 异常会静默吃掉后续所有订阅者，是极难查的 bug。
 *  3. 返回 unsubscribe 函数而不是提供 off(name, fn)：少一个「传错引用」的失败面。
 *  4. 不做通配符/命名空间继承。只支持 `prefix:*` 一种通配，够用且可预测。
 */

const listeners = new Map(); // event -> Set<fn>
let debug = false;

/** 打开后每次派发打日志。排事件流问题时比读代码快得多。 */
export function setDebug(on) {
  debug = !!on;
}

export function on(event, handler) {
  if (typeof handler !== "function") {
    throw new TypeError(`events.on("${event}") 需要一个函数`);
  }
  let set = listeners.get(event);
  if (!set) {
    set = new Set();
    listeners.set(event, set);
  }
  set.add(handler);
  return function unsubscribe() {
    const s = listeners.get(event);
    if (!s) return;
    s.delete(handler);
    if (s.size === 0) listeners.delete(event); // 避免 Map 无穷增长
  };
}

/** 只触发一次的订阅。用于「等首帧就绪」这类场景。 */
export function once(event, handler) {
  const off = on(event, (payload, name) => {
    off();
    handler(payload, name);
  });
  return off;
}

export function emit(event, payload) {
  if (debug) {
    try { console.debug("[events]", event, payload); } catch { /* 忽略 */ }
  }
  // 先快照：订阅者在回调里 on/off 不应影响本轮派发
  const exact = listeners.get(event);
  const targets = exact ? Array.from(exact) : [];

  // `prefix:*` 通配只匹配「有冒号」的事件，避免 "*" 意外吞掉所有东西
  const idx = event.indexOf(":");
  if (idx > 0) {
    const wildcard = listeners.get(event.slice(0, idx) + ":*");
    if (wildcard) targets.push(...wildcard);
  }

  for (const fn of targets) {
    try {
      fn(payload, event);
    } catch (err) {
      // 订阅者的异常不能打断其他订阅者，也不能冒泡到 emit 调用方
      // （调用方通常正处在渲染流程中间，一个进度条报错不该炸掉整个聊天流）
      console.error(`[events] 订阅者处理 "${event}" 时抛错：`, err);
    }
  }
  return targets.length;
}

/** 清空。测试与页面卸载用。传 event 只清该事件。 */
export function clear(event) {
  if (event === undefined) listeners.clear();
  else listeners.delete(event);
}

/** 当前某事件的订阅数，调试用。 */
export function listenerCount(event) {
  return listeners.get(event)?.size ?? 0;
}

/**
 * 把「等某件事发生」写成 await。
 * 替代 chat.js 里 `setTimeout` 轮询 window.RoleplayLLM 就绪的写法。
 *
 * @example await waitFor("llm:ready", 3000).catch(() => null);
 */
export function waitFor(event, timeoutMs = 0) {
  return new Promise((resolve, reject) => {
    let timer = null;
    const off = on(event, (payload) => {
      if (timer) clearTimeout(timer);
      off();
      resolve(payload);
    });
    if (timeoutMs > 0) {
      timer = setTimeout(() => {
        off();
        const err = new Error(`等待事件超时：${event}`);
        err.name = "TimeoutError";
        reject(err);
      }, timeoutMs);
    }
  });
}
