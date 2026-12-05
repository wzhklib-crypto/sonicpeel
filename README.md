# SonicPeel

<p align="center">
  <img src="assets/demo.gif" alt="SonicPeel splitting one mixed waveform into vocals, accompaniment and effects" width="800">
</p>

**SonicPeel is an offline vocal remover and audio source separation tool for macOS.** It splits any song, video, or recording into **vocals, accompaniment (music), and sound effects** — fully on-device, with no upload. It also works as a local stem splitter and speaker diarization tool: interviews can be separated into one track per speaker. Think of it as a privacy-first, offline alternative to online vocal removers, stem splitters, and karaoke generators.

All AI inference runs locally — your audio never leaves the machine. Only sign-in and usage reporting require a network connection.

> **Note:** This repository contains source code and documentation only. The packaged `.app` / `.dmg` and model weights are **not** included. See [Model dependencies](#model-dependencies).

## Features

- **Three-stem separation** — one-click split into vocals, accompaniment (music), and sound effects (local stem splitter, no cloud)
- **Speaker diarization** — automatically detects speakers and exports one track per person (up to 4; overlapping speech from 2 speakers can be genuinely separated)
- **Dual engines**:
  - **Fast** (default): Demucs + Bandit + CAM++, ~7–8× realtime
  - **Pro**: BS-RoFormer 6-stem + Bandit + ERes2NetV2 + MossFormer2, ~12–15× realtime; can further split drums / bass / guitar / piano
- **Native glass UI** — Swift + AppKit, drag-and-drop; results land in a `_sfx` folder next to the source file
- **Offline & private** — AI vocal separation runs entirely on your Mac; audio is never uploaded
- **Team system** — sign-up / sign-in, cloud usage reporting, member disable / delete

## Use cases

- **Karaoke & instrumentals** — remove vocals from a song to get a clean backing / karaoke track
- **Podcast & interview editing** — isolate each speaker into their own track, even when two people talk at once
- **Video & film post-production** — extract sound effects or dialogue from mixed footage
- **Music production** — split stems (vocals, drums, bass, guitar, piano) for remixing and practice
- **Accessibility** — isolate vocals or instruments to practice along with a track

## Why SonicPeel?

| | SonicPeel | LALAL.ai | Moises | Ultimate Vocal Remover | Spleeter / Demucs CLI |
|---|---|---|---|---|---|
| **Runs fully offline** | Yes | No (cloud) | No (cloud) | Yes | Yes |
| **Audio uploaded to a server** | Never | Yes | Yes | No | No |
| **Free & open source (MIT)** | Yes | No (paid per minute) | No (free tier + subscription) | Yes (GPL) | Yes |
| **Graphical interface** | Native macOS app | Web | Web / app | Desktop app | No (command line) |
| **Chinese UI** | Yes | No | No | No | No |
| **One track per speaker** | Yes (up to 4) | No | No | No | No |
| **Overlapping speech separation** | Yes (2 speakers) | Limited | No | Via models | No |
| **Two speed/quality engines** | Yes (fast + pro) | No | No | Model choice only | No |
| **Team accounts / usage reporting** | Yes | Yes | Yes | No | No |

**In short:** online tools (LALAL.ai, Moises) require uploading your audio and charge per use — a problem for confidential interviews or internal material. Open-source alternatives (UVR, Spleeter/Demucs) run locally but are command-line or music-focused, with no per-speaker separation and no Chinese interface. SonicPeel is the offline, GUI, open-source option built for interview and video post-production workflows.

> Honest note: SonicPeel is macOS-only, CPU-based, and does not bundle model weights. If you need Windows, GPU batch processing, or CLI music stems, UVR or Demucs may fit better.

## Repository layout

```
src/
├── ui/          Swift/AppKit source: main.swift, auth.swift, Info.plist, etc.
├── backend/     Python scripts for separation, diarization, and Pro mode
├── server/      Zero-dependency Python backend + admin panel (SQLite)
├── build/       Scripts to compile, sign, and package the DMG
└── legacy_tk/   Early Tk prototype, kept for reference
docs/
└── ARCHITECTURE.md   Full architecture, pipeline, and design notes
src/server/
└── DEPLOYMENT.md     Team login + admin panel deployment guide
```

## Tech stack

| Component | Technology |
|---|---|
| UI | Swift 5 / AppKit / NSVisualEffectView |
| Vocals & accompaniment (Fast) | Demucs `HDEMUCS_HIGH_MUSDB_PLUS` |
| Vocals & accompaniment (Pro) | BS-RoFormer SW 6-stem ONNX |
| Sound effects | Bandit |
| Speaker embedding | CAM++ (Fast) / ERes2NetV2 (Pro) |
| Overlapping speech | MossFormer2_SS_16K |
| VAD | FSMN-VAD |
| Backend runtime | Python 3.11 / torch 2.2.2 / numpy 1.26.4 |
| Server | Python standard library + SQLite |

## Quick start (run the backend from source)

The backend scripts can run standalone, without the GUI:

```bash
# Three-stem separation
python3 src/backend/separate.py input.mp4 output_dir \
  --stems vocals,accompaniment,effects --device cpu

# Pro mode
python3 src/backend/pro_separate.py input.mp4 output_dir \
  --stems vocals,accompaniment,effects --device cpu
```

You need to prepare your own Python environment (torch 2.2.2, numpy 1.26.4, demucs, bandit, modelscope, etc.) and the corresponding model weights.

## Model dependencies

Model weights are large (several GB in total) and are not bundled in this repository. Follow the "Version manifest" section in [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) to download them and place them in the expected cache directories.

## Server deployment

The server is a single file with zero dependencies. See [src/server/DEPLOYMENT.md](src/server/DEPLOYMENT.md). **Before deploying, change the `admin_password` and server-address placeholders in `config.json`.**

## Known limitations

- macOS only; the UI is compiled for Intel x86_64 (Apple Silicon needs Rosetta)
- CPU inference; no batch queue
- Up to 4 speakers
- Only audio is exported — no video with vocals removed

## Keywords

offline vocal remover, AI vocal separator, audio source separation, stem splitter, stem separation, remove vocals from song, karaoke maker, instrumental generator, on-device audio processing, local audio separation, no-upload audio editor, macOS audio tool, speaker diarization, interview speaker separation, Demucs GUI, BS-RoFormer, Bandit, MossFormer2

## License

MIT — see [LICENSE](LICENSE).
