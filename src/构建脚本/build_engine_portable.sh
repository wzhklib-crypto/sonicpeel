#!/bin/bash
# 重建 SonicPeel.app 内嵌引擎（Python 运行时 + 依赖 + 模型）
#
# 用法：
#   bash build_engine_portable.sh /path/to/工作区
#   （工作区里应有 sfx-separator-pkg/.venv、.venv-diarize、diarize_split.py、3D-Speaker、SonicPeel.app）
#
# 依赖：两份 Python 3.11 venv 已经装好、modelscope 模型已下载到 ~/.cache/modelscope。
# 说明：本脚本是原 tools/build_engine.sh 的可移植版，唯一区别是不再写死 /Users/imacpro-12/...

set -euo pipefail

ROOT="${1:-$(pwd)}"
APP="$ROOT/SonicPeel.app/Contents/Resources/engine"
DEMUC_VENV="$ROOT/sfx-separator-pkg/.venv"
DIA_VENV="$ROOT/.venv-diarize"
PKG="$ROOT/sfx-separator-pkg"

# Python 运行时来源：优先工作区里的 .python311，其次从现有 app 里取，最后用 uv 的默认位置
if [ -d "$ROOT/.python311" ]; then
    PYSRC="$ROOT/.python311"
elif [ -x "$APP/py/demucs/bin/python3" ]; then
    PYSRC="$APP/py/demucs"
elif [ -d "$HOME/.local/share/uv/python/cpython-3.11.17-macos-x86_64-none" ]; then
    PYSRC="$HOME/.local/share/uv/python/cpython-3.11.17-macos-x86_64-none"
else
    echo "找不到 Python 3.11 运行时，请把 python-build-standalone 放到 $ROOT/.python311"; exit 1
fi

echo "工作区：$ROOT"
echo "运行时：$PYSRC"

echo "==> 清理旧引擎"
rm -rf "$APP"
mkdir -p "$APP/app" "$APP/py" "$APP/cache"

echo "==> 复制 Python 运行时 x2（APFS 克隆，省空间）"
cp -Rc "$PYSRC" "$APP/py/demucs"
cp -Rc "$PYSRC" "$APP/py/diarize"

echo "==> 复制依赖"
cp -Rc "$DEMUC_VENV/lib/python3.11/site-packages/." "$APP/py/demucs/lib/python3.11/site-packages/"
cp -Rc "$DIA_VENV/lib/python3.11/site-packages/." "$APP/py/diarize/lib/python3.11/site-packages/"

echo "==> 复制后端脚本与随包模型"
cp -c "$PKG/separate.py" "$PKG/ffmpeg_setup.py" "$APP/app/"
cp -c "$ROOT/diarize_split.py" "$APP/app/"
cp -Rc "$PKG/bandit_v1" "$APP/app/"
cp -Rc "$PKG/models" "$APP/app/"
cp -Rc "$PKG/hub" "$APP/app/"
cp -Rc "$PKG/bin" "$APP/app/"
cp -Rc "$ROOT/3D-Speaker" "$APP/app/"
chmod +x "$APP/app/bin/ffmpeg"

echo "==> 复制 modelscope 模型缓存（CAM++ 声纹 + FSMN-VAD）"
rm -rf "$APP/cache/modelscope"
mkdir -p "$APP/cache/modelscope"
cp -Rc "$HOME/.cache/modelscope/models" "$APP/cache/modelscope/" 2>/dev/null || true
cp -Rc "$HOME/.cache/modelscope/hub"    "$APP/cache/modelscope/" 2>/dev/null || true

echo "==> 瘦身"
rm -rf "$APP/py"/*/lib/python3.11/site-packages/torch/test 2>/dev/null || true
find "$APP" -name "__pycache__" -type d -prune -exec rm -rf {} + 2>/dev/null || true
find "$APP" -name ".DS_Store" -delete 2>/dev/null || true
rm -rf "$APP/app/3D-Speaker/.git" 2>/dev/null || true

echo "==> 完成"
du -sh "$APP" "$APP/py/demucs" "$APP/py/diarize" "$APP/app" "$APP/cache"
echo
echo "下一步：bash build_app.command $ROOT   （重新编译并签名）"
