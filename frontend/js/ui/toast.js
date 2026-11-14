/**
 * ui/toast.js —— 统一 Toast。
 *
 * 为什么要有：改造前 chat.js / knowledge.js / llm-switch.js / voice.js
 * 各写了一份几乎相同的 toast()（4 份，实测），只有 voice-center.js 因为用了
 * 不同的样式类（`t-label`）和更长的停留时间（2600ms + 300ms 淡出）而不同。
 *
 * 取舍：**不做成一份带参数的万能实现然后强行替换 5 处**。
 * voice-center 的停留时间长是因为面板里读错误信息需要时间，改成 1900ms
 * 是行为回退。因此本模块提供两种节奏：
 *   - toast()        —— 与原 chat/knowledge/llm/voice 完全一致（1.9s 直删）
 *   - toastSticky()  —— 与原 voice-center 一致（2.6s + 300ms 淡出）
 * 调用方按原行为选一个，视觉零变化。
 */

function ensureHost() {
  return document.getElementById("toasts");
}

function build(icon, label, value) {
  const t = document.createElement("div");
  t.className = "toast";
  // 全部 textContent 拼接：icon/label/value 将来即便传入用户文本也不会注入。
  // 这是原实现的既有安全属性，必须保留。
  const i = document.createElement("span");
  i.className = "t-icon";
  i.textContent = icon;

  const l = document.createElement("span");
  l.textContent = label;

  t.appendChild(i);
  t.appendChild(l);

  if (value != null && value !== "") {
    const v = document.createElement("span");
    v.className = "t-val";
    v.textContent = value;
    t.appendChild(v);
  }
  return t;
}

/**
 * 标准 Toast（1.9s 后直接移除）。
 * 与原 chat.js:218 / knowledge.js / llm-switch.js:123 / voice.js 行为逐字一致。
 */
export function toast(icon, label, value) {
  const host = ensureHost();
  if (!host) return null;
  const t = build(icon, label, value);
  host.appendChild(t);
  setTimeout(() => t.remove(), 1900);
  return t;
}

/**
 * 长停留 Toast（2.6s 后淡出 300ms）。
 * 与原 voice-center.js:155 行为一致 —— 面板里的错误信息要留够阅读时间。
 */
export function toastSticky(icon, label, value) {
  const host = ensureHost();
  if (!host) return null;
  const t = build(icon, label, value);
  // 原实现用 t-label 类；该类只在 voice-center 的内联样式里定义，
  // 而 .toast > span 已覆盖同样的排版，故统一不加，避免依赖未定义类。
  host.appendChild(t);
  setTimeout(() => {
    t.classList.add("out");
    setTimeout(() => t.remove(), 300);
  }, 2600);
  return t;
}
