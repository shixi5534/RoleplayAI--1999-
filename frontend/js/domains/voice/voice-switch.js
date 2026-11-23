/**
 * domains/voice/voice-switch.js —— 语音方案切换控件（顶栏/语音面板内）。
 *
 * 这是本次重构**新增**的 UI，不是纯搬迁。用既有端点：
 *   GET /voice/capabilities  → engines[] / plans[] / language / configured_engine
 *   PUT /voice/runtime       → { engine?, plan?, language?, fallback_edge? }
 * 实测这两个端点都存在（src/roleplay/api/voice_center.py:103/111/116）。
 *
 * 设计依据（来自 voice-center.js 的既有教训，注释原文）：
 *   「面板只显示引擎**真正支持**的参数：capabilities 里 native_params[x].supported
 *     为 false 的项一律渲染成说明文字而不是控件。给一个动了没反应的滑块，
 *     比不给更糟——用户会以为调了有效。」
 * 因此这里只暴露「方案」这一项，且只列出 capabilities 实际返回的方案。
 * 不去猜引擎参数（那是声音中心弹层的事，职责边界不混）。
 *
 * 切换后**不改 .env、不重启**：后端只写 data/voice/runtime.json。因此可以
 * 反复切换试听，这也是为什么它适合做成常驻控件。
 */

import { toast } from "../../ui/toast.js";
import { emit } from "../../core/events.js";
import { voiceRuntimeStore } from "../../core/state.js";
import * as voiceApi from "./voice-api.js";

/**
 * 建语音方案切换控件。
 *
 * @param {object} opts
 * @param {HTMLElement} opts.mount 挂载点
 * @param {(msg:string,kind?:string)=>void} [opts.notify] 自定义提示（默认用 toast）
 * @returns {{refresh:()=>Promise<void>, element:HTMLElement}}
 */
export function createVoiceSwitch({ mount, notify = toast }) {
  const wrap = document.createElement("div");
  wrap.className = "voice-switch";
  wrap.id = "voice-switch";

  const label = document.createElement("span");
  label.className = "voice-switch-label";
  label.textContent = "语音方案";

  const sel = document.createElement("select");
  sel.className = "voice-switch-select";
  sel.id = "voice-switch-select";
  sel.title = "切换语音方案（即时生效，不需重启服务）";

  const hint = document.createElement("span");
  hint.className = "voice-switch-hint";
  hint.id = "voice-switch-hint";

  wrap.appendChild(label);
  wrap.appendChild(sel);
  wrap.appendChild(hint);
  mount.appendChild(wrap);

  let caps = null;
  let busy = false;

  function renderOptions() {
    sel.innerHTML = "";
    const plans = (caps && Array.isArray(caps.plans) ? caps.plans : []).filter(Boolean);
    if (!plans.length) {
      // 没有方案列表时退化为「按引擎切换」，避免控件完全不可用
      const engines = (caps && Array.isArray(caps.engines) ? caps.engines : [])
        .filter((e) => e && e.available !== false);
      if (!engines.length) {
        sel.disabled = true;
        const o = document.createElement("option");
        o.textContent = "（后端未返回可用方案）";
        sel.appendChild(o);
        hint.textContent = "";
        return;
      }
      engines.forEach((e) => {
        const o = document.createElement("option");
        o.value = "engine:" + e.engine;
        o.textContent = e.label || e.engine;
        sel.appendChild(o);
      });
      const cur = voiceRuntimeStore.pick("engine") || (caps && caps.configured_engine) || "";
      sel.disabled = false;
      sel.value = "engine:" + cur;
      hint.textContent = "";
      return;
    }

    plans.forEach((p) => {
      const o = document.createElement("option");
      o.value = "plan:" + (p.id || "");
      o.textContent = p.label || p.id || "";
      if (p.engine) o.dataset.engine = p.engine;
      sel.appendChild(o);
    });
    sel.disabled = false;

    const curPlan = voiceRuntimeStore.pick("plan") || (caps && caps.plan && caps.plan.id) ||
      (caps && caps.runtime && caps.runtime.plan) || "";
    if (curPlan) {
      sel.value = "plan:" + curPlan;
      // 若当前方案不在列表里（后端新增/改名），保留但不选中任何项会让 value 变空，
      // 此时回落到第一项，避免显示空白下拉。
      if (!sel.value) sel.value = "plan:" + (plans[0].id || "");
    }
    updateHint();
  }

  function updateHint() {
    if (!caps) {
      hint.textContent = "";
      return;
    }
    const plans = Array.isArray(caps.plans) ? caps.plans : [];
    const id = (sel.value || "").replace(/^plan:/, "");
    const plan = plans.find((p) => p && p.id === id);
    if (plan && plan.description) {
      hint.textContent = plan.description;
      hint.title = plan.description;
    } else {
      const lang = voiceRuntimeStore.pick("language") || caps.language || "";
      hint.textContent = lang ? `语言：${lang}` : "";
      hint.title = hint.textContent;
    }
  }

  async function applyChange() {
    if (busy) return;
    busy = true;
    sel.disabled = true;
    const prevValue = sel.value;
    const raw = sel.value || "";
    try {
      let payload;
      if (raw.startsWith("engine:")) {
        payload = { engine: raw.slice(7) };
      } else {
        const planId = raw.slice(5);
        const plan = (caps.plans || []).find((p) => p && p.id === planId);
        payload = { plan: planId };
        // 方案自带引擎时一并下发，避免后端出现「方案 A + 引擎 B」的矛盾组合
        if (plan && plan.engine) payload.engine = plan.engine;
      }
      const res = await voiceApi.putRuntime(payload);
      // 用后端返回值作为真相，而不是假设成功（后端会回写 effective 值）
      voiceRuntimeStore.set({
        engine: (res && res.engine) || "",
        plan: (res && res.plan) || "",
        language: (res && res.language) || "",
        fallback_edge: !!(res && res.fallback_edge),
        loaded: true,
      });
      emit("voice:runtime-changed", res || {});
      notify("🔊", "已切换语音方案", sel.options[sel.selectedIndex]?.textContent || "");
      updateHint();
    } catch (e) {
      // 失败要回滚选中项，否则 UI 显示新方案但后端仍是旧的（静默不一致）
      sel.value = prevValue;
      notify("⚠️", "语音方案切换失败", e.message);
    } finally {
      busy = false;
      sel.disabled = false;
    }
  }

  sel.addEventListener("change", applyChange);

  async function refresh() {
    caps = await voiceApi.capabilities();
    if (!caps) {
      sel.innerHTML = "";
      sel.disabled = true;
      const o = document.createElement("option");
      o.textContent = "（语音服务不可用）";
      sel.appendChild(o);
      hint.textContent = "读取 /voice/capabilities 失败";
      return;
    }
    // 把后端真实运行时灌进 store，控件才有正确初值
    try {
      const rt = await voiceApi.getRuntime();
      if (rt) {
        voiceRuntimeStore.set({
          engine: rt.engine || "",
          plan: rt.plan || "",
          language: rt.language || "",
          fallback_edge: !!rt.fallback_edge,
          loaded: true,
        }, { silent: true });
      }
    } catch { /* 运行时读不到不影响方案列表展示 */ }
    renderOptions();
  }

  return { element: wrap, refresh };
}
