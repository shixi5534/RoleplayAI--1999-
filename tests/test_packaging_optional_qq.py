"""审查 P1-3：`websockets` 是可选依赖，主应用不能被它拖下水。

缺陷回顾：`channels/qq_onebot.py` 顶层 `import websockets`，而 `main.py` 曾经
无条件顶层导入该模块；`pyproject.toml` 的 dependencies 与所有 extras 都没声明
websockets（只写在 requirements.txt 的注释段）。于是按 README 的
`pip install -e ".[dev]"` 装完后 `from roleplay.main import app` 直接
ModuleNotFoundError，与 `qq_enabled` 是否开启无关。

修复后：websockets 在 extras.qq 里声明，且 main.py 仅在 qq_enabled 时按需导入。

本文件锁定：
1. pyproject 声明了 extras.qq 且包含 websockets；
2. main.py 不在模块顶层导入 qq_onebot；
3. 主应用导入路径不依赖 websockets。
"""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def test_pyproject_declares_websockets_extra():
    text = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    assert re.search(r"^qq\s*=\s*\[", text, re.M), "pyproject 缺少 extras.qq"
    qq_line = re.search(r"^qq\s*=\s*\[(.*?)\]", text, re.M | re.S)
    assert qq_line and "websockets" in qq_line.group(1), "extras.qq 未声明 websockets"


def test_websockets_not_hard_dependency():
    """websockets 不得出现在基础 dependencies 里（否则又变成硬依赖）。"""
    text = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    deps = re.search(r"^dependencies\s*=\s*\[(.*?)^\]", text, re.M | re.S)
    assert deps, "未找到 dependencies 段"
    body = re.sub(r"#[^\n]*", "", deps.group(1))  # 去掉注释再判断
    assert "websockets" not in body


def test_main_does_not_import_qq_at_module_level():
    """main.py 顶层不得出现 `from .channels.qq_onebot import ...`。"""
    src = (ROOT / "src" / "roleplay" / "main.py").read_text(encoding="utf-8")
    # 顶层导入区 = 第一个 def/class 之前的部分
    head = src.split("\ndef ", 1)[0].split("\nclass ", 1)[0]
    assert "qq_onebot" not in head, "main.py 仍在顶层导入 qq_onebot（websockets 变硬依赖）"


def test_main_imports_qq_lazily():
    """按需导入必须存在，否则渠道功能就丢了。"""
    src = (ROOT / "src" / "roleplay" / "main.py").read_text(encoding="utf-8")
    assert "from .channels.qq_onebot import start_qq_channel" in src
    # 且被包在 try/except ModuleNotFoundError 里（缺依赖时给出可操作提示）
    assert "except ModuleNotFoundError" in src


def test_main_app_imports_without_websockets():
    """主应用导入路径不得因 websockets 缺失而失败。

    做法：把 websockets 从 sys.modules 摘掉并阻断重新导入，然后全新导入
    roleplay.main；只要顶层不再 import qq_onebot 就不会炸。
    """
    import builtins
    import importlib
    import sys

    saved_mods = {
        k: sys.modules[k] for k in list(sys.modules) if k.startswith("roleplay")
    }
    for k in saved_mods:
        del sys.modules[k]

    real_import = builtins.__import__

    def _blocked(name, *a, **kw):
        if name == "websockets" or name.startswith("websockets."):
            raise ModuleNotFoundError("No module named 'websockets'")
        return real_import(name, *a, **kw)

    builtins.__import__ = _blocked
    try:
        mod = importlib.import_module("roleplay.main")
        assert hasattr(mod, "app")
    finally:
        builtins.__import__ = real_import
        for k in list(sys.modules):
            if k.startswith("roleplay"):
                del sys.modules[k]
        sys.modules.update(saved_mods)
