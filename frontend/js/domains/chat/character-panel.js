/**
 * domains/chat/character-panel.js —— 角色人设管理弹层（列表 / 新建 / 编辑 / 切换 / 删除 / 联网入库）。
 *
 * 从原 chat.js 的「角色人设管理 + 联网 + 历史恢复」段（约 320 行）迁出。
 * 拆出来的理由：角色管理是一个完整的小域，与「流式对话」只在
 * 「当前角色 id 供 TTS 绑定」这一处交叉（通过 store 传递，不再直接读闭包变量）。
 *
 * 表单的三个特殊字段格式**必须原样保留**（它们是后端 card 的契约）：
 *   core_anchors       数组 ↔ 每行一条
 *   emotion_strategies 对象 ↔ 每行 "标签: 策略"
 *   emotional_layers   对象 ↔ JSON 文本（留空 = 不启用）
 */

import { toast } from "../../ui/toast.js";
import { characterStore } from "../../core/state.js";
import { emit } from "../../core/events.js";
import * as characterApi from "./character-api.js";

let els = {};
let characters = [];
let activeId = null;
let editingId = null;
let closeTimer = null;
let initialized = false;

export function getActiveId() {
  return activeId;
}

/* ───────────── 弹层开关 ───────────── */

function openPanel() {
  if (!els.backdrop) return;
  if (closeTimer) { clearTimeout(closeTimer); closeTimer = null; }
  els.backdrop.hidden = false;
  void els.backdrop.offsetWidth;
  els.backdrop.classList.add("open");
  loadCharacters();
}

function closePanel() {
  if (!els.backdrop) return;
  els.backdrop.classList.remove("open");
  if (closeTimer) clearTimeout(closeTimer);
  closeTimer = setTimeout(() => {
    if (els.backdrop) els.backdrop.hidden = true;
    closeTimer = null;
  }, 200);
  if (els.form) els.form.hidden = true;
}

export function togglePanel() {
  if (!els.backdrop) return;
  if (els.backdrop.classList.contains("open")) closePanel();
  else openPanel();
}

export function isOpen() {
  return !!(els.backdrop && els.backdrop.classList.contains("open"));
}

/* ───────────── 列表 ───────────── */

async function loadCharacters() {
  try {
    const data = await characterApi.listCharacters();
    characters = (data && data.characters) || [];
    activeId = (data && data.active_id) || null;
    characterStore.set({ id: activeId || "", loaded: true }, { silent: true });
    renderList();
    await refreshActiveCharacter();
  } catch (e) {
    toast("⚠️", "人设加载失败", e.message);
  }
}

function renderList() {
  if (!els.list) return;
  els.list.innerHTML = "";
  if (!characters.length) {
    const empty = document.createElement("div");
    empty.className = "c-desc";
    empty.textContent = "暂无角色，点「新建角色」创建一个吧。";
    els.list.appendChild(empty);
    return;
  }
  characters.forEach((c) => {
    const row = document.createElement("div");
    row.className = "char-row";

    const name = document.createElement("span");
    name.className = "c-name";
    name.textContent = c.name;

    const desc = document.createElement("span");
    desc.className = "c-desc";
    desc.textContent = c.description || "";

    row.appendChild(name);
    row.appendChild(desc);

    if (c.active) {
      const badge = document.createElement("span");
      badge.className = "c-active";
      badge.textContent = "当前";
      row.appendChild(badge);
    }

    const switchBtn = document.createElement("button");
    switchBtn.textContent = c.active ? "使用中" : "切换";
    switchBtn.disabled = c.active;
    switchBtn.addEventListener("click", () => activate(c.id));
    row.appendChild(switchBtn);

    const editBtn = document.createElement("button");
    editBtn.textContent = "编辑";
    editBtn.addEventListener("click", () => openForm(c.id));
    row.appendChild(editBtn);

    const delBtn = document.createElement("button");
    delBtn.className = "danger";
    delBtn.textContent = "删除";
    delBtn.addEventListener("click", () => removeCharacter(c.id));
    row.appendChild(delBtn);

    els.list.appendChild(row);
  });
}

async function refreshActiveCharacter() {
  try {
    const data = await characterApi.getActiveCharacter();
    const name = (data && data.name) || "无名者";
    const chatName = document.getElementById("chat-name");
    const avatar = document.getElementById("chat-avatar");
    const stageName = document.getElementById("stage-name");
    if (chatName) chatName.textContent = name;
    if (avatar) avatar.textContent = (name || "无").slice(0, 1);
    if (stageName) stageName.textContent = name;
    characterStore.set({ id: (data && data.id) || activeId || "", name }, { silent: true });
    // 通知关心「当前角色变了」的域（语音 TTS 的 character_id 绑定依赖它）
    emit("character:changed", { id: (data && data.id) || activeId || "", name });
  } catch { /* 激活角色读不到不影响列表展示 */ }
}

async function activate(id, silent) {
  try {
    await characterApi.activateCharacter(id);
    activeId = id;
    await refreshActiveCharacter();
    await loadCharacters();
    if (!silent) toast("🔄", "已切换角色", "");
  } catch (e) {
    toast("⚠️", "切换失败", e.message);
  }
}

async function removeCharacter(id) {
  if (!window.confirm("确定删除该角色？此操作不可撤销。")) return;
  try {
    await characterApi.deleteCharacter(id);
    toast("🗑️", "已删除角色");
    await loadCharacters();
  } catch (e) {
    toast("⚠️", "删除失败", e.message);
  }
}

/* ───────────── 表单 ───────────── */

function openForm(id) {
  editingId = id || null;
  if (els.formErr) els.formErr.textContent = "";
  if (id) {
    if (els.formTitle) els.formTitle.textContent = "编辑角色";
    characterApi.getCharacter(id)
      .then((d) => fillForm((d && d.card) || {}))
      .catch(() => fillForm({}));
  } else {
    if (els.formTitle) els.formTitle.textContent = "新建角色";
    fillForm({});
  }
  if (els.form) els.form.hidden = false;
}

function fillForm(card) {
  const set = (id, v) => {
    const e = document.getElementById(id);
    if (e) e.value = v;
  };
  set("f-name", card.name || "");
  set("f-description", card.description || "");
  set("f-personality", card.personality || "");
  set("f-background", card.background || "");
  set("f-behavior_rules", card.behavior_rules || "");
  // P0-2 锚点：数组 ↔ 每行一条
  set("f-core_anchors", Array.isArray(card.core_anchors) ? card.core_anchors.join("\n") : "");
  // P0-3 策略表：对象 ↔ 每行 "标签: 策略"
  set(
    "f-emotion_strategies",
    card.emotion_strategies && typeof card.emotion_strategies === "object"
      ? Object.keys(card.emotion_strategies)
          .map((k) => k + ": " + card.emotion_strategies[k])
          .join("\n")
      : ""
  );
  // P1-3 情感层次：对象 ↔ JSON 文本（留空表示不启用）
  const layers = card.emotional_layers;
  set(
    "f-emotional_layers",
    layers && typeof layers === "object" && Object.keys(layers).length
      ? JSON.stringify(layers, null, 2)
      : ""
  );
  set("f-scenario", card.scenario || "");
  set("f-tone", card.tone || "");
  set("f-first_mes", card.first_mes || "");
  set("f-mes_example", card.mes_example || "");
  set("f-system_prompt", card.system_prompt || "");
}

function readAnchors() {
  const e = document.getElementById("f-core_anchors");
  if (!e) return [];
  return e.value.split("\n").map((s) => s.trim()).filter(Boolean);
}

function readEmotionStrategies() {
  const out = {};
  const e = document.getElementById("f-emotion_strategies");
  if (!e) return out;
  e.value.split("\n").forEach((ln) => {
    const i = ln.indexOf(":");
    if (i <= 0) return; // 无冒号的行忽略
    const k = ln.slice(0, i).trim().toLowerCase();
    const v = ln.slice(i + 1).trim();
    if (k && v) out[k] = v;
  });
  return out;
}

/** 留空 → null（不覆盖该字段）；内容非法 → 抛出，由 save 拦下提示。 */
function readEmotionalLayers() {
  const e = document.getElementById("f-emotional_layers");
  const raw = e ? e.value.trim() : "";
  if (!raw) return null;
  let parsed;
  try {
    parsed = JSON.parse(raw);
  } catch {
    throw new Error("情感节奏 / 防备层不是合法 JSON");
  }
  if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
    throw new Error("情感节奏 / 防备层必须是 JSON 对象");
  }
  return parsed;
}

function readForm() {
  const val = (id) => {
    const e = document.getElementById(id);
    return e ? e.value.trim() : "";
  };
  return {
    name: val("f-name"),
    description: val("f-description"),
    personality: val("f-personality"),
    background: val("f-background"),
    behavior_rules: val("f-behavior_rules"),
    core_anchors: readAnchors(),
    emotion_strategies: readEmotionStrategies(),
    emotional_layers: readEmotionalLayers(),
    scenario: val("f-scenario"),
    tone: val("f-tone"),
    first_mes: val("f-first_mes"),
    mes_example: val("f-mes_example"),
    system_prompt: val("f-system_prompt") || null,
  };
}

async function save() {
  let payload;
  try {
    payload = readForm();
  } catch (e) {
    if (els.formErr) els.formErr.textContent = (e && e.message) || "表单内容有误";
    return;
  }
  if (!payload.name) {
    if (els.formErr) els.formErr.textContent = "名称不能为空";
    return;
  }
  try {
    if (editingId) {
      await characterApi.updateCharacter(editingId, payload);
      toast("✅", "已更新", payload.name);
    } else {
      const d = await characterApi.createCharacter(payload);
      toast("✅", "已新建", payload.name);
      if (d && d.id) await activate(d.id, true);
    }
    if (els.form) els.form.hidden = true;
    await loadCharacters();
  } catch (e) {
    if (els.formErr) els.formErr.textContent = "保存失败：" + e.message;
  }
}

/* ───────────── 联网入库 ───────────── */

async function webIngest() {
  const q = window.prompt("联网检索并入知识库，输入查询词：", "");
  if (!q || !q.trim()) return;
  try {
    const d = await characterApi.webIngest(q.trim(), 5);
    toast(
      "🌐",
      "联网入库",
      ((d && d.stored) || 0) + " 段 / " + (((d && d.sources) || []).length) + " 源"
    );
  } catch (e) {
    toast("⚠️", "联网失败", e.message);
  }
}

/* ───────────── 初始化 ───────────── */

export function init() {
  if (initialized) return;
  initialized = true;

  els = {
    backdrop: document.getElementById("char-backdrop"),
    list: document.getElementById("char-list"),
    form: document.getElementById("char-form"),
    formTitle: document.getElementById("char-form-title"),
    formErr: document.getElementById("char-form-err"),
    newBtn: document.getElementById("char-new"),
    saveBtn: document.getElementById("char-save"),
    cancelBtn: document.getElementById("char-cancel"),
    webBtn: document.getElementById("char-web"),
    close: document.getElementById("char-close"),
  };

  // 宠物页没有这些 DOM：不绑定任何东西，等价于原 PET_MODE 的跳过逻辑
  const trigger = document.getElementById("btn-characters");
  if (trigger) trigger.addEventListener("click", togglePanel);
  if (els.close) els.close.addEventListener("click", closePanel);
  if (els.backdrop) {
    els.backdrop.addEventListener("click", (e) => {
      if (e.target === els.backdrop) closePanel();
    });
  }
  if (els.newBtn) els.newBtn.addEventListener("click", () => openForm(null));
  if (els.saveBtn) els.saveBtn.addEventListener("click", save);
  if (els.cancelBtn) els.cancelBtn.addEventListener("click", () => { if (els.form) els.form.hidden = true; });
  if (els.webBtn) els.webBtn.addEventListener("click", webIngest);
}

/** 首屏拉一次（顶栏/头像/舞台名即时反映当前角色）。 */
export function bootstrap() {
  if (!document.getElementById("char-backdrop")) return;
  loadCharacters();
}

export function debugState() {
  return { characters: characters.length, activeId, editingId, isOpen: isOpen() };
}
