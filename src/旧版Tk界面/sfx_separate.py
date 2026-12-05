#!/usr/bin/env python3
"""
从视频/音频中分离出「音效」轨（speech / music / effects 三轨）。

模型: Bandit Plus (BSRNN, ZFTurbo Music-Source-Separation-Training, DnR v3)
权重: output/bandit_plus.chpt  (speech / music / effects, 44.1kHz)

依赖: torch / torchaudio / soundfile / numpy / spafe
      （librosa 与 pytorch_lightning 用轻量 shim 顶替，避免源码编译）

用法:
  python sfx_separate.py <输入视频或音频> <输出目录> [--stems speech,music,effects]
"""
from __future__ import annotations

import argparse
import sys
import types
from pathlib import Path

import numpy as np
import soundfile as sf
import torch
import torchaudio as ta

HERE = Path(__file__).resolve().parent
MODEL_CODE = HERE / "bandit_v1"


# --------------------------------------------------------------------- shims
def _install_shims() -> None:
    # librosa: bandsplit 只用 hz_to_midi / midi_to_hz 做频带切分
    if "librosa" not in sys.modules:
        m = types.ModuleType("librosa")
        m.hz_to_midi = lambda f: 12.0 * np.log2(np.maximum(np.asarray(f, float), 1e-12) / 440.0) + 69.0
        m.midi_to_hz = lambda n: 440.0 * np.power(2.0, (np.asarray(n, float) - 69.0) / 12.0)
        sys.modules["librosa"] = m

    # pytorch_lightning: 模型只是继承 LightningModule，推理时用不到任何功能
    if "pytorch_lightning" not in sys.modules:
        pl = types.ModuleType("pytorch_lightning")
        pl.LightningModule = torch.nn.Module
        sys.modules["pytorch_lightning"] = pl


# --------------------------------------------------------------------- model
def build_model(weights: Path, device: torch.device):
    _install_shims()
    if str(MODEL_CODE) not in sys.path:
        sys.path.insert(0, str(MODEL_CODE))
    from models.bandit.core.model import MultiMaskMultiSourceBandSplitRNNSimple

    model = MultiMaskMultiSourceBandSplitRNNSimple(
        in_channel=1,
        stems=["speech", "music", "effects"],
        band_specs="musical",
        fs=44100,
        require_no_overlap=False,
        require_no_gap=True,
        normalize_channel_independently=False,
        treat_channel_as_feature=True,
        n_sqm_modules=8,
        emb_dim=128,
        rnn_dim=256,
        bidirectional=True,
        rnn_type="GRU",
        mlp_dim=512,
        hidden_activation="Tanh",
        hidden_activation_kwargs=None,
        complex_mask=True,
        n_fft=2048,
        win_length=2048,
        hop_length=512,
        window_fn="hann_window",
        wkwargs=None,
        power=None,
        center=True,
        normalized=True,
        pad_mode="constant",
        onesided=True,
        n_bands=64,
        use_freq_weights=True,
    )

    state = torch.load(weights, map_location="cpu", weights_only=False)
    if isinstance(state, dict) and "state_dict" in state:
        state = state["state_dict"]

    missing, unexpected = model.load_state_dict(state, strict=False)
    if missing:
        raise RuntimeError(f"权重缺键 {len(missing)}: {missing[:6]}")
    if unexpected:
        print(f"[warn] 权重多余键 {len(unexpected)}: {unexpected[:4]}")

    return model.float().to(device).eval()


# --------------------------------------------------------------------- audio
def load_audio(path: Path, sr: int) -> torch.Tensor:
    wav, orig_sr = ta.load(str(path), normalize=True)
    if orig_sr != sr:
        wav = ta.functional.resample(wav, orig_sr, sr)
    if wav.shape[0] == 1:
        wav = wav.repeat(2, 1)
    elif wav.shape[0] > 2:
        wav = wav[:2]
    return wav.float()


@torch.inference_mode()
def demix(model, mix: torch.Tensor, device, chunk_size: int = 264600,
          num_overlap: int = 4, batch_size: int = 1):
    stems = list(model.stems)
    n_stems = len(stems)
    fade = chunk_size // 10
    step = chunk_size // num_overlap
    border = chunk_size - step

    x = mix
    length_init = x.shape[-1]
    if length_init > 2 * border and border > 0:
        x = torch.nn.functional.pad(x, (border, border), mode="reflect")

    window = torch.ones(chunk_size)
    window[:fade] = torch.linspace(0, 1, fade)
    window[-fade:] = torch.linspace(1, 0, fade)

    result = torch.zeros((n_stems,) + x.shape, dtype=torch.float32)
    counter = torch.zeros((n_stems,) + x.shape, dtype=torch.float32)

    i, buf, locs = 0, [], []
    total = x.shape[1]
    while i < total:
        part = x[:, i:i + chunk_size]
        clen = part.shape[-1]
        mode = "reflect" if clen > chunk_size // 2 else "constant"
        part = torch.nn.functional.pad(part, (0, chunk_size - clen), mode=mode, value=0)
        buf.append(part)
        locs.append((i, clen))
        i += step

        if len(buf) >= batch_size or i >= total:
            arr = torch.stack(buf, dim=0).to(device)
            out = model(arr).cpu()
            is_final = i >= total
            for j, (s, ln) in enumerate(locs):
                w = window.clone()
                if s == 0:
                    w[:fade] = 1
                if is_final and j == len(locs) - 1:
                    w[-fade:] = 1
                result[..., s:s + ln] += out[j, ..., :ln] * w[..., :ln]
                counter[..., s:s + ln] += w[..., :ln]
            buf.clear()
            locs.clear()
            print(f"  ..{min(i, total)}/{total}", flush=True)

    result = result / counter.clamp(min=1e-8)
    if length_init > 2 * border and border > 0:
        result = result[..., border:-border]
    return {stem: result[k] for k, stem in enumerate(stems)}


def peak_normalize(x: torch.Tensor, target_db: float = -1.0) -> torch.Tensor:
    peak = x.abs().max().item()
    if peak < 1e-9:
        return x
    return x * (10 ** (target_db / 20.0) / peak)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("input", type=Path)
    ap.add_argument("outdir", type=Path)
    ap.add_argument("--weights", type=Path, default=HERE / "output" / "bandit_plus.chpt")
    ap.add_argument("--stems", default="effects")
    ap.add_argument("--sr", type=int, default=44100)
    ap.add_argument("--device", default="cpu")
    args = ap.parse_args()
    if not args.input.exists():
        raise SystemExit(f"输入不存在: {args.input}")
    args.outdir.mkdir(parents=True, exist_ok=True)
    device = torch.device(args.device)

    print(f"[1/3] 加载模型 -> {device}")
    model = build_model(args.weights, device)

    print(f"[2/3] 读取音频: {args.input.name}")
    mix = load_audio(args.input, args.sr)
    print(f"      {mix.shape[1] / args.sr:.2f}s / {mix.shape[0]}ch / {args.sr}Hz")

    print("[3/3] 分离中")
    stems = demix(model, mix.to(device), device)

    want = {s.strip() for s in args.stems.split(",") if s.strip()}
    stats = []
    for name, audio in stems.items():
        arr = audio.transpose(0, 1).numpy()
        peak = float(np.abs(arr).max())
        rms = float(np.sqrt((arr ** 2).mean()))
        stats.append((name, peak, rms))
        if name in want:
            out = peak_normalize(audio).transpose(0, 1).numpy()
            path = args.outdir / f"{args.input.stem}__{name}.wav"
            sf.write(str(path), out, args.sr, subtype="PCM_24")
            print(f"  [写出] {path}  peak={peak:.4f} rms={rms:.5f}")
    for name, peak, rms in stats:
        if name not in want:
            print(f"  [丢弃] {name}  peak={peak:.4f} rms={rms:.5f}")

    print("完成。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
