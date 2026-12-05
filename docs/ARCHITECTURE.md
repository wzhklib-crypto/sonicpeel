# SonicPeel architecture & implementation notes

> Last updated: evening of 2026-12-02 · Version 1.2 (added Fast / Pro dual engines)
> This document is written for the next developer (or the next AI) picking up the project. Read it once and you will know what this thing is, how to run it, and where the traps are.

---

## 0. In one sentence

SonicPeel is a **macOS audio stem-separation utility**: it splits video/audio into **vocals / accompaniment / sound effects**, and can further split interviews into one track per speaker. The UI is a genuine Swift + AppKit glass window, and **all Python environments and models are bundled inside the app**. **Since v1.1 there is a team login gate**: the app requires sign-in on launch, usage is reported to a cloud backend, and admins can see who is using it and disable/delete members. **Since v1.2 there are two engines**: Fast (Demucs + Bandit + CAM++, default) and Pro (BS-RoFormer 6-stem + Bandit + ERes2NetV2 + MossFormer2, with cleaner separation and genuine splitting of overlapping speech from two people). Audio separation runs entirely on-device; audio is never uploaded.

---

## ⭐ Dual-engine quick reference (the most important v1.2 change)

| | Fast (default) | Pro |
|---|---|---|
| Script | `separate.py` | `pro_separate.py` |
| Vocals/accompaniment | Demucs `HDEMUCS_HIGH_MUSDB_PLUS` | BS-RoFormer SW 6-stem ONNX (fp16, 353 MB) |
| Sound effects | Bandit | Bandit (same weights) |
| Accompaniment cleanliness | hard mutually-exclusive split | hard split + 6-stem summation |
| Sub-stems | none | drums / bass / other / guitar / piano |
| Speaker embedding | CAM++ | ERes2NetV2 (zh-cn 16k, EER 2.31%) |
| Overlapping speech | cannot split (time-sliced) | MossFormer2_SS_16K genuine separation (2 speakers only) |
| Measured on 6s clip | ~2 min | 1m25s (3 stems) + 34s (diarization) |
| UI toggle | `modeSeg.selectedSegment == 0` | `== 1`, `pendingPro` decides the script |

Key environment variables: for Pro diarization Swift passes `SONICPEEL_SV_MODEL=eres2netv2` and `--mossformer`; `pro_separate.py`'s `--stems` only accepts internal English names.

---

## ⭐ Login-system quick reference (the most important v1.1 change)

**Server**: Alibaba Cloud ECS `YOUR_SERVER_IP` (Ubuntu 22.04), backend on port `8899`.
- Backend script: source at `src/server/server.py` (single pure-stdlib Python file + SQLite, zero pip dependencies)
- Server deployment path: `/opt/sonicpeel-server/`; systemd service name `sonicpeel` (starts on boot)
- Admin panel: `http://YOUR_SERVER_IP:8899/` (admin login)
- **Admin password**: `CHANGE_ME_ADMIN_PASSWORD` (in `config.json` and server `/opt/sonicpeel-server/config.json`; change it)
- Client reads server address from inside the app bundle: `Contents/Resources/server.txt` (currently a hard-coded public address)

**Common ops commands** (after SSH into the server):
```bash
systemctl status sonicpeel          # service status
systemctl restart sonicpeel         # restart
curl http://127.0.0.1:8899/api/health   # local health check (GET! not POST)
journalctl -u sonicpeel -n 30        # view logs
```

**Client login module**: `src/ui/auth.swift` (standalone file; compile it together with main.swift)
```bash
swiftc -O -framework AppKit -framework Foundation app/main.swift app/auth.swift -o SonicPeel
```
- Critical startup trap: `bootstrap()` must be triggered with `DispatchQueue.main.asyncAfter(0.1)` *after* `app.run()`, otherwise the login window does not show.
- Three validation paths: no login state → login window / valid token → main UI / disabled → bounce back to login window.
- On successful separation, `wrapUp` reports a usage event; when offline it caches to `pending_events.json` and uploads when reconnected.
- Login state is stored at `~/Library/Application Support/SonicPeel/auth.json`.

**Deployment traps learned the hard way**:
1. The Alibaba Cloud web terminal defaults to "Agent mode"; switch to "Shell" for commands to actually run.
2. The server has no unzip; `apt install unzip` pops an interactive purple dialog and hangs → use `python3 -c "import zipfile;..."` instead.
3. Files were uploaded to `/` instead of `/root` → locate with `find / -iname "*sonicpeel*.zip"`.
4. During debugging, sed changed the port to 8898, causing connection failures → confirm `config.json` says 8899.
5. **Most critical**: the security group needs a manual inbound rule (Allow / Custom TCP / 8899 / 8899 / 0.0.0.0/0). Changing only the server is useless; public traffic cannot get in.
6. `health` is a GET endpoint; POST returns `{"ok":false,"error":"Not found"}` — that is normal, don't misjudge it as a crashed service.

---

## 1. What the two packages are

```
SonicPeel_handover_backup_2026-12-02/
├── 01_installer_package/ (give this to end users)
│   ├── SonicPeel-1.1.dmg          986 MB image (contains a 2.8 GB self-contained app with login)
│   ├── user_guide.txt             for end users: install, login, usage, troubleshooting
│   └── first_open_fix.command     clears quarantine flag + launch (fixes "damaged" warning)
│
└── 02_dev_package/ (kept by the developer)
    ├── 00_read_me_handover.md      <- what you are reading (original Chinese)
    ├── 01_source/
    │   ├── ui/main.swift          entire main program (~1000 lines, AppKit)
    │   ├── ui/auth.swift          ★v1.1 login/register/token validation/offline re-upload module
    │   ├── ui/server.txt          ★v1.1 client server address (public IP)
    │   ├── server/server.py       ★v1.1 cloud backend (register/login/report/admin APIs, zero deps)
    │   ├── server/admin.html      ★v1.1 admin panel web page
    │   ├── server/deploy.sh       ★v1.1 one-click deploy script (systemd daemon)
    │   ├── server/config.json     ★v1.1 backend config (port 8899 / admin password)
    │   ├── server/DEPLOYMENT.md   ★v1.1 full deployment walkthrough
    │   ├── ui/Info.plist          app config (name, icon, accepted document types)
    │   ├── ui/gen_glass_bg.py     script to generate the glass background image
    │   ├── ui/glass_bg*.png       glass background assets
    │   ├── ui/sonicpeel_icon.jpg  original icon image
    │   ├── backend/separate.py    main 3-stem separation script (Demucs + Bandit)
    │   ├── backend/diarize_split.py main speaker-splitting script (3D-Speaker + KMeans)
    │   ├── backend/ffmpeg_setup.py ffmpeg discovery/setup
    │   ├── build/build_engine.sh          original packaging script (hardcoded paths, local only)
    │   ├── build/build_engine_portable.sh portable version (use this on a new machine)
    │   ├── build/build_app.command        compile + sign
    │   └── legacy_tk/             first Tk UI (sonicpeel.py, etc.), kept for reference
    ├── 02_conversations_and_memory/
    │   ├── full_conversation.jsonl raw conversation from 11-30 to 12-02 (20 MB)
    │   ├── conversation_summary.md human-readable: what/why/traps
    │   ├── daily_memory/          daily work logs (the most faithful process record)
    │   └── global_memory.md       cross-project user preferences
    ├── 03_assets_and_screenshots/ UI evolution screenshots, final renders
    ├── 04_environment_and_deps/
    │   ├── model_manifest.md
    │   ├── pip_demucs.txt / pip_diarize.txt
    │   └── 3D-Speaker/            speaker model library source (2.5 MB, no .git)
    └── 05_test_assets/
        ├── interview_test.mp4     58s real interview (two people, main validation asset)
        └── e2e_clip.mp4           12s clip (quick smoke test)
```

---

## 2. Architecture

```
┌──────────────────────────────────────────────┐
│  SonicPeel.app  (Swift / AppKit)             │
│  · NSVisualEffectView glass window           │
│  · drag&drop / file picker · stem toggles    │
│  · speaker options                           │
│  · progress parsing · result table ·         │
│    preview (afplay) · logs                   │
└───────────────┬──────────────────────────────┘
                │ Process() child, captures stdout
                │ stdin → /dev/null (important!)
    ┌───────────┴────────────┐
    │                        │
┌───▼─────────────────┐  ┌───▼──────────────────┐
│ py/demucs/python3   │  │ py/diarize/python3   │
│ separate.py         │  │ diarize_split.py     │
│ · Demucs HDEMUCS    │  │ · FSMN-VAD cut       │
│   → vocals          │  │ · CAM++ embedding    │
│ · Bandit            │  │ · KMeans clustering  │
│   → speech/music/fx │  │ · cut&concat by      │
│ · hard-exclusive    │  │   cluster + export   │
│   3-stem split      │  │ · Wiener de-residual │
└─────────────────────┘  └──────────────────────┘
```

Key point: **the two Python environments are separate**. The diarization environment has its own copy because of dependency conflicts (numpy 1.x / old sklearn); they cannot be merged.

### Pipeline

1. **Three-stem separation** (`separate.py`, demucs env)
   - ffmpeg decodes any audio/video → 44.1 kHz stereo
   - Demucs `HDEMUCS_HIGH_MUSDB_PLUS` produces `vocals` / the rest
   - Bandit further splits "the rest" into `speech` / `music` / `effects`
   - Hard-exclusive: accompaniment = rest − effects; effects gated; vocals kept from Demucs
   - On init prints `[1/3] [2/3] [3/3]`, each chunk prints `..N/M` (the UI computes progress from this)

2. **Speaker splitting** (`diarize_split.py`, diarize env, optional)
   - Input is the **raw vocal track from the previous step** (not the de-residual one! see trap #4)
   - VAD cuts sentences → CAM++ embedding per 1.5 s chunk
   - If a speaker count is given, KMeans(n); auto mode searches k=1..4 using **cluster-center cosine** (>0.82 treated as the same person)
   - Prints `[1/4]`…`[4/4]`; the UI pushes progress from 85 to 98

3. **Wrap-up** (`wrapUp` in Swift)
   - Copies `.diarize/说话人N.wav` → `说话人N_人声.wav`
   - Deletes hidden intermediates `.ref_*.wav`, `.vocal_clean.wav`
   - Refreshes the result table, sets status to "Done · exported N files"

### Output naming

```
<source_name>_sfx/
  <name>_人声.wav              (vocals)
  <name>_伴奏（配乐）.wav        (accompaniment)
  <name>_音效.wav              (sound effects)
  说话人1_人声.wav              (speaker 1 — only when diarization is checked)
  说话人2_人声.wav
  .diarize/timeline.json       (kept, so you can see which segments each person spoke)
```

> Note: output file names are intentionally kept in Chinese. They are produced by the Python backends and parsed by the Swift UI (`STEM_ZH` / `trackName()`); changing them requires synchronized edits on both sides.

---

### Pro pipeline (new in v1.2, `pro_separate.py`)

Runs in the same demucs environment, only the model and split method change:

1. ffmpeg decode → 44.1 kHz stereo (reuses `prepare_audio` from `separate.py`)
2. **Bandit** first splits `speech / music / effects` (same as Fast; the heaviest CPU step)
3. **BS-RoFormer SW 6-stem ONNX** (`models/bs_roformer_sw_6stem_fp16.onnx`, 353 MB)
   - `RF_STEMS = [bass, drums, other, vocals, guitar, piano]`, 44.1 kHz, `N_FFT=2048 / HOP=512 / WIN=2048`
   - Chunked at `CHUNK=176400` (4 s), 25% overlap, frequency-domain weighted splice
   - Accompaniment = drums+bass+other+guitar+piano; with effects enabled it runs `hard_clean_accompaniment` to suppress music under speech segments
4. Writes Chinese-named outputs: `人声 / 伴奏（配乐） / 音效 / 鼓 / 贝斯 / 其他 / 吉他 / 钢琴`

Diarization differences (`diarize_split.py`):
- `SONICPEEL_SV_MODEL=eres2netv2` → monkey-patches `_idz.get_speaker_embedding_model`, directly constructs `ERes2NetV2(feat_dim=80, embedding_size=192, m_channels=64, baseWidth=26, scale=2, expansion=2)` and loads `pretrained_eres2netv2.ckpt` (after `load_state_dict(strict=False)` you must verify missing is empty)
- `--mossformer` → overlapping 2-speaker segments go through genuine `MossFormer2_SS_16K` separation (output `(nspk, 1, T)`), then greedily assigned to speakers by per-segment energy; **must chdir to a temp dir containing a `checkpoints/MossFormer2_SS_16K` symlink**, otherwise clearvoice silently fails to download and falls back to random weights
- MossFormer2 only runs when `n_spk == 2`; other speaker counts fall back to the original time-slice-and-concat

---

### Acceptance commands (run after any change, headless, fully offline)

Set `E=/Applications/SonicPeel.app/Contents/Resources/engine`, use `env -i` to clean the environment and point `HOME` at an empty dir — it counts as truly self-contained only if these pass:

```bash
mkdir -p /tmp/emptyhome

# 1) Pro three-stem
env -i HOME=/tmp/emptyhome PATH="$E/app/bin:/usr/bin:/bin" \
    PYTHONNOUSERSITE=1 PYTHONDONTWRITEBYTECODE=1 \
    MODELSCOPE_CACHE="$E/cache/modelscope" TORCH_HOME="$E/app/hub" \
    "$E/py/demucs/bin/python3" "$E/app/pro_separate.py" input.mp4 /tmp/pkgpro_sfx \
    --stems vocals,accompaniment,effects --keep-refs --device cpu

# 2) Pro diarization (consumes the vocal track from step 1)
env -i HOME=/tmp/emptyhome PATH="$E/app/bin:/usr/bin:/bin" \
    PYTHONNOUSERSITE=1 PYTHONDONTWRITEBYTECODE=1 \
    MODELSCOPE_CACHE="$E/cache/modelscope" TORCH_HOME="$E/app/hub" \
    SONICPEEL_MODEL_CACHE="$E/cache/modelscope/hub/models" SONICPEEL_SV_MODEL=eres2netv2 \
    "$E/py/diarize/bin/python3" "$E/app/diarize_split.py" \
    /tmp/pkgpro_sfx/input_人声.wav /tmp/pkgpro_sfx/.diarize \
    --refs-dir /tmp/pkgpro_sfx --mossformer

# 3) Quantify separation quality (lower cross-correlation = cleaner;
#    vocals/accompaniment/effects should be < 0.1, two speakers 0.1~0.3)
```

Reference timing on a 6s clip: Pro three-stem 1m25s, diarization 34s.
Reference values: vocals vs accompaniment 0.028, vocals vs effects 0.059, accompaniment vs effects 0.009, speaker1 vs 2 0.225.

```bash
# 4) GUI end-to-end (actually opens a window and runs once)
env SONICPEEL_AUTOTEST=/tmp/protest6.mp4 SONICPEEL_AUTOPRO=1 SONICPEEL_AUTODIA=1 \
    /Applications/SonicPeel.app/Contents/MacOS/SonicPeel
```
> Don't launch GUI/long jobs with `cmd &`: the shell exits and sends SIGTERM. Use a manageable background task instead.

---

## 3. Restoring on a new computer

### Case A: you just want to keep using it (no code changes)
Double-click `01_installer_package/SonicPeel-1.2.dmg` → drag SonicPeel into Applications → eject the image →
right-click the icon and choose "Open" once. No Python needed, no dependencies to install.

The DMG window layout (background + arrow + icon positions) is written by `dmgbuild` into `.DS_Store`.
To change the look, rerun `src/build/make_dmg_bg.py` to generate the background, then edit `icon_locations` in `src/build/dmg_settings.py`.
Note: `size` must be generous (currently hard-coded 3600m); dmgbuild's auto-size is too small and fails midway with
`No space left on device` (hit this once).

### Case B: continue development / keep having AI help
1. Put the whole `02_dev_package` in a fixed directory, e.g. `~/SonicPeel-dev`.
2. Extract the engine bundled in the app (background env + models are inside; same set the app runs):
   ```bash
   bash src/build/extract_engine.command      # extracts to ~/SonicPeel-dev/engine by default
   ```
   After extraction you can run the backend from the command line for isolated algorithm work:
   ```bash
   ~/SonicPeel-dev/engine/py/demucs/bin/python3 \
       ~/SonicPeel-dev/engine/app/separate.py input.mp4 /tmp/out \
       --stems vocals,accompaniment,effects --device cpu --keep-refs
   ```
3. Easiest edit path: **modify files inside the app bundle directly**
   ```bash
   SC=/Applications/SonicPeel.app/Contents/Resources/engine
   # backend
   cp src/backend/diarize_split.py   "$SC/app/diarize_split.py"
   cp src/backend/separate.py        "$SC/app/separate.py"
   # UI → recompile
   cp src/ui/main.swift ./app/main.swift
   bash src/build/build_app.command ~/SonicPeel-dev
   ```
   Note: after copying into `/Applications` the signature breaks; `build_app.command` re-signs in its last step.

4. Full rebuild from scratch (architecture change / dependency upgrade): follow `04_environment_and_deps/model_manifest.md`.

### Case C: package a new build for someone else
```bash
# 1. Engine incremental sync (do NOT rm -rf and rebuild; see handbook D-0)
bash src/build/build_engine.sh ~/SonicPeel-dev

# 2. Compile + sign (main.swift + auth.swift together)
swiftc -O -framework AppKit -framework QuartzCore app/main.swift app/auth.swift \
       -o /tmp/SonicPeel_new
cp -c /tmp/SonicPeel_new SonicPeel.app/Contents/MacOS/SonicPeel
codesign --force --deep -s - SonicPeel.app && codesign -v SonicPeel.app

# 3. Deploy + make dmg (dmgbuild not installed here, use hdiutil directly)
mv /Applications/SonicPeel.app ~/.Trash/SonicPeel_old.app
cp -Rc SonicPeel.app /Applications/
SG=/tmp/dmgstage; mkdir -p "$SG"
cp -Rc /Applications/SonicPeel.app "$SG/"
cp user_guide.txt first_open_fix.command "$SG/"; ln -s /Applications "$SG/Applications"
hdiutil create -volname "SonicPeel 1.2" -srcfolder "$SG" -ov -format UDZO \
       -imagekey zlib-level=9 SonicPeel-1.2.dmg
hdiutil verify SonicPeel-1.2.dmg        # must be VALID
```
Using `cp -R` to `/Applications` or an external disk is blocked by TCC (clonefile fails); use `ditto` or `cp -Rc`.
A 3.9 GB app compresses to ~2.1 GB dmg (1.4 GB of it is incompressible model weights); allow ~4 GB free space during compression.

---

## 4. Key implementation details (read before changing code)

| Location | Notes |
|---|---|
| `engine()` | First looks for `Bundle.main/Resources/engine/py/demucs/bin/python3`; only falls back to a hardcoded dev path if missing. The check is interpreter existence, not directory existence. |
| `Engine.env()` | Child env: clears `PYTHONHOME/PYTHONPATH/VIRTUAL_ENV`, sets `PYTHONNOUSERSITE=1`, `PYTHONDONTWRITEBYTECODE=1`, `PATH` to bundled `app/bin`, `SONICPEEL_MODEL_CACHE` to bundled model dir. **Missing any one of these causes network access or reads/writes to the user's ~/.cache.** |
| `run()` | `p.standardInput = FileHandle.nullDevice` — deleting this line causes random hangs (see trap #1). |
| `onLine()` | Progress is parsed from stdout with regex: `..N/M` × 0.85; diarization stage watches `[1/4]`…`[4/4]`. Changing backend print formats must be mirrored here. |
| `StemTile` | The stem tabs are custom-drawn: the canvas/layer draws only dashed rounded borders, **no fill** (the user explicitly required "the box blends into the page"); clicking anywhere on the tile toggles it. |
| `wrapUp()` | Cleans hidden files, copies speaker tracks, refreshes the table. If diarization fails, the 3-stem result is kept and no global error is raised. |
| `SONICPEEL_AUTOTEST` | Env var carrying a file path; on launch the app auto-selects it and starts (end-to-end testing). With `SONICPEEL_AUTODIA=1` it auto-checks diarization. |

---

## 5. Traps already hit (ordered by importance — don't repeat them)

1. **A GUI-launched child process inherits the TTY as stdin; ffmpeg hangs on interactive reads**
   Symptom: the UI stays at "Starting…" forever, `ps` shows python + ffmpeg alive but CPU 0.
   Fix: Swift side `p.standardInput = FileHandle.nullDevice`, Python side add `-nostdin` to ffmpeg. **Both are required.**

2. **modelscope validates the model repo over the network on every init**
   Offline → `NetworkError`, i.e. "packaged but unusable offline".
   Fix: point `Diarization3Dspeaker(model_cache_dir=...)` at the bundled dir; `diarize_split.py` reads `SONICPEEL_MODEL_CACHE`. If the target dir contains `<model_id>/configuration.json`, no network call is made.

3. **`cp -R` to `/Applications` or an external disk is rejected by TCC**
   Fix: always use `ditto`. After ditto the ad-hoc signature breaks; must re-sign with `codesign --force --deep -s -`.

4. **De-residual audio must not be used for speaker embedding**
   Masking out frequency bands drifts the CAM++ embedding; a 12s clip gets judged as 3–4 people.
   Fix: **use the raw vocal track for embedding; only export segments from de-residual audio** (this is why `diarize_split.py` keeps `diarize(args.input, ...)` separate from the `audio` variable).

5. **3D-Speaker's built-in clustering is unusable**
   `CommonClustering` degenerates to AHC when chunk < 40 (ignores speaker count), mer_cos 0.8 over-merges, small clusters are filtered as noise → two real speakers yield only one.
   Fix: abandon its clustering entirely; use KMeans + cluster-center cosine (`_auto_labels`).

6. **A second Demucs pass cannot remove music from the vocal track**
   Feed the vocal track to Demucs again and it classifies the whole thing as vocals ("accompaniment" RMS 0.0008).
   Fix: use Bandit's speech/music/effects three-way estimate as a Wiener mask (`clean_vocal`, power=2, floor=0.01).

7. **Tk cannot do "transparent outer window + solid inner controls"**
   `-alpha` cascades to all child controls. The first Tk UI had to pick one or the other; switching to Swift/AppKit finally solved it.

8. **Auto speaker count is unstable on short clips**
   12s gives only 8 chunks, not enough embedding statistics. The UI keeps manual "2 / 3 / 4 speakers" options for this. Reliable only above ~40s.

9. **App opens but login always reports "Cannot connect to server, check network"** (hit on v1.2 install day)
   Root cause: `Info.plist` missing the ATS exception. macOS App Transport Security blocks plain HTTP by default, while the client connects to `http://YOUR_SERVER_IP:8899`; URLSession returns `The resource could not be loaded because the App Transport Security policy requires the use of a secure connection`.
   **Command-line `curl` and `swift` scripts are not bound by ATS**, so "CLI works, app doesn't" is this symptom — don't chase the network.
   Fix: add to `Info.plist`:
   ```xml
   <key>NSAppTransportSecurity</key>
   <dict>
     <key>NSAllowsArbitraryLoads</key><true/>
     <key>NSAllowsLocalNetworking</key><true/>
     <key>NSExceptionDomains</key>
     <dict><key>YOUR_SERVER_IP</key>
       <dict><key>NSExceptionAllowsInsecureHTTPLoads</key><true/><key>NSIncludesSubdomains</key><true/></dict>
     </dict>
   </dict>
   ```
   Re-sign. Note: **patching an already-installed app may still not take effect** because LaunchServices caches the old ATS decision — run `lsregister -f /Applications/SonicPeel.app` to re-register (already added to `first_open_fix.command`).
   Verify: write a fake token to `~/Library/Application Support/SonicPeel/auth.json` and launch; if the file is auto-cleared, the request really reached the server (invalid token → hard failure → clear state).

10. **Adding files to the bundle after signing → the dmg's app signature is invalid**
    Symptom: `codesign -v` reports `a sealed resource is missing or invalid`.
    Fix: make all changes (model cache, scripts, plist) before `codesign`, then `hdiutil create`; after the dmg is built, re-run `codesign -v` inside the image to verify.

11. **`rm -rf engine` blocked by safety policy / per-file full copy painfully slow**
    Fix: compare by top-level package name with `comm -23`, copy only what's missing using `cp -Rc` (APFS clone). 740 MB cache in 3.6s, 3.9 GB app deploy in 17s.
    Also: never launch background tasks with `cmd &` — the shell exits and SIGTERMs them; use a manageable background task.

---

## 6. Known limitations / next steps

- **Performance**: CPU inference. Fast ~7–8× realtime; Pro ~12–15× realtime, bottleneck is Bandit effects separation (a solo run eats 1586% CPU); RoFormer 6-stem itself costs only 2.7× realtime (53s for a 20s clip).
- **Size**: 3.9 GB (two torch copies logically duplicate ~900 MB but APFS clone makes physical usage smaller than `du`). To shrink, merge into one shared library and rerun all validation.
- **Signing**: currently ad-hoc; first open requires right-click. Real distribution needs an Apple Developer account ($99/year) + notarization; see `03_assets_and_screenshots/distribution_checklist.md`.
- **Concurrency**: one file at a time, no queue.
- **Speaker cap**: 4. A roundtable above 4 needs UI dropdown and `_auto_labels` k-range changes.
- **No video repackaging**: only audio is exported; no "vocals-removed video". Add one ffmpeg mux step in `wrapUp` if needed.
- **MossFormer2 only applies at 2 speakers**: overlapping segments above 3 speakers are still time-sliced; to generalize, split per (speaker, chunk), cost grows linearly with speaker count.
- **Pro timing hint**: for long material, first run a 10–20s excerpt to pick the engine, then process the full file.

---

## 7. Version manifest

| Component | Version |
|---|---|
| macOS build machine | 12.x / Intel x86_64 (iMac Pro, 36 threads) |
| Swift compiler | `swiftc -O`, target x86_64 |
| CPython (two runtimes) | 3.11.17 (python-build-standalone, relocatable) |
| torch / torchaudio | 2.2.2 / 2.2.2 |
| numpy | 1.26.4 (**cannot upgrade to 2.x**, incompatible with torch 2.2.2) |
| scikit-learn | 1.3.2 (diarize env) |
| modelscope | 1.40.3 |
| onnxruntime | 1.19.2 (Pro RoFormer inference, demucs env) |
| Demucs weights | torchaudio `HDEMUCS_HIGH_MUSDB_PLUS` (hub/, 319 MB) |
| Bandit weights | `bandit_plus.chpt` (142 MB) |
| BS-RoFormer SW 6-stem | `bs_roformer_sw_6stem_fp16.onnx` (353 MB, external STFT, 4s chunks + 25% overlap) |
| MossFormer2 speech separation | `alibabasglab/MossFormer2_SS_16K` (639 MB, clearvoice 0.1.2 / MIT) |
| ERes2NetV2 embedding | `iic/speech_eres2netv2_sv_zh-cn_16k-common@v1.0.0` (69 MB, 17.86 M params, CN-Celeb EER 2.31%) |
| CAM++ embedding (Fast) | `iic/speech_campplus_sv_zh_en_16k-common_advanced@v1.0.0` |
| FSMN-VAD | `iic/speech_fsmn_vad_zh-cn-16k-common-pytorch@v2.0.4` |
| ffmpeg | bundled static binary (75 MB) |
| librosa | 0.11.0 (**custom lightweight shim**, see trap note, avoids llvmlite build) |

---

## 8. What to do next

By priority:

1. Get a developer account → proper signing + notarization + dmg (checklist ready).
2. Size optimization (merge torch, 2.8 GB → 1.9 GB).
3. Keep the video track (vocals removed but picture intact — very common for short-video use).
4. Batch queue.

Before changing anything, please read the (original Chinese) conversation summary — it explains why each decision was made and the user's explicit requirements (e.g. "no solid cards", "the box must blend into the page").
