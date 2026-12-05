#!/bin/bash
# 编译 SonicPeel 主程序并重新签名。
# 用法：bash build_app.command /path/to/工作区
#   工作区里应有 app/main.swift 与 SonicPeel.app 骨架（Contents/Info.plist、Resources/）

set -euo pipefail
ROOT="${1:-$(pwd)}"
SRC="$ROOT/app/main.swift"
APP="$ROOT/SonicPeel.app"

[ -f "$SRC" ] || { echo "找不到 $SRC"; exit 1; }
[ -d "$APP" ] || { echo "找不到 $APP"; exit 1; }

echo "==> 编译"
swiftc -O "$SRC" -o "$APP/Contents/MacOS/SonicPeel"

echo "==> 清隔离标记 + 临时签名"
xattr -dr com.apple.quarantine "$APP" 2>/dev/null || true
codesign --force --deep -s - "$APP"

echo "==> 校验"
codesign -v "$APP" && echo "签名 OK"
du -sh "$APP"
echo
echo "完成。运行：open \"$APP\""
