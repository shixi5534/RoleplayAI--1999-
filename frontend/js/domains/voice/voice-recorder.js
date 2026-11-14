/**
 * domains/voice/voice-recorder.js —— 录音（STT 输入）。
 *
 * 这段是整个前端最"危险"的代码：它持有真实的麦克风资源，任何引用泄漏都表现为
 * 浏览器标签页一直显示"正在使用麦克风"、麦克风指示灯常亮，用户只能刷新页面。
 *
 * 原 voice.js 已经踩过两个坑并修好了，重构必须原样保留：
 *  1. **并发锁 starting**：getUserMedia 是异步的，await 期间再点麦克风会重复
 *     申请流，前一个流无人释放。
 *  2. **代际令牌 micGen**：「停止后立刻重录」时，旧会话的 onstop 会停掉新会话的
 *     音轨并上传新会话的空数据。因此每个会话必须持有自己的 stream/chunks/startTs
 *     引用（sessionStream/sessionChunks/sessionStartTs），onstop 只操作本会话资源。
 *
 * 这两条都不是"优化"，是修过的 bug。丢掉就复活。
 */

export function isRecordingSupported() {
  return !!(navigator.mediaDevices && navigator.mediaDevices.getUserMedia && window.MediaRecorder);
}

/**
 * 建一个录音控制器。
 *
 * @param {object} deps
 * @param {(chunks:Blob[]) => Promise<void>} deps.onClip  录音结束后的上传回调
 * @param {(msg:string, kind?:string) => void} deps.notify 提示回调（原 toast）
 * @param {(state:{recording:boolean})=>void} [deps.onStateChange] 状态回调，供 UI 换样式
 */
export function createRecorder(deps) {
  const { onClip, notify, onStateChange } = deps;

  let mediaRecorder = null;
  let recordingStream = null;
  let recordingTimer = null;
  let starting = false;   // getUserMedia 并发锁
  let micGen = 0;         // 会话代际号

  function setState(recording) {
    if (typeof onStateChange === "function") {
      try { onStateChange({ recording }); } catch { /* UI 回调异常不影响录音 */ }
    }
  }

  function pickMimeType() {
    // 优先 webm/opus；Safari 回退 mp4
    let mimeType = "audio/webm;codecs=opus";
    if (!MediaRecorder.isTypeSupported(mimeType)) {
      mimeType = "audio/webm";
      if (!MediaRecorder.isTypeSupported(mimeType)) {
        mimeType = "audio/mp4";
        if (!MediaRecorder.isTypeSupported(mimeType)) mimeType = "";
      }
    }
    return mimeType;
  }

  async function start() {
    if (!isRecordingSupported()) {
      notify("⚠️", "浏览器不支持录音");
      return;
    }
    if (mediaRecorder && mediaRecorder.state === "recording") return;
    if (starting) return; // 并发锁：避免重复申请麦克风流
    starting = true;
    const gen = ++micGen;

    let stream = null;
    try {
      stream = await navigator.mediaDevices.getUserMedia({ audio: true });
    } catch {
      starting = false;
      notify("⚠️", "麦克风权限被拒");
      return;
    }

    // 代际校验：await 期间 stop() 已被调用，本次会话作废，立即释放刚拿到的流
    if (gen !== micGen) {
      stream.getTracks().forEach((t) => t.stop());
      starting = false;
      return;
    }

    recordingStream = stream;
    starting = false;

    // 会话级资源：onstop 只操作本会话，避免跨会话串数据
    const sessionStream = stream;
    const sessionChunks = [];
    const sessionStartTs = Date.now();

    const mimeType = pickMimeType();
    mediaRecorder = mimeType
      ? new MediaRecorder(sessionStream, { mimeType })
      : new MediaRecorder(sessionStream);

    mediaRecorder.ondataavailable = (e) => {
      if (e.data && e.data.size > 0) sessionChunks.push(e.data);
    };

    mediaRecorder.onstop = async () => {
      // 只停本会话的音轨（模块级 recordingStream 可能已被新会话替换）
      sessionStream.getTracks().forEach((t) => t.stop());
      if (recordingStream === sessionStream) recordingStream = null;
      const duration = Date.now() - sessionStartTs;
      if (duration < 300) {
        notify("ℹ️", "录音太短，已忽略"); // <300ms 多为误触
        return;
      }
      await onClip(sessionChunks);
    };

    mediaRecorder.start();
    setState(true);

    // 超时保护：最长 60 秒自动停止（避免用户忘了点停止）
    recordingTimer = setTimeout(() => {
      if (mediaRecorder && mediaRecorder.state === "recording") stop();
    }, 60000);

    notify("🎙️", "开始录音");
  }

  function stop() {
    // 代际推进：使 await 中的 start() 作废（拿到流后立即释放）
    micGen++;
    if (recordingTimer) {
      clearTimeout(recordingTimer);
      recordingTimer = null;
    }
    if (mediaRecorder && mediaRecorder.state === "recording") {
      mediaRecorder.stop();
    }
    setState(false);
  }

  function toggle() {
    if (mediaRecorder && mediaRecorder.state === "recording") stop();
    else start();
  }

  return {
    start,
    stop,
    toggle,
    isRecording: () => !!(mediaRecorder && mediaRecorder.state === "recording"),
    isSupported: isRecordingSupported,
    /** 页面卸载时释放麦克风，避免指示灯常亮 */
    dispose() {
      stop();
      if (recordingStream) {
        recordingStream.getTracks().forEach((t) => t.stop());
        recordingStream = null;
      }
    },
  };
}
