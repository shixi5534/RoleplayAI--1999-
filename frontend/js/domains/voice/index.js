/**
 * domains/voice/index.js —— 语音域门面。
 *
 * 公开 API 与重构前 window.RoleplayVoice **逐项一致**：
 *   init / startRecording / stopRecording / toggleRecording / speak /
 *   stopSpeaking / isRecording / isSpeaking / getSettings / toggleVoicePanel
 *
 * 谁在用（实测）：
 *   chat.js  → getSettings, speak
 *   pet.js   → isRecording, speak, startRecording, stopRecording, stopSpeaking
 * 任何一项缺失都会让上面两处直接 TypeError，因此 API 形状不能妥协。
 */

import * as panel from "./voice-panel.js";
import { on as busOn, emit as busEmit, once as busOnce } from "../../core/events.js";

export const init = panel.init;
export const startRecording = panel.startRecording;
export const stopRecording = panel.stopRecording;
export const toggleRecording = panel.toggleRecording;
export const speak = panel.speak;
export const stopSpeaking = panel.stopSpeaking;
export const toggleVoicePanel = panel.toggleVoicePanel;
export const isRecording = () => panel.debugState().recording === true;
export const isSpeaking = () => panel.debugState().speaking === true;
export const getSettings = () => panel.debugState().settings;

/** 语音域对外补充能力（非原 API，供 chat 域在切换角色时同步） */
export const setCharacterId = panel.setCharacterId;

if (typeof window !== "undefined") {
  window.RoleplayVoice = {
    init,
    startRecording,
    stopRecording,
    toggleRecording,
    speak,
    stopSpeaking,
    isRecording,
    isSpeaking,
    getSettings,
    toggleVoicePanel,
  };
  window.RoleplayVoice.__module = true;

  /**
   * 把事件总线暴露给经典脚本。
   *
   * 为什么必须暴露：pet.html 里的 pet-voice-bridge.js 是经典脚本，
   * 它需要订阅 voice:stt-result 才能复现原 voice.js:252
   * 「识别完直接调 RoleplayPet.onVoiceInput」的行为。
   * 经典脚本无法 import ES module，所以这里挂一个最小门面。
   * 只暴露 on/emit/once 三个方法，不放整个模块对象。
   */
  window.RoleplayEvents = { on: busOn, emit: busEmit, once: busOnce };

  // 自举：模块必定在经典脚本之后执行，需自己在解析完成时初始化。
  // 原 voice.js 是经典脚本，在 IIFE 末尾按 readyState 调 init()，语义相同。
  function boot() {
    try {
      panel.init();
    } catch (err) {
      console.warn("[voice] 初始化失败：", err && err.message);
    }
  }
  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", boot, { once: true });
  } else {
    boot();
  }
}
