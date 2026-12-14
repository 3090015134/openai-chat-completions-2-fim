"""桌面启动器：双击 → 后台静默起服务 → 自动打开管理页。

设计要点：
- 无终端窗口（打包时 --windowed），所有异常写日志 + 原生对话框
- 单实例：instance.lock 记 {pid, port}，二次双击只唤起浏览器
- 端口占用自动顺延
"""

from __future__ import annotations

import json
import logging
import os
import socket
import sys
import threading
import time
import webbrowser
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any

from app import paths
from app.config import ConfigError, load_settings, write_example_config

log = logging.getLogger("fim2chat.launcher")

PORT_CANDIDATES = 12  # 8000..8011
HEALTH_TIMEOUT_S = 15.0


# ── 日志 ────────────────────────────────────────────────────
def setup_file_logging() -> None:
    paths.ensure_dirs()
    handler = RotatingFileHandler(
        paths.logs_dir() / "app.log",
        maxBytes=2 * 1024 * 1024,
        backupCount=3,
        encoding="utf-8",
    )
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    root = logging.getLogger()
    root.addHandler(handler)
    if root.level > logging.INFO:
        root.setLevel(logging.INFO)


# ── 原生对话框 ──────────────────────────────────────────────
def notify(title: str, message: str, *, error: bool = False) -> None:
    """跨平台原生提示；失败则静默，绝不因提示本身崩溃。"""
    if os.environ.get("FIM2CHAT_NO_DIALOG"):
        print(f"[{title}] {message}", file=sys.stderr)
        return
    try:
        if sys.platform == "win32":
            import ctypes

            icon = 0x10 if error else 0x40
            ctypes.windll.user32.MessageBoxW(0, message, title, icon)
            return
        if sys.platform == "darwin":
            import subprocess

            # AppleScript 字符串只认 \\ 与 \" 两种转义，不能用 json.dumps
            def qs(text: str) -> str:
                return '"' + text.replace("\\", "\\\\").replace('"', '\\"') + '"'

            script = (
                f"display dialog {qs(message)} with title {qs(title)} "
                'buttons {"好"} default button 1'
            )
            if error:
                script += " with icon stop"
            subprocess.run(["osascript", "-e", script], check=False, timeout=60, capture_output=True)
            return
        print(f"[{title}] {message}", file=sys.stderr)
    except Exception:  # pragma: no cover
        pass


# ── 单实例 ──────────────────────────────────────────────────
def read_lock() -> dict[str, Any] | None:
    lock = paths.instance_lock_path()
    if not lock.exists():
        return None
    try:
        data = json.loads(lock.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except (OSError, ValueError):
        return None


def write_lock(pid: int, port: int) -> None:
    paths.ensure_dirs()
    paths.instance_lock_path().write_text(
        json.dumps({"pid": pid, "port": port, "ts": time.time()}), encoding="utf-8"
    )


def clear_lock() -> None:
    try:
        paths.instance_lock_path().unlink(missing_ok=True)
    except OSError:
        pass


def pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    try:
        if sys.platform == "win32":
            import ctypes

            PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
            handle = ctypes.windll.kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
            if not handle:
                return False
            ctypes.windll.kernel32.CloseHandle(handle)
            return True
        os.kill(pid, 0)
        return True
    except (OSError, PermissionError, AttributeError):
        return False


def existing_instance() -> dict[str, Any] | None:
    """返回仍在运行且健康检查通过的实例信息。"""
    data = read_lock()
    if not data:
        return None
    pid = int(data.get("pid") or 0)
    port = int(data.get("port") or 0)
    if not (pid_alive(pid) and port):
        clear_lock()
        return None
    if not health_ok(port, timeout_s=2.0):
        return None
    return data


# ── 端口与健康 ──────────────────────────────────────────────
def port_free(host: str, port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            sock.bind((host, port))
            return True
        except OSError:
            return False


def pick_port(host: str, preferred: int) -> int:
    for offset in range(PORT_CANDIDATES):
        candidate = preferred + offset
        if candidate > 65535:
            break
        if port_free(host, candidate):
            return candidate
    raise RuntimeError(f"端口 {preferred}..{preferred + PORT_CANDIDATES - 1} 全部被占用")


def health_ok(port: int, timeout_s: float = HEALTH_TIMEOUT_S) -> bool:
    import urllib.error
    import urllib.request

    deadline = time.monotonic() + timeout_s
    url = f"http://127.0.0.1:{port}/health"
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=1.5) as resp:
                if resp.status == 200:
                    return True
        except (urllib.error.URLError, OSError, ValueError):
            time.sleep(0.25)
    return False


# ── 主流程 ──────────────────────────────────────────────────
def _run_server(host: str, port: int) -> None:
    import uvicorn

    from app import lifecycle
    from app.main import create_app

    settings = load_settings()
    server = uvicorn.Server(
        uvicorn.Config(
            create_app(settings),
            host=host,
            port=port,
            log_config=None,
            access_log=False,
            lifespan="on",
        )
    )
    lifecycle.register_server(server)
    server.run()


def prepare_config() -> None:
    """首次启动生成默认配置，并把配置错误提前暴露（带行号）。"""
    cfg_path = paths.config_path()
    if not cfg_path.exists():
        write_example_config(cfg_path)
        log.info("已生成默认配置：%s", cfg_path)
    load_settings()


def wait_for_previous(timeout_s: float = 15.0) -> None:
    """管理页重启时，新进程要等旧进程释放端口与 lock。"""
    raw = os.environ.pop("FIM2CHAT_RESTART_FROM", "")
    old_pid = int(raw) if raw.isdigit() else 0
    if not old_pid:
        return
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        if not pid_alive(old_pid):
            break
        time.sleep(0.1)
    clear_lock()
    log.info("重启：旧进程 %s 已退出", old_pid)


def main() -> int:
    setup_file_logging()
    restarting = bool(os.environ.get("FIM2CHAT_RESTART_FROM"))
    try:
        paths.ensure_dirs()
        prepare_config()
        settings = load_settings()
    except ConfigError as exc:
        log.error("配置错误：%s", exc)
        notify("fim2chat 启动失败", f"配置文件有误：\n{exc}\n\n文件：{paths.config_path()}", error=True)
        return 2
    except Exception as exc:  # pragma: no cover
        log.exception("初始化失败")
        notify("fim2chat 启动失败", f"初始化失败：{exc}\n\n日志：{paths.logs_dir() / 'app.log'}", error=True)
        return 2

    host = settings.server.host
    preferred = settings.server.port

    if restarting:
        # 重启路径：旧实例还在跑，不能走单实例分支
        wait_for_previous()

    # 已有实例且健康 → 只唤起浏览器
    running = existing_instance()
    if running and settings.app.single_instance and not restarting:
        url = f"http://127.0.0.1:{running['port']}/admin"
        log.info("检测到运行中的实例 (%s)，打开 %s", running["pid"], url)
        if settings.app.open_browser:
            webbrowser.open(url)
        else:
            notify("fim2chat", f"服务已在运行：{url}")
        return 0

    try:
        port = pick_port(host, preferred)
    except RuntimeError as exc:
        log.error("%s", exc)
        notify("fim2chat 启动失败", str(exc), error=True)
        return 3

    if port != preferred:
        log.warning("端口 %s 被占用，改用 %s", preferred, port)

    if settings.app.single_instance:
        write_lock(os.getpid(), port)

    thread = threading.Thread(target=_run_server, args=(host, port), name="uvicorn", daemon=True)
    thread.start()

    url = f"http://127.0.0.1:{port}/admin"
    if not health_ok(port):
        log.error("服务在 %ss 内未就绪", HEALTH_TIMEOUT_S)
        notify(
            "fim2chat 启动失败",
            f"服务未能正常启动。\n\n日志：{paths.logs_dir() / 'app.log'}",
            error=True,
        )
        clear_lock()
        return 4

    log.info("服务就绪：%s", url)
    if restarting:
        log.info("重启完成，跳过自动开页")
    elif settings.app.open_browser:
        webbrowser.open(url)
    else:
        notify("fim2chat 已启动", f"控制台：{url}")

    try:
        while thread.is_alive():
            thread.join(timeout=1.0)
    except KeyboardInterrupt:
        log.info("收到中断信号，正在退出")
    finally:
        clear_lock()
    return 0


def _excepthook(exc_type, exc_value, exc_tb) -> None:
    """窗口模式下未捕获异常没有终端可见，必须落 crash.log。"""
    import traceback

    text = "".join(traceback.format_exception(exc_type, exc_value, exc_tb))
    log.error("未捕获异常：\n%s", text)
    try:
        paths.ensure_dirs()
        (paths.logs_dir() / "crash.log").write_text(text, encoding="utf-8")
    except OSError:
        pass
    notify("fim2chat 发生错误", f"程序异常退出，详情见：\n{paths.logs_dir() / 'crash.log'}", error=True)


if __name__ == "__main__":
    sys.excepthook = _excepthook
    raise SystemExit(main())
