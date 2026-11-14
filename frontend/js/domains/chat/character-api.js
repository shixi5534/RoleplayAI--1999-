/**
 * domains/chat/character-api.js —— 角色人设端点封装。
 *
 * 端点逐字沿用原 chat.js（路径未改）：
 *   GET    /api/characters
 *   GET    /api/characters/active
 *   GET    /api/characters/{id}
 *   POST   /api/characters
 *   PUT    /api/characters/{id}
 *   POST   /api/characters/{id}/activate
 *   DELETE /api/characters/{id}
 *   POST   /api/knowledge/web-ingest
 *   GET    /api/sessions/{sid}/history
 */

import { getJSON, postJSON, requestJSON } from "../../core/api.js";

export async function listCharacters() {
  return getJSON("/api/characters", { timeoutMs: 12000 });
}

export async function getActiveCharacter() {
  return getJSON("/api/characters/active", { timeoutMs: 12000 });
}

export async function getCharacter(id) {
  return getJSON("/api/characters/" + encodeURIComponent(id), { timeoutMs: 12000 });
}

export async function createCharacter(card) {
  return postJSON("/api/characters", card, { timeoutMs: 20000 });
}

export async function updateCharacter(id, card) {
  return requestJSON("/api/characters/" + encodeURIComponent(id), {
    method: "PUT",
    body: card,
    timeoutMs: 20000,
  });
}

export async function activateCharacter(id) {
  return requestJSON("/api/characters/" + encodeURIComponent(id) + "/activate", {
    method: "POST",
    timeoutMs: 15000,
  });
}

export async function deleteCharacter(id) {
  return requestJSON("/api/characters/" + encodeURIComponent(id), {
    method: "DELETE",
    timeoutMs: 20000,
  });
}

export async function webIngest(query, maxResults = 5) {
  return postJSON(
    "/api/knowledge/web-ingest",
    { query, max_results: maxResults },
    { timeoutMs: 60000 } // 联网抓取+切块+入库，给足时间
  );
}

export async function getHistory(sessionId) {
  return getJSON("/api/sessions/" + encodeURIComponent(sessionId) + "/history", {
    timeoutMs: 15000,
  });
}
