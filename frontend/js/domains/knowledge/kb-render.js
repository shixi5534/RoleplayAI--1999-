/**
 * domains/knowledge/kb-render.js —— 知识库的纯渲染函数（不含网络、不含状态）。
 *
 * 抽出来的理由：原 knowledge.js 里「文档行 / 块卡片 / 检索结果」的 DOM 构造
 * 占了近 200 行，与请求逻辑交织。这些函数是纯的（输入数据 → 输出节点），
 * 最容易单独核对，也最不该被网络代码牵连。
 */

import { esc, fmtSize, fmtTime } from "../../core/dom.js";

/**
 * 扩展名 → 徽章。键**不带点**，因为后端 doc.format 返回的是 "md"/"docx"
 * 这种裸扩展名（实测：knowledge.js 原实现也按这个形状查表）。
 */
export const EXT_BADGE = {
  md: "MD", markdown: "MD", txt: "TXT", html: "HTML", htm: "HTML",
  json: "JSON", csv: "CSV", pdf: "PDF", docx: "DOCX",
};

/** 命名空间 → 中文标签。与重构前 knowledge.js:26-32 逐项一致。 */
export const NS_PRETTY = {
  docs: "通用资料",
  persona: "人设",
  events: "长期记忆",
  web: "联网",
  episodic: "情节片段",
};

export const ACCEPT_EXT = [".md", ".markdown", ".txt", ".html", ".htm", ".json", ".csv", ".pdf", ".docx"];

export function badgeFor(format, name) {
  const f = String(format || "").toLowerCase();
  if (EXT_BADGE[f]) return EXT_BADGE[f];
  // 兜底：format 缺失时从文件名猜
  const dot = String(name || "").lastIndexOf(".");
  if (dot >= 0) {
    const ext = String(name).slice(dot + 1).toLowerCase();
    if (EXT_BADGE[ext]) return EXT_BADGE[ext];
  }
  return "DOC";
}

export function nsLabel(ns, counts) {
  const prefix = NS_PRETTY[ns] ? NS_PRETTY[ns] + " · " : "";
  const n = counts && counts[ns] != null ? `（${counts[ns]}）` : "";
  return prefix + ns + n;
}

export function validExt(name) {
  const dot = String(name).lastIndexOf(".");
  if (dot < 0) return false;
  return ACCEPT_EXT.indexOf(String(name).slice(dot).toLowerCase()) >= 0;
}

export function scoreClass(s) {
  if (s >= 0.3) return "";
  if (s >= 0.15) return "mid";
  return "low";
}

/**
 * 检索结果高亮。
 * 注意：先 esc() 再插 <mark>，顺序不能反 —— 反过来会把用户查询里的
 * `<script>` 当 HTML 执行。原实现就是这个顺序（esc 后 replace），保持一致。
 */
export function highlight(text, query) {
  const raw = text == null ? "" : String(text);
  const q = (query || "").trim();
  if (!q) return esc(raw);
  const parts = q.split(/\s+/).filter(Boolean);
  let re;
  try {
    re = new RegExp("(" + parts.map((p) => p.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")).join("|") + ")", "gi");
  } catch {
    return esc(raw);
  }
  return esc(raw).replace(re, "<mark>$1</mark>");
}

function emptyBox(text) {
  const d = document.createElement("div");
  d.className = "kb-doc-empty";
  d.textContent = text;
  return d;
}

/** 文档列表。docs 为后端 /documents 的 documents[]。 */
export function renderDocList(listEl, docs, handlers = {}) {
  listEl.innerHTML = "";
  if (!docs.length) {
    listEl.appendChild(emptyBox("暂无文档。拖拽文件到上方区域，或点击上传。"));
    return 0;
  }
  docs.forEach((doc) => {
    const row = document.createElement("div");
    row.className = "kb-doc-row";

    const name = document.createElement("span");
    name.className = "kb-doc-name";
    name.textContent = doc.title || doc.doc_id;

    const meta = document.createElement("span");
    meta.className = "kb-doc-meta";
    const badge = badgeFor(doc.format, doc.title || doc.doc_id);
    meta.textContent =
      `${badge} · ${doc.chunk_count} 块 · ${fmtSize(doc.size)} · ${fmtTime(doc.created_at)}`;

    const actions = document.createElement("span");
    actions.className = "kb-doc-actions";

    const btnPreview = document.createElement("button");
    btnPreview.type = "button";
    btnPreview.textContent = "块预览";
    btnPreview.addEventListener("click", () => handlers.onPreview && handlers.onPreview(doc));

    const btnDel = document.createElement("button");
    btnDel.type = "button";
    btnDel.className = "kb-del-btn";
    btnDel.textContent = "删除";
    btnDel.addEventListener("click", () => handlers.onDelete && handlers.onDelete(doc));

    actions.appendChild(btnPreview);
    actions.appendChild(btnDel);
    row.appendChild(name);
    row.appendChild(meta);
    row.appendChild(actions);
    listEl.appendChild(row);
  });
  return docs.length;
}

/** 知识块预览卡片。 */
export function renderChunks(listEl, chunks) {
  listEl.innerHTML = "";
  if (!chunks.length) {
    listEl.appendChild(emptyBox("该文档没有可预览的知识块。"));
    return;
  }
  chunks.forEach((c, i) => {
    const card = document.createElement("div");
    card.className = "kb-chunk-card";

    const text = document.createElement("div");
    text.className = "kb-chunk-text";
    text.textContent = c.text || "";

    const meta = document.createElement("div");
    meta.className = "kb-chunk-meta";
    const m = c.meta || {};
    const pairs = [
      ["#", String(i + 1)],
      ["section", m.section],
      ["format", m.format],
      ["source", m.source],
      ["id", m.id],
    ];
    pairs.forEach(([k, v]) => {
      if (v == null || v === "") return;
      const span = document.createElement("span");
      span.textContent = `${k}: ${v}`;
      meta.appendChild(span);
    });

    card.appendChild(text);
    card.appendChild(meta);
    listEl.appendChild(card);
  });
}

/** 检索结果。 */
export function renderSearchResults(wrap, results, query) {
  wrap.innerHTML = "";
  if (!results.length) {
    const card = document.createElement("div");
    card.className = "kb-sr-card";
    card.textContent = "未命中任何知识块。";
    wrap.appendChild(card);
    return;
  }
  results.forEach((r) => {
    const card = document.createElement("div");
    card.className = "kb-sr-card";

    const head = document.createElement("div");
    head.className = "kb-sr-head";

    const score = document.createElement("span");
    score.className = "kb-sr-score " + scoreClass(r.score || 0);
    score.textContent = (r.score || 0).toFixed(4);

    const src = document.createElement("span");
    const m = r.meta || {};
    src.textContent = m.title || m.section || "";

    const ns = document.createElement("span");
    ns.className = "kb-sr-ns";
    ns.textContent = r.namespace || "";

    head.appendChild(score);
    head.appendChild(src);
    head.appendChild(ns);

    const text = document.createElement("div");
    text.className = "kb-sr-text";
    text.innerHTML = highlight(r.text || "", query);

    card.appendChild(head);
    card.appendChild(text);
    wrap.appendChild(card);
  });
}

/** 简单的错误卡片（检索失败等）。 */
export function renderErrorCard(wrap, message) {
  wrap.innerHTML = "";
  const card = document.createElement("div");
  card.className = "kb-sr-card";
  card.textContent = message;
  wrap.appendChild(card);
}
