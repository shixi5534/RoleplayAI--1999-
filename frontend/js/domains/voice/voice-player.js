/**
 * domains/voice/voice-player.js —— TTS 播放器。
 *
 * 这里的每一条守卫都对应一个真实故障：
 *  1. **代际令牌 speakGen**：连续触发朗读时，先发的请求后返回会覆盖新音频，
 *     表现为两段声音重叠。fetch 完成后必须校验令牌。
 *  2. **blob URL 泄漏**：pause() 不触发 onended，所以"中途停止"不会走到
 *     onended 里的 revoke。必须把 url 挂在 audio 实例上（_blobUrl），
 *     stop 时手动 revoke。否则每中断一次泄漏一个 blob，长时间使用内存涨。
 *  3. **play() 被 autoplay 拒绝**：必须清掉 onended/onerror 并 revoke，
 *     否则 isSpeaking() 恒 true（状态假阳性，UI 永远显示"正在说话"）。
 *
 * 事件契约（live2d 待机调度依赖，不能改名）：
 *   window 上的 tts:started / tts:finished 自定义事件。
 *   stopSpeaking() 走 pause 路径**不**触发 tts:finished —— 否则会被误判"说完了"。
 */

import * as voiceApi from "./voice-api.js";

export function createPlayer(deps = {}) {
  const {
    notify = () => {},
    getSettings = () => ({}),
    getCharacterId = () => "",
  } = deps;

  let currentAudio = null;
  let speakGen = 0;

  function friendlyPlaybackError(e) {
    if (!e) return null;
    const n = (e.name || "") + (e.message || "");
    if (/NotSupportedError|MEDIA_ERR_SRC_NOT_SUPPORTED|no supported source/i.test(n)) {
      return "音频格式不支持或被浏览器安全策略拦截（CSP），请检查后端 TTS 是否返回有效 MP3";
    }
    if (/AbortError/i.test(n)) return null; // 主动 stop 造成的中断，不提示
    return e.message || null;
  }

  function fire(name) {
    try {
      window.dispatchEvent(new CustomEvent(name, { detail: {} }));
    } catch { /* 事件派发失败不影响播放 */ }
  }

  /**
   * 合成并播放。
   * @param {string} text
   * @param {object} [opts] { character_id?, voice_id?, speed?, volume?, on_end?, on_error? }
   */
  async function speak(text, opts) {
    opts = opts || {};
    if (!text || !String(text).trim()) return;

    // 代际：本次调用的唯一标识
    const gen = ++speakGen;
    stop(); // 先停当前正在播的，避免重叠

    const settings = getSettings() || {};
    const voiceId = opts.voice_id != null ? opts.voice_id : settings.voice_id;
    const speed = opts.speed != null ? opts.speed : settings.tts_speed;
    const volume = opts.volume != null ? opts.volume : settings.tts_volume;
    const characterId = opts.character_id || getCharacterId();

    try {
      const { url } = await voiceApi.tts({
        text,
        voice_id: voiceId,
        speed,
        volume,
        character_id: characterId,
      });

      // 竞态守卫：fetch 期间又有新 speak，丢弃本次结果
      if (gen !== speakGen) {
        URL.revokeObjectURL(url);
        return;
      }

      const audio = new Audio(url);
      audio._blobUrl = url; // 供 stop() 在 pause 路径 revoke（pause 不触发 onended）
      currentAudio = audio;

      audio.onended = () => {
        URL.revokeObjectURL(url);
        currentAudio = null;
        // 自然播完才报 tts:finished（live2d 收尾微动作 + 恢复表情）
        fire("tts:finished");
        if (opts.on_end) opts.on_end();
      };

      audio.onerror = (e) => {
        URL.revokeObjectURL(url);
        currentAudio = null;
        console.error("[voice] Audio playback error:", e);
        const msg = friendlyPlaybackError(e);
        if (msg) notify("⚠️", "播放失败", msg);
        if (opts.on_error) opts.on_error(e);
      };

      try {
        await audio.play();
        // 播放真正开始才广播 tts:started（说话中不插播待机动作）
        fire("tts:started");
      } catch (playErr) {
        // autoplay 被拒：必须清理，否则 url 泄漏 + isSpeaking() 恒 true
        URL.revokeObjectURL(url);
        if (currentAudio) {
          currentAudio.onended = null;
          currentAudio.onerror = null;
        }
        currentAudio = null;
        throw playErr;
      }
    } catch (e) {
      const msg = friendlyPlaybackError(e);
      notify("⚠️", "播放失败", msg || e.message);
      console.error("[voice] TTS error:", e);
      if (opts.on_error) opts.on_error(e);
    }
  }

  function stop() {
    if (!currentAudio) return;
    const url = currentAudio._blobUrl;
    try {
      currentAudio.pause();
    } catch { /* 某些浏览器在已卸载元素上 pause 会抛 */ }
    currentAudio.onended = null;
    currentAudio.onerror = null;
    currentAudio = null;
    if (url) URL.revokeObjectURL(url); // 中断必 revoke，否则 blob 泄漏
  }

  return {
    speak,
    stop,
    isSpeaking: () => !!currentAudio,
  };
}
