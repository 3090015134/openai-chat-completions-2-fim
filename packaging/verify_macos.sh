#!/usr/bin/env bash
# 校验已构建的 macOS 产物（在 build_macos.sh 之后跑）
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

ARCH="${F2C_ARCH:-arm64}"
VERSION="$(.venv/bin/python -c 'import tomllib,pathlib;print(tomllib.loads(pathlib.Path("pyproject.toml").read_text())["project"]["version"])')"
APP="dist/fim2chat.app"
DMG="dist/fim2chat-${VERSION}-${ARCH}.dmg"
fail=0

check() {
  local name="$1"; shift
  if "$@" >/dev/null 2>&1; then
    echo "  [OK]   $name"
  else
    echo "  [FAIL] $name"
    fail=1
  fi
}

echo "==> 产物存在性"
check "app bundle" test -d "$APP"
check "dmg 文件" test -f "$DMG"

echo "==> 架构"
got_arch="$(lipo -archs "$APP/Contents/MacOS/fim2chat" 2>/dev/null || echo none)"
if [[ "$got_arch" == "$ARCH" ]]; then
  echo "  [OK]   主程序架构 $got_arch"
else
  echo "  [FAIL] 主程序架构 $got_arch，期望 $ARCH"; fail=1
fi
py_bin="$(find "$APP/Contents/Frameworks/Python.framework/Versions" -maxdepth 2 -name Python -type f | head -1)"
if [[ -n "$py_bin" ]] && lipo -archs "$py_bin" 2>/dev/null | grep -qw "$ARCH"; then
  echo "  [OK]   内嵌 Python 架构 $(lipo -archs "$py_bin")"
else
  echo "  [FAIL] 内嵌 Python 架构不合预期（$py_bin）"; fail=1
fi

# 所有 Mach-O（含 .so）都必须是目标架构，避免混入 x86_64 依赖
bad_macho=0
while IFS= read -r -d '' f; do
  archs="$(lipo -archs "$f" 2>/dev/null || true)"
  [[ -z "$archs" ]] && continue
  if ! grep -qw "$ARCH" <<<"$archs"; then
    echo "  [FAIL] 架构不符：$f -> $archs"
    bad_macho=1
  fi
done < <(find "$APP" -type f \( -perm -u+x -o -name '*.so' \) -print0)
[[ $bad_macho == 0 ]] && echo "  [OK]   全部 Mach-O 均为 $ARCH"

echo "==> 静态资源"
check "管理页 html" test -f "$APP/Contents/Resources/app/web/admin.html"
check "Info.plist" test -f "$APP/Contents/Info.plist"

echo "==> 代码签名"
check "深入校验签名" codesign --verify --deep --strict "$APP"
# ad-hoc 签名不会有 designated requirement，只校验签名类型与 bundle id
# 注意：不能用 `codesign -dvv ... | grep -q`——grep -q 命中后会关闭管道，
# codesign 收到 SIGPIPE 返回非 0，在 set -o pipefail 下会被误判为失败。
sig_info="$(codesign -dvv "$APP" 2>&1 || true)"
if grep -q 'Signature=adhoc' <<<"$sig_info"; then
  echo "  [OK]   ad-hoc 签名"
else
  echo "  [FAIL] 签名类型不是 adhoc"; fail=1
fi
if grep -q 'Identifier=com.local.fim2chat' <<<"$sig_info"; then
  echo "  [OK]   bundle id"
else
  echo "  [FAIL] bundle id 不对"; fail=1
fi

echo "==> DMG 完整性"
tmpmnt="$(mktemp -d)"
if hdiutil attach "$DMG" -nobrowse -readonly -mountpoint "$tmpmnt" >/dev/null 2>&1; then
  check "内含 fim2chat.app" test -d "$tmpmnt/fim2chat.app"
  check "Applications 符号链接" test -L "$tmpmnt/Applications"
  check "说明文件" test -f "$tmpmnt/请先读我.txt"
  hdiutil detach "$tmpmnt" -force >/dev/null 2>&1 || true
else
  echo "  [FAIL] DMG 无法挂载"; fail=1
fi
rmdir "$tmpmnt" 2>/dev/null || true

echo "==> 冒烟启动（隔离 HOME，端口 8899）"
SMOKE="$(mktemp -d)"
mkdir -p "$SMOKE/Library/Application Support/fim2chat"
cat > "$SMOKE/Library/Application Support/fim2chat/config.yaml" <<'YAML'
server:
  host: 127.0.0.1
  port: 8899
app:
  open_browser: false
  single_instance: true
YAML
HOME="$SMOKE" FIM2CHAT_NO_DIALOG=1 "$APP/Contents/MacOS/fim2chat" >/dev/null 2>&1 &
smoke_pid=$!
ok=0
for _ in $(seq 1 40); do
  if curl -s -m 1 http://127.0.0.1:8899/health >/dev/null 2>&1; then ok=1; break; fi
  sleep 0.5
done
if [[ $ok == 1 ]]; then
  echo "  [OK]   /health 就绪"
  if curl -s -m 3 -o /dev/null -w '%{http_code}' http://127.0.0.1:8899/admin | grep -q 200; then
    echo "  [OK]   /admin 可访问"
  else
    echo "  [FAIL] /admin 不可访问"; fail=1
  fi
  curl -s -X POST http://127.0.0.1:8899/admin/api/shutdown >/dev/null 2>&1 || true
  sleep 2
  if curl -s -m 1 http://127.0.0.1:8899/health >/dev/null 2>&1; then
    echo "  [FAIL] 停止后端口仍在响应"; fail=1
    kill "$smoke_pid" 2>/dev/null || true
  else
    echo "  [OK]   停止后进程已退出"
  fi
else
  echo "  [FAIL] 冒烟启动超时"; fail=1
  kill "$smoke_pid" 2>/dev/null || true
fi
rm -rf "$SMOKE"

echo
if [[ $fail == 0 ]]; then
  echo "全部检查通过。可分发文件：$DMG"
  shasum -a 256 "$DMG"
else
  echo "存在失败项，请先修复再分发。" >&2
  exit 1
fi
