# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller 打包配置（onedir + macOS .app）。

- onedir：macOS .app 本就是目录，onefile 与 BUNDLE 不兼容（v7 会直接报错），
  且 onedir 冷启动远快于 onefile 的运行时解包。
- 目标架构：macOS arm64（Apple Silicon）。设 F2C_ARCH=universal2 可出通用包。
- uvicorn 的 loop/protocol/lifespan 全是运行时动态导入，必须写进 hiddenimports，
  否则打包后启动即崩（最高频坑）。
- Windows/Linux 产物为 dist/fim2chat/ 目录，双击其中的 fim2chat(.exe)。
"""

from pathlib import Path

import os
import sys

block_cipher = None
IS_MAC = sys.platform == "darwin"
# 默认 arm64；macOS 上出 Intel 包设 F2C_ARCH=x86_64，通用包设 universal2
TARGET_ARCH = os.environ.get("F2C_ARCH", "arm64" if sys.platform == "darwin" else None)
# spec 在 build 目录执行，路径以仓库根（本 spec 的上一级）为基准
ROOT = Path(SPECPATH).resolve().parent  # noqa: F821

uvicorn_hidden = [
    "uvicorn.logging",
    "uvicorn.loops",
    "uvicorn.loops.auto",
    "uvicorn.loops.asyncio",
    "uvicorn.protocols",
    "uvicorn.protocols.http",
    "uvicorn.protocols.http.auto",
    "uvicorn.protocols.http.h11_impl",
    "uvicorn.protocols.websockets",
    "uvicorn.protocols.websockets.auto",
    "uvicorn.protocols.websockets.websockets_impl",
    "uvicorn.lifespan",
    "uvicorn.lifespan.on",
    "uvicorn.lifespan.off",
]

a = Analysis(
    [str(ROOT / "app" / "launcher.py")],
    pathex=[str(ROOT)],
    binaries=[],
    datas=[(str(ROOT / "app" / "web"), "app/web")],
    hiddenimports=uvicorn_hidden,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["tkinter", "matplotlib", "numpy", "pandas"],
    noarchive=False,
)

pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="fim2chat",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,          # 无终端窗口
    disable_windowed_traceback=False,
    target_arch=TARGET_ARCH,
    codesign_identity=None,
    entitlements_file=None,
    icon=None,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="fim2chat",
)

if IS_MAC:
    app = BUNDLE(
        coll,
        name="fim2chat.app",
        icon=None,
        bundle_identifier="com.local.fim2chat",
        info_plist={
            "CFBundleShortVersionString": "0.1.0",
            "CFBundleVersion": "1",
            "CFBundleDisplayName": "fim2chat",
            "LSBackgroundOnly": "1",       # 不在 Dock 显示
            "NSHighResolutionCapable": "True",
            "LSUIElement": "1",
        },
    )
