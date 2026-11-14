"""声音中心面板端到端冒烟（真实浏览器）。

前置：后端 dev server 已运行（默认 http://127.0.0.1:8777）。
用法：
    .venv\\Scripts\\python.exe tests\\e2e_voice_center.py [base_url]

检查项：
 1. 页面无 console error / pageerror；
 2. 顶栏按钮能打开声音中心弹层；
 3. 五个标签页逐个点击后都渲染出内容（不是空白、不留 loading）；
 4. 「运行诊断」页在 Audio8 未配置时给出可读提示而非崩掉；
 5. 「游戏原声」页能列出无名者原声库并翻出片段。
"""
from __future__ import annotations

import sys

from playwright.sync_api import sync_playwright

CHROME = r"C:/Users/Lenovo/AppData/Local/ms-playwright/chromium-1217/chrome-win64/chrome.exe"
DEFAULT_URL = "http://127.0.0.1:8777/"

TABS = [
    ("characters", "角色声音"),
    ("params", "合成参数"),
    ("clone", "音色克隆"),
    ("clips", "游戏原声"),
    ("diagnostics", "运行诊断"),
]

results: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    results.append((name, ok, detail))
    mark = "PASS" if ok else "FAIL"
    print(f"[{mark}] {name}" + (f" — {detail}" if detail else ""))


def wait_body(page, min_len: int = 40, timeout_ms: int = 15000) -> int:
    """等 #vc-body 渲染出真正的内容，返回最终正文长度。

    两个坑（都实测踩过）：
    1. 不能用固定 sleep。面板正文要等 `GET /voice/capabilities` 回来才填，
       冷启动首次请求慢（服务刚起、要扫原声库 manifest）。
    2. 只看长度不够。caps 还没回来时 `#vc-body` 是占位文案
       （「正在加载引擎能力…」或「后端未就绪…」），长度不到 40、语义完全相反，
       表现为"第一次跑 10/15、热跑 15/15"的假阴性。
       所以要显式排除这些占位文案。
    """
    deadline = timeout_ms
    length = 0
    PLACEHOLDERS = ("后端未就绪", "正在加载")
    while deadline > 0:
        try:
            text = page.eval_on_selector(
                "#vc-body", "el => (el.innerText || '').trim()"
            )
        except Exception:  # noqa: BLE001 - 弹层重渲染瞬间元素可能取不到
            text = ""
        length = len(text)
        if length >= min_len and not any(p in text for p in PLACEHOLDERS):
            return length
        page.wait_for_timeout(200)
        deadline -= 200
    return length


def main(base: str) -> int:
    console_errors: list[str] = []
    page_errors: list[str] = []

    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path=CHROME, headless=True)
        page = browser.new_page(viewport={"width": 1400, "height": 900})
        page.on(
            "console",
            lambda m: console_errors.append(f"{m.type}: {m.text}")
            if m.type == "error"
            else None,
        )
        page.on("pageerror", lambda e: page_errors.append(str(e)))

        page.goto(base, wait_until="networkidle")

        # 0. 等脚本就绪：面板 JS 未加载时点按钮什么也不会发生，必须先确认挂上了
        ready = page.wait_for_function(
            "() => !!window.RoleplayVoiceCenter", timeout=15000
        ) is not None
        check("面板脚本已加载", ready, "window.RoleplayVoiceCenter")

        # 1. 弹层初始是隐藏的
        hidden = page.eval_on_selector("#vc-backdrop", "el => el.hasAttribute('hidden')")
        check("弹层初始隐藏", hidden is True, f"hidden={hidden}")

        # 2. 点顶栏按钮打开
        page.click("#btn-voice-center")
        page.wait_for_timeout(400)
        opened = page.eval_on_selector("#vc-backdrop", "el => el.classList.contains('open')")
        check("顶栏按钮打开弹层", opened is True, f"open={opened}")

        # 3. 五个标签页逐个点，抓渲染结果
        for tab_id, label in TABS:
            sel = f'.vc-tab[data-tab="{tab_id}"]'
            exists = page.query_selector(sel) is not None
            if not exists:
                check(f"标签页存在：{label}", False, f"找不到 {sel}")
                continue
            page.click(sel)
            body_len = wait_body(page, 40)
            check(f"标签页渲染：{label}", body_len > 40, f"正文 {body_len} 字符")
        # 4. 运行诊断页：Audio8 未配置时应给中文说明
        page.click('.vc-tab[data-tab="diagnostics"]')
        wait_body(page, 40)
        diag_text = page.eval_on_selector("#vc-body", "el => el.innerText || ''")
        has_badge = page.query_selector("#vc-body .vc-badge") is not None
        badge_text = page.eval_on_selector(
            "#vc-body .vc-badge", "el => (el.innerText || '').trim()"
        ) if has_badge else ""
        check("诊断页有在线徽章", has_badge, f"徽章文案「{badge_text}」")
        mentions_audio8 = "Audio8" in diag_text
        check("诊断页提到 Audio8", mentions_audio8, diag_text[:60].replace("\n", " "))

        # 5. 游戏原声页：应列出库并加载片段
        page.click('.vc-tab[data-tab="clips"]')
        wait_body(page, 40)
        # 片段列表要等 /voice/clips 回来才有，单独等它（最多 12s）
        try:
            page.wait_for_selector("#vc-body .vc-item", timeout=12000)
        except Exception:  # noqa: BLE001 - 下面的 check 会如实报告数量为 0
            pass
        clips_text = page.eval_on_selector("#vc-body", "el => el.innerText || ''")
        items = page.query_selector_all("#vc-body .vc-item")
        check("原声库列出片段", len(items) > 0, f"{len(items)} 条")
        has_subtitle = "字幕" in clips_text or "zh" in clips_text
        check("原声页含字幕信息", has_subtitle, clips_text[:60].replace("\n", " "))

        # 6. Esc 关闭
        page.keyboard.press("Escape")
        page.wait_for_timeout(400)
        closed = page.eval_on_selector("#vc-backdrop", "el => el.hasAttribute('hidden')")
        check("Esc 关闭弹层", closed is True, f"hidden={closed}")

        browser.close()

    # 7. 无 JS 错误
    check("无 pageerror", not page_errors, "; ".join(page_errors[:3]))
    # 已知噪音：desktop-pet.js 会探测 127.0.0.1:39231+ 的桌面端回环服务，
    # 该请求必然被 CSP `connect-src 'self'` 拦下 —— 这是既有的设计取舍（探测失败即视为未运行），
    # 与声音中心无关，故从断言中排除，避免掩盖真正的新错误。
    KNOWN_NOISE = ("/ping", "39231", "39232", "39233", "39234", "39235")
    real_console_errors = [
        e
        for e in console_errors
        if "favicon" not in e
        and "404" not in e
        and not any(n in e for n in KNOWN_NOISE)
    ]
    check("无 console error", not real_console_errors, "; ".join(real_console_errors[:3]))

    failed = [r for r in results if not r[1]]
    print(f"\n{len(results) - len(failed)}/{len(results)} 通过")
    return 0 if not failed else 1


if __name__ == "__main__":
    url = sys.argv[1] if len(sys.argv) > 1 else DEFAULT_URL
    # 等后端就绪再跑：刚 Start-Process 起的服务 1 秒内还没监听，
    # goto 会直接 ERR_CONNECTION_REFUSED —— 那是启动竞态，不是面板缺陷。
    import time

    import httpx

    deadline = time.monotonic() + 60
    while time.monotonic() < deadline:
        try:
            if httpx.get(url.rstrip("/") + "/health", timeout=2.0).status_code == 200:
                break
        except Exception:  # noqa: BLE001 - 还没起来，继续等
            pass
        time.sleep(0.5)
    else:
        print(f"[FAIL] 后端未在 60s 内就绪：{url}")
        raise SystemExit(1)
    raise SystemExit(main(url))
