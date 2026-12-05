#!/usr/bin/env python3
"""
ffmpeg 自动安装工具。

检测 Mac 芯片架构（含 Rosetta 转译判断），下载对应的静态 ffmpeg 到包内
bin/ffmpeg，之后所有功能优先使用包内 ffmpeg——无需 Homebrew、无需管理员权限。

命令行直接运行本文件即可安装：python ffmpeg_setup.py
"""
from __future__ import annotations

import gzip
import os
import platform
import shutil
import subprocess
import urllib.request
from pathlib import Path

PKG = Path(__file__).resolve().parent
BIN = PKG / "bin"

# eugeneware/ffmpeg-static 发布的 macOS 静态二进制（gzip 压缩）
RELEASE_BASE = "https://github.com/eugeneware/ffmpeg-static/releases/download/b6.1.1"
URLS = {
    "arm64": f"{RELEASE_BASE}/ffmpeg-darwin-arm64.gz",
    "x86_64": f"{RELEASE_BASE}/ffmpeg-darwin-x64.gz",
}


def mac_arch() -> str:
    """真实 CPU 架构。Apple Silicon 上即使 Python 跑在 Rosetta 里也返回 arm64。"""
    try:
        out = subprocess.run(["sysctl", "-n", "sysctl.proc_translated"],
                             capture_output=True, text=True, timeout=5)
        if out.stdout.strip() == "1":
            return "arm64"  # Rosetta 转译运行，说明真实架构是 Apple Silicon
    except Exception:
        pass
    m = platform.machine().lower()
    if m == "arm64":
        return "arm64"
    return "x86_64"


def _works(p: Path) -> bool:
    """验证 ffmpeg 能真正运行（防止架构不匹配，如 Intel 版拷到未装 Rosetta 的 M 系列上）。"""
    try:
        r = subprocess.run([str(p), "-version"], capture_output=True, timeout=20)
        return r.returncode == 0
    except Exception:
        return False


def bundled_ffmpeg() -> Path | None:
    p = BIN / "ffmpeg"
    if p.exists() and os.access(p, os.X_OK) and _works(p):
        return p
    return None


def find_ffmpeg() -> str | None:
    """优先包内 ffmpeg（须验证可运行），其次系统 PATH。返回可执行文件路径或 None。"""
    b = bundled_ffmpeg()
    if b:
        return str(b)
    return shutil.which("ffmpeg")


def install(progress=None) -> Path:
    """下载并安装 ffmpeg 到包内 bin/。progress(got_bytes, total_bytes) 可选。"""
    b = bundled_ffmpeg()
    if b:
        return b
    # 已有但跑不了的旧文件（架构不匹配），先清掉再下本机架构的
    stale = BIN / "ffmpeg"
    if stale.exists():
        stale.unlink()

    arch = mac_arch()
    url = URLS.get(arch)
    if not url:
        raise RuntimeError(f"不支持的架构：{arch}")

    BIN.mkdir(parents=True, exist_ok=True)
    gz_tmp = BIN / "ffmpeg.gz.part"
    out_tmp = BIN / "ffmpeg.tmp"

    req = urllib.request.Request(url, headers={"User-Agent": "sfx-separator/1.0"})
    with urllib.request.urlopen(req, timeout=120) as r, open(gz_tmp, "wb") as f:
        total = int(r.headers.get("Content-Length") or 0)
        got = 0
        while True:
            chunk = r.read(1 << 16)
            if not chunk:
                break
            f.write(chunk)
            got += len(chunk)
            if progress and total:
                progress(got, total)

    with gzip.open(gz_tmp, "rb") as zin, open(out_tmp, "wb") as zout:
        shutil.copyfileobj(zin, zout)

    out = BIN / "ffmpeg"
    os.replace(out_tmp, out)
    os.chmod(out, 0o755)
    gz_tmp.unlink(missing_ok=True)

    # 验证可运行
    ver = subprocess.run([str(out), "-version"], capture_output=True, text=True, timeout=30)
    if ver.returncode != 0:
        raise RuntimeError(f"下载的 ffmpeg 无法运行：{ver.stderr[:200]}")
    return out


def main() -> int:
    if bundled_ffmpeg():
        print(f"已安装：{bundled_ffmpeg()}")
        return 0
    arch = mac_arch()
    print(f"检测到架构 {arch}，开始下载 ffmpeg（约 20-25MB）…")
    last = [0]

    def cb(got: int, total: int) -> None:
        pct = 100 * got // total
        if pct != last[0]:
            last[0] = pct
            print(f"\r  下载进度 {pct}%（{got/1e6:.0f}/{total/1e6:.0f}MB）", end="", flush=True)

    path = install(cb)
    print(f"\n安装完成：{path}")
    print(subprocess.run([str(path), "-version"], capture_output=True,
                         text=True).stdout.splitlines()[0])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
