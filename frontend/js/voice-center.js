/*
 * voice-center.js —— 声音中心弹层（顶栏「声音」按钮驱动）。
 *
 * 与 voice.js 的分工：
 *   voice.js        输入/输出通道（录音、/voice/tts 播放、自动朗读开关）
 *   本文件          配置与素材管理（角色绑定 / 参数 / 克隆 / 原声库 / 诊断）
 *
 * 设计约束：
 *   1. CSP script-src 'self' → 必须外置文件，禁止内联脚本。
 *   2. 面板只显示**引擎真正支持的参数**：capabilities 里 native_params[x].supported
 *      为 false 的项一律渲染成说明文字而不是控件。给一个动了没反应的滑块，
 *      比不给更糟——用户会以为调了有效。
 *   3. 任何合成失败只提示错误，绝不静默改成播放别的声音（那会让人以为克隆成功了）。
 *   4. 全部符号挂 window.RoleplayVoiceCenter，避免与 chat.js / voice.js 冲突。
 *
 * 后端约定（src/roleplay/api/voice_center.py）：
 *   GET    /voice/capabilities                    能力/当前方案/限额
 *   GET    /voice/runtime     PUT /voice/runtime  运行时覆盖（方案/引擎/语言/回退）
 *   GET    /voice/profiles    POST /voice/profiles GET|PUT|DELETE /voice/profiles/{id}
 *   GET    /voice/characters/{id}/binding  PUT/DELETE 同上
 *   POST   /voice/preview                         试听（不落盘）
 *   POST   /voice/stop                            叫停排队合成
 *   GET    /voice/references  POST /voice/references  GET /voice/references/{id}/audio
 *   DELETE /voice/references/{id}
 *   GET    /voice/clips       GET /voice/clips/{character}?lang=&slot=
 *   GET    /voice/engines/audio8/status   POST .../start|stop|test
 *   GET    /voice/cache       DELETE /voice/cache
 */
(function () {
  "use strict";

  const API = ""; // 同源
  const VOICE_API = API + "/voice";
  const CHAR_API = API + "/api/characters";

  const TABS = [
    { id: "characters", label: "角色声音" },
    { id: "params", label: "合成参数" },
    { id: "clone", label: "音色克隆" },
    { id: "clips", label: "游戏原声" },
    { id: "diagnostics", label: "运行诊断" },
  ];

  // 参数名 → 中文标签（与后端 PARAM_LABELS 对齐；仅用于面板显示）
  const PARAM_LABELS = {
    speed: "语速",
    pitch_hz: "音调 (Hz)",
    volume: "音量",
    temperature: "采样温度",
    top_p: "核采样 top_p",
    top_k: "top_k",
    repetition_penalty: "重复惩罚",
    seed: "随机种子",
    max_new_tokens: "最大生成长度",
    cfg_scale: "引导强度",
  };

  // 参数控件定义（只有 capabilities 说支持时才渲染）
  const PARAM_SPECS = {
    speed: { min: 0.5, max: 2.0, step: 0.05, def: 1.0 },
    temperature: { min: 0, max: 2, step: 0.05, def: 0.8 },
    top_p: { min: 0, max: 1, step: 0.01, def: 0.9 },
    top_k: { min: 0, max: 100, step: 1, def: 0 },
    repetition_penalty: { min: 0.5, max: 4, step: 0.05, def: 1.0 },
    cfg_scale: { min: 0, max: 20, step: 0.1, def: 1.0 },
    seed: { min: 0, max: 2147483647, step: 1, def: 0, int: true },
    max_new_tokens: { min: 0, max: 8192, step: 64, def: 0, int: true },
  };

  const PROVIDER_LABEL = {
    audio8: "Audio8（本地 GPU）",
    edge: "Edge TTS（在线）",
  };

  // 语言显示名。键集与后端 allowed_languages() 一致；这里只是文案，
  // 「有哪些语言可选」必须以后端 capabilities.languages 为准。
  const LANG_LABEL = {
    en: "英文",
    zh: "中文",
  };

  function langLabel(v) {
    return LANG_LABEL[v] || v || "—";
  }

  // 合成语言（caps.languages）：只约束 TTS 用哪套音色。
  function synthLangs() {
    return (caps && caps.languages) || ["en"];
  }

  // 原声语言（caps.clip_languages）：原声库里实际有配音的那些。
  // 与合成语言分开——合成只出英文，不代表不许听中文原声。
  // 后端没给该字段时退回合成语言，至少不会渲染出空下拉。
  function clipLangs() {
    const list = caps && caps.clip_languages;
    return (Array.isArray(list) && list.length) ? list : synthLangs();
  }

  const SLOT_LABEL = {
    enter: "登场",
    click: "点击",
    happy: "开心",
    sad: "难过",
    surprise: "惊讶",
    sleep: "睡眠",
    idle: "待机",
    intel: "情报",
    battle: "战斗",
  };

  // ── 状态 ──
  let els = {};
  let caps = null;             // /voice/capabilities 结果
  let runtime = null;          // /voice/runtime 结果
  let characters = [];         // [{id,name,description,active}]
  let profiles = [];           // 声音档案
  let references = [];         // 参考音频
  let activeTab = "characters";
  let activeCharacterId = "";  // 当前正在编辑绑定的角色
  let currentAudio = null;     // 面板内试听播放器
  let panelCloseTimer = null;
  let previewSeq = 0;          // 试听竞态令牌

  // ── 小工具 ──
  function $(id) {
    return document.getElementById(id);
  }

  function esc(s) {
    const d = document.createElement("div");
    d.textContent = s == null ? "" : String(s);
    return d.innerHTML;
  }

  function fmtTime(ts) {
    if (!ts) return "—";
    const d = new Date(ts * 1000);
    const p = (x) => String(x).padStart(2, "0");
    return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}`;
  }

  function fmtSec(v) {
    const n = Number(v);
    if (!Number.isFinite(n) || n <= 0) return "未知";
    return n.toFixed(1) + "s";
  }

  function fmtSize(n) {
    const v = Number(n) || 0;
    if (v < 1024) return v + " B";
    if (v < 1024 * 1024) return (v / 1024).toFixed(1) + " KB";
    return (v / 1024 / 1024).toFixed(2) + " MB";
  }

  function toast(icon, label, value) {
    const t = document.createElement("div");
    t.className = "toast";
    const i = document.createElement("span");
    i.className = "t-icon";
    i.textContent = icon;
    const l = document.createElement("span");
    l.className = "t-label";
    l.textContent = label;
    t.appendChild(i);
    t.appendChild(l);
    if (value) {
      const v = document.createElement("span");
      v.className = "t-val";
      v.textContent = value;
      t.appendChild(v);
    }
    const host = $("toasts");
    if (host) host.appendChild(t);
    setTimeout(() => {
      t.classList.add("out");
      setTimeout(() => t.remove(), 300);
    }, 2600);
  }

  /**
   * 从错误响应体里抠出**给人看的**那句话。
   *
   * 后端有两套错误信封：全局处理器包成 {error:{code,message,details}}
   * （见 src/roleplay/errors/handlers.py），voice 接口自己返回 {detail:...}。
   * 只读 detail 会让 400/413 的拒绝理由永远显示成 "HTTP 400"。
   */
  function errText(data, text, status) {
    if (data) {
      if (data.error && data.error.message) return String(data.error.message);
      if (data.detail) return typeof data.detail === "string" ? data.detail : JSON.stringify(data.detail);
      if (data.message) return String(data.message);
    }
    return text || "HTTP " + status;
  }

  /** 统一的 JSON 请求；非 2xx 抛出带后端理由的 Error。 */
  async function apiJSON(url, opts) {
    opts = opts || {};
    const init = { method: opts.method || "GET" };
    if (opts.body !== undefined) {
      init.headers = { "Content-Type": "application/json" };
      init.body = JSON.stringify(opts.body);
    }
    const resp = await fetch(url, init);
    const text = await resp.text();
    let data = null;
    try {
      data = text ? JSON.parse(text) : null;
    } catch (_) {
      data = null;
    }
    if (!resp.ok) {
      const err = new Error(errText(data, text, resp.status));
      err.status = resp.status;
      err.payload = data;
      throw err;
    }
    return data;
  }

  /** 拉一段音频并播放（试听/原声/参考音频共用）。 */
  async function playAudioResponse(resp, seq, label) {
    if (!resp.ok) {
      const txt = await resp.text().catch(() => "");
      let parsed = null;
      try {
        parsed = JSON.parse(txt);
      } catch (_) {}
      throw new Error(errText(parsed, txt, resp.status));
    }
    const engine = resp.headers.get("X-Voice-Engine") || "";
    const fallback = resp.headers.get("X-Voice-Fallback") === "1";
    const blob = await resp.blob();
    if (seq != null && seq !== previewSeq) return null; // 已被更新的试听取代
    const url = URL.createObjectURL(blob);
    stopPanelAudio();
    const audio = new Audio(url);
    audio._blobUrl = url;
    currentAudio = audio;
    audio.onended = () => {
      URL.revokeObjectURL(url);
      currentAudio = null;
    };
    audio.onerror = () => {
      URL.revokeObjectURL(url);
      currentAudio = null;
      toast("⚠️", "播放失败", "浏览器无法解码这段音频");
    };
    await audio.play();
    if (label) {
      toast(
        fallback ? "↩️" : "▶️",
        label,
        fallback ? engine + "（已回退）" : engine || ""
      );
    }
    return { engine, fallback, bytes: blob.size };
  }

  function stopPanelAudio() {
    if (currentAudio) {
      const url = currentAudio._blobUrl;
      try {
        currentAudio.pause();
      } catch (_) {}
      currentAudio.onended = null;
      currentAudio.onerror = null;
      currentAudio = null;
      if (url) URL.revokeObjectURL(url);
    }
  }

  // ── 弹层开关 ──
  function openPanel(tab) {
    if (!els.backdrop) return;
    if (tab && TABS.some((t) => t.id === tab)) activeTab = tab;
    els.backdrop.hidden = false;
    void els.backdrop.offsetWidth;
    els.backdrop.classList.add("open");
    if (panelCloseTimer) {
      clearTimeout(panelCloseTimer);
      panelCloseTimer = null;
    }
    // 标签栏是静态的，必须立刻画出来：等 capabilities 回来再渲染的话，
    // 冷启动（后端刚起、首次请求要扫原声库）会先给用户一个既没标签也没内容的空弹层，
    // 看起来像"点了没反应"。
    renderTabs();
    showBodyLoading();
    refreshAll();
  }

  function showBodyLoading() {
    if (!els.body) return;
    els.body.innerHTML =
      '<div class="vc-empty">正在加载引擎能力…</div>';
  }

  function closePanel() {
    if (!els.backdrop) return;
    stopPanelAudio();
    els.backdrop.classList.remove("open");
    panelCloseTimer = setTimeout(() => {
      panelCloseTimer = null;
      els.backdrop.hidden = true;
    }, 200);
  }

  function togglePanel(tab) {
    if (!els.backdrop) return;
    if (els.backdrop.hidden || !els.backdrop.classList.contains("open")) openPanel(tab);
    else closePanel();
  }

  // ── 引擎能力辅助 ──
  function engineCap(name) {
    if (!caps || !Array.isArray(caps.engines)) return null;
    return caps.engines.find((e) => e.engine === name) || null;
  }

  function paramSupported(engineName, key) {
    const cap = engineCap(engineName);
    if (!cap) return false;
    const native = cap.native_params || {};
    if (native[key] && native[key].supported) return true;
    const adv = cap.advanced_params || [];
    return adv.some((a) => a.name === key);
  }

  // ─────────────────────────── 数据刷新 ───────────────────────────

  async function refreshAll() {
    await Promise.all([loadCaps(), loadCharacters(), loadProfiles()]);
    renderTabs();
    renderActiveTab();
  }

  async function loadCaps() {
    try {
      caps = await apiJSON(VOICE_API + "/capabilities");
      runtime = caps.runtime || null;
    } catch (e) {
      caps = null;
      setBanner("无法读取引擎能力：" + e.message + "（后端未启动或路由不存在）", true);
    }
  }

  async function loadCharacters() {
    try {
      const data = await apiJSON(CHAR_API);
      characters = (data && data.characters) || [];
      const activeId = (data && data.active_id) || "";
      if (!activeCharacterId) {
        activeCharacterId =
          activeId || (characters[0] && characters[0].id) || "";
      }
    } catch (e) {
      characters = [];
    }
  }

  async function loadProfiles() {
    try {
      const data = await apiJSON(VOICE_API + "/profiles");
      profiles = (data && data.profiles) || [];
    } catch (e) {
      profiles = [];
    }
  }

  async function loadReferences() {
    try {
      const data = await apiJSON(VOICE_API + "/references");
      references = (data && data.references) || [];
    } catch (e) {
      references = [];
    }
  }

  function setBanner(text, isError) {
    if (!els.banner) return;
    if (!text) {
      els.banner.hidden = true;
      els.banner.textContent = "";
      return;
    }
    els.banner.hidden = false;
    els.banner.textContent = text;
    els.banner.className = "vc-banner" + (isError ? " err" : "");
  }

  // ─────────────────────────── 标签页 ───────────────────────────

  function renderTabs() {
    if (!els.tabs) return;
    els.tabs.innerHTML = "";
    TABS.forEach((t) => {
      const b = document.createElement("button");
      b.type = "button";
      b.className = "vc-tab" + (t.id === activeTab ? " active" : "");
      // data-tab 供样式定位与 e2e 冒烟脚本稳定选中（按序号点按钮太脆）
      b.dataset.tab = t.id;
      b.textContent = t.label;
      b.setAttribute("aria-selected", t.id === activeTab ? "true" : "false");
      b.addEventListener("click", () => {
        activeTab = t.id;
        renderTabs();
        renderActiveTab();
      });
      els.tabs.appendChild(b);
    });
  }

  function renderActiveTab() {
    if (!els.body) return;
    stopPanelAudio();
    els.body.innerHTML = "";
    if (!caps) {
      els.body.innerHTML =
        '<div class="vc-empty">后端未就绪。请确认服务已启动（<code>/voice/capabilities</code> 可访问）。</div>';
      return;
    }
    const map = {
      characters: renderCharactersTab,
      params: renderParamsTab,
      clone: renderCloneTab,
      clips: renderClipsTab,
      diagnostics: renderDiagnosticsTab,
    };
    (map[activeTab] || renderCharactersTab)();
  }

  // ── 1. 角色声音 ──
  async function renderCharactersTab() {
    const wrap = document.createElement("div");
    wrap.className = "vc-section";

    const lang = caps.language || "en";
    const plan = caps.plan || {};
    wrap.appendChild(
      hintBox(
        `当前方案：${plan.label || "—"}。${plan.description || ""}` +
          `主用语言：${langLabel(lang)}。` +
          "角色绑定决定「这个角色用哪个声音档案」，绑定写入后立刻对新合成生效。"
      )
    );

    if (!characters.length) {
      wrap.appendChild(emptyBox("还没有角色。先在「人设」里创建角色。"));
      els.body.appendChild(wrap);
      return;
    }

    // 角色选择
    const pickerRow = document.createElement("div");
    pickerRow.className = "vc-row";
    const pickerLabel = document.createElement("span");
    pickerLabel.className = "vc-label";
    pickerLabel.textContent = "角色";
    const picker = document.createElement("select");
    picker.className = "vc-select";
    characters.forEach((c) => {
      const o = document.createElement("option");
      o.value = c.id;
      o.textContent = c.name + (c.active ? "（当前对话角色）" : "");
      picker.appendChild(o);
    });
    picker.value = activeCharacterId;
    picker.addEventListener("change", () => {
      activeCharacterId = picker.value;
      renderActiveTab();
    });
    pickerRow.appendChild(pickerLabel);
    pickerRow.appendChild(picker);
    wrap.appendChild(pickerRow);

    // 绑定详情
    const detail = document.createElement("div");
    detail.className = "vc-card";
    detail.textContent = "正在读取绑定…";
    wrap.appendChild(detail);
    els.body.appendChild(wrap);

    let bindingData = null;
    try {
      bindingData = await apiJSON(
        VOICE_API + "/characters/" + encodeURIComponent(activeCharacterId) + "/binding"
      );
    } catch (e) {
      detail.className = "vc-card err";
      detail.textContent = "读取绑定失败：" + e.message;
      return;
    }

    const binding = bindingData.binding || null;
    const profile = bindingData.profile || null;
    detail.innerHTML = "";

    if (bindingData.warning) {
      detail.appendChild(warnLine(bindingData.warning));
    }

    const info = document.createElement("div");
    info.className = "vc-kv";
    info.innerHTML =
      `<span>已绑定档案</span><b>${profile ? esc(profile.name) : "（未绑定）"}</b>` +
      `<span>引擎</span><b>${
        profile ? esc(PROVIDER_LABEL[profile.engine] || profile.engine) : "—"
      }</b>` +
      `<span>语言</span><b>${
        profile ? esc(langLabel(profile.language)) : "—"
      }</b>` +
      `<span>参考音频</span><b>${
        profile && profile.reference_id
          ? esc(profile.reference_id)
          : profile
          ? "未使用（通用音色）"
          : "—"
      }</b>`;
    detail.appendChild(info);

    // 档案选择 + 保存
    const row = document.createElement("div");
    row.className = "vc-row";
    const lab = document.createElement("span");
    lab.className = "vc-label";
    lab.textContent = "绑定档案";
    const sel = document.createElement("select");
    sel.className = "vc-select";
    const none = document.createElement("option");
    none.value = "";
    none.textContent = "（不绑定，用全局默认）";
    sel.appendChild(none);
    profiles.forEach((p) => {
      const o = document.createElement("option");
      o.value = p.id;
      o.textContent =
        p.name +
        " · " +
        (PROVIDER_LABEL[p.engine] || p.engine) +
        (p.reference_id ? " · 克隆" : "");
      sel.appendChild(o);
    });
    sel.value = (binding && binding.profile_id) || "";
    row.appendChild(lab);
    row.appendChild(sel);
    detail.appendChild(row);

    // 原声优先 / 原声语言
    //
    // 诚实标注：这两个设置会存进绑定文件，但**网页朗读这条链路目前不消费它们**。
    // 原因不是漏做，而是"播原声"和"念当前回复"是两件不同的事：原声切片有自己的台词，
    // 若在显示当前回复文字的同时播一条无关原声，文字和声音就对不上——这正是设计里
    // 明令禁止的。真要支持，得让前端改显示切片自带的双语字幕（属后续阶段）。
    // 现阶段游戏原声由桌面宠物 / QQ 通道各自播，网页这边一律走合成。
    // 所以这里禁用而不是留着让人勾了没反应。
    const clipRow = document.createElement("label");
    clipRow.className = "vc-row";
    clipRow.innerHTML =
      '<span class="vc-label">优先播游戏原声</span>';
    const clipChk = document.createElement("input");
    clipChk.type = "checkbox";
    clipChk.checked = !!(binding && binding.use_clip_first);
    clipChk.disabled = true;
    clipRow.appendChild(clipChk);
    detail.appendChild(clipRow);

    const clRow = document.createElement("div");
    clRow.className = "vc-row";
    clRow.innerHTML = '<span class="vc-label">原声语言</span>';
    const clSel = document.createElement("select");
    clSel.className = "vc-select";
    clSel.disabled = true;
    // 原声语言 = 原声库里实际有配音的那些（caps.clip_languages），
    // 不是合成语言（caps.languages）。这条控件当前本就禁用（见下方注释），
    // 但列错语言会让人以为"中文原声被删了"。
    [["", "跟随全局"]].concat((clipLangs()).map((v) => [v, `${langLabel(v)}原声`]))
      .forEach(([v, t]) => {
        const o = document.createElement("option");
        o.value = v;
        o.textContent = t;
        clSel.appendChild(o);
      });
    clSel.value = (binding && binding.clip_lang) || "";
    clRow.appendChild(clSel);
    detail.appendChild(clRow);

    detail.appendChild(
      noteLine("「优先播游戏原声」当前只保存设置，不改变网页朗读：原声切片自带台词，" +
        "在显示本轮回复文字的同时播一条无关原声会让字幕和声音对不上。" +
        "游戏原声仍由桌面宠物与 QQ 通道各自播放；网页这边一律走合成。")
    );

    // 覆盖参数（只显示该档案引擎支持的）
    const engName = profile ? profile.engine : "audio8";
    const ov = (binding && binding.overrides) || {};
    const ovWrap = document.createElement("div");
    ovWrap.className = "vc-sub";
    ovWrap.textContent = "本次绑定覆盖（留空 = 用档案默认）";
    detail.appendChild(ovWrap);
    const ovInputs = {};
    const candidateKeys = ["speed", "pitch_hz", "volume"].concat(
      ((engineCap(engName) || {}).advanced_params || []).map((a) => a.name)
    );
    candidateKeys.forEach((key) => {
      if (key === "pitch_hz") {
        const cap = engineCap(engName);
        const pitchSupported = cap && cap.native_params && cap.native_params.pitch &&
          cap.native_params.pitch.supported;
        if (!pitchSupported) return;
      } else if (key !== "volume" && !paramSupported(engName, key)) {
        return;
      }
      const r = document.createElement("div");
      r.className = "vc-row";
      const l = document.createElement("span");
      l.className = "vc-label";
      l.textContent = PARAM_LABELS[key] || key;
      const inp = document.createElement("input");
      inp.type = "number";
      inp.className = "vc-input";
      inp.step = "0.05";
      if (ov[key] != null) inp.value = String(ov[key]);
      ovInputs[key] = inp;
      r.appendChild(l);
      r.appendChild(inp);
      detail.appendChild(r);
    });

    // 操作按钮
    const actions = document.createElement("div");
    actions.className = "vc-actions";

    const saveBtn = button("保存绑定", "primary", async () => {
      const overrides = {};
      Object.keys(ovInputs).forEach((k) => {
        const raw = ovInputs[k].value.trim();
        if (raw === "") return;
        const num = Number(raw);
        if (Number.isFinite(num)) overrides[k] = num;
      });
      try {
        await apiJSON(
          VOICE_API + "/characters/" + encodeURIComponent(activeCharacterId) + "/binding",
          {
            method: "PUT",
            body: {
              profile_id: sel.value,
              overrides: overrides,
              clip_lang: clSel.value,
              use_clip_first: clipChk.checked,
            },
          }
        );
        toast("✅", "已保存绑定");
        renderActiveTab();
      } catch (e) {
        toast("⚠️", "保存失败", e.message);
      }
    });
    actions.appendChild(saveBtn);

    const clearBtn = button("解除绑定", "", async () => {
      try {
        await apiJSON(
          VOICE_API + "/characters/" + encodeURIComponent(activeCharacterId) + "/binding",
          { method: "DELETE" }
        );
        toast("✅", "已解除绑定");
        renderActiveTab();
      } catch (e) {
        toast("⚠️", "解除失败", e.message);
      }
    });
    actions.appendChild(clearBtn);

    const testBtn = button("用此绑定试听", "", async () => {
      await doPreview({
        character_id: activeCharacterId,
        text: "",
      });
    });
    actions.appendChild(testBtn);

    detail.appendChild(actions);
  }

  // ── 2. 合成参数 ──
  function renderParamsTab() {
    const wrap = document.createElement("div");
    wrap.className = "vc-section";

    wrap.appendChild(
      hintBox(
        "这里改的是**全局**运行时设置，立刻生效并跨重启保留（写在 data/voice/runtime.json），" +
          "不需要改 .env 或重启服务。只显示当前引擎真实支持的参数。"
      )
    );

    // 方案
    const planRow = document.createElement("div");
    planRow.className = "vc-row";
    planRow.innerHTML = '<span class="vc-label">声音方案</span>';
    const planSel = document.createElement("select");
    planSel.className = "vc-select wide";
    (caps.plans || []).forEach((p) => {
      const o = document.createElement("option");
      o.value = p.id;
      o.textContent = p.label;
      planSel.appendChild(o);
    });
    planSel.value = (caps.plan && caps.plan.id) || "";
    planRow.appendChild(planSel);
    wrap.appendChild(planRow);

    const planDesc = document.createElement("div");
    planDesc.className = "vc-note";
    const refreshPlanDesc = () => {
      const p = (caps.plans || []).find((x) => x.id === planSel.value);
      planDesc.textContent = p ? p.description : "";
    };
    refreshPlanDesc();
    planSel.addEventListener("change", refreshPlanDesc);
    wrap.appendChild(planDesc);

    // 引擎
    const engRow = document.createElement("div");
    engRow.className = "vc-row";
    engRow.innerHTML = '<span class="vc-label">引擎</span>';
    const engSel = document.createElement("select");
    engSel.className = "vc-select";
    [
      ["edge", "Edge TTS（在线，免 GPU）"],
      ["audio8", "Audio8（本地 GPU，支持克隆）"],
      ["auto", "自动（优先 Audio8，失败回退 Edge）"],
    ].forEach(([v, t]) => {
      const o = document.createElement("option");
      o.value = v;
      o.textContent = t;
      engSel.appendChild(o);
    });
    engSel.value = caps.configured_engine || "edge";
    engRow.appendChild(engSel);
    wrap.appendChild(engRow);

    // 主用语言
    // 下拉内容来自后端 capabilities.languages（= ROLEPLAY_VOICE_LANGUAGES_ALLOWED）。
    // 不在前端写死 en/zh：允许集合收窄成只有 en 时，这里就不该出现中文选项——
    // 否则用户选了它，后端会回落到英文，看起来像"设置不生效"。
    const langRow = document.createElement("div");
    langRow.className = "vc-row";
    langRow.innerHTML = '<span class="vc-label">主用语言</span>';
    const langSel = document.createElement("select");
    langSel.className = "vc-select";
    (caps.languages || ["en"]).forEach((v) => {
      const o = document.createElement("option");
      o.value = v;
      o.textContent = LANG_LABEL[v] || v;
      langSel.appendChild(o);
    });
    langSel.value = caps.language || "en";
    if ((caps.languages || []).length <= 1) {
      // 只有一个可选值时锁死：一个不能选的下拉会让人以为漏了配置。
      langSel.disabled = true;
    }
    langRow.appendChild(langSel);
    wrap.appendChild(langRow);
    wrap.appendChild(
      noteLine(
        "语言只决定「用哪套音色说话」，不会把回复内容翻译成另一种语言。" +
          "要中文回复就在对话侧切角色卡语言。"
      )
    );
    if ((caps.languages || []).length <= 1) {
      wrap.appendChild(
        noteLine(
          "当前只启用了一种语音语言。要放开其他语言，改 .env 的 " +
            "ROLEPLAY_VOICE_LANGUAGES_ALLOWED（逗号分隔，第一个是默认）。"
        )
      );
    }

    // Edge 回退
    const fbRow = document.createElement("label");
    fbRow.className = "vc-row";
    fbRow.innerHTML = '<span class="vc-label">Audio8 失败时回退 Edge</span>';
    const fbChk = document.createElement("input");
    fbChk.type = "checkbox";
    fbChk.checked = !!caps.fallback_edge;
    fbRow.appendChild(fbChk);
    wrap.appendChild(fbRow);
    wrap.appendChild(
      noteLine("回退会换成完全不同的音色。调试克隆效果时建议关掉，否则「没克隆上」会被 Edge 声音掩盖。")
    );

    // 参数区：只渲染支持的
    const engName = engSel.value;
    const paramBox = document.createElement("div");
    paramBox.className = "vc-card";
    wrap.appendChild(paramBox);
    const inputs = {};

    function rebuildParams() {
      paramBox.innerHTML = "";
      const cur = engSel.value;
      const cap = engineCap(cur);
      if (!cap) {
        paramBox.textContent = "该引擎能力未知";
        return;
      }
      const native = cap.native_params || {};

      // 语速
      if (native.speed && native.speed.supported) {
        const spec = PARAM_SPECS.speed;
        paramBox.appendChild(
          sliderRow(
            "语速",
            spec,
            (runtimeParams().speed != null ? runtimeParams().speed : spec.def),
            (v) => {
              inputs.speed = v;
            },
            "speed"
          )
        );
      }
      // 音调
      if (native.pitch && native.pitch.supported) {
        const p = native.pitch;
        paramBox.appendChild(
          sliderRow(
            `音调（${p.unit || "Hz"} 偏移）`,
            { min: p.min != null ? p.min : -50, max: p.max != null ? p.max : 50, step: 1, def: 0 },
            runtimeParams().pitch_hz != null ? runtimeParams().pitch_hz : 0,
            (v) => {
              inputs.pitch_hz = v;
            },
            "pitch_hz"
          )
        );
        if (p.note) paramBox.appendChild(noteLine(p.note));
      } else if (native.pitch && native.pitch.note) {
        paramBox.appendChild(noteLine("音调：" + native.pitch.note));
      }
      // 音量
      if (native.volume && native.volume.supported) {
        const v = native.volume;
        paramBox.appendChild(
          sliderRow(
            "音量",
            { min: v.min != null ? v.min : 0, max: v.max != null ? v.max : 1, step: 0.05, def: 1 },
            runtimeParams().volume != null ? runtimeParams().volume : 1,
            (x) => {
              inputs.volume = x;
            },
            "volume"
          )
        );
      } else if (native.volume && native.volume.note) {
        paramBox.appendChild(noteLine("音量：" + native.volume.note));
      }

      // 高级参数
      const adv = cap.advanced_params || [];
      if (adv.length) {
        const title = document.createElement("div");
        title.className = "vc-sub";
        title.textContent = "引擎高级参数";
        paramBox.appendChild(title);
        adv.forEach((a) => {
          const spec = PARAM_SPECS[a.name];
          if (!spec) {
            const r = document.createElement("div");
            r.className = "vc-row";
            r.innerHTML =
              `<span class="vc-label">${esc(a.label || a.name)}</span>`;
            const inp = document.createElement("input");
            inp.type = "text";
            inp.className = "vc-input";
            inp.placeholder = "留空不传";
            const cur2 = runtimeParams()[a.name];
            if (cur2 != null) inp.value = String(cur2);
            inp.addEventListener("input", () => {
              const raw = inp.value.trim();
              if (raw === "") delete inputs[a.name];
              else inputs[a.name] = spec && spec.int ? parseInt(raw, 10) : raw;
            });
            r.appendChild(inp);
            paramBox.appendChild(r);
            return;
          }
          paramBox.appendChild(
            sliderRow(
              a.label || a.name,
              spec,
              runtimeParams()[a.name] != null ? runtimeParams()[a.name] : spec.def,
              (v) => {
                inputs[a.name] = v;
              },
              a.name
            )
          );
        });
      }

      if (cap.notes && cap.notes.length) {
        const notes = document.createElement("div");
        notes.className = "vc-notes";
        cap.notes.forEach((n) => {
          const d = document.createElement("div");
          d.textContent = "· " + n;
          notes.appendChild(d);
        });
        paramBox.appendChild(notes);
      }
    }

    // 运行时参数快照：从当前绑定的"全局默认档案"读不到时用空对象
    let _runtimeParams = {};
    function runtimeParams() {
      return _runtimeParams;
    }

    rebuildParams();
    engSel.addEventListener("change", () => {
      _runtimeParams = {};
      rebuildParams();
    });

    // 应用 / 试听
    const actions = document.createElement("div");
    actions.className = "vc-actions";

    actions.appendChild(
      button("应用运行时设置", "primary", async () => {
        try {
          caps.runtime = await apiJSON(VOICE_API + "/runtime", {
            method: "PUT",
            body: {
              engine: engSel.value,
              plan: planSel.value,
              language: langSel.value,
              fallback_edge: fbChk.checked,
            },
          });
          runtime = caps.runtime;
          await loadCaps();
          toast("✅", "已应用", "方案/引擎/语言已切换");
          renderActiveTab();
        } catch (e) {
          toast("⚠️", "应用失败", e.message);
        }
      })
    );

    actions.appendChild(
      button("用上面参数试听", "", async () => {
        const overrides = {};
        Object.keys(inputs).forEach((k) => {
          if (inputs[k] != null && inputs[k] !== "") overrides[k] = inputs[k];
        });
        await doPreview({
          engine: engSel.value === "auto" ? "" : engSel.value,
          language: langSel.value,
          overrides: overrides,
        });
      })
    );

    actions.appendChild(
      button("停止排队合成", "", async () => {
        try {
          const r = await apiJSON(VOICE_API + "/stop", { method: "POST" });
          toast("⏹", "已叫停", r.note || "");
        } catch (e) {
          toast("⚠️", "失败", e.message);
        }
      })
    );

    wrap.appendChild(actions);

    // 保存为档案
    const saveBox = document.createElement("div");
    saveBox.className = "vc-card";
    saveBox.innerHTML = '<div class="vc-sub">把当前参数存成可复用的声音档案</div>';
    const nameRow = document.createElement("div");
    nameRow.className = "vc-row";
    nameRow.innerHTML = '<span class="vc-label">档案名</span>';
    const nameInp = document.createElement("input");
    nameInp.type = "text";
    nameInp.className = "vc-input";
    nameInp.placeholder = "例如 无名者·英文 v1";
    nameRow.appendChild(nameInp);
    saveBox.appendChild(nameRow);
    saveBox.appendChild(
      button("另存为新档案", "", async () => {
        const name = nameInp.value.trim();
        if (!name) {
          toast("⚠️", "请填档案名");
          return;
        }
        const params = {};
        Object.keys(inputs).forEach((k) => {
          if (inputs[k] != null && inputs[k] !== "") params[k] = inputs[k];
        });
        try {
          await apiJSON(VOICE_API + "/profiles", {
            method: "POST",
            body: {
              name: name,
              engine: engSel.value === "auto" ? "audio8" : engSel.value,
              language: langSel.value,
              params: params,
            },
          });
          toast("✅", "档案已保存", name);
          nameInp.value = "";
          await loadProfiles();
        } catch (e) {
          toast("⚠️", "保存失败", e.message);
        }
      })
    );
    wrap.appendChild(saveBox);

    els.body.appendChild(wrap);
  }

  // ── 3. 音色克隆 ──
  async function renderCloneTab() {
    const wrap = document.createElement("div");
    wrap.className = "vc-section";

    const audio8 = engineCap("audio8");
    const cloneOk = audio8 && audio8.cloning;

    wrap.appendChild(
      hintBox(
        "零样本克隆：上传一段 3~60 秒的干净人声，模型照这个音色说任意文本。" +
          "参考音频留在本机 data/voice/references/，不会上传到任何服务器" +
          "（Audio8 推理服务本身也是本机回环）。" +
          "带 BGM、混响、多人说话的素材会明显掉相似度。"
      )
    );

    if (!cloneOk) {
      wrap.appendChild(emptyBox("当前引擎不支持克隆。"));
      els.body.appendChild(wrap);
      return;
    }

    await loadReferences();

    // 上传区
    const upCard = document.createElement("div");
    upCard.className = "vc-card";
    upCard.innerHTML = '<div class="vc-sub">上传参考音频</div>';

    const drop = document.createElement("div");
    drop.className = "vc-drop";
    drop.innerHTML =
      '<div class="vc-drop-icon">⤒</div><div>点击选择或拖入音频</div>' +
      '<div class="vc-drop-sub">wav / mp3 / m4a / flac / ogg / opus / webm</div>';
    const fileInp = document.createElement("input");
    fileInp.type = "file";
    fileInp.accept = "audio/*,.wav,.mp3,.m4a,.flac,.ogg,.opus,.webm";
    fileInp.hidden = true;
    drop.appendChild(fileInp);
    drop.addEventListener("click", () => fileInp.click());
    drop.addEventListener("dragover", (e) => {
      e.preventDefault();
      drop.classList.add("dragover");
    });
    drop.addEventListener("dragleave", () => drop.classList.remove("dragover"));
    drop.addEventListener("drop", (e) => {
      e.preventDefault();
      drop.classList.remove("dragover");
      if (e.dataTransfer.files && e.dataTransfer.files[0]) {
        pendingFile = e.dataTransfer.files[0];
        updatePending();
      }
    });
    fileInp.addEventListener("change", () => {
      if (fileInp.files && fileInp.files[0]) {
        pendingFile = fileInp.files[0];
        updatePending();
      }
    });
    upCard.appendChild(drop);

    let pendingFile = null;
    const pendingLine = document.createElement("div");
    pendingLine.className = "vc-note";
    upCard.appendChild(pendingLine);
    function updatePending() {
      pendingLine.textContent = pendingFile
        ? `已选择：${pendingFile.name}（${fmtSize(pendingFile.size)}）`
        : "";
    }

    // 名称 / 语言 / 授权
    const nameRow = document.createElement("div");
    nameRow.className = "vc-row";
    nameRow.innerHTML = '<span class="vc-label">素材名称</span>';
    const refNameInp = document.createElement("input");
    refNameInp.type = "text";
    refNameInp.className = "vc-input";
    refNameInp.placeholder = "例如 无名者·英文原声片段";
    nameRow.appendChild(refNameInp);
    upCard.appendChild(nameRow);

    const refLangRow = document.createElement("div");
    refLangRow.className = "vc-row";
    refLangRow.innerHTML = '<span class="vc-label">素材语言</span>';
    const refLangSel = document.createElement("select");
    refLangSel.className = "vc-select";
    // 同样只列启用语言：上传一条当前不会用到的语言素材，
    // 只会占磁盘并让人以为"传了就生效"。
    (caps.languages || ["en"]).forEach((v) => {
      const o = document.createElement("option");
      o.value = v;
      o.textContent = LANG_LABEL[v] || v;
      refLangSel.appendChild(o);
    });
    if ((caps.languages || []).length <= 1) refLangSel.disabled = true;
    refLangRow.appendChild(refLangSel);
    upCard.appendChild(refLangRow);

    const consentRow = document.createElement("label");
    consentRow.className = "vc-row";
    consentRow.innerHTML =
      '<span class="vc-label">我确认已获得该声音本人的使用授权</span>';
    const consentChk = document.createElement("input");
    consentChk.type = "checkbox";
    consentRow.appendChild(consentChk);
    upCard.appendChild(consentRow);
    upCard.appendChild(
      noteLine("这条是服务端强校验：不勾选后端会直接拒绝保存，不只是界面提示。")
    );

    upCard.appendChild(
      button("上传并校验", "primary", async () => {
        if (!pendingFile) {
          toast("⚠️", "先选择音频文件");
          return;
        }
        if (!consentChk.checked) {
          toast("⚠️", "请先确认授权");
          return;
        }
        const fd = new FormData();
        fd.append("audio", pendingFile, pendingFile.name);
        fd.append("name", refNameInp.value.trim() || pendingFile.name);
        fd.append("language", refLangSel.value);
        fd.append("consent_confirmed", "true");
        try {
          const resp = await fetch(VOICE_API + "/references", {
            method: "POST",
            body: fd,
          });
          const text = await resp_text(resp);
          if (!resp.ok) {
            // 后端的拒绝理由（未确认授权 / 时长不合规 / 后缀不支持）要原样给用户看
            let parsed = null;
            try {
              parsed = JSON.parse(text);
            } catch (_) {}
            throw new Error(errText(parsed, text, resp.status));
          }
          const data = JSON.parse(text);
          toast(
            "✅",
            "已保存参考音频",
            fmtSec((data.probe && data.probe.duration_sec) || data.duration_sec)
          );
          if (data.probe_note) toast("ℹ️", "提示", data.probe_note);
          pendingFile = null;
          pendingLine.textContent = "";
          fileInp.value = "";
          refNameInp.value = "";
          consentChk.checked = false;
          await loadReferences();
          renderActiveTab();
        } catch (e) {
          toast("⚠️", "上传失败", e.message);
        }
      })
    );
    wrap.appendChild(upCard);

    // 已保存素材
    const listCard = document.createElement("div");
    listCard.className = "vc-card";
    listCard.innerHTML = '<div class="vc-sub">已保存的参考音频</div>';
    if (!references.length) {
      listCard.appendChild(emptyBox("还没有参考音频。"));
    } else {
      references.forEach((r) => {
        const row = document.createElement("div");
        row.className = "vc-item";
        const info = document.createElement("div");
        info.className = "vc-item-main";
        info.innerHTML =
          `<b>${esc(r.name)}</b>` +
          `<span class="vc-meta">${fmtSec(r.duration_sec)} · ${
            langLabel(r.language)
          } · ${esc(r.original_filename || "")} · ${fmtTime(r.created_at)}${
            r.file_exists === false ? " · ⚠️ 文件缺失" : ""
          }</span>`;
        row.appendChild(info);

        const playBtn = button("试听", "", async () => {
          try {
            const resp = await fetch(
              VOICE_API + "/references/" + encodeURIComponent(r.id) + "/audio"
            );
            await playAudioResponse(resp, null, "参考音频");
          } catch (e) {
            toast("⚠️", "播放失败", e.message);
          }
        });
        playBtn.classList.add("small");
        row.appendChild(playBtn);

        const mkBtn = button("建档案", "", async () => {
          const name = (r.name || "克隆音色") + " · 档案";
          try {
            const p = await apiJSON(VOICE_API + "/profiles", {
              method: "POST",
              body: {
                name: name,
                engine: "audio8",
                language: r.language || "en",
                reference_id: r.id,
              },
            });
            toast("✅", "已建档案", p.name || name);
            await loadProfiles();
          } catch (e) {
            toast("⚠️", "建档案失败", e.message);
          }
        });
        mkBtn.classList.add("small");
        row.appendChild(mkBtn);

        const delBtn = button("删除", "danger small", async () => {
          try {
            await apiJSON(
              VOICE_API + "/references/" + encodeURIComponent(r.id),
              { method: "DELETE" }
            );
            toast("🗑", "已删除");
            await loadReferences();
            renderActiveTab();
          } catch (e) {
            toast("⚠️", "删除失败", e.message);
          }
        });
        row.appendChild(delBtn);

        listCard.appendChild(row);
      });
    }
    wrap.appendChild(listCard);

    // 档案列表（克隆结果）
    const profCard = document.createElement("div");
    profCard.className = "vc-card";
    profCard.innerHTML = '<div class="vc-sub">声音档案</div>';
    if (!profiles.length) {
      profCard.appendChild(emptyBox("还没有声音档案。"));
    } else {
      profiles.forEach((p) => {
        const row = document.createElement("div");
        row.className = "vc-item";
        const info = document.createElement("div");
        info.className = "vc-item-main";
        const paramText = Object.keys(p.params || {})
          .map((k) => `${PARAM_LABELS[k] || k}=${p.params[k]}`)
          .join(" ");
        info.innerHTML =
          `<b>${esc(p.name)}</b>` +
          `<span class="vc-meta">${esc(PROVIDER_LABEL[p.engine] || p.engine)} · ${
            langLabel(p.language)
          }${p.reference_id ? " · 克隆" : " · 通用音色"}${
            paramText ? " · " + esc(paramText) : ""
          }</span>`;
        row.appendChild(info);

        const playBtn = button("试听", "", async () => {
          await doPreview({ profile_id: p.id, language: p.language });
        });
        playBtn.classList.add("small");
        row.appendChild(playBtn);

        const delBtn = button("删除", "danger small", async () => {
          try {
            await apiJSON(VOICE_API + "/profiles/" + encodeURIComponent(p.id), {
              method: "DELETE",
            });
            toast("🗑", "档案已删除");
            await loadProfiles();
            renderActiveTab();
          } catch (e) {
            toast("⚠️", "删除失败", e.message);
          }
        });
        row.appendChild(delBtn);

        profCard.appendChild(row);
      });
    }
    wrap.appendChild(profCard);

    els.body.appendChild(wrap);
  }

  async function resp_text(resp) {
    try {
      return await resp.text();
    } catch (_) {
      return "";
    }
  }

  // ── 4. 游戏原声库 ──
  async function renderClipsTab() {
    const wrap = document.createElement("div");
    wrap.className = "vc-section";
    // 别写死"中/英双语"：语言收窄后只有英配，说了双语会让人以为少了素材。
    // 原声页的语言筛选读 clip_languages（原声库实际有配音的语言），
    // 不要读 caps.languages——后者是合成白名单，会把中文原声一起藏起来。
    const libLangs = clipLangs();
    const langText = libLangs.map((v) => langLabel(v)).join(" / ");
    wrap.appendChild(
      hintBox(
        `游戏里的原配音切片（当前启用：${langText}）。这些是真人原声，不占显存也不需要推理。` +
          "「原声优先」目前由桌面宠物与 QQ 通道生效（情绪命中槽位时播对应切片）；" +
          "网页朗读这边一律走合成——因为切片自带台词，配当前回复的字幕会对不上。" +
          "试听只播音频，字幕文字在这里单独列出——两者是独立的。"
      )
    );

    let libraries = [];
    try {
      const data = await apiJSON(VOICE_API + "/clips");
      libraries = (data && data.libraries) || [];
    } catch (e) {
      wrap.appendChild(emptyBox("读取原声库失败：" + e.message));
      els.body.appendChild(wrap);
      return;
    }

    if (!libraries.length) {
      wrap.appendChild(
        emptyBox("没有找到原声库。素材应放在 frontend/assets/voice/<角色>/manifest.json。")
      );
      els.body.appendChild(wrap);
      return;
    }

    const lib = libraries[0];
    const libRow = document.createElement("div");
    libRow.className = "vc-row";
    libRow.innerHTML = '<span class="vc-label">原声库</span>';
    const libSel = document.createElement("select");
    libSel.className = "vc-select wide";
    libraries.forEach((l) => {
      const o = document.createElement("option");
      o.value = l.character;
      o.textContent = `${l.character}（${l.clip_count} 段 / ${
        (l.langs || []).join("+") || "?"
      }）`;
      libSel.appendChild(o);
    });
    libRow.appendChild(libSel);
    wrap.appendChild(libRow);

    const filterRow = document.createElement("div");
    filterRow.className = "vc-row";
    filterRow.innerHTML = '<span class="vc-label">筛选</span>';
    const langSel = document.createElement("select");
    langSel.className = "vc-select";
    const slotSel = document.createElement("select");
    slotSel.className = "vc-select";
    filterRow.appendChild(langSel);
    filterRow.appendChild(slotSel);
    wrap.appendChild(filterRow);

    const listBox = document.createElement("div");
    listBox.className = "vc-card vc-cliplist";
    wrap.appendChild(listBox);
    els.body.appendChild(wrap);

    function fillFilters(l) {
      langSel.innerHTML = "";
      const allLang = document.createElement("option");
      allLang.value = "";
      allLang.textContent = "全部语言";
      langSel.appendChild(allLang);
      (l.langs || []).forEach((lg) => {
        const o = document.createElement("option");
        o.value = lg;
        o.textContent = `${langLabel(lg)}原声`;
        langSel.appendChild(o);
      });
      slotSel.innerHTML = "";
      const allSlot = document.createElement("option");
      allSlot.value = "";
      allSlot.textContent = "全部槽位";
      slotSel.appendChild(allSlot);
      (l.slots || []).forEach((s) => {
        const o = document.createElement("option");
        o.value = s;
        o.textContent = (SLOT_LABEL[s] || s) + " · " + s;
        slotSel.appendChild(o);
      });
    }

    async function loadLib() {
      const character = libSel.value;
      const l = libraries.find((x) => x.character === character);
      if (l && !langSel.options.length) fillFilters(l);
      listBox.textContent = "正在载入…";
      let detail = null;
      try {
        const q = new URLSearchParams();
        if (langSel.value) q.set("lang", langSel.value);
        if (slotSel.value) q.set("slot", slotSel.value);
        detail = await apiJSON(
          VOICE_API + "/clips/" + encodeURIComponent(character) + "?" + q.toString()
        );
      } catch (e) {
        listBox.textContent = "载入失败：" + e.message;
        return;
      }
      listBox.innerHTML = "";
      const head = document.createElement("div");
      head.className = "vc-note";
      head.textContent = `共 ${detail.total} 段，当前返回 ${detail.returned} 段`;
      listBox.appendChild(head);

      (detail.clips || []).forEach((c) => {
        const row = document.createElement("div");
        row.className = "vc-item";
        const info = document.createElement("div");
        info.className = "vc-item-main";
        const sub = c.subtitle || {};
        // 优先显示这条切片自己的语言：只启用英文时却把中文译文顶在上面，
        // 点开听英文、眼睛读中文，容易以为"放错了"。
        const text = sub[c.lang] || sub.zh || sub.en || "";
        info.innerHTML =
          `<b>${esc(c.id)}</b>` +
          `<span class="vc-meta">${esc(c.lang)} · ${fmtSec(c.dur)} · ${esc(
            (c.slots || []).join(",")
          )}</span>` +
          (text ? `<span class="vc-sub-text">${esc(text)}</span>` : "");
        row.appendChild(info);

        const b = button("▶", "", () => {
          // 原声就是静态文件，直接播，不必回后端
          stopPanelAudio();
          const a = new Audio(API + c.url);
          currentAudio = a;
          a.onended = () => {
            currentAudio = null;
          };
          a.onerror = () => {
            currentAudio = null;
            toast("⚠️", "播放失败", "原声文件缺失或格式不支持");
          };
          a.play().catch((e) => toast("⚠️", "播放失败", e.message));
        });
        b.classList.add("small");
        row.appendChild(b);
        listBox.appendChild(row);
      });
      if (!detail.clips || !detail.clips.length) {
        listBox.appendChild(emptyBox("这个筛选条件下没有片段。"));
      }
    }

    libSel.addEventListener("change", () => {
      langSel.innerHTML = "";
      slotSel.innerHTML = "";
      loadLib();
    });
    langSel.addEventListener("change", loadLib);
    slotSel.addEventListener("change", loadLib);
    fillFilters(lib);
    await loadLib();
  }

  // ── 5. 运行诊断 ──
  async function renderDiagnosticsTab() {
    const wrap = document.createElement("div");
    wrap.className = "vc-section";

    const statusCard = document.createElement("div");
    statusCard.className = "vc-card";
    statusCard.textContent = "正在探测…";
    wrap.appendChild(statusCard);

    const cacheCard = document.createElement("div");
    cacheCard.className = "vc-card";
    cacheCard.textContent = "正在读取缓存…";
    wrap.appendChild(cacheCard);

    els.body.appendChild(wrap);

    // Audio8 状态
    let status = null;
    try {
      status = await apiJSON(VOICE_API + "/engines/audio8/status");
    } catch (e) {
      statusCard.className = "vc-card err";
      statusCard.textContent = "诊断接口不可用：" + e.message;
    }
    if (status) {
      statusCard.innerHTML = "";
      const probe = status.probe || {};
      const proc = status.process || {};
      const online = !!probe.online;
      const badge = `<span class="vc-badge ${online ? "ok" : "bad"}">${
        online ? "在线" : "离线"
      }</span>`;
      statusCard.innerHTML =
        `<div class="vc-kv">` +
        `<span>Audio8 服务</span><b>${badge} ${esc(status.base_url || "（未配置地址）")}</b>` +
        `<span>接口</span><b>${esc(status.endpoint || "—")}</b>` +
        `<span>模型</span><b>${esc(status.model || "—")}</b>` +
        `<span>并发上限</span><b>${esc(status.max_concurrency)}</b>` +
        `<span>推理进程</span><b>${
          proc.running ? "托管运行中 pid=" + esc(proc.pid) : proc.configured ? "已配置命令，未运行" : "未配置托管命令"
        }</b>` +
        `<span>探测详情</span><b>${esc(probe.detail || probe.status || "—")}</b>` +
        `</div>`;
      if (status.process_note) {
        statusCard.appendChild(noteLine(status.process_note));
      }

      const actions = document.createElement("div");
      actions.className = "vc-actions";
      actions.appendChild(
        button("启动托管进程", "", async () => {
          try {
            await apiJSON(VOICE_API + "/engines/audio8/start", { method: "POST" });
            toast("▶️", "已请求启动", "首次加载模型可能数十秒");
            renderActiveTab();
          } catch (e) {
            toast("⚠️", "启动失败", e.message);
          }
        })
      );
      actions.appendChild(
        button("停止托管进程", "", async () => {
          try {
            await apiJSON(VOICE_API + "/engines/audio8/stop", { method: "POST" });
            toast("⏹", "已请求停止");
            renderActiveTab();
          } catch (e) {
            toast("⚠️", "停止失败", e.message);
          }
        })
      );
      actions.appendChild(
        button("端到端自检", "primary", async () => {
          toast("⏳", "正在合成一句测试文本…");
          try {
            const r = await apiJSON(VOICE_API + "/engines/audio8/test", {
              method: "POST",
            });
            if (r.ok) toast("✅", "自检通过", r.detail || "");
            else toast("❌", "自检失败（" + (r.stage || "?") + "）", r.detail || "");
            renderActiveTab();
          } catch (e) {
            toast("⚠️", "自检失败", e.message);
          }
        })
      );
      statusCard.appendChild(actions);
      statusCard.appendChild(
        noteLine(
          "只探测 /health 不够：进程活着但模型加载失败、codec 缺失时 health 仍返回 200。" +
            "所以自检会真合成一句再判断。"
        )
      );
    }

    // 缓存
    try {
      const cache = await apiJSON(VOICE_API + "/cache");
      cacheCard.innerHTML = "";
      const kv = document.createElement("div");
      kv.className = "vc-kv";
      kv.innerHTML =
        `<span>缓存条目</span><b>${esc(cache.entries != null ? cache.entries : cache.count || 0)}</b>` +
        `<span>占用</span><b>${fmtSize(cache.bytes || 0)}</b>` +
        // 后端字段是 limit_bytes（不是 max_bytes）；读错会让上限永远显示 0
        `<span>上限</span><b>${fmtSize(cache.limit_bytes || cache.max_bytes || 0)}</b>`;
      cacheCard.appendChild(kv);
      const acts = document.createElement("div");
      acts.className = "vc-actions";
      acts.appendChild(
        button("清空缓存", "danger", async () => {
          try {
            const r = await apiJSON(VOICE_API + "/cache", { method: "DELETE" });
            toast("🗑", "已清空", (r.deleted || 0) + " 条");
            renderActiveTab();
          } catch (e) {
            toast("⚠️", "失败", e.message);
          }
        })
      );
      cacheCard.appendChild(acts);
    } catch (e) {
      cacheCard.className = "vc-card err";
      cacheCard.textContent = "缓存信息不可用：" + e.message;
    }

    // 运行时设置
    const rtCard = document.createElement("div");
    rtCard.className = "vc-card";
    rtCard.innerHTML = '<div class="vc-sub">当前运行时设置</div>';
    const rt = caps.runtime || {};
    const rtKv = document.createElement("div");
    rtKv.className = "vc-kv";
    rtKv.innerHTML =
      `<span>来源</span><b>${rt.source === "runtime" ? "data/voice/runtime.json（面板覆盖）" : ".env（默认）"}</b>` +
      `<span>引擎</span><b>${esc(rt.engine || "—")}</b>` +
      `<span>方案</span><b>${esc(rt.plan || "—")}</b>` +
      `<span>语言</span><b>${esc(langLabel(rt.language))}</b>` +
      `<span>Edge 回退</span><b>${rt.fallback_edge ? "开" : "关"}</b>`;
    rtCard.appendChild(rtKv);
    rtCard.appendChild(
      button("全部恢复为 .env 默认", "", async () => {
        try {
          await apiJSON(VOICE_API + "/runtime", {
            method: "PUT",
            body: { engine: "", plan: "", language: "", fallback_edge: null },
          });
          toast("↩️", "已恢复默认");
          await loadCaps();
          renderActiveTab();
        } catch (e) {
          toast("⚠️", "失败", e.message);
        }
      })
    );
    wrap.appendChild(rtCard);
  }

  // ── 试听 ──
  async function doPreview(payload) {
    const seq = ++previewSeq;
    toast("⏳", "合成中…", "单卡串行时可能要等几秒");
    try {
      const resp = await fetch(VOICE_API + "/preview", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      const out = await playAudioResponse(resp, seq, "试听");
      if (out && out.bytes < 1000) {
        toast("ℹ️", "音频很短", out.bytes + " 字节，可能合成异常");
      }
      return out;
    } catch (e) {
      if (seq === previewSeq) toast("⚠️", "合成失败", e.message);
      return null;
    }
  }

  // ─────────────────────────── DOM 构件 ───────────────────────────

  function button(label, cls, onClick) {
    const b = document.createElement("button");
    b.type = "button";
    b.className = "vc-btn" + (cls ? " " + cls : "");
    b.textContent = label;
    b.addEventListener("click", onClick);
    return b;
  }

  function hintBox(text) {
    const d = document.createElement("div");
    d.className = "vc-hint";
    d.textContent = text;
    return d;
  }

  function noteLine(text) {
    const d = document.createElement("div");
    d.className = "vc-note";
    d.textContent = text;
    return d;
  }

  function warnLine(text) {
    const d = document.createElement("div");
    d.className = "vc-note warn";
    d.textContent = "⚠️ " + text;
    return d;
  }

  function emptyBox(text) {
    const d = document.createElement("div");
    d.className = "vc-empty";
    d.textContent = text;
    return d;
  }

  function sliderRow(label, spec, value, onChange, key) {
    const row = document.createElement("div");
    row.className = "vc-row";
    const l = document.createElement("span");
    l.className = "vc-label";
    const val = document.createElement("span");
    val.className = "vc-val";
    const num = Number(value);
    const start = Number.isFinite(num) ? num : spec.def;
    l.textContent = label;
    val.textContent = String(start);
    const r = document.createElement("input");
    r.type = "range";
    r.min = String(spec.min);
    r.max = String(spec.max);
    r.step = String(spec.step);
    r.value = String(start);
    r.addEventListener("input", () => {
      const v = spec.int ? parseInt(r.value, 10) : parseFloat(r.value);
      val.textContent = String(v);
      onChange(v);
    });
    // 初始值也写进 inputs，避免"没动滑块就不带这个参数"
    onChange(start);
    row.appendChild(l);
    row.appendChild(r);
    row.appendChild(val);
    return row;
  }

  // ─────────────────────────── 初始化 ───────────────────────────

  function init() {
    els.backdrop = $("vc-backdrop");
    if (!els.backdrop) return;
    els.tabs = $("vc-tabs");
    els.body = $("vc-body");
    els.banner = $("vc-banner");

    const closeBtn = $("vc-close");
    if (closeBtn) closeBtn.addEventListener("click", closePanel);
    els.backdrop.addEventListener("click", (e) => {
      if (e.target === els.backdrop) closePanel();
    });
    document.addEventListener("keydown", (e) => {
      if (e.key === "Escape" && els.backdrop && els.backdrop.classList.contains("open")) {
        closePanel();
      }
    });

    const btn = $("btn-voice-center");
    if (btn) btn.addEventListener("click", () => togglePanel());

    console.log("[voice-center] 声音中心已初始化");
  }

  window.RoleplayVoiceCenter = {
    init,
    open: openPanel,
    close: closePanel,
    toggle: togglePanel,
    refresh: refreshAll,
  };

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    init();
  }
})();
