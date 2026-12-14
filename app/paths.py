"""统一可写路径定位。

打包成桌面程序后，安装目录通常只读（Windows 的 Program Files、macOS 的 .app），
所有可变数据（配置、日志、采集数据）都必须落到用户目录。
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

APP_NAME = "fim2chat"


def is_frozen() -> bool:
    """是否运行在 PyInstaller 打包产物中。"""
    return bool(getattr(sys, "frozen", False))


def bundle_dir() -> Path:
    """内置只读资源目录（打包后是 sys._MEIPASS，否则是仓库根目录）。"""
    if is_frozen():
        return Path(getattr(sys, "_MEIPASS"))
    return Path(__file__).resolve().parent.parent


def user_data_dir() -> Path:
    """用户数据目录，按平台约定。

    显式支持 FIM2CHAT_HOME 覆盖（测试/便携安装用）；macOS 上 ``Path.home()``
    不跟随 HOME 环境变量，所以隔离测试必须靠这个变量。
    """
    override = os.environ.get("FIM2CHAT_HOME")
    if override:
        return Path(os.path.expanduser(override))
    if sys.platform == "win32":
        base = os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
        return Path(base) / APP_NAME
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / APP_NAME
    base = os.environ.get("XDG_DATA_HOME") or str(Path.home() / ".local" / "share")
    return Path(base) / APP_NAME


def config_path() -> Path:
    return user_data_dir() / "config.yaml"


def logs_dir() -> Path:
    return user_data_dir() / "logs"


def instance_lock_path() -> Path:
    return user_data_dir() / "instance.lock"


def expand_path(raw: str | os.PathLike[str]) -> Path:
    """展开 ~ 与环境变量；相对路径相对用户数据目录解析。"""
    text = os.path.expandvars(os.path.expanduser(str(raw)))
    path = Path(text)
    if not path.is_absolute():
        path = user_data_dir() / path
    return path


def ensure_dirs() -> None:
    user_data_dir().mkdir(parents=True, exist_ok=True)
    logs_dir().mkdir(parents=True, exist_ok=True)
