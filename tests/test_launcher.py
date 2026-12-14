"""启动器工具函数的单元测试（不真正起服务）。"""

from __future__ import annotations

import json
import socket

import pytest

from app import launcher, paths


@pytest.fixture()
def data_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "user_data_dir", lambda: tmp_path)
    monkeypatch.setattr(paths, "logs_dir", lambda: tmp_path / "logs")
    monkeypatch.setattr(paths, "instance_lock_path", lambda: tmp_path / "instance.lock")
    monkeypatch.setattr(paths, "config_path", lambda: tmp_path / "config.yaml")
    (tmp_path / "logs").mkdir(parents=True, exist_ok=True)
    return tmp_path


def test_pick_port_returns_preferred_when_free():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        free_port = s.getsockname()[1]
    assert launcher.pick_port("127.0.0.1", free_port) == free_port


def test_pick_port_skips_busy():
    holder = socket.socket()
    holder.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    holder.bind(("127.0.0.1", 0))
    holder.listen(1)
    busy = holder.getsockname()[1]
    try:
        chosen = launcher.pick_port("127.0.0.1", busy)
        assert chosen != busy
        assert busy < chosen <= busy + launcher.PORT_CANDIDATES
    finally:
        holder.close()


def test_lock_roundtrip(data_dir):
    launcher.write_lock(4321, 8001)
    data = launcher.read_lock()
    assert data["pid"] == 4321
    assert data["port"] == 8001
    launcher.clear_lock()
    assert launcher.read_lock() is None


def test_read_lock_tolerates_garbage(data_dir):
    (data_dir / "instance.lock").write_text("{not json", encoding="utf-8")
    assert launcher.read_lock() is None


def test_pid_alive_self():
    import os

    assert launcher.pid_alive(os.getpid()) is True
    assert launcher.pid_alive(-1) is False


def test_existing_instance_clears_stale_lock(data_dir):
    launcher.write_lock(999_999, 8000)  # 不存在的 pid
    assert launcher.existing_instance() is None
    assert not (data_dir / "instance.lock").exists()


def test_prepare_config_creates_default(data_dir):
    launcher.prepare_config()
    cfg = data_dir / "config.yaml"
    assert cfg.exists()
    text = cfg.read_text(encoding="utf-8")
    assert "fim_prefix" in text  # 默认 FIM 模板已写入


def test_prepare_config_raises_on_bad_yaml(data_dir):
    from app.config import ConfigError

    (data_dir / "config.yaml").write_text("server:\n  port: [oops\n", encoding="utf-8")
    with pytest.raises(ConfigError):
        launcher.prepare_config()


def test_notify_does_not_raise(monkeypatch):
    monkeypatch.setenv("FIM2CHAT_NO_DIALOG", "1")
    launcher.notify("标题", "内容")  # 非交互环境应静默
