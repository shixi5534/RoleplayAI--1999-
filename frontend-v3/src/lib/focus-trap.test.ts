import { describe, expect, it } from "vitest";
import {
  TABBABLE_SELECTOR,
  getTabbableElements,
  isTabbable,
  nextTrapIndex,
  type FocusableLike,
} from "./use-focus-trap";

/**
 * 纯逻辑测试（node 环境，无 DOM）。
 * 用一个最小 mock 模拟「元素」：只实现 isTabbable / getTabbableElements 真正读取的
 * 那几处属性（tagName / disabled / hidden / getAttribute / hasAttribute / closest）。
 */
function mockElement(options: {
  tag?: string;
  type?: string;
  disabled?: boolean;
  hidden?: boolean;
  attrs?: Record<string, string>;
  closestHit?: boolean;
}): FocusableLike {
  const attrs = options.attrs ?? {};
  return {
    tagName: (options.tag ?? "BUTTON").toUpperCase(),
    type: options.type,
    disabled: options.disabled,
    hidden: options.hidden,
    getAttribute: (name: string) => (name in attrs ? attrs[name] : null),
    hasAttribute: (name: string) => name in attrs,
    closest: () => (options.closestHit ? {} : null),
  };
}

/** 给 getTabbableElements 用的最小「容器」：只提供 querySelectorAll。 */
function mockRoot<T>(items: T[]) {
  return { querySelectorAll: () => items } as unknown as HTMLElement;
}

describe("TABBABLE_SELECTOR", () => {
  it("覆盖 button / a[href] / input / [tabindex] 等常见可聚焦来源", () => {
    for (const part of ["button", "a[href]", "input", "select", "textarea", "[tabindex]"]) {
      expect(TABBABLE_SELECTOR).toContain(part);
    }
  });
});

describe("isTabbable", () => {
  it("普通 button / a[href] 可聚焦", () => {
    expect(isTabbable(mockElement({ tag: "button" }))).toBe(true);
    expect(isTabbable(mockElement({ tag: "a", attrs: { href: "#x" } }))).toBe(true);
  });

  it("排除 disabled（属性或 React disabled 属性）", () => {
    expect(isTabbable(mockElement({ disabled: true }))).toBe(false);
    expect(isTabbable(mockElement({ attrs: { disabled: "" } }))).toBe(false);
    expect(isTabbable(mockElement({ attrs: { "aria-disabled": "true" } }))).toBe(false);
  });

  it("排除 tabindex=-1（以及任何负值）", () => {
    expect(isTabbable(mockElement({ attrs: { tabindex: "-1" } }))).toBe(false);
    expect(isTabbable(mockElement({ attrs: { tabindex: "-5" } }))).toBe(false);
    expect(isTabbable(mockElement({ attrs: { tabindex: "0" } }))).toBe(true);
    expect(isTabbable(mockElement({ attrs: { tabindex: "3" } }))).toBe(true);
  });

  it("排除 hidden / aria-hidden / 处于隐藏祖先内", () => {
    expect(isTabbable(mockElement({ hidden: true }))).toBe(false);
    expect(isTabbable(mockElement({ attrs: { hidden: "" } }))).toBe(false);
    expect(isTabbable(mockElement({ attrs: { "aria-hidden": "true" } }))).toBe(false);
    expect(isTabbable(mockElement({ closestHit: true }))).toBe(false);
  });

  it("排除 input[type=hidden]，其它 input 保留", () => {
    expect(isTabbable(mockElement({ tag: "input", type: "hidden" }))).toBe(false);
    expect(isTabbable(mockElement({ tag: "input", type: "text" }))).toBe(true);
    expect(isTabbable(mockElement({ tag: "input" }))).toBe(true);
  });

  it("不会把 contenteditable=false 或普通 div 当错（非候选项由选择器负责）", () => {
    // isTabbable 只做语义过滤；一个没有 tabindex 的 div 由 TABBABLE_SELECTOR 过滤掉。
    expect(isTabbable(mockElement({ tag: "div" }))).toBe(true);
  });
});

describe("getTabbableElements", () => {
  it("按 querySelectorAll 的 DOM 顺序返回，并剔除不可聚焦项", () => {
    const first = mockElement({ tag: "button" });
    const disabled = mockElement({ tag: "button", disabled: true });
    const tabindexMinus = mockElement({ tag: "div", attrs: { tabindex: "-1" } });
    const hidden = mockElement({ tag: "button", hidden: true });
    const last = mockElement({ tag: "input", type: "text" });

    const result = getTabbableElements(mockRoot([first, disabled, tabindexMinus, hidden, last]));
    expect(result).toHaveLength(2);
    expect(result[0]).toBe(first as unknown as HTMLElement);
    expect(result[1]).toBe(last as unknown as HTMLElement);
  });

  it("空容器 / 无 querySelectorAll 的兜底返回 []", () => {
    expect(getTabbableElements(mockRoot([]))).toEqual([]);
    expect(getTabbableElements({} as unknown as HTMLElement)).toEqual([]);
  });
});

describe("nextTrapIndex", () => {
  it("向后循环：末项回绕到首项", () => {
    expect(nextTrapIndex(0, 3, false)).toBe(1);
    expect(nextTrapIndex(1, 3, false)).toBe(2);
    expect(nextTrapIndex(2, 3, false)).toBe(0);
  });

  it("向前循环（Shift+Tab）：首项回绕到末项", () => {
    expect(nextTrapIndex(2, 3, true)).toBe(1);
    expect(nextTrapIndex(1, 3, true)).toBe(0);
    expect(nextTrapIndex(0, 3, true)).toBe(2);
  });

  it("单项时原地不动", () => {
    expect(nextTrapIndex(0, 1, false)).toBe(0);
    expect(nextTrapIndex(0, 1, true)).toBe(0);
  });

  it("焦点不在候选项上（-1）时：向后取首个，向前取末个", () => {
    expect(nextTrapIndex(-1, 4, false)).toBe(0);
    expect(nextTrapIndex(-1, 4, true)).toBe(3);
  });

  it("total <= 0 时返回 -1（无目标）", () => {
    expect(nextTrapIndex(0, 0, false)).toBe(-1);
    expect(nextTrapIndex(0, 0, true)).toBe(-1);
    expect(nextTrapIndex(3, -2, false)).toBe(-1);
  });

  it("越界 current 被夹到合法范围后再移动", () => {
    // 99 夹到末项 2：向后回绕到 0，向前到 1
    expect(nextTrapIndex(99, 3, false)).toBe(0);
    expect(nextTrapIndex(99, 3, true)).toBe(1);
    // 负值夹到 -1（不在候选项上）：向后取首项 0，向前取末项 2
    expect(nextTrapIndex(-9, 3, false)).toBe(0);
    expect(nextTrapIndex(-9, 3, true)).toBe(2);
  });

  it("多次调用形成完整循环，覆盖全部索引", () => {
    let index = -1;
    const seen: number[] = [];
    for (let step = 0; step < 5; step += 1) {
      index = nextTrapIndex(index, 5, false);
      seen.push(index);
    }
    expect(seen).toEqual([0, 1, 2, 3, 4]);
    expect(nextTrapIndex(index, 5, false)).toBe(0);

    let back = 0;
    const backSeen: number[] = [];
    for (let step = 0; step < 5; step += 1) {
      back = nextTrapIndex(back, 5, true);
      backSeen.push(back);
    }
    expect(backSeen).toEqual([4, 3, 2, 1, 0]);
  });
});
