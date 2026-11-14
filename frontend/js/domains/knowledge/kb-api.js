/**
 * domains/knowledge/kb-api.js —— 知识库端点封装。
 *
 * 端点逐字沿用原 knowledge.js（路径与查询参数一个都没改）：
 *   GET    /api/knowledge/stats
 *   GET    /api/knowledge/documents?ns=
 *   DELETE /api/knowledge/documents/{doc_id}?ns=
 *   GET    /api/knowledge/chunks?ns=&doc_id=
 *   POST   /api/knowledge/upload        multipart: file + ns
 *   GET    /api/knowledge/search?q=&ns=&top_k=&hybrid=
 *
 * 新增（后端尚未实现，见 getChannels/putChannels）：
 *   GET    /api/knowledge/channels
 *   PUT    /api/knowledge/channels
 * 这两个端点**实测不存在**（src/roleplay/api/knowledge.py 12 条路由无 channels），
 * 因此调用方必须处理 404，不可当作「返回了空列表」。
 */

import { getJSON, getWithQuery, delJSON, requestJSON } from "../../core/api.js";

const KB = "/api/knowledge";

export async function getStats() {
  return getJSON(KB + "/stats", { timeoutMs: 8000 });
}

export async function getDocuments(ns) {
  return getWithQuery(KB + "/documents", { ns }, { timeoutMs: 15000 });
}

export async function deleteDocument(docId, ns) {
  return getWithQuery(KB + "/documents/" + encodeURIComponent(docId), { ns }, {
    method: "DELETE",
    timeoutMs: 20000,
  });
}

export async function getChunks(ns, docId) {
  return getWithQuery(KB + "/chunks", { ns, doc_id: docId }, { timeoutMs: 15000 });
}

export async function search(q, ns, topK, hybrid = true) {
  return getWithQuery(KB + "/search", { q, ns, top_k: topK, hybrid }, { timeoutMs: 20000 });
}

/**
 * 上传单个文件。
 *
 * 为什么保留 XMLHttpRequest 而不用 fetch：
 * 原实现要靠 xhr.upload.onprogress 驱动进度条（0→100%）。
 * fetch 至今没有可移植的上传进度事件，换成 fetch 会让进度条变成
 * 「一直 0% 然后突然完成」——这是可见的功能回退，不能为了统一而牺牲。
 *
 * @param {(pct:number)=>void} onProgress 0-100
 */
export function upload(file, ns, onProgress) {
  return new Promise((resolve, reject) => {
    const fd = new FormData();
    fd.append("file", file);
    fd.append("ns", ns);
    const xhr = new XMLHttpRequest();
    xhr.open("POST", KB + "/upload");
    if (typeof onProgress === "function") {
      xhr.upload.onprogress = (ev) => {
        if (ev.lengthComputable) onProgress(Math.round((ev.loaded / ev.total) * 100));
      };
    }
    xhr.onload = () => {
      if (xhr.status >= 200 && xhr.status < 300) {
        try {
          resolve(JSON.parse(xhr.responseText));
        } catch {
          reject(new Error("响应解析失败"));
        }
      } else {
        let detail = "HTTP " + xhr.status;
        try {
          const j = JSON.parse(xhr.responseText);
          if (j && j.detail) detail = typeof j.detail === "string" ? j.detail : JSON.stringify(j.detail);
        } catch { /* 非 JSON 错误体，保留状态码 */ }
        reject(new Error(detail));
      }
    };
    xhr.onerror = () => reject(new Error("网络错误"));
    xhr.onabort = () => reject(new Error("上传已取消"));
    xhr.send(fd);
  });
}

/* ─────────────── 通道（后端未实现，必须容忍 404） ─────────────── */

/**
 * 读取知识通道配置。
 *
 * @returns {{supported:boolean, channels:Array, active:string, error?:string}}
 *   supported=false 表示后端没有这个端点（404），UI 应显示「该功能需升级后端」，
 *   而**不能**显示「当前有 0 个通道」——那会让用户以为通道被清空了。
 */
export async function getChannels() {
  try {
    const data = await getJSON(KB + "/channels", { timeoutMs: 8000 });
    const channels = Array.isArray(data && data.channels) ? data.channels : [];
    return {
      supported: true,
      channels,
      active: (data && (data.active || data.active_channel)) || "",
    };
  } catch (err) {
    if (err && err.isNotFound) {
      return { supported: false, channels: [], active: "", error: "后端未提供该接口" };
    }
    // 网络错误 ≠ 后端未实现，要让用户看到真实原因
    return { supported: null, channels: [], active: "", error: err && err.message };
  }
}

/**
 * 写入知识通道配置。
 * 后端未实现时同样返回 supported=false，由 UI 提示升级。
 */
export async function putChannels(payload) {
  try {
    const data = await requestJSON(KB + "/channels", {
      method: "PUT",
      body: payload,
      timeoutMs: 10000,
    });
    return { supported: true, data };
  } catch (err) {
    if (err && err.isNotFound) {
      return { supported: false, error: "后端未提供该接口" };
    }
    return { supported: null, error: err && err.message };
  }
}
