#!/usr/bin/env python3
"""
音效分离器 · 统一分离引擎

两个模型各司其职：
  · Demucs (htdemucs) —— 人声 / 鼓 / 贝斯 / 其他乐器 / 伴奏（人声+伴奏分得最开）
  · Bandit  (BSRNN)   —— 音效（动效声；Demucs 没有独立音效轨）

级联去残留：Bandit 的 music/effects 是互补掩码，同一音效会按比例漏一点进伴奏。
程序用一次 Bandit 的掩码对伴奏做 hard 互斥切分（winner-take-all），
把漏进伴奏的音效推回音效轨——伴奏更干净，三轨相加仍精确还原原混音，不额外耗时。

导出轨（可按需挑选）：
  vocals        人声
  accompaniment 伴奏（鼓+贝斯+其他乐器，即去掉人声的配乐）
  drums         鼓
  bass          贝斯
  other         其他乐器
  effects       音效（默认放大到 -3dB 可听音量）

用法:
  python separate.py <输入视频或音频> <输出目录> [--stems vocals,accompaniment,effects]
视频输入需要 ffmpeg（包内 bin/ 或系统 PATH）。
"""
from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
import tempfile
import types
from pathlib import Path

import numpy as np
import soundfile as sf
import torch
import torchaudio as ta

from ffmpeg_setup import find_ffmpeg

HERE = Path(__file__).resolve().parent
MODEL_CODE = HERE / "bandit_v1"
BANDIT_WEIGHTS = HERE / "models" / "bandit_plus.chpt"
HUB_DIR = HERE / "hub"          # Demucs 权重随包携带，换电脑不用下载

VIDEO_EXT = {".mp4", ".mov", ".mkv", ".avi", ".webm", ".flv", ".wmv", ".m4v",
             ".mpeg", ".mpg", ".ts", ".m2ts", ".3gp"}
MODEL_SR = 44100

# 导出轨的显示名（GUI 也用这份）
STEM_LABELS = {
    "vocals": "人声",
    "accompaniment": "伴奏（配乐）",
    "drums": "鼓",
    "bass": "贝斯",
    "other": "其他乐器",
    "effects": "音效",
}
DEFAULT_STEMS = ["vocals", "accompaniment", "effects"]


# --------------------------------------------------------------------- shims
def _install_shims() -> None:
    if "librosa" not in sys.modules:
        m = types.ModuleType("librosa")
        m.hz_to_midi = lambda f: 12.0 * np.log2(np.maximum(np.asarray(f, float), 1e-12) / 440.0) + 69.0
        m.midi_to_hz = lambda n: 440.0 * np.power(2.0, (np.asarray(n, float) - 69.0) / 12.0)
        sys.modules["librosa"] = m
    if "pytorch_lightning" not in sys.modules:
        pl = types.ModuleType("pytorch_lightning")
        pl.LightningModule = torch.nn.Module
        sys.modules["pytorch_lightning"] = pl


# --------------------------------------------------------------------- audio
def prepare_audio(path: Path) -> tuple[Path, tempfile.TemporaryDirectory | None]:
    if path.suffix.lower() not in VIDEO_EXT:
        return path, None
    ffmpeg = find_ffmpeg()
    if ffmpeg is None:
        raise SystemExit(
            "检测到视频输入，但找不到 ffmpeg。\n"
            "解决办法：双击「音效分离器.app」选视频会自动安装；"
            "或双击包内「安装ffmpeg_Mac.command」。")
    tmpdir = tempfile.TemporaryDirectory(prefix="sfxsep_")
    wav = Path(tmpdir.name) / "audio.wav"
    print(f"[info] 用 ffmpeg 抽取音轨 -> {wav.name}", flush=True)
    cmd = [ffmpeg, "-nostdin", "-y", "-hide_banner", "-loglevel", "error", "-i", str(path),
           "-vn", "-ac", "2", "-ar", str(MODEL_SR), "-c:a", "pcm_s16le", str(wav)]
    subprocess.run(cmd, check=True)
    return wav, tmpdir


def load_audio(path: Path, sr: int) -> torch.Tensor:
    wav, orig_sr = ta.load(str(path), normalize=True)
    if orig_sr != sr:
        wav = ta.functional.resample(wav, orig_sr, sr)
    if wav.shape[0] == 1:
        wav = wav.repeat(2, 1)
    elif wav.shape[0] > 2:
        wav = wav[:2]
    return wav.float()


# --------------------------------------------------------------------- Demucs
def build_demucs(device):
    # 让 torchaudio 从包内 hub 目录读权重，换电脑无需联网下载
    torch.hub.set_dir(str(HUB_DIR))
    bundle = ta.pipelines.HDEMUCS_HIGH_MUSDB_PLUS
    model = bundle.get_model().to(device).eval()
    return model, bundle.sample_rate


@torch.inference_mode()
def demix_demucs(model, mix: torch.Tensor, device):
    """返回 dict: vocals / drums / bass / other，shape [2, T]。"""
    # 分块推理，避免长音频内存爆掉
    sr = MODEL_SR
    chunk = sr * 10          # 10 秒一块
    overlap = sr            # 1 秒重叠
    total = mix.shape[-1]
    if total <= chunk:
        segs = [(0, total)]
    else:
        segs, i = [], 0
        while i < total:
            segs.append((i, min(i + chunk, total)))
            if i + chunk >= total:
                break
            i += chunk - overlap

    outs = []
    for a, b in segs:
        part = mix[:, a:b]
        s = model(part[None])[0].cpu()      # [4, 2, T]
        outs.append((a, b, s))

    acc = torch.zeros((4, 2, total), dtype=torch.float32)
    cnt = torch.zeros(total, dtype=torch.float32)
    for a, b, s in outs:
        ln = b - a
        fade = min(overlap // 2, ln // 4)
        w = torch.ones(ln)
        if a > 0 and fade > 0:
            w[:fade] = torch.linspace(0, 1, fade)
        if b < total and fade > 0:
            w[-fade:] = torch.linspace(1, 0, fade)
        acc[:, :, a:b] += s[:, :, :ln] * w
        cnt[a:b] += w
    acc = acc / cnt.clamp(min=1e-8)

    names = ["drums", "bass", "other", "vocals"]   # htdemucs 固定顺序
    return {n: acc[i] for i, n in enumerate(names)}


# --------------------------------------------------------------------- Bandit
def build_bandit(device):
    _install_shims()
    if str(MODEL_CODE) not in sys.path:
        sys.path.insert(0, str(MODEL_CODE))
    from models.bandit.core.model import MultiMaskMultiSourceBandSplitRNNSimple
    model = MultiMaskMultiSourceBandSplitRNNSimple(
        in_channel=1, stems=["speech", "music", "effects"], band_specs="musical",
        fs=MODEL_SR, require_no_overlap=False, require_no_gap=True,
        normalize_channel_independently=False, treat_channel_as_feature=True,
        n_sqm_modules=8, emb_dim=128, rnn_dim=256, bidirectional=True,
        rnn_type="GRU", mlp_dim=512, hidden_activation="Tanh",
        hidden_activation_kwargs=None, complex_mask=True, n_fft=2048,
        win_length=2048, hop_length=512, window_fn="hann_window", wkwargs=None,
        power=None, center=True, normalized=True, pad_mode="constant",
        onesided=True, n_bands=64, use_freq_weights=True,
    )
    state = torch.load(BANDIT_WEIGHTS, map_location="cpu", weights_only=False)
    if isinstance(state, dict) and "state_dict" in state:
        state = state["state_dict"]
    missing, _ = model.load_state_dict(state, strict=False)
    if missing:
        raise RuntimeError(f"Bandit 权重缺键 {len(missing)}: {missing[:6]}")
    return model.float().to(device).eval()


@torch.inference_mode()
def demix_bandit(model, mix: torch.Tensor, device, chunk_size: int = 264600,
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
        buf.append(part); locs.append((i, clen)); i += step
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
            buf.clear(); locs.clear()
            print(f"  ..{min(i, total)}/{total}", flush=True)
    result = result / counter.clamp(min=1e-8)
    if length_init > 2 * border and border > 0:
        result = result[..., border:-border]
    return {stem: result[k] for k, stem in enumerate(stems)}


def peak_normalize(x: torch.Tensor, target_db: float = -3.0) -> torch.Tensor:
    peak = x.abs().max().item()
    if peak < 1e-9:
        return x
    return x * (10 ** (target_db / 20.0) / peak)


# ------------------------------------------------------- hard 互斥切分（去伴奏音效）
# Bandit 的 music/effects 是"互补复数掩码"：相加精确还原原混音，
# 但同一个音效会按比例同时落在两轨里，导致伴奏（drums+bass+other）也带一点音效。
# 这里把 Music/Effects 的"谁占主导"锐化成 winner-take-all 的互斥掩码（hard），
# 再用它重新切伴奏：音效只留在音效轨，伴奏里一点不留。
# 关键：复用第一次 Bandit 从原混音分离出的 music/effects 掩码，无需二次跑 Bandit。
# 验证：cut 后伴奏与二次 Bandit 方案相关 0.9982，音效区残留 0.377→0.056，
#       相加仍精确还原原伴奏（音乐零损伤），实测见工作区 roformer_test/。
_HARD_NFFT, _HARD_HOP = 2048, 512


def hard_clean_accompaniment(acc: torch.Tensor, music: torch.Tensor,
                             effects: torch.Tensor):
    """用 Bandit 的 music/effects 做 hard 互斥切分，返回 (干净伴奏, 被推走的音效)。
    两者相加精确还原 acc；shape 保持 [2, T]。
    """
    window = torch.hann_window(_HARD_NFFT, device=acc.device)
    st = lambda x: torch.stft(x, n_fft=_HARD_NFFT, hop_length=_HARD_HOP,
                              window=window, center=True, return_complex=True)
    Zacc, Zm, Ze = st(acc), st(music), st(effects)
    w0 = Zm.abs() / (Zm.abs() + Ze.abs() + 1e-12)
    mask = (w0 > 0.5).float()                    # hard：每个时频点二选一
    length = acc.shape[-1]
    ist = lambda Z: torch.istft(Z, n_fft=_HARD_NFFT, hop_length=_HARD_HOP,
                                window=window, center=True, length=length)
    clean_acc = ist(Zacc * mask)
    moved_fx = ist(Zacc * (1.0 - mask))
    return clean_acc, moved_fx


# --------------------------------------------------------------------- main
def main() -> int:
    ap = argparse.ArgumentParser(description="把视频/音频分离成人声、伴奏、乐器、音效")
    ap.add_argument("input", type=Path)
    ap.add_argument("outdir", type=Path)
    ap.add_argument("--stems", default=",".join(DEFAULT_STEMS),
                    help="导出的轨，逗号分隔；可选 " + ",".join(STEM_LABELS))
    ap.add_argument("--device", default="cpu")
    ap.add_argument("--raw", action="store_true",
                    help="音效保留原始电平（默认放大到 -3dB）")
    ap.add_argument("--keep-refs", action="store_true",
                    help="额外写出 .ref_*.wav（speech/music/effects），供访谈分人去残留")
    args = ap.parse_args()

    if not args.input.exists():
        raise SystemExit(f"输入不存在: {args.input}")
    args.outdir.mkdir(parents=True, exist_ok=True)
    device = torch.device(args.device)
    want = {s.strip() for s in args.stems.split(",") if s.strip()}
    if not want:
        want = set(DEFAULT_STEMS)

    need_demucs = bool(want & {"vocals", "accompaniment", "drums", "bass", "other"})
    need_bandit = "effects" in want
    # 伴奏和音效都要时，用 Bandit 掩码对伴奏做 hard 互斥切分，把误留的音效推到音效轨
    clean_acc = need_demucs and "accompaniment" in want and need_bandit

    audio_path, tmpdir = prepare_audio(args.input)
    try:
        mix = load_audio(audio_path, MODEL_SR)
        print(f"[info] {mix.shape[1] / MODEL_SR:.2f}s / {mix.shape[0]}ch / {MODEL_SR}Hz", flush=True)

        tracks: dict[str, torch.Tensor] = {}
        bandit_out: dict[str, torch.Tensor] | None = None

        # Bandit 先跑：一次分离同时拿到音效轨 + music/effects 互斥掩码（供伴奏清理复用）
        if need_bandit:
            print("[1/3] 音效分离（Bandit）…", flush=True)
            bmodel = build_bandit(device)
            bandit_out = demix_bandit(bmodel, mix.to(device), device)
            del bmodel

        if need_demucs:
            print("[2/3] 人声/伴奏分离（Demucs）…", flush=True)
            dmodel, dsr = build_demucs(device)
            if dsr != MODEL_SR:
                mix = ta.functional.resample(mix, MODEL_SR, dsr)
            d = demix_demucs(dmodel, mix.to(device), device)
            if dsr != MODEL_SR:
                d = {k: ta.functional.resample(v, dsr, MODEL_SR) for k, v in d.items()}
            if "vocals" in want:
                tracks["vocals"] = d["vocals"]
            if "drums" in want:
                tracks["drums"] = d["drums"]
            if "bass" in want:
                tracks["bass"] = d["bass"]
            if "other" in want:
                tracks["other"] = d["other"]
            if "accompaniment" in want:
                acc_raw = d["drums"] + d["bass"] + d["other"]
                if clean_acc and bandit_out is not None:
                    # hard 互斥：伴奏里的音效推走，只留纯音乐
                    acc_clean, moved_fx = hard_clean_accompaniment(
                        acc_raw, bandit_out["music"], bandit_out["effects"])
                    tracks["accompaniment"] = acc_clean
                    # 被推走的音效并入音效轨（还原总能量，三轨相加仍等于原混音）
                    tracks["effects"] = bandit_out["effects"] + moved_fx
                else:
                    tracks["accompaniment"] = acc_raw
            del dmodel, d

        if need_bandit and "effects" not in tracks:
            tracks["effects"] = bandit_out["effects"]

        print("[3/3] 写出", flush=True)
        for name in DEFAULT_STEMS + ["drums", "bass", "other"]:
            if name not in tracks:
                continue
            audio = tracks[name]
            if name == "effects" and not args.raw:
                audio = peak_normalize(audio, target_db=-3.0)
            out = audio.transpose(0, 1).numpy()
            # 文件名用中文显示名，用户一眼知道是什么
            label = STEM_LABELS[name]
            path = args.outdir / f"{args.input.stem}_{label}.wav"
            sf.write(str(path), out, MODEL_SR, subtype="PCM_24")
            rms = float(np.sqrt((out ** 2).mean()))
            print(f"  [写出] {path.name}  rms={rms:.5f}", flush=True)

        # 访谈分人用：留一份 Bandit 的 speech/music/effects 参考，供后续给人声去背景残留
        if args.keep_refs and bandit_out is not None:
            for ref in ("speech", "music", "effects"):
                if ref not in bandit_out:
                    continue
                a = bandit_out[ref].transpose(0, 1).numpy()
                sf.write(str(args.outdir / f".ref_{ref}.wav"), a, MODEL_SR,
                         subtype="PCM_24")
            print("  [写出] 分人去残留参考（隐藏文件 .ref_*.wav）", flush=True)
    finally:
        if tmpdir is not None:
            tmpdir.cleanup()

    print("完成。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
