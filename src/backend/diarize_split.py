#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
说话人分离（访谈分人）· 后台验证脚本
=================================================
目标：输入一段「人声轨」(只有人说话、已去掉音乐/音效)，
      识别里面有几个人、各在什么时候说话，
      再按人切段拼接，导出「每人一个 wav」。

技术栈：阿里 3D-Speaker 的 CAM++ 说话人日志（中文优化、CPU 可跑、模型走 ModelScope）。
       diarization 只回答"谁在何时说话"，输出 [[开始秒, 结束秒, 说话人编号], ...]。
       本脚本在其上做切段拼接，得到每人独立音轨。

适用：访谈 / 会议等「轮流说话、很少重叠」场景。
      （若多人频繁抢话重叠，需要真正的声源分离模型，另说。）

用法：
  python diarize_split.py <输入wav> <输出目录> [--speakers N] [--min-gap 0.35]

  --speakers N  手动指定人数（如访谈 2 人）；不指定则自动估计。
  --min-gap     同一人相邻片段间隔小于该秒数就跨过静音连起来（默认 0.35）。
"""
import argparse
import os
import sys
import types
from pathlib import Path

import numpy as np
import soundfile as sf

HERE = Path(__file__).resolve().parent
SPK_DIR = HERE / "3D-Speaker"

# 3D-Speaker 的 infer_diarization.py 顶层 import pyannote.audio，但只有开
# overlap 检测才真正用。我们只做"谁在何时说话"，用 mock 绕开这个重依赖。
def _install_pyannote_stub():
    if "pyannote" in sys.modules:
        return
    pyannote = types.ModuleType("pyannote")
    audio = types.ModuleType("pyannote.audio")
    class _Missing:
        def __getattr__(self, name):
            raise RuntimeError("pyannote 仅在 --include-overlap 时需要；本脚本不启用该功能")
    audio.Inference = _Missing
    audio.Model = _Missing
    pyannote.audio = audio
    sys.modules["pyannote"] = pyannote
    sys.modules["pyannote.audio"] = audio

_install_pyannote_stub()


# 3D-Speaker 的 cluster.py 顶层硬 import umap/hdbscan（需 llvmlite 编译，
# 在 Intel Mac 上极易失败）。默认聚类是 spectral，根本不调用这俩，塞空模块绕开。
def _install_cluster_stub():
    for name in ("umap", "hdbscan"):
        if name not in sys.modules:
            m = types.ModuleType(name)
            m.UMAP = type("UMAP", (), {"__init__": lambda self, *a, **k: None})
            m.HDBSCAN = type("HDBSCAN", (), {"__init__": lambda self, *a, **k: None})
            sys.modules[name] = m


_install_cluster_stub()
sys.path.insert(0, str(SPK_DIR))

from speakerlab.bin.infer_diarization import Diarization3Dspeaker  # noqa: E402
import speakerlab.bin.infer_diarization as _idz  # noqa: E402


# ---------------------------------------------------------------- 声纹模型选择
# 快档用 CAM++（7.2M，最省）；精修档用 ERes2NetV2（17.8M，中文 EER 2.31%，抗噪更强）。
# ERes2NetV2 的架构参数是标准的，直接构造即可，不走 3D-Speaker 的 Config 字符串。
SV_MODE = os.environ.get("SONICPEEL_SV_MODEL", "campplus")


def _install_eres2netv2(cache_dir: str | None):
    """把 get_speaker_embedding_model 换成 ERes2NetV2。"""
    import torch
    from speakerlab.models.eres2net.ERes2NetV2 import ERes2NetV2
    from speakerlab.process.processor import FBank

    def _get(device=None, cache_dir_arg=None):
        cd = (cache_dir_arg or cache_dir
              or os.path.expanduser("~/.cache/modelscope/hub/models"))
        model_dir = os.path.join(cd, "iic", "speech_eres2netv2_sv_zh-cn_16k-common")
        ckpt = os.path.join(model_dir, "pretrained_eres2netv2.ckpt")
        if not ckpt or not os.path.isfile(ckpt):
            raise RuntimeError(f"ERes2NetV2 权重未找到: {ckpt}")
        feat = FBank(n_mels=80, sample_rate=16000, mean_nor=True)
        m = ERes2NetV2(feat_dim=80, embedding_size=192, m_channels=64,
                       baseWidth=26, scale=2, expansion=2)
        st = torch.load(ckpt, map_location="cpu")
        if isinstance(st, dict) and "state_dict" in st:
            st = st["state_dict"]
        missing, _ = m.load_state_dict(st, strict=False)
        if missing:
            raise RuntimeError(f"ERes2NetV2 权重缺键 {len(missing)}: {missing[:5]}")
        m.eval()
        if device is not None:
            m.to(device)
        return m, feat

    _idz.get_speaker_embedding_model = _get


# ---------------------------------------------------------------- MossFormer2
def _mossformer_ckpt_dir() -> str | None:
    """定位 MossFormer2_SS_16K 权重目录（包内优先，其次用户缓存）。"""
    cands = []
    ms = os.environ.get("MODELSCOPE_CACHE")
    if ms:
        cands.append(os.path.join(ms, "models", "alibabasglab--MossFormer2_SS_16K", "snapshots", "master"))
    sc = os.environ.get("SONICPEEL_MODEL_CACHE")   # <cache>/modelscope/hub/models
    if sc:
        root = os.path.dirname(os.path.dirname(os.path.dirname(sc)))  # -> <cache>/modelscope
        cands.append(os.path.join(root, "models", "alibabasglab--MossFormer2_SS_16K", "snapshots", "master"))
    cands.append(os.path.expanduser(
        "~/.cache/modelscope/models/alibabasglab--MossFormer2_SS_16K/snapshots/master"))
    for c in cands:
        if os.path.isfile(os.path.join(c, "last_best_checkpoint")):
            return c
    return None


def mossformer_separate(audio: np.ndarray, sr: int, log=print):
    """把一段（可能重叠的）人声拆成两人干净轨。返回 [np(T2)] * 2 @16k，失败返回 None。"""
    ck = _mossformer_ckpt_dir()
    if not ck:
        log("      [跳过] 未找到 MossFormer2 权重")
        return None
    import shutil
    import tempfile
    work = None
    prev = os.getcwd()
    try:
        import torch
        import torchaudio as ta
        from clearvoice import ClearVoice
        t = torch.from_numpy(audio.astype(np.float32))
        if t.ndim == 1:
            t = t[None, :]
        if sr != 16000:
            t = ta.functional.resample(t, sr, 16000)
        t16 = t.mean(0, keepdim=True)
        # clearvoice 只在 cwd/checkpoints/MossFormer2_SS_16K 找权重，建个临时工作目录软链过去
        work = tempfile.mkdtemp(prefix="moss_")
        ckdir = os.path.join(work, "checkpoints")
        os.makedirs(ckdir, exist_ok=True)
        os.symlink(ck, os.path.join(ckdir, "MossFormer2_SS_16K"))
        os.chdir(work)
        cv = ClearVoice(task="speech_separation", model_names=["MossFormer2_SS_16K"])
        out = np.asarray(cv(input_path=t16.numpy()), dtype=np.float32)
        if out.ndim == 3:      # (spk, 1, T)
            out = out[:, 0, :]
        elif out.ndim == 2:    # (spk, T) 或 (T, spk)
            if out.shape[0] > out.shape[1]:
                out = out.T
        return [out[i] for i in range(out.shape[0])]
    except Exception as e:
        log(f"      [跳过] MossFormer2 失败：{e}")
        return None
    finally:
        os.chdir(prev)
        if work:
            shutil.rmtree(work, ignore_errors=True)


def _assign_tracks_to_speakers(tracks, sr, segs, n_spk):
    """按各说话人时间段的能量，把 MossFormer2 的匿名轨对到说话人编号。"""
    scores = np.zeros((len(tracks), n_spk))
    for ti, aud in enumerate(tracks):
        n = len(aud)
        for st, ed, sp in segs:
            i0, i1 = max(0, int(st * sr)), min(n, int(ed * sr))
            if i1 > i0:
                scores[ti, sp] += float((aud[i0:i1] ** 2).sum())
    # 贪心分配，谁在哪位说话人时段能量高就归谁
    assign = {}
    used = set()
    for ti in range(len(tracks)):
        best, bestv = None, -1
        for sp in range(n_spk):
            if sp in used:
                continue
            if scores[ti, sp] > bestv:
                best, bestv = sp, scores[ti, sp]
        if best is not None:
            assign[ti] = best
            used.add(best)
    return assign



def _vote_frames(chunks, labels, total_samples, fs, hop_s=0.01):
    """把重叠 chunk 的说话人标签按帧投票，得到逐帧标签（-1=静音）。"""
    hop = max(1, int(hop_s * fs))
    nframes = total_samples // hop + 1
    nlab = int(labels.max()) + 1
    votes = np.zeros((nframes, nlab), dtype=np.int32)
    for (st, ed), lab in zip(chunks, labels):
        f0 = max(0, int(st * fs) // hop)
        f1 = min(nframes, int(ed * fs) // hop)
        if f1 > f0:
            votes[f0:f1, int(lab)] += 1
    present = votes.sum(1) > 0
    fl = votes.argmax(1).astype(int)
    fl[~present] = -1
    # 前向填充静音帧，让时间轴连续
    last = -1
    for i in range(nframes):
        if fl[i] >= 0:
            last = fl[i]
        elif last >= 0:
            fl[i] = last
    # 中值滤波去抖动
    from scipy.ndimage import median_filter
    fl = median_filter(fl, size=7, mode="nearest")
    return fl, hop


def _frames_to_segs(fl, hop, fs, min_dur=0.25):
    """逐帧标签 -> [[st, ed, spk], ...]，合并过短碎段。"""
    segs = []
    n = len(fl)
    i = 0
    while i < n:
        j = i
        while j < n and fl[j] == fl[i]:
            j += 1
        st, ed = i * hop / fs, j * hop / fs
        if ed - st >= min_dur:
            segs.append([st, ed, int(fl[i])])
        i = j
    # 合并相邻同标签
    merged = []
    for s in segs:
        if merged and merged[-1][2] == s[2] and s[0] - merged[-1][1] < 0.5:
            merged[-1][1] = s[1]
        else:
            merged.append(s)
    return merged


SPK_SAME_COS = 0.82        # 两簇中心余弦高于此值 → 判为同一个人（合并）
MIN_CLUSTER_RATIO = 0.08   # 小于总块数 8% 的簇视为噪声，不单独算一个人
MIN_SPK_SECONDS = 1.2      # 一位说话人总发言短于 1.2 秒，视为噪声并给主要说话人


def _auto_labels(emb):
    """自动判人数：KMeans 试 k=2..4，再用「簇中心余弦」把同一个人并回去。

    实测依据（同一批 chunk 的 CAM++ 声纹）：
        真实两人访谈  k=2 两簇中心余弦 ≈ 0.67  → 是两个不同的人
        同一个人 32s  k=2 两簇中心余弦 ≈ 0.90  → 其实是一个人，只是被硬切
    silhouette 在这个任务上几乎分不开（两人 0.112 / 单人 0.103），
    所以用人声纹的「像不像」作为判据，宁可保守判单人，也不硬拆出假人。
    """
    from sklearn.cluster import KMeans
    from sklearn.metrics import silhouette_score
    from sklearn.metrics.pairwise import cosine_similarity

    n = len(emb)
    best = None          # (score, labels, k)
    for k in range(2, min(5, n)):
        km = KMeans(n_clusters=k, n_init=10, random_state=0).fit(emb)
        centers = km.cluster_centers_

        # 1) 并查集：中心余弦过高的簇视为同一个人
        sim = cosine_similarity(centers)
        parent = list(range(k))

        def find(a):
            while parent[a] != a:
                parent[a] = parent[parent[a]]
                a = parent[a]
            return a

        for i in range(k):
            for j in range(i + 1, k):
                if sim[i][j] > SPK_SAME_COS:
                    ri, rj = find(i), find(j)
                    if ri != rj:
                        parent[rj] = ri
        merged = np.array([find(x) for x in km.labels_])
        uniq = {u: i for i, u in enumerate(sorted(set(merged.tolist())))}
        lab = np.array([uniq[x] for x in merged.tolist()])
        kk = len(uniq)
        if kk < 2:                     # 全被并成同一个人
            continue

        # 2) 剔除过小的簇（零星噪声块，不构成一个人）
        cnt = np.bincount(lab, minlength=kk)
        if (cnt / cnt.sum() >= MIN_CLUSTER_RATIO).sum() < 2:
            continue
        # 小簇直接并入最近的大簇
        big = [i for i in range(kk) if cnt[i] / cnt.sum() >= MIN_CLUSTER_RATIO]
        if len(big) < kk:
            for i in range(kk):
                if i in big:
                    continue
                j = max(big, key=lambda b: cosine_similarity(
                    centers[[b]], centers[[i]])[0, 0])
                lab[lab == i] = j
            remap = {u: i for i, u in enumerate(sorted(set(lab.tolist())))}
            lab = np.array([remap[x] for x in lab.tolist()])
            kk = len(remap)
            if kk < 2:
                continue

        # 3) 多个候选 k 里挑聚类质量最好的（并列时偏向更少人数：宁可保守）
        try:
            score = silhouette_score(emb, lab)
        except Exception:
            continue
        if best is None or score > best[0] + 0.05:
            best = (score, lab, kk)

    if best is None:
        return np.zeros(n, dtype=int), 1     # 判为单人
    return best[1], best[2]


def diarize(wav_path: str, speaker_num=None):
    """返回 [[start, end, speaker_id], ...]（按时间排序）。

    做法：3D-Speaker 的 VAD + CAM++ 提声纹，聚类改用 KMeans，
    并用「簇中心余弦」把同一个人并回去（绕开其自带 spectral 聚类把
    少数说话人当噪声过滤、以及短音频强行拆出假人的两个坑）。
    """
    from speakerlab.utils.fileio import load_audio
    from sklearn.cluster import KMeans

    # 打包态：模型随 app 走，给 3D-Speaker 一个本地缓存目录，它就完全不联网
    # 目录结构需为 <cache>/iic/<model_id>/{configuration.json,模型权重}
    model_cache = os.environ.get("SONICPEEL_MODEL_CACHE") or None
    if model_cache and not os.path.isdir(model_cache):
        model_cache = None
    # 精修档：在构造分人器之前把声纹换成 ERes2NetV2
    if SV_MODE == "eres2netv2":
        _install_eres2netv2(model_cache)
    p = Diarization3Dspeaker(device=None, speaker_num=speaker_num,
                             model_cache_dir=model_cache)
    wav = load_audio(wav_path, None, p.fs)
    total = wav.shape[1]
    if total < int(0.3 * p.fs):
        return []

    vad = p.do_vad(wav)
    if not vad:
        return []

    # 语音段内按 1.5s 窗 / 0.75s 步长切块（重叠，后面按帧投票消重叠）
    chunks = [c for (st, ed) in vad for c in p.chunk(st, ed)]
    if not chunks:
        return []
    emb = p.do_emb_extraction(chunks, wav)

    if len(chunks) < 2:
        return [[float(vad[0][0]), float(vad[0][1]), 0]]

    if speaker_num:
        labels = KMeans(n_clusters=min(speaker_num, len(chunks)),
                        n_init=10, random_state=0).fit_predict(emb)
    else:
        labels, _effective = _auto_labels(emb)

    fl, hop = _vote_frames(chunks, labels, total, p.fs)

    # 过短的说话人视为噪声：总发言不足 1.2 秒，并给发言最多的那位
    try:
        cnt = np.bincount(fl, minlength=int(fl.max()) + 1)
        if len(cnt) > 1:
            main = int(np.argmax(cnt))
            changed = False
            for s in range(len(cnt)):
                secs = cnt[s] * hop / p.fs          # hop 是采样点数，不是秒
                if s != main and secs < MIN_SPK_SECONDS:
                    fl[fl == s] = main
                    changed = True
            if changed:
                uniq = sorted(set(fl.tolist()))
                remap = {u: i for i, u in enumerate(uniq)}
                fl = np.array([remap[x] for x in fl.tolist()])
    except Exception:
        pass

    return _frames_to_segs(fl, hop, p.fs)


def merge_segments(segs, min_gap=0.35):
    """把同一说话人、间隔很小的片段跨静音合并，减少碎段。"""
    if not segs:
        return []
    by_spk = {}
    for st, ed, spk in segs:
        by_spk.setdefault(int(spk), []).append((float(st), float(ed)))
    merged = {}
    for spk, items in by_spk.items():
        items.sort()
        out = []
        for st, ed in items:
            if out and st - out[-1][1] <= min_gap:
                out[-1] = (out[-1][0], max(out[-1][1], ed))
            else:
                out.append((st, ed))
        merged[spk] = out
    return merged


def build_tracks(audio, sr, merged, total_dur, fade=0.02):
    """把每个人的片段填进独立音轨：自己说话处保留、其余静音。"""
    tracks = {}
    for spk, segs in merged.items():
        buf = np.zeros_like(audio)
        for st, ed in segs:
            i0 = max(0, int(st * sr))
            i1 = min(len(audio), int(ed * sr))
            if i1 <= i0:
                continue
            seg = audio[i0:i1].copy()
            n = len(seg)
            f = min(int(fade * sr), n // 2)
            if f > 1:
                ramp = np.linspace(0, 1, f)
                seg[:f] *= ramp
                seg[-f:] *= ramp[::-1]
            buf[i0:i1] = seg
        tracks[spk] = buf
    return tracks


def clean_vocal(audio, sr, ref_paths, power=2.0, floor=0.01):
    """用 Bandit 的 speech/music/effects 参考给人声轨去背景残留。

    原理：人声轨（Demucs vocals）在说话时会漏进一部分配乐/音效。
    用 Bandit 对同一段素材给出的 music、effects 估计做时频掩码，
    只在「speech 占优」的时频点保留人声，音乐/音效占优的点压掉。
    """
    try:
        import torch
    except Exception as e:
        print(f"      [跳过] 无法加载 torch：{e}")
        return audio

    def load(p):
        x, s = sf.read(str(p), dtype="float32", always_2d=True)
        x = x.mean(axis=1)
        if s != sr:
            import torchaudio
            x = torchaudio.functional.resample(
                torch.from_numpy(x), s, sr).numpy()
        n = min(len(x), len(audio))
        return x[:n]

    refs = [load(p) for p in ref_paths]
    n = min(len(audio), *(len(r) for r in refs))
    src = torch.from_numpy(audio[:n].copy())
    win = torch.hann_window(2048)
    kw = dict(n_fft=2048, hop_length=512, window=win, center=True)
    Zv = torch.stft(src, return_complex=True, **kw)
    mags = [torch.stft(torch.from_numpy(r[:n].copy()), return_complex=True, **kw).abs()
            for r in refs]
    sp, mu, ef = mags[0], mags[1], mags[2]
    up = sp.pow(power)
    g = up / (up + mu.pow(power) + ef.pow(power) + 1e-10)
    g = torch.clamp(g, min=floor)
    out = torch.istft(Zv * g, length=n, **kw).numpy()
    out = np.concatenate([out, audio[n:]]) if n < len(audio) else out
    before = float(np.sqrt((audio ** 2).mean()))
    after = float(np.sqrt((out ** 2).mean()))
    print(f"      去残留：rms {before:.4f} → {after:.4f}")
    return out.astype(np.float32)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("input", help="输入 wav（建议是人声轨，16k 单声道最佳）")
    ap.add_argument("outdir", help="输出目录")
    ap.add_argument("--speakers", type=int, default=None, help="手动指定说话人数")
    ap.add_argument("--min-gap", type=float, default=0.35, help="同一人相邻片段合并间隔(秒)")
    ap.add_argument("--refs-dir", default=None,
                    help="含 .ref_speech/.ref_music/.ref_effects.wav 的目录，给了就先给人声去背景残留")
    ap.add_argument("--mossformer", action="store_true",
                    help="精修档：2 人时用 MossFormer2 把重叠人声真分离（每人一条干净轨）")
    args = ap.parse_args()

    out = Path(args.outdir)
    out.mkdir(parents=True, exist_ok=True)

    print(f"[1/4] 读取音频：{args.input}")
    audio, sr = sf.read(args.input, dtype="float32", always_2d=True)
    audio = audio.mean(axis=1)  # 转单声道
    dur = len(audio) / sr
    print(f"      时长 {dur:.1f}s，采样率 {sr}Hz")

    # 去残留只用于导出的音轨；声纹日志仍用原始人声（掩码挖空的频段会让声纹漂移、误判人数）
    if args.refs_dir:
        rd = Path(args.refs_dir)
        refs = [rd / f".ref_{k}.wav" for k in ("speech", "music", "effects")]
        if all(p.exists() for p in refs):
            print("      [去残留] 用 Bandit 参考压掉说话时的配乐/音效…")
            audio = clean_vocal(audio, sr, refs)
            dur = len(audio) / sr
        else:
            print("      [去残留] 未找到参考文件，跳过")

    print(f"[2/4] 说话人日志（{'ERes2NetV2 精修' if SV_MODE == 'eres2netv2' else 'CAM++'} 中文模型）...")
    segs = diarize(args.input, args.speakers)
    if not segs:
        print("[错误] 没有检测到任何语音。")
        sys.exit(1)
    n_spk = max(int(s[2]) for s in segs) + 1
    print(f"      检测到 {n_spk} 位说话人，{len(segs)} 个语音片段")

    # 保存时间轴
    import json
    timeline = [{"start": round(float(s), 3), "end": round(float(e), 3),
                 "speaker": int(p)} for s, e, p in segs]
    (out / "时间轴.json").write_text(
        json.dumps(timeline, ensure_ascii=False, indent=2), encoding="utf-8")
    with open(out / "时间轴.rttm", "w", encoding="utf-8") as f:
        for s, e, p in segs:
            f.write(f"SPEAKER audio 0 {float(s):.3f} {float(e)-float(s):.3f} "
                    f"<NA> <NA> {int(p)} <NA> <NA>\n")

    print("[3/4] 按人切段拼接...")
    merged = merge_segments(segs, args.min_gap)

    # 精修档 2 人：用 MossFormer2 把重叠人声真正拆开，输出每人的干净音轨
    if args.mossformer and n_spk == 2:
        print("      [精修] MossFormer2 分离重叠人声…")
        mtracks = mossformer_separate(audio, sr, log=print)
        if mtracks and len(mtracks) >= 2:
            assign = _assign_tracks_to_speakers(mtracks[:2], 16000, segs, n_spk)
            by_spk = {}
            for ti, spk in assign.items():
                by_spk[spk] = mtracks[ti]
            if len(by_spk) == 2:
                tracks = {}
                for spk in range(n_spk):
                    if spk in by_spk:
                        aud16 = by_spk[spk]
                    else:
                        continue
                    # 16k -> 原采样率，保持与其它轨格式一致
                    import torch
                    import torchaudio as ta
                    t = torch.from_numpy(aud16.astype(np.float32)).unsqueeze(0)
                    if sr != 16000:
                        t = ta.functional.resample(t, 16000, sr)
                    tracks[spk] = t.squeeze(0).numpy()
                print("      [精修] 已按说话人拆成干净音轨（含重叠分离）")
            else:
                tracks = build_tracks(audio, sr, merged, dur)
        else:
            print("      [精修] 分离失败，回退到按时间段切分")
            tracks = build_tracks(audio, sr, merged, dur)
    else:
        tracks = build_tracks(audio, sr, merged, dur)

    print("[4/4] 导出每人音轨...")
    for spk in sorted(tracks):
        name = f"说话人{spk+1}.wav"
        sf.write(str(out / name), tracks[spk], sr)
        secs = sum(e - s for s, e in merged.get(spk, []))
        print(f"      {name}：说话 {secs:.1f}s")

    # 额外导出一份预览混音（各人不同声像，便于对照）
    print("完成。输出目录：", out)


if __name__ == "__main__":
    main()
