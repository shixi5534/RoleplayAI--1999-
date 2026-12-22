import { afterEach, describe, expect, it, vi } from "vitest";
import { getActiveCharacter } from "../services/character-api";

afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

/**
 * ## 这些测试防的是什么（2026-12-09 实测的真实缺陷）
 *
 * v2 前端**从不调用任何 `/api/characters/*` 接口**，角色是硬编码在
 * `CharacterDrawer.tsx` 里的静态文案。于是 `store.character.characterId`
 * 永远是初始值 `""`，而 `createVoicePlayer` 的 `getSettings()` 把它原样
 * 作为 TTS 请求的 `character_id` 发出。
 *
 * 后端拿到空 character_id 时 `_profile_for("")` 直接返回 `(None, None)`，
 * **角色的声音绑定从未生效** —— 明明配好了「无名者 · 英配克隆」档案
 * （en/08 参考音频、已绑定 wu_ming_zhe），实际合成用的却是 Audio8 默认音色。
 *
 * 用户侧唯一能感知到的就是「音色不对」，且没有任何报错。
 * 实测同一句话：
 *   不传 character_id → 258 KB / 2.93 s
 *   传   character_id → 213 KB / 2.41 s（音频 sha256 不同）
 */
describe("active character", () => {
  it("reads id and name from /api/characters/active", async () => {
    const fetchImpl = vi.fn<typeof fetch>().mockResolvedValue(
      new Response(JSON.stringify({ id: "wu_ming_zhe", card: { name: "无名者" } }), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      }),
    );
    vi.stubGlobal("fetch", fetchImpl);

    await expect(getActiveCharacter()).resolves.toEqual({ id: "wu_ming_zhe", name: "无名者" });
    expect(fetchImpl.mock.calls[0][0]).toBe("/api/characters/active");
  });

  it("prefers a top-level name over the nested card name", async () => {
    const fetchImpl = vi.fn<typeof fetch>().mockResolvedValue(
      new Response(JSON.stringify({ id: "c1", name: "顶层名", card: { name: "卡内名" } }), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      }),
    );
    vi.stubGlobal("fetch", fetchImpl);
    await expect(getActiveCharacter()).resolves.toEqual({ id: "c1", name: "顶层名" });
  });

  it("returns null when the backend reports no active character", async () => {
    // 后端无激活角色时返回空对象或不含 id —— 必须按"没有角色"处理，
    // 而不是拿空字符串去请求 TTS（那正是旧缺陷的形态）。
    const fetchImpl = vi.fn<typeof fetch>().mockResolvedValue(
      new Response(JSON.stringify({}), { status: 200 }),
    );
    vi.stubGlobal("fetch", fetchImpl);
    await expect(getActiveCharacter()).resolves.toBeNull();
  });

  it("returns null instead of throwing when the request fails", async () => {
    // 角色同步是增强项：失败不能阻断对话与朗读主链路。
    const fetchImpl = vi.fn<typeof fetch>().mockRejectedValue(new Error("network down"));
    vi.stubGlobal("fetch", fetchImpl);
    await expect(getActiveCharacter()).resolves.toBeNull();
  });

  it("trims whitespace so a blank id never reaches TTS", async () => {
    const fetchImpl = vi.fn<typeof fetch>().mockResolvedValue(
      new Response(JSON.stringify({ id: "   " }), { status: 200 }),
    );
    vi.stubGlobal("fetch", fetchImpl);
    await expect(getActiveCharacter()).resolves.toBeNull();
  });
});
