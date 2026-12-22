"""应用入口的静态托管测试（不触发 lifespan / 重型服务）。"""
from fastapi.testclient import TestClient

import roleplay.main as main


def _create_app(tmp_path, monkeypatch, *, with_v2_dist: bool):
    repo = tmp_path / "repo"
    legacy_dir = repo / "frontend"
    legacy_dir.mkdir(parents=True)
    (legacy_dir / "index.html").write_text("legacy index", encoding="utf-8")
    (legacy_dir / "pet.html").write_text("legacy pet", encoding="utf-8")

    dist_dir = repo / "frontend-v2" / "dist"
    if with_v2_dist:
        dist_dir.mkdir(parents=True)
        (dist_dir / "index.html").write_text("v2 index", encoding="utf-8")

    # create_app 依据 main.py 的位置推导仓库根目录，测试中将定位重定向到临时目录。
    monkeypatch.setattr(main, "__file__", str(repo / "src" / "roleplay" / "main.py"))
    return main.create_app()


def test_v2_static_mount_serves_dist_and_preserves_legacy_routes(tmp_path, monkeypatch):
    app = _create_app(tmp_path, monkeypatch, with_v2_dist=True)
    client = TestClient(app)  # 不使用上下文，避免启动 lifespan 和业务依赖
    try:
        # 降级计数是进程级全局状态，别的用例可能已经累加过 → 先复位再断言初始态
        from roleplay.core import degrade

        degrade.reset()
        response = client.get("/v2/")
        assert response.status_code == 200
        assert response.text == "v2 index"

        assert client.get("/").text == "legacy index"
        assert client.get("/pet.html").text == "legacy pet"
        # /health 现在额外暴露降级计数（审查 P2-5）
        health = client.get("/health").json()
        assert health["status"] == "ok"
        assert health["degraded"] == {}
        assert health["degraded_total"] == 0

        # 业务路由与桌宠桥接仍注册在根静态挂载之前。
        paths = client.get("/openapi.json").json()["paths"]
        assert "/chat" in paths
        assert "/api/desktop-pet/launch" in paths
    finally:
        client.close()


def test_missing_v2_dist_does_not_prevent_app_startup(tmp_path, monkeypatch):
    app = _create_app(tmp_path, monkeypatch, with_v2_dist=False)
    client = TestClient(app)
    try:
        assert client.get("/health").status_code == 200
        assert client.get("/").text == "legacy index"
        assert client.get("/v2/").status_code == 404
        assert all(getattr(route, "name", None) != "frontend-v2" for route in app.routes)
    finally:
        client.close()
