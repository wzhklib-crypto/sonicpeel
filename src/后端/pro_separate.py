#!/usr/bin/env python3
"""
SonicPeel 精修档 · 分离引擎（Pro）
=================================================
和快档（separate.py：Demucs+Bandit）并列的高质量路线，用当前开源 SOTA：
  · BS-RoFormer 6 轨（ONNX）—— 人声/伴奏分得最开，人声最干净（44.1k）
  · Bandit (BSRNN)         —— 音效轨（speech/music/effects 三分离）
  · 伴奏硬互斥清理          —— 把漏进伴奏的音效推回音效轨（复用 separate.py 的算法）

和快档的区别：
  快档 Demucs 人声 SDR ≈ 8.3dB；本档 BS-RoFormer ≈ 12dB，串音明显更少。
  代价：CPU 上慢 3~5 倍（1 分钟音频约 2.5~4 分钟）。

输出（与快档同名，GUI 无需改动）：
  {stem}_人声.wav / _伴奏（配乐）.wav / _音效.wav / _鼓.wav / _贝斯.wav / _其他.wav / _吉他.wav / _钢琴.wav

用法：
  python pro_separate.py <输入视频或音频> <输出目录> [--stems ...] [--raw] [--keep-refs]
"""
from __future__ import annotations

import argparse
import subprocess
import tempfile
from pathlib import Path

import numpy as np
import soundfile as sf
import torch
import torchaudio as ta
import onnxruntime as ort

from ffmpeg_setup import find_ffmpeg
import separate as base   # 复用 Bandit 推理 + 硬互斥清理 + 音频准备

HERE = Path(__file__).resolve().parent
ROFORMER = HERE / "models" / "bs_roformer_sw_6stem_fp16.onnx"

VIDEO_EXT = base.VIDEO_EXT
SR = 44100
CHUNK = 176400        # 4s
N_FFT, HOP, WIN = 2048, 512, 2048
OVERLAP_FRAC = 0.25
# BS-RoFormer-SW 6 轨模型固定输出顺序
RF_STEMS = ["bass", "drums", "other", "vocals", "guitar", "piano"]
CN = {"bass": "贝斯", "drums": "鼓", "other": "其他",
      "vocals": "人声", "guitar": "吉他", "piano": "钢琴"}


def _window():
    return torch.hann_window(WIN, periodic=True)


@torch.inference_mode()
def _stft(wav: torch.Tensor, win: torch.Tensor):
    spec = torch.stft(wav, n_fft=N_FFT, hop_length=HOP, win_length=WIN, window=win,
                      center=True, pad_mode="reflect", normalized=False,
                      onesided=True, return_complex=True)
    return spec.real.numpy().astype(np.float32), spec.imag.numpy().astype(np.float32)


@torch.inference_mode()
def _istft(real: np.ndarray, imag: np.ndarray, win: torch.Tensor, length: int):
    spec = torch.as_tensor(real) + 1j * torch.as_tensor(imag)
    ns, nc, f, t = spec.shape
    flat = spec.reshape(ns * nc, f, t)
    audio = torch.istft(flat, n_fft=N_FFT, hop_length=HOP, win_length=WIN, window=win,
                        center=True, normalized=False, onesided=True, length=length)
    return audio.reshape(ns, nc, length).numpy().astype(np.float32)


@torch.inference_mode()
def demix_roformer(mix: torch.Tensor, log=print):
    """mix: [2, T] @44.1k -> dict{stem: [2,T]}（6 轨）"""
    sess = ort.InferenceSession(str(ROFORMER), providers=["CPUExecutionProvider"],
                                sess_options=ort.SessionOptions())
    n = mix.shape[-1]
    win = _window()
    overlap = int(CHUNK * OVERLAP_FRAC)
    step = CHUNK - overlap
    nseg = max(1, int(np.ceil((n - overlap) / step)))
    acc = np.zeros((len(RF_STEMS), 2, n), dtype=np.float64)
    wsum = np.zeros(n, dtype=np.float64)
    fade_in = np.linspace(0, 1, overlap, endpoint=False).astype(np.float32)
    fade_out = np.linspace(1, 0, overlap, endpoint=False).astype(np.float32)

    for seg in range(nseg):
        start = seg * step
        length = min(CHUNK, n - start)
        part = mix[:, start:start + length]
        if length < CHUNK:
            part = torch.nn.functional.pad(part, (0, CHUNK - length))
        r, im = _stft(part, win)
        outs = sess.run(None, {"spec_real": r[None], "spec_imag": im[None]})
        if len(outs) == 2:
            orr, oim = outs[0], outs[1]
        else:
            o = outs[0]
            orr, oim = o[..., 0], o[..., 1]
        orr = np.asarray(orr, dtype=np.float32)
        oim = np.asarray(oim, dtype=np.float32)
        if orr.ndim == 5 and orr.shape[0] == 1:
            orr, oim = orr[0], oim[0]
        seg_audio = _istft(orr, oim, win, CHUNK)

        w = np.ones(length, dtype=np.float32)
        if seg > 0 and overlap > 0:
            w[:overlap] = fade_in[:overlap]
        if seg < nseg - 1 and overlap > 0:
            w[CHUNK - overlap:] = fade_out[:overlap]
        if length < CHUNK and seg < nseg - 1:
            tail = length - overlap
            w[:] = 1
            if seg > 0:
                w[:overlap] = fade_in[:overlap]
            w[tail:] = fade_out[:overlap]
        acc[:, :, start:start + length] += seg_audio[:, :, :length] * w[None, None, :]
        wsum[start:start + length] += w
        log(f"  ..{min((seg+1)*step, n)}/{n}")

    acc /= np.maximum(wsum[None, None, :], 1e-8)
    return {name: torch.from_numpy(acc[i]) for i, name in enumerate(RF_STEMS)}


def main() -> int:
    ap = argparse.ArgumentParser(description="SonicPeel 精修档：BS-RoFormer 6轨 + Bandit 音效")
    ap.add_argument("input", type=Path)
    ap.add_argument("outdir", type=Path)
    ap.add_argument("--stems", default=",".join(base.DEFAULT_STEMS))
    ap.add_argument("--device", default="cpu")
    ap.add_argument("--raw", action="store_true")
    ap.add_argument("--keep-refs", action="store_true")
    args = ap.parse_args()

    if not args.input.exists():
        raise SystemExit(f"输入不存在: {args.input}")
    args.outdir.mkdir(parents=True, exist_ok=True)
    device = torch.device(args.device)
    want = {s.strip() for s in args.stems.split(",") if s.strip()} or set(base.DEFAULT_STEMS)

    need_roformer = bool(want & {"vocals", "accompaniment", "drums", "bass", "other"})
    need_bandit = "effects" in want
    clean_acc = need_roformer and "accompaniment" in want and need_bandit

    audio_path, tmpdir = base.prepare_audio(args.input)
    try:
        mix = base.load_audio(audio_path, SR)
        print(f"[info] {mix.shape[1] / SR:.2f}s / {mix.shape[0]}ch / {SR}Hz（精修档）", flush=True)

        tracks: dict[str, torch.Tensor] = {}
        bandit_out = None

        if need_bandit:
            print("[1/3] 音效分离（Bandit）…", flush=True)
            bmodel = base.build_bandit(device)
            bandit_out = base.demix_bandit(bmodel, mix.to(device), device)
            del bmodel

        if need_roformer:
            print("[2/3] 人声/伴奏分离（BS-RoFormer 6 轨）…", flush=True)
            rf = demix_roformer(mix, log=print)
            # 中英映射到内部名
            m = {"vocals": "vocals", "drums": "drums", "bass": "bass",
                 "other": "other", "guitar": "guitar", "piano": "piano"}
            for key in ("vocals", "drums", "bass"):
                if key in want:
                    tracks[key] = rf[m[key]]
            if "other" in want:
                tracks["other"] = rf["other"]
            # 吉他/钢琴：只有 RoFormer 6 轨才有，快档没有
            if "guitar" in want:
                tracks["guitar"] = rf["guitar"]
            if "piano" in want:
                tracks["piano"] = rf["piano"]
            if "accompaniment" in want:
                acc_raw = rf["drums"] + rf["bass"] + rf["other"] + rf["guitar"] + rf["piano"]
                if clean_acc and bandit_out is not None:
                    acc_clean, moved_fx = base.hard_clean_accompaniment(
                        acc_raw, bandit_out["music"], bandit_out["effects"])
                    tracks["accompaniment"] = acc_clean
                    tracks["effects"] = bandit_out["effects"] + moved_fx
                else:
                    tracks["accompaniment"] = acc_raw
            del rf

        if need_bandit and "effects" not in tracks:
            tracks["effects"] = bandit_out["effects"]

        print("[3/3] 写出", flush=True)
        order = ["vocals", "accompaniment", "effects", "drums", "bass", "other", "guitar", "piano"]
        labels = dict(base.STEM_LABELS)
        labels.update({"guitar": "吉他", "piano": "钢琴"})
        for name in order:
            if name not in tracks:
                continue
            audio = tracks[name]
            if name == "effects" and not args.raw:
                audio = base.peak_normalize(audio, target_db=-3.0)
            out = audio.transpose(0, 1).numpy()
            path = args.outdir / f"{args.input.stem}_{labels[name]}.wav"
            sf.write(str(path), out, SR, subtype="PCM_24")
            rms = float(np.sqrt((out ** 2).mean()))
            print(f"  [写出] {path.name}  rms={rms:.5f}", flush=True)

        if args.keep_refs and bandit_out is not None:
            for ref in ("speech", "music", "effects"):
                if ref not in bandit_out:
                    continue
                a = bandit_out[ref].transpose(0, 1).numpy()
                sf.write(str(args.outdir / f".ref_{ref}.wav"), a, SR, subtype="PCM_24")
            print("  [写出] 分人去残留参考（隐藏文件 .ref_*.wav）", flush=True)
    finally:
        if tmpdir is not None:
            tmpdir.cleanup()

    print("完成。", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
