#!/bin/bash
# 把 Python 运行时 + 依赖 + 模型塞进 SonicPeel.app/Contents/Resources/engine
set -euo pipefail
ROOT="/Users/imacpro-12/WorkBuddy/2026-11-30-15-03-55"
APP="$ROOT/SonicPeel.app/Contents/Resources/engine"
PYSRC="/Users/imacpro-12/.local/share/uv/python/cpython-3.11.17-macos-x86_64-none"
DEMUC_VENV="$ROOT/sfx-separator-pkg/.venv"
DIA_VENV="$ROOT/.venv-diarize"
PKG="$ROOT/sfx-separator-pkg"

echo "==> 清理旧目录"
rm -rf "$APP"
mkdir -p "$APP/app" "$APP/py" "$APP/cache"

echo "==> 复制 Python 运行时 x2（APFS 克隆，省空间）"
cp -Rc "$PYSRC" "$APP/py/demucs"
cp -Rc "$PYSRC" "$APP/py/diarize"

echo "==> 复制依赖（demucs）"
cp -Rc "$DEMUC_VENV/lib/python3.11/site-packages/." "$APP/py/demucs/lib/python3.11/site-packages/"
echo "==> 复制依赖（diarize）"
cp -Rc "$DIA_VENV/lib/python3.11/site-packages/." "$APP/py/diarize/lib/python3.11/site-packages/"

echo "==> 复制后端脚本与随包模型"
cp -c "$PKG/separate.py" "$PKG/pro_separate.py" "$PKG/ffmpeg_setup.py" "$APP/app/"
cp -c "$ROOT/diarize_split.py" "$APP/app/"
cp -Rc "$PKG/bandit_v1" "$APP/app/"
cp -Rc "$PKG/models" "$APP/app/"
cp -Rc "$PKG/hub" "$APP/app/"
cp -Rc "$PKG/bin" "$APP/app/"
cp -Rc "$ROOT/3D-Speaker" "$APP/app/"
chmod +x "$APP/app/bin/ffmpeg"

echo "==> 复制 modelscope 模型缓存"
cp -Rc "$HOME/.cache/modelscope/." "$APP/cache/modelscope/"

echo "==> 清掉多余的东西"
rm -rf "$APP/py"/*/lib/python3.11/site-packages/torch/test 2>/dev/null || true
find "$APP" -name "__pycache__" -type d -prune -exec rm -rf {} + 2>/dev/null || true
find "$APP" -name ".DS_Store" -delete 2>/dev/null || true
rm -rf "$APP/app/3D-Speaker/.git" 2>/dev/null || true

echo "==> 就绪"
du -sh "$APP" "$APP/py/demucs" "$APP/py/diarize" "$APP/app" "$APP/cache"
