import json

import pytest
import respx
from httpx import ASGITransport, AsyncClient

from app.config import Settings
from app.main import create_app

BASE = "http://downstream.test/v1"


@pytest.fixture(autouse=True)
def no_real_restart(monkeypatch):
    """改监听地址会调度自动重启：测试里结不能真起进程、真关服务。"""
    from app import admin as admin_mod
    from app import lifecycle

    scheduled: list[dict] = []
    monkeypatch.setattr(
        admin_mod, "schedule_restart", lambda info, delay_s=0.8: scheduled.append(info)
    )
    monkeypatch.setattr(admin_mod, "spawn_replacement", lambda: None)
    monkeypatch.setattr(lifecycle, "request_shutdown", lambda: True)
    return scheduled


@pytest.fixture()
def settings(tmp_path):
    s = Settings()
    s.upstream.base_url = BASE
    s.collector.enabled = False
    s.config_file = tmp_path / "config.yaml"
    return s


@pytest.fixture()
async def client(settings):
    app = create_app(settings)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://127.0.0.1:8000") as c:
        async with app.router.lifespan_context(app):
            yield c


def chat_body(content: str) -> dict:
    return {
        "id": "c1",
        "object": "chat.completion",
        "created": 1,
        "model": "m",
        "choices": [{"index": 0, "message": {"role": "assistant", "content": content}, "finish_reason": "stop"}],
        "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
    }


# ── 页面 ──────────────────────────────────────────────────
async def test_admin_page_served(client):
    resp = await client.get("/admin")
    assert resp.status_code == 200
    assert "fim2chat 控制台" in resp.text


async def test_index_redirects(client):
    resp = await client.get("/", follow_redirects=False)
    assert resp.status_code in (302, 307)
    assert resp.headers["location"] == "/admin"


# ── 状态 ──────────────────────────────────────────────────
@respx.mock
async def test_status(client):
    respx.get(f"{BASE}/models").respond(200, json={"data": []})
    resp = await client.get("/admin/api/status")
    assert resp.status_code == 200
    data = resp.json()
    assert data["upstream"]["reachable"] is True
    assert "fim_tokens" in data
    assert data["collector"]["enabled"] is False


# ── 配置读写 ──────────────────────────────────────────────
async def test_config_roundtrip(client, settings):
    resp = await client.get("/admin/api/config")
    assert resp.status_code == 200
    assert "server:" in resp.text

    modified = resp.text.replace("port: 8000", "port: 8123")
    put = await client.put("/admin/api/config", content=modified.encode(), headers={"Content-Type": "text/yaml"})
    assert put.status_code == 200
    assert put.json()["ok"] is True

    # 磁盘确实写入
    assert "8123" in settings.config_file.read_text(encoding="utf-8")
    # 热重载生效
    status = (await client.get("/admin/api/status")).json()
    assert status["server"]["port"] == 8123


async def test_config_get_returns_file_text_with_comments(client, settings):
    """GET 必须回磁盘原文，而不是重新序列化的结果。"""
    raw = (
        "# 顶部注释\n"
        "server:\n"
        "  host: 127.0.0.1   # 监听地址\n"
        "  port: 8000        # 监听端口\n"
        "\n"
        "# 模型映射\n"
        "models: {}\n"
    )
    settings.config_file.write_text(raw, encoding="utf-8")
    resp = await client.get("/admin/api/config")
    assert resp.status_code == 200
    assert resp.text == raw


async def test_config_get_without_file_returns_template(client, settings):
    settings.config_file.unlink(missing_ok=True)
    resp = await client.get("/admin/api/config")
    assert resp.status_code == 200
    assert "# fim2chat 配置文件" in resp.text
    assert "collector:" in resp.text


async def test_config_save_preserves_comments(client, settings):
    raw = settings.config_file
    raw.write_text(
        "# 顶部注释\nserver:\n  host: 127.0.0.1   # 监听地址\n  port: 8000  # 监听端口\n",
        encoding="utf-8",
    )
    edited = raw.read_text(encoding="utf-8").replace("port: 8000", "port: 8123")
    await client.put("/admin/api/config", content=edited.encode(), headers={"Content-Type": "text/yaml"})

    after = raw.read_text(encoding="utf-8")
    assert "# 顶部注释" in after
    assert "# 监听地址" in after
    assert "# 监听端口" in after
    # 再读一次仍是原文
    again = await client.get("/admin/api/config")
    assert again.text == after


async def test_config_invalid_yaml_rejected_and_untouched(client, settings):
    settings.config_file.write_text("server:\n  port: 8000\n", encoding="utf-8")
    bad = b"server:\n  port: [unclosed\n"
    resp = await client.put("/admin/api/config", content=bad, headers={"Content-Type": "text/yaml"})
    assert resp.status_code == 400
    assert resp.json()["error"]["type"] == "config_error"
    # 原文件未被破坏
    assert "8000" in settings.config_file.read_text(encoding="utf-8")


async def test_config_invalid_value_rejected(client, settings):
    settings.config_file.write_text("server:\n  port: 8000\n", encoding="utf-8")
    resp = await client.put(
        "/admin/api/config", content=b"server:\n  port: 999999\n", headers={"Content-Type": "text/yaml"}
    )
    assert resp.status_code == 400
    assert "port" in resp.json()["error"]["message"]


async def test_config_backup_created(client, settings):
    settings.config_file.write_text("server:\n  port: 8000\n", encoding="utf-8")
    await client.put(
        "/admin/api/config", content=b"server:\n  port: 8001\n", headers={"Content-Type": "text/yaml"}
    )
    backup = settings.config_file.with_suffix(".yaml.bak")
    assert backup.exists()
    assert "8000" in backup.read_text(encoding="utf-8")


async def test_config_port_change_schedules_restart(client, settings, no_real_restart):
    settings.config_file.write_text("server:\n  port: 8000\n", encoding="utf-8")
    resp = await client.put(
        "/admin/api/config",
        content=b"server:\n  port: 8100\n",
        headers={"Content-Type": "text/yaml"},
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["need_restart"] is True
    assert data["restart"]["old_port"] == 8000
    assert data["restart"]["port"] == 8100
    assert data["restart"]["url"].endswith(":8100/admin")
    assert [r["port"] for r in no_real_restart] == [8100]


async def test_config_server_unchanged_does_not_restart(client, settings, no_real_restart):
    settings.config_file.write_text("server:\n  port: 8000\n", encoding="utf-8")
    resp = await client.put(
        "/admin/api/config",
        content=b"server:\n  host: 127.0.0.1\n  port: 8000\n",
        headers={"Content-Type": "text/yaml"},
    )
    assert resp.status_code == 200
    assert resp.json()["need_restart"] is False
    assert resp.json()["restart"] is None
    assert no_real_restart == []


def test_browse_host_rewrites_wildcard():
    from app.admin import browse_host

    assert browse_host("0.0.0.0") == "127.0.0.1"
    assert browse_host("::") == "127.0.0.1"
    assert browse_host("127.0.0.1") == "127.0.0.1"
    assert browse_host("192.168.1.9") == "192.168.1.9"


# ── 测试补全 ──────────────────────────────────────────────
@respx.mock
async def test_test_completion(client):
    respx.post(f"{BASE}/chat/completions").respond(200, json=chat_body("```\nMID\n```"))
    resp = await client.post(
        "/admin/api/test-completion",
        json={"model": "fim-default", "prefix": "PRE\n", "suffix": "SUF", "max_tokens": 32},
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["text"] == "MID"
    assert data["raw_text"] == "```\nMID\n```"
    assert data["mode"] == "explicit_suffix"


@respx.mock
async def test_test_completion_upstream_error(client):
    respx.post(f"{BASE}/chat/completions").respond(500, json={"error": {"message": "boom"}})
    resp = await client.post("/admin/api/test-completion", json={"prefix": "p", "suffix": "s"})
    assert resp.status_code == 502
    assert resp.json()["error"]["type"] == "upstream_error"


# ── 日志 ──────────────────────────────────────────────────
async def test_logs_endpoint(client):
    # 触发一条日志
    await client.post("/v1/completions", content=b"bad", headers={"Content-Type": "application/json"})
    resp = await client.get("/admin/api/logs?tail=50")
    assert resp.status_code == 200
    items = resp.json()["items"]
    assert any("JSON" in it["message"] or "json" in it["message"] for it in items)


# ── 采集开关 ──────────────────────────────────────────────
async def test_collector_toggle(client, settings, tmp_path):
    path = tmp_path / "data" / "fim.jsonl"
    settings.collector.path = str(path)
    settings.config_file.write_text(
        "# 采集配置\nserver:\n  port: 8000  # 端口\ncollector:\n  enabled: false  # 是否采集\n",
        encoding="utf-8",
    )

    resp = await client.post("/admin/api/collector", json={"enabled": True})
    assert resp.status_code == 200
    assert resp.json()["enabled"] is True

    # 只改了一行，注释全在
    saved = settings.config_file.read_text(encoding="utf-8")
    assert "# 采集配置" in saved
    assert "# 端口" in saved
    assert "enabled: true  # 是否采集" in saved
    assert "port: 8000" in saved

    # 写一行数据验证真的落盘
    rt = client._transport.app.state.runtime
    rt.collector.record(
        model="m", prefix="p", suffix="s", middle="mid", finish_reason="stop", latency_ms=1.0, mode="explicit_suffix"
    )
    import asyncio

    for _ in range(50):
        await asyncio.sleep(0.02)
        if path.exists() and path.stat().st_size > 0:
            break
    assert path.exists()
    line = json.loads(path.read_text(encoding="utf-8").strip().splitlines()[0])
    assert line["middle"] == "mid"


# ── 生命周期 ──────────────────────────────────────────────
async def test_shutdown_requests_server_exit(client, monkeypatch):
    from app import lifecycle

    called = {"n": 0}

    def fake_shutdown() -> bool:
        called["n"] += 1
        return True

    monkeypatch.setattr(lifecycle, "request_shutdown", fake_shutdown)
    resp = await client.post("/admin/api/shutdown")
    assert resp.status_code == 200
    assert resp.json()["ok"] is True

    import asyncio

    for _ in range(60):
        if called["n"]:
            break
        await asyncio.sleep(0.02)
    assert called["n"] == 1


def test_restart_argv_for_module_launch(monkeypatch):
    """开发模式下必须还原成 `python -m app.launcher`，不能丢 -m 参数。"""
    import sys
    import types

    from app import admin as admin_mod
    from app import paths

    fake_main = types.ModuleType("__main__")
    fake_main.__spec__ = types.SimpleNamespace(name="app.launcher")
    monkeypatch.setitem(sys.modules, "__main__", fake_main)
    monkeypatch.setattr(paths, "is_frozen", lambda: False)
    monkeypatch.setattr(sys, "executable", "/usr/bin/python3")
    monkeypatch.setattr(sys, "argv", ["launcher", "--flag"])

    assert admin_mod.restart_argv() == ["/usr/bin/python3", "-m", "app.launcher", "--flag"]


def test_restart_argv_for_frozen(monkeypatch):
    import sys

    from app import admin as admin_mod
    from app import paths

    monkeypatch.setattr(paths, "is_frozen", lambda: True)
    monkeypatch.setattr(sys, "executable", "/opt/fim2chat")
    monkeypatch.setattr(sys, "argv", ["/opt/fim2chat"])

    assert admin_mod.restart_argv() == ["/opt/fim2chat"]
