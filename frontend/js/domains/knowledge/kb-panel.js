/**
 * domains/knowledge/kb-panel.js —— 知识库弹层：状态机、事件绑定、通道切换。
 *
 * 分块对应原 knowledge.js 的四个段落：
 *   命名空间 / 文档列表 / 块预览 / 删除    → 本文件
 *   拖拽上传（含 XHR 进度）                → kb-api.upload + 本文件
 *   检索测试（评分 + 高亮）                → kb-render
 *   新增：知识通道切换                     → 本文件
 *
 * 保留原实现的两个易错点修复（它们是真 bug 的修复，不能因为重构丢掉）：
 *  1. reqSeq 竞态：快速切换命名空间时，先发的慢请求后返回会覆盖新结果。
 *  2. 多文件串行上传：原 `forEach(uploadFile)` 因 uploading 锁只会传第一个，
 *     且没有任何提示。改为 for-await 串行。
 */

import { byId, fmtSize } from "../../core/dom.js";
import { toast } from "../../ui/toast.js";
import * as kbApi from "./kb-api.js";
import * as kbRender from "./kb-render.js";
import { knowledgeStore } from "../../core/state.js";
import { emit } from "../../core/events.js";

let els = {};
let reqSeq = 0;              // 请求竞态序号
let panelCloseTimer = null;
let chunksCloseTimer = null;
let uploading = false;
let bootstrapped = false;

/* ─────────────────── 弹层开关 ─────────────────── */

export function openPanel() {
  if (!els.backdrop) return;
  if (panelCloseTimer) { clearTimeout(panelCloseTimer); panelCloseTimer = null; }
  els.backdrop.hidden = false;
  void els.backdrop.offsetWidth;
  els.backdrop.classList.add("open");
  refreshAll();
}

export function closePanel() {
  if (!els.backdrop) return;
  els.backdrop.classList.remove("open");
  if (panelCloseTimer) clearTimeout(panelCloseTimer);
  panelCloseTimer = setTimeout(() => {
    if (els.backdrop) els.backdrop.hidden = true;
    panelCloseTimer = null;
  }, 200);
}

export function togglePanel() {
  if (!els.backdrop) return;
  if (els.backdrop.classList.contains("open")) closePanel();
  else openPanel();
}

function openChunksPanel(doc) {
  if (!els.chunksBackdrop) return;
  if (chunksCloseTimer) { clearTimeout(chunksCloseTimer); chunksCloseTimer = null; }
  els.chunksTitle.textContent = "知识块预览";
  els.chunksSub.textContent = doc.title || doc.doc_id;
  els.chunksBackdrop.hidden = false;
  void els.chunksBackdrop.offsetWidth;
  els.chunksBackdrop.classList.add("open");
}

function closeChunksPanel() {
  if (!els.chunksBackdrop) return;
  els.chunksBackdrop.classList.remove("open");
  if (chunksCloseTimer) clearTimeout(chunksCloseTimer);
  chunksCloseTimer = setTimeout(() => {
    if (els.chunksBackdrop) els.chunksBackdrop.hidden = true;
    chunksCloseTimer = null;
  }, 200);
}

/* ─────────────────── 命名空间 / 文档 ─────────────────── */

async function loadNamespaces() {
  try {
    const data = await kbApi.getStats();
    const counts = (data && data.counts) || {};
    const sel = els.nsSel;
    const prev = knowledgeStore.pick("namespace") || "docs";
    sel.innerHTML = "";
    const namespaces = Object.keys(counts);
    if (!namespaces.length) namespaces.push("docs");
    namespaces.sort();
    namespaces.forEach((ns) => {
      const opt = document.createElement("option");
      opt.value = ns;
      opt.textContent = kbRender.nsLabel(ns, counts);
      sel.appendChild(opt);
    });
    // 恢复上次选择（若仍存在）
    const ns = namespaces.indexOf(prev) >= 0 ? prev : "docs";
    knowledgeStore.set({ namespace: ns }, { silent: true });
    sel.value = ns;
  } catch (e) {
    els.count.textContent = "";
    toast("⚠️", "命名空间加载失败", e.message);
  }
}

async function loadDocuments() {
  const mySeq = ++reqSeq;
  try {
    const data = await kbApi.getDocuments(knowledgeStore.pick("namespace"));
    if (mySeq !== reqSeq) return; // 已有更新的请求，丢弃本次
    const docs = (data && data.documents) || [];
    kbRender.renderDocList(els.docList, docs, { onPreview: openChunksForDoc, onDelete: deleteDoc });
    els.count.textContent = `共 ${docs.length} 篇`;
  } catch (e) {
    if (mySeq !== reqSeq) return;
    els.docList.innerHTML = "";
    els.count.textContent = "";
    toast("⚠️", "文档列表加载失败", e.message);
  }
}

async function openChunksForDoc(doc) {
  openChunksPanel(doc);
  const mySeq = ++reqSeq;
  try {
    const data = await kbApi.getChunks(knowledgeStore.pick("namespace"), doc.doc_id);
    if (mySeq !== reqSeq) return;
    kbRender.renderChunks(els.chunksList, (data && data.chunks) || []);
  } catch (e) {
    if (mySeq !== reqSeq) return;
    els.chunksList.innerHTML = "";
    const d = document.createElement("div");
    d.className = "kb-doc-empty";
    d.textContent = "块加载失败：" + e.message;
    els.chunksList.appendChild(d);
  }
}

async function deleteDoc(doc) {
  const title = doc.doc_id === "legacy" ? "历史数据（无 doc_id 的存量条目）" : doc.title;
  if (!window.confirm(`确定删除「${title}」吗？将移除 ${doc.chunk_count} 个知识块，不可恢复。`)) return;
  try {
    const r = await kbApi.deleteDocument(doc.doc_id, knowledgeStore.pick("namespace"));
    toast("🗑️", "已删除", `${(r && r.removed) || 0} 块`);
    loadDocuments();
    loadNamespaces();
  } catch (e) {
    toast("⚠️", "删除失败", e.message);
  }
}

/* ─────────────────── 上传 ─────────────────── */

function setUploadMsg(text, kind) {
  if (!els.uploadMsg) return;
  els.uploadMsg.textContent = text || "";
  els.uploadMsg.className = "kb-upload-msg" + (kind ? " " + kind : "");
}

async function uploadOne(file) {
  uploading = true;
  els.uploadProgress.hidden = false;
  els.uploadName.textContent = file.name + "（" + fmtSize(file.size) + "）";
  els.uploadFill.style.width = "0%";
  setUploadMsg("", "");
  try {
    const stored = await kbApi.upload(file, knowledgeStore.pick("namespace"), (pct) => {
      els.uploadFill.style.width = pct + "%";
    });
    els.uploadFill.style.width = "100%";
    setUploadMsg(`「${file.name}」导入完成：${stored.stored} 块`, "ok");
    loadDocuments();
    loadNamespaces();
  } catch (e) {
    els.uploadFill.style.width = "0%";
    setUploadMsg("导入失败：" + e.message, "err");
  } finally {
    uploading = false;
  }
}

async function handleFiles(files) {
  const list = Array.prototype.slice.call(files || []);
  if (!list.length) return;
  if (uploading) return; // 串行队列已在跑，避免并发打乱进度条
  const bad = list.filter((f) => !kbRender.validExt(f.name));
  if (bad.length) {
    setUploadMsg("不支持的文件类型：" + bad.map((f) => f.name).join("、"), "err");
    return;
  }
  // 串行：旧版 forEach 会因 uploading 锁静默只传第一个文件
  for (let i = 0; i < list.length; i++) {
    await uploadOne(list[i]);
  }
  if (list.length > 1) setUploadMsg(`已导入 ${list.length} 个文件`, "ok");
}

/* ─────────────────── 检索 ─────────────────── */

async function doSearch() {
  const q = els.searchQ.value.trim();
  if (!q) {
    els.searchResults.innerHTML = "";
    return;
  }
  const topK = els.searchK.value || "3";
  const mySeq = ++reqSeq;
  try {
    const data = await kbApi.search(q, knowledgeStore.pick("namespace"), topK, true);
    if (mySeq !== reqSeq) return; // 快速连续检索只渲染最后一次
    kbRender.renderSearchResults(els.searchResults, (data && data.results) || [], q);
  } catch (e) {
    if (mySeq !== reqSeq) return;
    kbRender.renderErrorCard(els.searchResults, "检索失败：" + e.message);
  }
}

/* ─────────────────── 知识通道切换（后端未实现时优雅降级） ─────────────────── */

/**
 * 通道控件。
 *
 * 后端 GET/PUT /api/knowledge/channels 目前**不存在**（实测）。
 * 处理原则：
 *   - 404  → 显示「该功能需升级后端」，控件禁用但**不隐藏**。
 *            隐藏会让用户以为从来没有这个功能；显示禁用态 + 原因才可解释。
 *   - 网络错误 → 显示真实错误，不冒充「未升级」（那是两回事）。
 *   - 成功   → 渲染下拉，切换时 PUT。
 */
async function loadChannels() {
  const wrap = els.channelsWrap;
  if (!wrap) return;
  const res = await kbApi.getChannels();
  knowledgeStore.set(
    { channels: res.channels, active_channel: res.active, server_supported: res.supported },
    { silent: true }
  );

  wrap.innerHTML = "";
  const label = document.createElement("label");
  label.className = "kb-ns-label";
  const text = document.createElement("span");
  text.textContent = "知识通道";
  label.appendChild(text);

  const sel = document.createElement("select");
  sel.className = "kb-ns-select";
  sel.id = "kb-channel";

  if (res.supported === true) {
    const opts = res.channels.length
      ? res.channels
      : [{ id: "", label: "（后端未返回通道）" }];
    opts.forEach((ch) => {
      const o = document.createElement("option");
      o.value = ch.id || ch.name || "";
      o.textContent = ch.label || ch.name || ch.id || "";
      sel.appendChild(o);
    });
    sel.value = res.active || (opts[0] && (opts[0].id || opts[0].name)) || "";
    sel.addEventListener("change", async () => {
      const r = await kbApi.putChannels({ active: sel.value });
      if (r.supported === false) {
        toast("⚠️", "该功能需升级后端");
        return;
      }
      if (r.error) {
        toast("⚠️", "通道切换失败", r.error);
        return;
      }
      knowledgeStore.set({ active_channel: sel.value });
      toast("🔀", "已切换知识通道", sel.value || "默认");
      emit("knowledge:channel-changed", { channel: sel.value });
      loadDocuments();
    });
    label.appendChild(sel);
  } else {
    // 降级：禁用 + 说明，不隐藏
    sel.disabled = true;
    const o = document.createElement("option");
    o.textContent = "—";
    sel.appendChild(o);
    label.appendChild(sel);
    wrap.appendChild(label);

    const hint = document.createElement("span");
    hint.className = "kb-channel-hint";
    hint.id = "kb-channel-hint";
    hint.textContent =
      res.supported === false
        ? "该功能需升级后端"
        : "通道配置读取失败：" + (res.error || "未知错误");
    wrap.appendChild(hint);
    return;
  }
  wrap.appendChild(label);
}

/* ─────────────────── 事件绑定与初始化 ─────────────────── */

function bindEvents() {
  const btn = document.getElementById("btn-knowledge");
  if (btn) btn.addEventListener("click", togglePanel);

  els.close.addEventListener("click", closePanel);
  els.backdrop.addEventListener("click", (e) => {
    if (e.target === els.backdrop) closePanel();
  });
  els.chunksClose.addEventListener("click", closeChunksPanel);
  els.chunksBackdrop.addEventListener("click", (e) => {
    if (e.target === els.chunksBackdrop) closeChunksPanel();
  });

  els.refresh.addEventListener("click", refreshAll);
  els.nsSel.addEventListener("change", () => {
    knowledgeStore.set({ namespace: els.nsSel.value });
    els.searchResults.innerHTML = "";
    loadDocuments();
  });

  const drop = els.uploadDrop;
  ["dragenter", "dragover"].forEach((ev) => {
    drop.addEventListener(ev, (e) => {
      e.preventDefault();
      drop.classList.add("dragover");
    });
  });
  ["dragleave", "drop"].forEach((ev) => {
    drop.addEventListener(ev, (e) => {
      e.preventDefault();
      drop.classList.remove("dragover");
    });
  });
  drop.addEventListener("drop", (e) => handleFiles(e.dataTransfer && e.dataTransfer.files));
  drop.addEventListener("click", () => els.fileInput.click());
  els.fileInput.addEventListener("change", () => {
    handleFiles(els.fileInput.files);
    els.fileInput.value = "";
  });

  els.searchBtn.addEventListener("click", doSearch);
  els.searchQ.addEventListener("keydown", (e) => {
    if (e.key === "Enter") doSearch();
  });
}

export function refreshAll() {
  loadNamespaces().then(loadDocuments);
  // 通道与文档互相独立，并行拉取，避免后端慢时拖住文档列表
  loadChannels();
}

export function init() {
  if (bootstrapped) return;
  els = {
    backdrop: byId("kb-backdrop"),
    close: byId("kb-close"),
    nsSel: byId("kb-ns"),
    count: byId("kb-count"),
    refresh: byId("kb-refresh"),
    channelsWrap: byId("kb-channels"),
    uploadDrop: byId("kb-upload-drop"),
    fileInput: byId("kb-file-input"),
    uploadProgress: byId("kb-upload-progress"),
    uploadName: byId("kb-upload-name"),
    uploadFill: byId("kb-upload-fill"),
    uploadMsg: byId("kb-upload-msg"),
    docList: byId("kb-doc-list"),
    searchQ: byId("kb-search-q"),
    searchK: byId("kb-search-k"),
    searchBtn: byId("kb-search-btn"),
    searchResults: byId("kb-search-results"),
    chunksBackdrop: byId("kb-chunks-backdrop"),
    chunksClose: byId("kb-chunks-close"),
    chunksTitle: byId("kb-chunks-title"),
    chunksSub: byId("kb-chunks-sub"),
    chunksList: byId("kb-chunks-list"),
  };
  if (!els.backdrop) return; // 元素缺失时静默降级（与原实现一致）
  bootstrapped = true;
  bindEvents();

  // Esc：知识库弹窗优先于聊天域的处理（捕获阶段先于冒泡）
  document.addEventListener(
    "keydown",
    (e) => {
      if (e.key !== "Escape") return;
      if (els.chunksBackdrop && els.chunksBackdrop.classList.contains("open")) {
        closeChunksPanel();
        e.stopPropagation();
        return;
      }
      if (els.backdrop && els.backdrop.classList.contains("open")) {
        closePanel();
        e.stopPropagation();
      }
    },
    true
  );
}

export function debugState() {
  return {
    ns: knowledgeStore.pick("namespace"),
    channels: knowledgeStore.pick("channels"),
    active: knowledgeStore.pick("active_channel"),
    serverSupported: knowledgeStore.pick("server_supported"),
  };
}
