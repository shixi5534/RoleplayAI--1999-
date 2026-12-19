import { useEffect, useRef, type RefObject } from "react";

/**
 * 可聚焦候选项选择器（WAI-ARIA APG 的 dialog / menu 模式里常用的那一组）。
 * 仅负责「筛出可能可聚焦的节点」，disabled / tabindex=-1 / hidden 等语义过滤在
 * `isTabbable` 里完成，方便在 node 环境用最小 mock 单测。
 */
export const TABBABLE_SELECTOR = [
  "a[href]",
  "area[href]",
  "button",
  "input",
  "select",
  "textarea",
  "iframe",
  "audio[controls]",
  "video[controls]",
  "summary",
  "[contenteditable]:not([contenteditable=\"false\"])",
  "[tabindex]",
].join(",");

/**
 * 结构化的「类元素」形状：真实 DOM 元素天然满足它，node 单测里的最小 mock
 * 也能满足它，不必在纯函数里强依赖 DOM 实现。
 */
export interface FocusableLike {
  tagName?: string;
  type?: string;
  disabled?: boolean;
  hidden?: boolean;
  getAttribute?: (name: string) => string | null;
  hasAttribute?: (name: string) => boolean;
  closest?: (selector: string) => unknown;
}

function readAttr(element: FocusableLike, name: string): string | null {
  return typeof element.getAttribute === "function" ? element.getAttribute(name) : null;
}

function hasAttr(element: FocusableLike, name: string): boolean {
  if (typeof element.hasAttribute === "function") return element.hasAttribute(name);
  return readAttr(element, name) !== null;
}

/** 单个节点是否真正可 Tab 聚焦（disabled / 隐藏 / tabindex<0 都被排除）。 */
export function isTabbable(element: FocusableLike): boolean {
  const tag = (element.tagName ?? "").toLowerCase();

  // 1) 原生禁用 / React 的 disabled 属性 / 无障碍禁用
  if (element.disabled === true || hasAttr(element, "disabled")) return false;
  if (readAttr(element, "aria-disabled") === "true") return false;

  // 2) 隐藏：自身 hidden 属性、aria-hidden，以及被祖先隐藏（若有 closest 可用）
  if (element.hidden === true || hasAttr(element, "hidden")) return false;
  if (readAttr(element, "aria-hidden") === "true") return false;
  if (typeof element.closest === "function") {
    if (element.closest("[hidden], [aria-hidden=\"true\"], [inert]")) return false;
  }

  // 3) <input type="hidden"> 不参与 Tab 顺序
  if (tag === "input") {
    const type = (element.type ?? readAttr(element, "type") ?? "text").toLowerCase();
    if (type === "hidden") return false;
  }

  // 4) 显式 tabindex：负值排除（-1 只能被脚本聚焦），>=0 保留
  const rawTabIndex = readAttr(element, "tabindex");
  if (rawTabIndex !== null) {
    const parsed = Number.parseInt(rawTabIndex, 10);
    if (Number.isFinite(parsed) && parsed < 0) return false;
  }

  return true;
}

/**
 * 返回 `root` 内按 DOM 顺序排列的可 Tab 聚焦元素（不含 root 自身）。
 * 纯查询，不读写焦点；root 可以是任意带 querySelectorAll 的对象（便于单测）。
 */
export function getTabbableElements(root: HTMLElement): HTMLElement[] {
  const node = root as unknown as {
    querySelectorAll?: (selector: string) => ArrayLike<HTMLElement>;
  };
  if (!node || typeof node.querySelectorAll !== "function") return [];
  const found = Array.prototype.slice.call(node.querySelectorAll(TABBABLE_SELECTOR)) as HTMLElement[];
  return found.filter((element) => isTabbable(element as unknown as FocusableLike));
}

/**
 * 计算焦点陷阱内的下一个索引（循环）。
 * - `shiftKey` 为 true 时向前回绕，否则向后回绕；
 * - `current < 0`（焦点当前不在任何候选项上）时，向后回绕取首项、向前回绕取末项；
 * - `total <= 0` 时返回 -1，表示「没有可移动的目标」。
 */
export function nextTrapIndex(current: number, total: number, shiftKey: boolean): number {
  if (!Number.isFinite(total) || total <= 0) return -1;
  const count = Math.floor(total);
  let index = Number.isFinite(current) ? Math.floor(current) : -1;
  if (index < -1) index = -1;
  if (index >= count) index = count - 1;
  if (shiftKey) return index <= 0 ? count - 1 : index - 1;
  return index < 0 || index >= count - 1 ? 0 : index + 1;
}

function focusElement(element: HTMLElement): void {
  try {
    element.focus({ preventScroll: true });
  } catch {
    element.focus();
  }
}

/** 判断节点是否位于某个「其它模态层」里（用于嵌套 dialog 时不抢 Tab）。 */
function closestModal(target: EventTarget | null): Element | null {
  const node = target as Element | null;
  if (!node || typeof node.closest !== "function") return null;
  return node.closest('[aria-modal="true"], [role="alertdialog"]');
}

/**
 * 焦点陷阱 hook。
 *
 * - 激活（`active === true`）时记录 `document.activeElement` 作为触发元素，并把焦点
 *   移入容器内第一个可 Tab 聚焦的元素；容器内没有可聚焦元素时聚焦容器本身
 *   （调用方需要给容器 `tabIndex={-1}`）。
 * - 若容器内已有元素在挂载时自行取得焦点（例如子组件的 `autoFocus`），尊重它，不再抢夺。
 * - Tab / Shift+Tab 在容器内循环（document 级 keydown，避免焦点掉到 body 后逃逸）。
 * - 若焦点当前落在另一个模态层（`aria-modal` / `alertdialog`）里，则让那层自己处理 Tab。
 * - 停用（`active` 变 false 或组件卸载）时，把焦点恢复到触发元素（仍连接在文档中才恢复）。
 *
 * 只依赖 `active` 与 `containerRef`：父组件每次渲染重建回调不会导致重复恢复焦点。
 */
export function useFocusTrap(active: boolean, containerRef: RefObject<HTMLElement>): void {
  const restoreRef = useRef<HTMLElement | null>(null);

  // 渲染期（commit 之前）捕获触发元素：此时容器尚未挂载，document.activeElement
  // 仍指向「打开这一层的按钮」。这样即使容器内的子组件用 autoFocus 在 commit
  // 阶段先把焦点拿走，我们仍记得该把焦点还给谁。
  if (active && restoreRef.current === null && typeof document !== "undefined") {
    const current = document.activeElement as HTMLElement | null;
    const container = containerRef.current;
    if (
      current &&
      current !== document.body &&
      current !== document.documentElement &&
      !(container && container.contains(current))
    ) {
      restoreRef.current = current;
    }
  }

  useEffect(() => {
    if (!active) return;
    const container = containerRef.current;
    if (!container) return;
    const doc = container.ownerDocument ?? document;

    const activeBefore = doc.activeElement as HTMLElement | null;
    const focusAlreadyInside =
      !!activeBefore && activeBefore !== container && container.contains(activeBefore);

    // 兜底：渲染期没捕获到（例如 active 由 false 变 true）时，用进入 effect 时的
    // 活跃元素作为恢复目标（仅当它位于容器之外，避免把容器内部元素当触发元素）。
    if (!focusAlreadyInside && activeBefore && activeBefore !== doc.body && !container.contains(activeBefore)) {
      restoreRef.current = restoreRef.current ?? activeBefore;
    }

    if (!focusAlreadyInside) {
      const tabbables = getTabbableElements(container);
      focusElement(tabbables[0] ?? container);
    }

    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key !== "Tab" || event.altKey || event.ctrlKey || event.metaKey) return;
      if (event.defaultPrevented) return;
      const root = containerRef.current;
      if (!root) return;

      // 焦点在别的模态层（例如抽屉之上的确认框）时，不抢它的 Tab。
      const modal = closestModal(event.target);
      if (modal && modal !== root) return;

      const tabbables = getTabbableElements(root);
      if (tabbables.length === 0) {
        event.preventDefault();
        focusElement(root);
        return;
      }

      const activeElement = doc.activeElement as HTMLElement | null;
      const currentIndex = activeElement ? tabbables.indexOf(activeElement) : -1;
      const nextIndex =
        currentIndex === -1
          ? event.shiftKey
            ? tabbables.length - 1
            : 0
          : nextTrapIndex(currentIndex, tabbables.length, event.shiftKey);
      event.preventDefault();
      const next = tabbables[nextIndex];
      if (next) focusElement(next);
    };

    doc.addEventListener("keydown", onKeyDown);

    return () => {
      doc.removeEventListener("keydown", onKeyDown);
      const restore = restoreRef.current;
      restoreRef.current = null;
      if (restore && restore.isConnected && typeof restore.focus === "function") {
        focusElement(restore);
      }
    };
  }, [active, containerRef]);
}
