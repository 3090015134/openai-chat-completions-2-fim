#!/usr/bin/env bash
# 构建 macOS 安装包：fim2chat.app → fim2chat-<版本>-<架构>.dmg
#
# 用法：
#   bash packaging/build_macos.sh              # 默认 arm64
#   F2C_ARCH=x86_64 bash packaging/build_macos.sh
#   F2C_ARCH=universal2 bash packaging/build_macos.sh
#
# 前置：uv pip install -e ".[build]"
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

ARCH="${F2C_ARCH:-arm64}"
VERSION="$(.venv/bin/python -c 'import tomllib,pathlib;print(tomllib.loads(pathlib.Path("pyproject.toml").read_text())["project"]["version"])')"
DIST="$ROOT/dist"
APP="$DIST/fim2chat.app"
DMG="$DIST/fim2chat-${VERSION}-${ARCH}.dmg"

if [[ "$(uname -s)" != "Darwin" ]]; then
  echo "错误：.dmg 只能在 macOS 上构建" >&2
  exit 1
fi

echo "==> 清理旧产物"
rm -rf "$DIST" "$ROOT/build"

echo "==> PyInstaller build (arch=$ARCH version=$VERSION)"
F2C_ARCH="$ARCH" .venv/bin/pyinstaller packaging/fim2chat.spec \
  --noconfirm --distpath "$DIST" --workpath "$ROOT/build"

if [[ ! -d "$APP" ]]; then
  echo "错误：未生成 $APP" >&2
  exit 1
fi
# onedir 的裸目录与 .app 内容完全重复，只保留 .app
rm -rf "$DIST/fim2chat"

echo "==> ad-hoc sign (not notarized)"
# 先签内部二进制，再签整个 bundle；--deep 不保证子项顺序，故多次执行
codesign --force --sign - --timestamp=none "$APP/Contents/MacOS/fim2chat" >/dev/null 2>&1 || true
codesign --force --deep --sign - "$APP"
codesign --verify --deep --strict "$APP" && echo "    签名校验通过"

echo "==> 组装 DMG 内容"
STAGE="$ROOT/build/dmg"
rm -rf "$STAGE" && mkdir -p "$STAGE"
cp -R "$APP" "$STAGE/"
ln -s /Applications "$STAGE/Applications"
cat > "$STAGE/请先读我.txt" <<'TXT'
fim2chat —— FIM 转 chat/completions 本地代理

安装
  1. 把 fim2chat.app 拖进右侧 Applications 文件夹
  2. 首次打开：在「应用程序」里右键 fim2chat → 打开 → 再点「打开」
     （未做苹果公证，直接双击会被 Gatekeeper 拦截）

使用
  启动后会在浏览器自动打开管理页 http://127.0.0.1:8000/admin
  把 IDE 插件的 base_url 指向 http://127.0.0.1:8000/v1 即可
  重复双击不会起第二个实例，只会再次打开管理页
  退出：管理页右上角「停止服务」

配置文件
  ~/Library/Application Support/fim2chat/config.yaml
日志
  ~/Library/Application Support/fim2chat/logs/app.log
TXT

echo "==> 生成 DMG"
rm -f "$DMG"
hdiutil create \
  -volname "fim2chat $VERSION" \
  -srcfolder "$STAGE" \
  -fs HFS+ \
  -format UDZO \
  -imagekey zlib-level=9 \
  -ov \
  "$DMG" >/dev/null
hdiutil verify "$DMG" >/dev/null && echo "    DMG 校验通过"

echo
echo "完成："
echo "  APP: $APP"
echo "  DMG: $DMG  ($(du -h "$DMG" | cut -f1))"
shasum -a 256 "$DMG" | awk '{print "  SHA256: "$1}'
