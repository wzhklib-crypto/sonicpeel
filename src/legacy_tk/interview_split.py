#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
访谈分轨 · 一条命令跑完整链路
=================================================
输入一段访谈视频/音频，输出：
  说话人1_人声.wav   每个说话人一条独立人声轨（非自己说话处静音）
  说话人2_人声.wav
  背景音乐.wav       三轨分离里的「伴奏（配乐）」
  音效.wav           三轨分离里的「音效」
  说话人时间轴.json   谁在几分几秒说话

思路：两条已有能力串联
  1) 三轨分离（Demucs+Bandit，在 sfx-separator-pkg/.venv）：人声 / 伴奏 / 音效
  2) 人声轨按说话人分人（CAM+++KMeans，在 .venv-diarize）

两个虚拟环境不同，所以用子进程分别调用。

用法：
  python interview_split.py <输入视频或音频> [输出目录] [--speakers N]
默认输出目录 interview_out，默认 2 位说话人。
"""
import argparse
import shutil
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent
SEP_PY = ROOT / "sfx-separator-pkg" / ".venv" / "bin" / "python"
SEP_SCRIPT = ROOT / "sfx-separator-pkg" / "separate.py"
DIA_PY = ROOT / ".venv-diarize" / "bin" / "python"
DIA_SCRIPT = ROOT / "diarize_split.py"


def run(cmd):
    print("[run]", " ".join(str(c) for c in cmd), flush=True)
    r = subprocess.run([str(c) for c in cmd])
    if r.returncode != 0:
        raise SystemExit(f"命令失败，退出码 {r.returncode}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("input", help="访谈视频或音频文件")
    ap.add_argument("outdir", nargs="?", default="interview_out", help="输出目录")
    ap.add_argument("--speakers", type=int, default=2, help="说话人数（默认 2）")
    args = ap.parse_args()

    inp = Path(args.input).resolve()
    if not inp.exists():
        raise SystemExit(f"输入文件不存在：{inp}")
    out = Path(args.outdir).resolve()
    out.mkdir(parents=True, exist_ok=True)
    stems = out / "_stems"
    stems.mkdir(exist_ok=True)

    print("[1/3] 三轨分离：人声 / 伴奏（配乐） / 音效 ...", flush=True)
    run([SEP_PY, SEP_SCRIPT, inp, stems, "--device", "cpu"])

    vocal = stems / f"{inp.stem}_人声.wav"
    if not vocal.exists():
        raise SystemExit(f"没找到人声轨：{vocal}")

    print("[2/3] 人声轨按说话人分人 ...", flush=True)
    spk_dir = out / "_speakers"
    spk_dir.mkdir(exist_ok=True)
    run([DIA_PY, DIA_SCRIPT, vocal, spk_dir, "--speakers", str(args.speakers)])

    print("[3/3] 整理成交付文件 ...", flush=True)
    acc = next(stems.glob(f"{inp.stem}_伴奏*.wav"), None)
    if acc:
        shutil.copy(acc, out / "背景音乐.wav")
    eff = stems / f"{inp.stem}_音效.wav"
    if eff.exists():
        shutil.copy(eff, out / "音效.wav")
    for w in sorted(spk_dir.glob("说话人*.wav")):
        shutil.copy(w, out / f"{w.stem}_人声.wav")
    tl = spk_dir / "时间轴.json"
    if tl.exists():
        shutil.copy(tl, out / "说话人时间轴.json")

    # 清掉中间产物目录名前的下划线，避免用户混淆 —— 直接保留在工作目录里便于排查
    print("\n完成，输出目录：", out)
    for p in sorted(out.iterdir()):
        if p.is_file() and p.suffix == ".wav":
            print("   ", p.name)


if __name__ == "__main__":
    main()
