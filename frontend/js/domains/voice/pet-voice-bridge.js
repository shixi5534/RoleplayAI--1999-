/**
 * domains/voice/pet-voice-bridge.js —— 宠物页语音桥接。
 *
 * ## 为什么需要它
 *
 * pet.html 的脚本顺序是 voice.js → chat.js → spine.js → pet-voice.js →
 * pet-subtitle.js → pet.js。其中 voice.js 排在 pet.js **之前**，
 * 而 pet.js 在**模块顶层**就写了 `window.RoleplayPet = { onVoiceInput }`，
 * 依赖 voice.js 里那句 `window.RoleplayPet.onVoiceInput(text)` 能找到它。
 *
 * 模块化后模块一律**在所有经典脚本之后**执行（实测见 probe-order.mjs），
 * 于是「voice 域 → RoleplayPet」这条边必须改成事件：
 *   voice 域广播 voice:stt-result
 *   本桥接订阅后调用 window.RoleplayPet.onVoiceInput(text)
 *
 * 用一个**独立的经典脚本**而不是把订阅写进 pet.js，理由：
 *   1. pet.js 是经典脚本，执行时机早于语音模块；订阅本身要等在 load 之后，
 *      写在 pet.js 顶层也没用（彼时事件还没发，但订阅可以先挂上——不过
 *      pet.js 顶层执行时 window.RoleplayPet 刚被赋值，订阅也能挂）；
 *      真正的问题是 voice 侧已经改为广播，pet.js 侧必须有人在经典脚本里订阅，
 *      否则就要改 pet.js（本次不改，避免回归面扩大）。
 *   2. 语义上这是「两个域的适配器」，不属于语音域也不属于宠物域，
 *      单独成文件后将来任一侧模块化都可独立删除。
 *
 * 行为等价性：语音域只在识别成功且文本非空时广播，因此这里等价于原
 * voice.js:252 的 `if (window.RoleplayPet && typeof onVoiceInput === "function")`
 * ——原实现有 typeof 守卫，这里也保留。
 *
 * 加载方式：appended by index.html / pet.html 的 <script>（经典，非 module），
 * 它自己监听 events:voice:stt-result。为不引入构建工具，事件总线以全局方式暴露。
 */
(function () {
  "use strict";

  /**
   * 兼容层：core/events.js 是 ES module，经典脚本不能 import。
   * 因此 index.js / voice/index.js 会把事件总线的三个方法挂到
   * window.RoleplayEvents 上（见 voice/index.js 的 exposeEvents 调用）。
   */
  function ready(fn) {
    if (document.readyState === "loading") {
      document.addEventListener("DOMContentLoaded", fn, { once: true });
    } else {
      fn();
    }
  }

  ready(function () {
    var bus = window.RoleplayEvents;
    if (!bus || typeof bus.on !== "function") {
      // 事件总线未暴露：说明语音模块没加载成功。
      // 此时不做任何事即可（宠物页语音输入本就依赖语音模块）。
      return;
    }
    bus.on("voice:stt-result", function (payload) {
      var text = payload && payload.text;
      if (!text) return;
      var pet = window.RoleplayPet;
      if (pet && typeof pet.onVoiceInput === "function") {
        pet.onVoiceInput(text);
      }
    });
  });
})();
