import { requestJSON } from "./http-client";

/**
 * 当前激活角色（后端 `/api/characters/active` 的响应）。
 *
 * 只取前端真正要用的字段：`id` 用于把 TTS 请求路由到该角色的声音档案，
 * `name` 用于界面显示。其余人设字段由后端在对话时自行加载，前端不需要。
 */
export interface ActiveCharacter {
  id: string;
  name: string;
}

interface ActiveCharacterPayload {
  id?: unknown;
  name?: unknown;
  card?: { name?: unknown };
}

/**
 * 读取当前激活角色。
 *
 * ## 为什么必须读（2026-12-09 修的真实缺陷）
 *
 * v2 前端**从来不调用任何 `/api/characters` 接口**，角色是硬编码在
 * `CharacterDrawer.tsx` 里的静态文案。后果是 `store.character.characterId`
 * 永远是 `""`（初始值），而 `createVoicePlayer` 的 `getSettings()` 把它
 * 直接作为 TTS 请求的 `character_id` 发出——于是后端 `_profile_for("")`
 * 返回 `(None, None)`，**角色声音绑定从来没生效过**。
 *
 * 现象就是"音色不对"：明明配好了「无名者 · 英配克隆」档案（en/08 参考音频、
 * 已绑定角色），实际合成用的却是 Audio8 的默认音色。
 * 实测同一句话：不传 character_id → 258 KB / 2.93 s；
 * 传 character_id → 213 KB / 2.41 s，两次音频 sha256 不同。
 *
 * 失败时返回 null 而不是抛错：角色取不到不应阻断整个界面，
 * 只是退化成"用全局默认音色"，与改造前行为一致（不引入新故障）。
 */
export async function getActiveCharacter(signal?: AbortSignal): Promise<ActiveCharacter | null> {
  try {
    const payload = (await requestJSON("/api/characters/active", {
      timeoutMs: 10_000,
      signal,
    })) as ActiveCharacterPayload;
    const id = typeof payload?.id === "string" ? payload.id.trim() : "";
    if (!id) return null;
    const rawName = payload.name ?? payload.card?.name;
    const name = typeof rawName === "string" ? rawName.trim() : "";
    return { id, name };
  } catch {
    // 后端未启动 / 网络异常 / 无激活角色：一律按"没有角色"处理。
    return null;
  }
}
