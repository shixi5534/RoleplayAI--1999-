/**
 * 经典脚本（非 ES module）加载器：Live2D 运行时与 legacy Spine 适配器都只能以
 * <script> 方式引入（它们是 IIFE，直接挂 window）。
 * 同一 src 只插一次；重复调用复用同一个 Promise 的结果。
 */
export function loadClassicScript(src: string, label = src): Promise<void> {
  return new Promise((resolve, reject) => {
    const existing = document.querySelector<HTMLScriptElement>(`script[data-lunaria-src="${src}"]`);
    if (existing) {
      if (existing.dataset.loaded === "true") resolve();
      else {
        existing.addEventListener("load", () => resolve(), { once: true });
        existing.addEventListener("error", () => reject(new Error(`无法加载 ${label}`)), { once: true });
      }
      return;
    }
    const script = document.createElement("script");
    script.src = src;
    script.async = false;
    script.dataset.lunariaSrc = src;
    script.onload = () => {
      script.dataset.loaded = "true";
      resolve();
    };
    script.onerror = () => {
      // 把失败的节点摘掉：重试必须插入一个全新的 <script>。留着它的话，下一次调用只会
      // 命中这个死节点、挂上永远不会再触发的 load/error 监听，舞台就停在「正在唤醒」。
      script.remove();
      reject(new Error(`无法加载 ${label}：${src}`));
    };
    document.head.appendChild(script);
  });
}
