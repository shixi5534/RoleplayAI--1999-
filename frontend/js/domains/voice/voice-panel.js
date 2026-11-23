/**
 * domains/voice/voice-panel.js —— 语音设置面板 + 组装对外 API。
 *
 * 与原 voice.js 的行为对齐点（逐项核对过）：
 *  - 面板 HTML 结构（id 全部一致：voice-panel / voice-auto-tts / voice-speed …）
 *  - 语速/音量滑块是 input 事件即时写 store（原来写 voiceState + saveVoiceState）
 *  - 试听按钮固定文本「你好，这是语音试听测试。」
 *  - 点面板空白处关闭；麦克风按钮在不支持录音时 display:none
 *
 * 改动（有明确理由，非风格偏好）：
 *  - 原 voice.js:252 直接调 window.RoleplayPet.onVoiceInput(text) 让语音域反向
 *    知道宠物域存在。现改为广播 voice:stt-result，谁关心谁订阅。
 *    pet.js 侧订阅即可，行为不变（聊天页无订阅者，等价于原来的 no-op 分支）。
 *  - 设置持久化从「自己读写 roleplay_voice_state」改为走 core/state 的
 *    voiceStore（同一 key、浅合并）。原因：pet.js 也读改写这个 key，
 *    两处各自整对象覆盖会互相抹字段。
 */

import { toast } from "../../ui/toast.js";
import { emit, on } from "../../core/events.js";
import { voiceStore } from "../../core/state.js";
import { createRecorder, isRecordingSupported } from "./voice-recorder.js";
import { createPlayer } from "./voice-player.js";
import { createVoiceSwitch } from "./voice-switch.js";
import { createVoiceStatus } from "./voice-status.js";
import * as voiceApi from "./voice-api.js";

let micBtn = null;
let voicePanelBtn = null;
let voicePanelEl = null;
let initialized = false;
let recorder = null;
let player = null;
let voiceSwitch = null;
let voiceStatus = null;

/** 当前角色 id，供 TTS 套用角色声音绑定。由 chat 域在切换角色时写入。 */
let currentCharacterId = "";

export function setCharacterId(id) {
  currentCharacterId = id ? String(id) : "";
}

function fmtNum(v, fallback) {
  const n = Number(v);
  return Number.isFinite(n) ? n : fallback;
}

/* ─────────────── 录音 → STT → 广播 ─────────────── */

async function handleClip(chunks) {
  if (!chunks || !chunks.length) return;
  toast("⏳", "识别中…");
  let text;
  try {
    text = await voiceApi.stt(chunks);
  } catch (e) {
    toast("⚠️", "语音识别失败", e.message);
    console.error("[voice] STT error:", e);
    return;
  }
  if (!text) {
    toast("ℹ️", "未识别到内容");
    return;
  }

  // 回填输入框（追加模式，不覆盖已有内容）
  const inputEl = document.getElementById("message-input");
  if (inputEl) {
    const existing = inputEl.value.trim();
    inputEl.value = existing ? existing + " " + text : text;
    inputEl.focus();
    inputEl.setSelectionRange(inputEl.value.length, inputEl.value.length);
  }

  // 广播识别结果：宠物页（pet.js）订阅后自动作为对话发送；
  // 聊天页没有订阅者，等价于原来那个 no-op 分支。
  emit("voice:stt-result", { text });

  toast("✅", "已识别", text.length > 12 ? text.slice(0, 12) + "…" : text);
}

/* ─────────────── 语音设置面板 ─────────────── */

function buildVoicePanel() {
  if (document.getElementById("voice-panel")) {
    voicePanelEl = document.getElementById("voice-panel");
    return;
  }

  const panel = document.createElement("div");
  panel.id = "voice-panel";
  panel.className = "voice-panel";
  panel.hidden = true;
  panel.innerHTML = `
      <div class="voice-panel-header">
        <span>🔊 语音设置</span>
        <button type="button" id="voice-panel-close" class="voice-panel-close" title="关闭">×</button>
      </div>
      <div class="voice-panel-body">
        <label class="voice-row">
          <span class="voice-label">自动朗读回复</span>
          <input type="checkbox" id="voice-auto-tts" />
        </label>
        <label class="voice-row">
          <span class="voice-label">音色 ID</span>
          <input type="text" id="voice-voice-id" placeholder="留空用默认" />
        </label>
        <label class="voice-row">
          <span class="voice-label">语速 <span id="voice-speed-val">1.0</span>×</span>
          <input type="range" id="voice-speed" min="0.5" max="2.0" step="0.1" />
        </label>
        <label class="voice-row">
          <span class="voice-label">音量 <span id="voice-volume-val">100</span></span>
          <input type="range" id="voice-volume" min="0" max="100" step="5" />
        </label>
        <button type="button" id="voice-test-btn" class="voice-test-btn">试听</button>
      </div>
    `;
  document.body.appendChild(panel);

  const closeBtn = document.getElementById("voice-panel-close");
  if (closeBtn) closeBtn.addEventListener("click", () => toggleVoicePanel(false));

  const autoTtsEl = document.getElementById("voice-auto-tts");
  const voiceIdEl = document.getElementById("voice-voice-id");
  const speedEl = document.getElementById("voice-speed");
  const speedVal = document.getElementById("voice-speed-val");
  const volumeEl = document.getElementById("voice-volume");
  const volumeVal = document.getElementById("voice-volume-val");

  const s = voiceStore.get();
  autoTtsEl.checked = !!s.auto_tts;
  voiceIdEl.value = s.voice_id || "";
  speedEl.value = String(s.tts_speed);
  speedVal.textContent = fmtNum(s.tts_speed, 1).toFixed(1);
  volumeEl.value = String(s.tts_volume);
  volumeVal.textContent = String(s.tts_volume);

  autoTtsEl.addEventListener("change", () => voiceStore.set({ auto_tts: autoTtsEl.checked }));
  voiceIdEl.addEventListener("change", () => voiceStore.set({ voice_id: voiceIdEl.value.trim() }));
  speedEl.addEventListener("input", () => {
    const v = parseFloat(speedEl.value);
    speedVal.textContent = v.toFixed(1);
    voiceStore.set({ tts_speed: v });
  });
  volumeEl.addEventListener("input", () => {
    const v = parseInt(volumeEl.value, 10);
    volumeVal.textContent = String(v);
    voiceStore.set({ tts_volume: v });
  });

  const testBtn = document.getElementById("voice-test-btn");
  if (testBtn) testBtn.addEventListener("click", () => speak("你好，这是语音试听测试。", {}));

  panel.addEventListener("click", (e) => {
    if (e.target === panel) toggleVoicePanel(false);
  });

  // 语音方案切换：挂到面板底部（既有端点，即时生效）
  const switcher = createVoiceSwitch({
    mount: panel.querySelector(".voice-panel-body"),
    notify: toast,
  });
  voiceSwitch = switcher;
  switcher.refresh();

  // 状态区块（排队中 N 条 / 当前引擎 / 命中规则理由 / 三段耗时）。
  // 这是「让用户知道为什么慢」的唯一入口：语音面板此前只显示配置项，
  // 用户遇到"点了没声音、十几秒后才出声"时面板上没有任何线索——
  // 而真实原因（排队 / 推理慢 / 路由去了 Edge）恰恰都能在这里一眼看到。
  const status = createVoiceStatus({
    mount: panel.querySelector(".voice-panel-body"),
    pollMs: 2000,
  });
  voiceStatus = status;
  // 打开面板才刷新：闭合时拉一次没人看，还会让 capabilities 在空闲时被空转。
  status.refresh().catch(() => {});
  status.start();

  voicePanelEl = panel;
}

export function toggleVoicePanel(force) {
  if (!voicePanelEl) buildVoicePanel();
  if (!voicePanelEl) return;
  const show = force != null ? force : voicePanelEl.hidden;
  voicePanelEl.hidden = !show;
  // 每次打开都立刻刷一次：用户点开面板的动机通常是"刚才怎么没声音"，
  // 此时最需要的是**当下**的队列/耗时，而不是 5 秒前的轮询结果。
  if (show && voiceStatus) {
    voiceStatus.refresh().catch(() => {});
    voiceStatus.start();
  }
}

/* ─────────────── 对外行为 ─────────────── */

export function speak(text, opts) {
  // 合成**开始**就立刻刷一次：排队是"点下去之后立刻发生的"，此时面板必须
  // 马上说出"排队中 N 条"。等定时轮询（2s）可能刚好错过整段排队窗口，
  // 用户就会觉得"它明明等了 6 秒，面板却说队列空闲"——面板变得不可信。
  if (voiceStatus) voiceStatus.refresh().catch(() => {});
  return player.speak(text, opts).finally(() => {
    // 合成结束后再刷一次：三段耗时（排队/推理/首音频）是**刚发生**的这次
    // 合成产生的，等下一轮轮询会让用户以为那个数字还是上一句的。
    // 失败也要刷：429（队列满）时队列数字恰恰是用户最需要看的。
    if (voiceStatus) voiceStatus.refresh().catch(() => {});
  });
}
export function stopSpeaking() {
  player.stop();
}
export function startRecording() {
  return recorder.start();
}
export function stopRecording() {
  recorder.stop();
}
export function toggleRecording() {
  return recorder.toggle();
}

function buildDeps() {
  recorder = createRecorder({
    onClip: handleClip,
    notify: toast,
    onStateChange: ({ recording }) => {
      if (!micBtn) return;
      if (recording) {
        micBtn.classList.add("recording");
        micBtn.title = "正在录音…再次点击结束";
      } else {
        micBtn.classList.remove("recording");
        micBtn.title = "按住或点击录音（语音输入）";
      }
    },
  });
  player = createPlayer({
    notify: toast,
    getSettings: () => voiceStore.get(),
    getCharacterId: () => currentCharacterId,
  });
  // 页面卸载释放麦克风，避免指示灯常亮（原实现没有，属净改进且无行为风险）
  window.addEventListener("pagehide", () => {
    try { recorder.dispose(); } catch { /* 卸载期异常无意义 */ }
  });
}

export function init() {
  if (initialized) return;
  initialized = true;

  buildDeps();

  micBtn = document.getElementById("mic-btn");
  voicePanelBtn = document.getElementById("voice-panel-btn");

  if (micBtn && !isRecordingSupported()) micBtn.style.display = "none";
  if (micBtn) micBtn.addEventListener("click", toggleRecording);
  if (voicePanelBtn) voicePanelBtn.addEventListener("click", () => toggleVoicePanel());

  // 只在「有语音面板入口」的页面预先构建设置面板。
  // pet.html 没有 #voice-panel-btn，且其 css/pet.css 里也没有 .voice-panel 样式
  // （实测 grep 为空），预制会给桌宠窗塞一个无样式的裸面板。
  // 原实现是无条件 build，但它只在 index.html 加载；模块化后本域被两个入口共用，
  // 必须显式区分，否则等于给宠物页引入新元素。
  if (voicePanelBtn) buildVoicePanel();

  // 初始化完成是可观测状态，用 debug 级别而非 log：默认不打扰控制台，
  // 需要时开 DevTools 的 Verbose 即可看到。
  console.debug("[voice] 语音模块已初始化");
}

/** 供测试/调试。 */
export function debugState() {
  return {
    initialized,
    recording: recorder ? recorder.isRecording() : null,
    speaking: player ? player.isSpeaking() : null,
    settings: voiceStore.get(),
    characterId: currentCharacterId,
    hasPanel: !!document.getElementById("voice-panel"),
    hasSwitch: !!document.getElementById("voice-switch"),
    hasStatus: !!document.getElementById("voice-status"),
  };
}
