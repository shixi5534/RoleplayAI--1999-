/*
 * murmur-bridge.js —— roleplay-ai 侧的接入层（宿主代码，不属于库）。
 *
 * 职责边界（见 MURMURATION_LIBRARY_PLAN 第 14 节）：
 *   - 本文件只做「宿主决定」：是否启用、每轮几条、多快触发、挂在哪个容器。
 *   - 解析不可信指令 → 安全 DTO 的工作全部交给库的 directive UMD，
 *     这里不写第二套正则、不自己构造 Timeline。
 *   - 粒子渲染 / 降级 / 清理 / reduced-motion 全部由库负责。
 *
 * 加载方式与 index.html 里其它脚本一致：普通 <script>，因此用的是
 * dist/directive.umd.min.js 暴露的 window.MurmurationDirective，
 * 以及 dist/murmuration.umd.min.js 暴露的 window.Murmuration。
 *
 * 独立成文件而不是塞进 chat.js：chat.js 已经 1300 多行，
 * 而且这个桥接需要能单独开关、单独测试。失败时一律静默降级为「不播放」，
 * 绝不因为一个装饰性动画影响聊天主流程。
 */
(function () {
  "use strict";

  // ---- 策略（宿主参数，不是库的默认值） ----------------------------------
  var POLICY = {
    enabled: true,
    // 每轮最多播放几次。计划里指出「每轮最多一次」是 prompt 约定，
    // 但模型不一定遵守；这里是执行侧的硬限制。
    maxPerReply: 1,
    // 两条指令之间至少间隔多久，避免连续多轮把页面刷成动画机。
    minGapMs: 4000,
    // 整轮内累计播放时长上限，超出的指令直接丢弃（资源安全）。
    maxTotalMsPerReply: 12000,
    // 指令块的标签。roleplay-ai 的 prompt 模板已经写成 ```murmur，
    // 所以这里沿用那个契约，而不是让库去改。
    tag: "murmur",
  };

  var LOG_PREFIX = "[murmur]";

  function devLog() {
    if (!POLICY.enabled) return;
    if (window.RoleplayMurmurDebug) {
      try {
        console.log.apply(console, [LOG_PREFIX].concat([].slice.call(arguments)));
      } catch (_) { /* console 不可用就算了 */ }
    }
  }

  /**
   * 显示流过滤器：把 ```murmur 代码块从「要显示的文字」里扣掉。
   *
   * 为什么需要它：chat.js 是逐 chunk 往气泡里追加文字的，模型一旦输出
   * 指令块，用户就会看到一大段裸露的 JSON。计划 15.4 节要求宿主聚合流、
   * 把未闭合的块留在缓冲区里——这就是那个缓冲区。
   *
   * 关键点：过滤器只影响「显示」，不影响「解析」。解析永远在 onComplete
   * 用完整原文做（见 handleReply 的注释）。所以即使这里的判断保守了一点，
   * 也不会让一条合法指令丢失。
   */
  function createDisplayFilter() {
    var buf = "";
    var openTag = "```" + POLICY.tag;
    var inside = false;

    /** buf 末尾是否停在一个「可能还没写完的 openTag」上。 */
    function partialOpenStart(s) {
      // 只看最后一行：指令块必须独占行首，上一行已经收尾的内容不可能
      // 再变成 openTag。
      var lineStart = s.lastIndexOf("\n") + 1;
      var tail = s.slice(lineStart);
      if (!tail) return -1;
      // 尾部是 openTag 的前缀（含空串之后的第一个反引号），就把它扣住。
      if (openTag.indexOf(tail) === 0) return lineStart;
      return -1;
    }

    return {
      /** 吃进一个 chunk，返回现在可以安全显示的文字。 */
      push: function (chunk) {
        if (!chunk) return "";
        buf += chunk;
        var out = "";
        // 循环处理，因为一个 chunk 里可能有多个块、或块结束又开新块。
        for (;;) {
          if (inside) {
            var close = buf.indexOf("```");
            if (close === -1) {
              // 块还没闭合：内容整体丢弃——它既不显示，也不需要留着，
              // 因为真正的解析走的是 onComplete 的完整原文，不依赖这里。
              buf = "";
              return out;
            }
            buf = buf.slice(close + 3);
            inside = false;
            continue;
          }
          var open = buf.indexOf(openTag);
          if (open === -1) {
            var hold = partialOpenStart(buf);
            if (hold === -1) {
              out += buf;
              buf = "";
            } else {
              out += buf.slice(0, hold);
              buf = buf.slice(hold);
            }
            return out;
          }
          // 行首才算真正的开标记，否则当普通文字。
          var lineStart = buf.lastIndexOf("\n", open - 1) + 1;
          if (buf.slice(lineStart, open).trim() !== "") {
            out += buf.slice(0, open + openTag.length);
            buf = buf.slice(open + openTag.length);
            continue;
          }
          out += buf.slice(0, open);
          buf = buf.slice(open + openTag.length);
          inside = true;
        }
      },
      /** 流结束：吐出剩余安全文字；未闭合的块按协议丢弃。 */
      flush: function () {
        var out = "";
        if (inside) {
          // 未闭合 → 不执行，也不显示（模型写崩了，显示半截 JSON 更糟）。
          devLog("指令块未闭合，已丢弃");
          buf = "";
          inside = false;
          return out;
        }
        out = buf;
        buf = "";
        return out;
      },
      reset: function () {
        buf = "";
        inside = false;
      },
    };
  }

  var state = {
    instance: null,
    // 当前播放句柄。play() 返回 {id, done, stop}，必须留着才能主动停；
    // 早期版本这里只存了实例，导致 stop() 实际上什么也没做。
    playback: null,
    lastPlayedAt: 0,
    playedThisReply: 0,
    totalMsThisReply: 0,
    container: null,
  };

  /** 库没加载成功时，所有入口安全返回 null / no-op。 */
  function libReady() {
    return typeof window.Murmuration === "function" && !!window.MurmurationDirective;
  }

  /**
   * 惰性创建实例。
   *
   * 容器是聊天区 .messages 的一个绝对定位覆盖层，而不是 body：
   * 覆盖层要跟着聊天滚动/裁剪，不能盖住舞台和输入框。
   * 没有容器就返回 null（例如宠物页没有聊天 DOM）。
   */
  function ensureInstance() {
    if (state.instance) return state.instance;
    if (!libReady()) return null;

    var host = document.getElementById("murmur-layer");
    if (!host) {
      host = document.createElement("div");
      host.id = "murmur-layer";
      // aria-hidden：这是纯装饰，屏幕阅读器不该读到任何内容。
      // pointer-events:none：绝不能挡住聊天区的点击。
      host.setAttribute("aria-hidden", "true");
      // 挂在 chat 面板上（而不是 .messages 内部）：
      // .messages 是滚动容器，覆盖层会被滚走。
      var chatPanel = document.querySelector(".chat") || document.body;
      chatPanel.appendChild(host);
    }
    state.container = host;

    try {
      state.instance = new window.Murmuration({
        container: host,
        count: 700,
        motion: "respect",
        seed: "roleplay",
        // 不抛异常：装饰性动画出错不该打断对话。
        throwOnError: false,
        autoCleanup: true,
      });
    } catch (err) {
      devLog("实例创建失败，降级为不播放:", err && err.message);
      state.instance = null;
    }
    return state.instance;
  }

  /** 新一轮开始：重置本轮计数。 */
  function beginReply() {
    state.playedThisReply = 0;
    state.totalMsThisReply = 0;
  }

  /**
   * 处理一条完整的助手回复。
   *
   * @param {string} fullReply 已聚合的完整回复文本
   * @returns {{played: boolean, reason?: string, clean?: string}}
   *
   * 注意：这里拿到的是「完整文本」。流式过程中绝不能解析——
   * 半截的 JSON 一定不合法，而且会把已显示的内容突然抹掉。
   * 计划的 15.4 节要求宿主自己聚合，这正是聚合点。
   */
  function handleReply(fullReply) {
    if (!POLICY.enabled) return { played: false, reason: "disabled" };
    if (!libReady()) return { played: false, reason: "library-missing" };
    if (typeof fullReply !== "string" || fullReply.indexOf("```" + POLICY.tag) === -1) {
      return { played: false, reason: "no-directive" };
    }

    // 频率控制放在解析之前：先挡掉多余的指令，省掉一次解析开销。
    var now = Date.now();
    if (state.playedThisReply >= POLICY.maxPerReply) {
      return { played: false, reason: "reply-limit" };
    }
    if (now - state.lastPlayedAt < POLICY.minGapMs) {
      return { played: false, reason: "cooldown" };
    }

    var parsed;
    try {
      parsed = window.MurmurationDirective.parseDirective(fullReply, { tag: POLICY.tag });
    } catch (err) {
      // parseDirective 承诺不抛异常；真抛了说明是库的 bug，
      // 这里兜住，聊天继续。
      devLog("解析异常，跳过:", err && err.message);
      return { played: false, reason: "parse-threw" };
    }

    devLog(
      "directive found=" + parsed.stats.found +
      " valid=" + parsed.stats.valid +
      " rejected=" + parsed.stats.rejected
    );

    // 被拒绝的块：日志里留原因，但不打断对话、不弹错误。
    for (var i = 0; i < parsed.directives.length; i++) {
      var d = parsed.directives[i];
      if (!d.timeline && d.errors && d.errors.length) {
        devLog("指令被拒绝:", d.errors.join("; "));
      }
    }

    var timeline = null;
    for (var j = 0; j < parsed.directives.length; j++) {
      if (parsed.directives[j].timeline) { timeline = parsed.directives[j].timeline; break; }
    }
    if (!timeline) return { played: false, reason: "no-valid-directive" };

    // 时长预算：把这条指令各阶段加起来，超预算就不播。
    var dur = timeline.scatter.duration + timeline.assemble.duration +
              timeline.hold + timeline.release.duration;
    if (state.totalMsThisReply + dur > POLICY.maxTotalMsPerReply) {
      return { played: false, reason: "duration-budget" };
    }

    var inst = ensureInstance();
    if (!inst) return { played: false, reason: "no-container" };

    try {
      state.playback = inst.play(timeline);
    } catch (err) {
      devLog("play() 失败，跳过:", err && err.message);
      return { played: false, reason: "play-threw" };
    }

    state.lastPlayedAt = now;
    state.playedThisReply++;
    state.totalMsThisReply += dur;

    return { played: true, clean: parsed.clean };
  }

  /** 停止当前播放（清空对话、切换角色时调用）。 */
  function stop() {
    if (state.playback && typeof state.playback.stop === "function") {
      try { state.playback.stop(); } catch (_) {}
    }
    state.playback = null;
    state.playedThisReply = 0;
    state.totalMsThisReply = 0;
  }

  /** 彻底销毁（页面卸载）。 */
  function destroy() {
    stop();
    if (state.instance) {
      try { state.instance.destroy(); } catch (_) {}
      state.instance = null;
    }
    var host = document.getElementById("murmur-layer");
    if (host && host.parentNode) host.parentNode.removeChild(host);
  }

  window.RoleplayMurmur = {
    POLICY: POLICY,
    beginReply: beginReply,
    handleReply: handleReply,
    createDisplayFilter: createDisplayFilter,
    stop: stop,
    destroy: destroy,
    isAvailable: libReady,
  };
})();
