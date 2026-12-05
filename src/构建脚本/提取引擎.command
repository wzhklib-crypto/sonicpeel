#!/bin/bash
# 把 SonicPeel 里打包好的引擎抽出来，供开发/命令行直接调用。
#
# 用法：双击本文件，或在终端 bash 本文件 [目标目录]
#   默认目标：~/SonicPeel-dev/engine
#
# 引擎来源优先级：
#   1. 同级的 01_装机包 里如果还留着 SonicPeel.app
#   2. 01_装机包 里的 SonicPeel-1.0.dmg（自动挂载）
#   3. /Applications/SonicPeel.app
#
# 抽出来之后可以直接跑后端（和 app 内跑的是同一套环境）：
#   ~/SonicPeel-dev/engine/py/demucs/bin/python3 \
#       ~/SonicPeel-dev/engine/app/separate.py 输入.mp4 输出目录 \
#       --stems vocals,accompaniment,effects --device cpu

set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
DEST="${1:-$HOME/SonicPeel-dev/engine}"
BASE="$HERE/../../.."          # 02_开发资料包/01_源码/构建脚本 → 备份根目录

APP=""
DMG=""
for p in "$HERE/../../../01_装机包（给别人用这份）/SonicPeel.app" \
         "/Applications/SonicPeel.app" \
         "$HOME/Applications/SonicPeel.app"; do
    if [ -x "$p/Contents/Resources/engine/py/demucs/bin/python3" ]; then APP="$p"; break; fi
done

if [ -z "$APP" ]; then
    for d in "$BASE"/*/SonicPeel-*.dmg "$BASE"/SonicPeel-*.dmg "$HERE"/../../../SonicPeel-*.dmg; do
        [ -f "$d" ] && { DMG="$d"; break; }
    done
fi

if [ -z "$APP" ] && [ -n "$DMG" ]; then
    echo "没有找到安装好的 app，改从镜像挂载：$DMG"
    MP="$(hdiutil attach -nobrowse -readonly "$DMG" | awk -F'\t' '/\/Volumes\//{print $NF; exit}')"
    if [ -n "$MP" ] && [ -x "$MP/SonicPeel.app/Contents/Resources/engine/py/demucs/bin/python3" ]; then
        APP="$MP/SonicPeel.app"
        MOUNTED="$MP"
        trap 'hdiutil detach "$MOUNTED" -quiet 2>/dev/null || true' EXIT
    fi
fi

if [ -z "$APP" ]; then
    echo "没找到 SonicPeel.app，也没找到安装镜像。"
    echo "请先双击 01_装机包 里的 dmg 把 app 装进「应用程序」，再运行本脚本。"
    read -n 1 -s -r -p "按任意键关闭…"; exit 1
fi

echo "来源：$APP"
echo "目标：$DEST"

if [ -d "$DEST" ]; then
    echo "目标已存在。要重新抽一份吗？会先删掉旧的。"
    read -r -p "输入 y 继续，其他键取消： " ans
    [ "$ans" = "y" ] || exit 0
    rm -rf "$DEST"
fi

mkdir -p "$(dirname "$DEST")"
echo "==> 复制中（约 2.8 GB，用 APFS 克隆，通常一两分钟）…"
ditto "$APP/Contents/Resources/engine" "$DEST"

echo "==> 校验"
"$DEST/py/demucs/bin/python3" -c "import torch, torchaudio; print('demucs 环境 OK, torch', torch.__version__)"
"$DEST/py/diarize/bin/python3" -c "import torch, sklearn, modelscope; print('diarize 环境 OK, sklearn', sklearn.__version__)"

echo
echo "完成。引擎在：$DEST"
du -sh "$DEST"
