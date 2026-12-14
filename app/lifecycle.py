"""进程内生命周期控制：让管理页能优雅停止 / 重启服务。

uvicorn 运行在后台线程时不会安装信号处理器，所以不能用发信号的方式停止，
必须直接置 Server.should_exit。
"""

from __future__ import annotations

from typing import Any

_server: Any = None


def register_server(server: Any) -> None:
    global _server
    _server = server


def request_shutdown() -> bool:
    """请求优雅停止；返回是否已找到运行中的 server。"""
    if _server is None:
        return False
    _server.should_exit = True
    return True
