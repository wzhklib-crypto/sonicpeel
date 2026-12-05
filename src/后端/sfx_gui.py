#!/usr/bin/env python3
"""
音效分离器 — 图形界面（macOS 原生磨砂玻璃）

视觉：半透明磨砂玻璃窗口（NSVisualEffectView），自动跟随系统浅色/深色；
      卡片浮在玻璃上、系统原生控件、圆角标题卡、自绘进度条。
功能：选择文件 / 窗口内拖入 / 拖到 .app 图标、勾选导出轨、进度与阶段、
      取消、打开结果、结果列表试听（afplay）、A/B 对比、最近文件、日志折叠。

底层分离引擎为 separate.py（Demucs 人声/伴奏 + Bandit 音效 + hard 互斥切分）。
所有 PyObjC 相关能力均为「可选增强」：不可用时自动降级为普通窗口，功能不受影响。
"""
from __future__ import annotations

import json
import queue
import re
import subprocess
import sys
import threading
from pathlib import Path

import tkinter as tk
from tkinter import ttk, filedialog, messagebox

from ffmpeg_setup import find_ffmpeg, install as install_ffmpeg

PKG = Path(__file__).resolve().parent
CORE = PKG / "separate.py"
RECENT_FILE = Path.home() / ".sfx_separator_recent.json"

STEMS = [
    ("vocals", "人声", "主唱 / 说唱"),
    ("accompaniment", "伴奏（配乐）", "音乐与人声之外的配乐"),
    ("effects", "音效", "动效声 / 环境声"),
    ("drums", "鼓", "细分乐器"),
    ("bass", "贝斯", "细分乐器"),
    ("other", "其他乐器", "细分乐器"),
]
DEFAULT_ON = {"vocals", "accompaniment", "effects"}
STEM_ZH = {k: z for k, z, _ in STEMS}
VIDEO_EXT = {".mp4", ".mov", ".mkv", ".avi", ".webm", ".flv", ".wmv", ".m4v",
             ".mpeg", ".mpg", ".ts", ".m2ts", ".3gp"}

PROG_RE = re.compile(r"\.\.(\d+)/(\d+)")
STAGE_RE = re.compile(r"^\[(\d)/3\]")
STAGE_NAMES = {"1": "分离人声与伴奏", "2": "提取音效并清理伴奏", "3": "写出音频文件"}

TRANSPARENT_BG = "systemTransparent"   # macOS Tk 下表示完全透明

# ---------------------------------------------------------------- 配色
PALETTES = {
    "light": dict(
        text="#1c1c1e", sub="#6e6e73", sub2="#8e8e93",
        card="#ffffff", card_border="#d8d8dd", card_alt="#f7f7fa",
        accent="#0a7cff", accent_fg="#ffffff", accent_soft="#e8f2ff",
        line="#e2e2e7", log_bg="#f6f6f9", log_text="#3a3a3e",
        success="#1a8c43", warn="#b26a00", drop_bg="#f0f6ff", drop_border="#a9caff",
        chip="#ececf1",
    ),
    "dark": dict(
        text="#f5f5f7", sub="#a1a1a6", sub2="#8e8e93",
        card="#2b2b2e", card_border="#424247", card_alt="#242427",
        accent="#0a84ff", accent_fg="#ffffff", accent_soft="#123253",
        line="#3a3a3f", log_bg="#1c1c1f", log_text="#d8d8de",
        success="#30d158", warn="#ffb340", drop_bg="#16263b", drop_border="#2f5f9e",
        chip="#333338",
    ),
}


class Theme:
    """跟随系统浅色/深色；不可用时降级为浅色。"""

    def __init__(self):
        self.dark = self._detect()
        self.p = PALETTES["dark" if self.dark else "light"]

    @staticmethod
    def _detect() -> bool:
        # 以系统设置为准：Tk 进程里 NSApp.effectiveAppearance() 有时与实际外观不一致
        try:
            r = subprocess.run(["defaults", "read", "-g", "AppleInterfaceStyle"],
                                capture_output=True, text=True, timeout=2)
            if r.returncode == 0:
                return "Dark" in r.stdout
        except Exception:
            pass
        try:
            from AppKit import NSApplication
            name = str(NSApplication.sharedApplication().effectiveAppearance().name())
            return "Dark" in name
        except Exception:
            return False

    def refresh(self) -> bool:
        d = self._detect()
        if d != self.dark:
            self.dark = d
            self.p = PALETTES["dark" if d else "light"]
            return True
        return False


# ---------------------------------------------------------------- 玻璃层
def glass_appearance(dark: bool):
    """按当前主题返回对应的 NSAppearance，保证玻璃明暗与文字配色一致。"""
    try:
        from AppKit import NSAppearance, NSAppearanceNameDarkAqua, NSAppearanceNameAqua
        return NSAppearance.appearanceNamed_(
            NSAppearanceNameDarkAqua if dark else NSAppearanceNameAqua)
    except Exception:
        return None


def apply_glass(root: tk.Tk, dark: bool = False):
    """把 NSVisualEffectView 插到 contentView 之下（唯一不遮挡控件的层级）。

    磨砂玻璃铺满窗口作底；各功能卡片自带实色浮在其上，玻璃从间隙透出。
    返回 vev；失败返回 None（自动降级为普通实色窗口）。
    """
    try:
        from AppKit import (NSApplication, NSColor, NSVisualEffectView,
                            NSVisualEffectMaterialPopover,
                            NSVisualEffectBlendingModeBehindWindow,
                            NSVisualEffectStateActive, NSWindowBelow,
                            NSViewWidthSizable, NSViewHeightSizable)
        app = NSApplication.sharedApplication()
        title = root.title()
        win = None
        for w in app.windows():
            try:
                if w.title() == title:
                    win = w
                    break
            except Exception:
                pass
        if win is None:
            return None
        win.setOpaque_(False)
        win.setBackgroundColor_(NSColor.clearColor())
        content = win.contentView()
        vev = NSVisualEffectView.alloc().initWithFrame_(content.frame())
        vev.setMaterial_(NSVisualEffectMaterialPopover)
        vev.setBlendingMode_(NSVisualEffectBlendingModeBehindWindow)
        vev.setState_(NSVisualEffectStateActive)
        vev.setAutoresizingMask_(NSViewWidthSizable | NSViewHeightSizable)
        content.superview().addSubview_positioned_relativeTo_(vev, NSWindowBelow, content)
        sync_glass_appearance(vev, dark)
        return vev
    except Exception:
        return None


def sync_glass_appearance(vev, dark: bool = False):
    if vev is None:
        return
    try:
        ap = glass_appearance(dark)
        if ap is not None:
            vev.setAppearance_(ap)
    except Exception:
        pass


# ---------------------------------------------------------------- 拖拽
_DROP_CALLBACK = None


def setup_drop(root: tk.Tk, on_files) -> bool:
    """macOS 原生窗口拖拽。失败返回 False（自动降级为点击选择 / 拖到 app 图标）。"""
    global _DROP_CALLBACK
    _DROP_CALLBACK = on_files
    try:
        from AppKit import NSApplication, NSFilenamesPboardType, NSDragOperationCopy
        from Foundation import NSObject

        class _DropDelegate(NSObject):
            def draggingEntered_(self, sender):
                return NSDragOperationCopy

            def draggingUpdated_(self, sender):
                return NSDragOperationCopy

            def performDragOperation_(self, sender):
                try:
                    pb = sender.draggingPasteboard()
                    files = pb.propertyListForType_(NSFilenamesPboardType)
                    if files and _DROP_CALLBACK:
                        _DROP_CALLBACK([str(f) for f in files])
                except Exception:
                    pass
                return True

        app = NSApplication.sharedApplication()
        title = root.title()
        win = next((w for w in app.windows() if w.title() == title), None)
        if win is None:
            return False
        deleg = _DropDelegate.alloc().init()
        win.registerForDraggedTypes_([NSFilenamesPboardType])
        win.setDelegate_(deleg)
        root._sfx_drop_delegate = deleg   # 保持强引用，防止被 GC
        return True
    except Exception:
        return False


# ---------------------------------------------------------------- 试听
class Player:
    def __init__(self, root: tk.Tk, on_state=None):
        self.root = root
        self.proc = None
        self.on_state = on_state
        self._ab_seq = []
        self._ab_timer = None

    def _state(self, s):
        if self.on_state:
            self.on_state(s)

    def play(self, path: Path):
        self.stop()
        try:
            self.proc = subprocess.Popen(["afplay", str(path)],
                                        stdout=subprocess.DEVNULL,
                                        stderr=subprocess.DEVNULL)
            self._state(f"试听中：{path.name}")
            self._watch()
        except Exception as e:
            self._state(f"试听失败：{e}")

    def _watch(self):
        if self.proc is not None and self.proc.poll() is None:
            self.root.after(250, self._watch)
        elif self.proc is not None:
            self.proc = None
            self._state("试听结束")

    def stop(self):
        if self._ab_timer is not None:
            try:
                self.root.after_cancel(self._ab_timer)
            except Exception:
                pass
            self._ab_timer = None
        self._ab_seq = []
        if self.proc is not None and self.proc.poll() is None:
            self.proc.terminate()
        self.proc = None

    def ab(self, a: Path, b: Path, seconds: int = 6):
        self.stop()
        self._ab_seq = [(a, "A"), (b, "B")]
        self._ab_step(0, seconds)

    def _ab_step(self, i: int, seconds: int):
        if i >= len(self._ab_seq):
            self._state("A/B 对比结束")
            self._ab_seq = []
            return
        path, tag = self._ab_seq[i]
        try:
            self.proc = subprocess.Popen(["afplay", str(path)],
                                          stdout=subprocess.DEVNULL,
                                          stderr=subprocess.DEVNULL)
            self._state(f"A/B 对比 · 正在播放 {tag}：{path.name}（{seconds}秒）")
        except Exception as e:
            self._state(f"试听失败：{e}")
            return
        self._ab_timer = self.root.after(seconds * 1000,
                                        lambda: self._ab_next(i, seconds))

    def _ab_next(self, i: int, seconds: int):
        if self.proc is not None and self.proc.poll() is None:
            self.proc.terminate()
        self.proc = None
        self._ab_step(i + 1, seconds)


# ---------------------------------------------------------------- 工具
def human_size(n: int) -> str:
    for u in ("B", "KB", "MB", "GB"):
        if n < 1024:
            return f"{n:.0f}{u}" if u == "B" else f"{n:.1f}{u}"
        n /= 1024.0
    return f"{n:.1f}TB"


def audio_info(path: Path) -> str:
    try:
        import soundfile as sf
        i = sf.info(str(path))
        return f"{i.duration:.1f} 秒 · {i.samplerate / 1000:g}kHz · {i.channels} 声道"
    except Exception:
        pass
    if path.suffix.lower() in VIDEO_EXT:
        ff = find_ffmpeg()
        if ff:
            try:
                r = subprocess.run([str(ff), "-i", str(path)],
                                   capture_output=True, text=True, timeout=15)
                m = re.search(r"Duration:\s*(\d+):(\d+):(\d+\.\d+)", r.stderr)
                if m:
                    sec = int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3))
                    return f"约 {sec:.1f} 秒 · 视频"
            except Exception:
                pass
    return ""


def load_recent() -> list[str]:
    try:
        return json.loads(RECENT_FILE.read_text(encoding="utf-8"))
    except Exception:
        return []


def save_recent(path: str):
    try:
        items = [p for p in load_recent() if p != path]
        items.insert(0, path)
        RECENT_FILE.write_text(json.dumps(items[:8], ensure_ascii=False, indent=2),
                               encoding="utf-8")
    except Exception:
        pass


def detect_device() -> str:
    # torch 2.2.2 的 MPS 不支持 FFT 算子（aten::_fft_r2c），固定 CPU。
    return "cpu"


# ---------------------------------------------------------------- 主界面
class App:
    def __init__(self, root: tk.Tk):
        self.root = root
        self.proc: subprocess.Popen | None = None
        self.q: queue.Queue = queue.Queue()
        self.outdir: Path | None = None
        self.theme = Theme()
        self.glass = None
        self.player = Player(root, self.set_hint)
        self.busy = False
        self.log_open = False
        self.result_files: list[Path] = []
        self.var_path = ""

        root.title("音效分离器")
        root.geometry("780x960")
        root.minsize(700, 760)

        # 玻璃拟态：窗口透明 + 底层磨砂玻璃；主卡片浮在玻璃上，四周露玻璃边框。
        # 所有文字落在实色主卡片上，对比度 100% 可控，不受窗口背后桌面影响。
        self.BG = self.theme.p["card"]
        self.transparent = False
        try:
            root.configure(bg=TRANSPARENT_BG)
            root.attributes("-transparent", True)
            self.transparent = True
        except Exception:
            pass

        self._build()
        root.update_idletasks()
        root.update()

        if self.transparent:
            self.glass = apply_glass(root, self.theme.dark)
            if self.glass is None:
                try:
                    root.attributes("-transparent", False)
                except Exception:
                    pass
                self.transparent = False
        if not self.transparent:
            # 玻璃不可用：整窗实色降级（仍是可用的正经窗口）
            try:
                root.configure(bg=self.theme.p["card_alt"])
                self.main_card.configure(bg=self.theme.p["card_alt"],
                                         highlightbackground=self.theme.p["card_border"])
            except Exception:
                pass
        self.drop_ok = setup_drop(root, self.on_drop_files)
        self._apply_theme()

        root.after(100, self.poll)
        root.after(1200, self._theme_tick)

        for a in sys.argv[1:]:
            if Path(a).exists():
                self.set_input(Path(a).resolve())
                self.start()
                break

    # ------------------------------------------------------------ 构建辅助
    def _frame(self, parent):
        f = tk.Frame(parent, bg=self.BG)
        self._tk_frames.append(f)
        return f

    def _label(self, parent, text, color_key="text", size=11, weight="normal"):
        lb = tk.Label(parent, text=text, bg=self.BG,
                      fg=self.theme.p[color_key],
                      font=("Helvetica", size, weight),
                      anchor="w", justify="left")
        self._tk_labels.append((lb, color_key))
        return lb

    def _check(self, parent, text, variable, command=None):
        P = self.theme.p
        cb = tk.Checkbutton(parent, text=text, variable=variable, command=command,
                            bg=self.BG, fg=P["text"], selectcolor=P["card"],
                            activebackground=self.BG, activeforeground=P["text"],
                            highlightthickness=0, font=("Helvetica", 10),
                            anchor="w")
        self._tk_checks.append(cb)
        return cb

    # ------------------------------------------------------------ 构建
    def _build(self):
        P = self.theme.p
        self._tk_frames = []
        self._tk_labels = []
        self._tk_checks = []

        # 主卡片：实色圆角观感浮在磨砂玻璃上，四周留 14px 露玻璃边框
        main = tk.Frame(self.root, bg=P["card"], highlightthickness=1,
                        highlightbackground=P["card_border"])
        main.pack(fill="both", expand=True, padx=14, pady=14)
        self.main_card = main
        self._tk_frames.append(main)

        outer = tk.Frame(main, bg=self.BG)
        outer.pack(fill="both", expand=True, padx=20, pady=18)
        self.outer = outer

        # ---- 标题卡（Canvas 自绘圆角，浮在玻璃上） ----
        self.head = tk.Canvas(outer, height=96, highlightthickness=0, bg=self.BG)
        self.head.pack(fill="x", pady=(0, 14))

        # ---- 文件投放卡片 ----
        drop = tk.Frame(outer, highlightthickness=1, bg=P["card"],
                        highlightbackground=P["drop_border"])
        drop.pack(fill="x", pady=(0, 12))
        self.drop_frame = drop
        inner = tk.Frame(drop, bg=P["card"])
        inner.pack(fill="both", expand=True, padx=16, pady=13)
        self.drop_inner = inner
        self.drop_icon = tk.Canvas(inner, width=40, height=40,
                                  highlightthickness=0, bg=P["card"])
        self.drop_icon.pack(side="left", padx=(0, 14))
        self.lbl_drop_title = tk.Label(inner, text="把视频或音频拖到这里",
                                       bg=P["card"], fg=P["text"],
                                       font=("Helvetica", 13, "bold"), anchor="w")
        self.lbl_drop_title.pack(anchor="w")
        self.lbl_drop_sub = tk.Label(
            inner, text="或点击右侧选择文件；也可以把文件拖到「音效分离器.app」图标上",
            bg=P["card"], fg=P["sub"], font=("Helvetica", 10), anchor="w")
        self.lbl_drop_sub.pack(anchor="w", pady=(2, 0))
        self.btn_pick = ttk.Button(inner, text="选择文件…", command=self.pick_file)
        self.btn_pick.pack(side="right", padx=(10, 0))
        for w in (drop, inner, self.lbl_drop_title, self.lbl_drop_sub, self.drop_icon):
            w.bind("<Button-1>", lambda e: self.pick_file() if not self.busy else None)

        # ---- 选中文件信息 ----
        info = self._frame(outer)
        info.pack(fill="x", pady=(0, 10))
        self.lbl_file = self._label(info, "尚未选择文件", "text", 11)
        self.lbl_file.pack(side="left")
        self.lbl_info = self._label(info, "", "sub", 10)
        self.lbl_info.pack(side="right")

        # ---- 导出内容 ----
        seg = self._frame(outer)
        seg.pack(fill="x", pady=(0, 10))
        self.seg_frame = seg
        self._label(seg, "导出内容", "text", 12, "bold").pack(anchor="w", pady=(0, 3))
        self._label(seg, "默认导出人声、伴奏、音效三轨；需要更细可展开细分乐器。",
                    "sub", 10).pack(anchor="w", pady=(0, 10))

        cards = self._frame(seg)
        cards.pack(fill="x")
        self.cards_frame = cards
        self.var_stems: dict[str, tk.BooleanVar] = {}
        self.stem_cards: dict[str, dict] = {}
        for i, (key, zh, desc) in enumerate(STEMS[:3]):
            v = tk.BooleanVar(value=(key in DEFAULT_ON))
            self.var_stems[key] = v
            c = tk.Frame(cards, bg=P["card_alt"], highlightthickness=1,
                         highlightbackground=P["card_border"])
            c.grid(row=0, column=i, sticky="nsew", padx=(0 if i == 0 else 8, 0), pady=2)
            cards.grid_columnconfigure(i, weight=1)
            dot = tk.Canvas(c, width=30, height=30, highlightthickness=0, bg=P["card_alt"])
            dot.pack(anchor="w", padx=12, pady=(10, 2))
            title = tk.Label(c, text=zh, bg=P["card_alt"], fg=P["text"],
                             font=("Helvetica", 12, "bold"), anchor="w")
            title.pack(anchor="w", padx=12)
            sub = tk.Label(c, text=desc, bg=P["card_alt"], fg=P["sub"],
                           font=("Helvetica", 9), anchor="w", wraplength=190)
            sub.pack(anchor="w", padx=12, pady=(1, 8))
            cb = tk.Checkbutton(c, text="导出此轨", variable=v, bg=P["card_alt"],
                                fg=P["text"], selectcolor=P["card"],
                                activebackground=P["card_alt"],
                                activeforeground=P["text"],
                                highlightthickness=0, font=("Helvetica", 10),
                                command=lambda k=key: self._sync_card(k))
            cb.pack(anchor="w", padx=12, pady=(0, 10))
            self.stem_cards[key] = dict(frame=c, dot=dot, title=title, sub=sub, cb=cb)
            for w in (c, dot, title, sub):
                w.bind("<Button-1>", lambda e, k=key: self._toggle(k))

        # 细分乐器（折叠）
        self.detail_open = False
        detail_bar = self._frame(seg)
        detail_bar.pack(fill="x", pady=(10, 0))
        self.btn_detail = ttk.Button(detail_bar, text="细分乐器  ▸",
                                     command=self.toggle_detail)
        self.btn_detail.pack(side="left")
        self.detail = self._frame(seg)
        for key, zh, _ in STEMS[3:]:
            v = tk.BooleanVar(value=False)
            self.var_stems[key] = v
            self._check(self.detail, zh, v).pack(side="left", padx=(0, 18))

        self.sep = tk.Frame(seg, height=1, bg=P["line"])
        self.sep.pack(fill="x", pady=10)
        self.var_raw = tk.BooleanVar(value=False)
        self.cb_raw = self._check(seg, "音效保留原始电平（默认已放大到可听音量）",
                                  self.var_raw)
        self.cb_raw.pack(anchor="w")

        # ---- 输出位置 ----
        outrow = self._frame(outer)
        outrow.pack(fill="x", pady=(0, 10))
        self.var_out = tk.StringVar(value="输出位置：选择文件后自动确定（与文件同目录）")
        self.lbl_out = self._label(outrow, "", "sub", 10)
        self.lbl_out.configure(textvariable=self.var_out)
        self.lbl_out.pack(side="left")

        # ---- 操作按钮 ----
        btn = self._frame(outer)
        btn.pack(fill="x", pady=(2, 10))
        self.btn_start = tk.Button(btn, text="开始提取", command=self.start,
                                   font=("Helvetica", 13, "bold"), relief="flat",
                                   padx=22, pady=8, cursor="pointinghand")
        self.btn_start.pack(side="left")
        self.btn_cancel = ttk.Button(btn, text="取消", command=self.cancel, state="disabled")
        self.btn_cancel.pack(side="left", padx=8)
        self.btn_open = ttk.Button(btn, text="打开结果文件夹", command=self.open_out,
                                   state="disabled")
        self.btn_open.pack(side="left", padx=8)

        # ---- 进度 ----
        prog = self._frame(outer)
        prog.pack(fill="x", pady=(0, 4))
        self.var_status = tk.StringVar(value="就绪")
        self.lbl_status = self._label(prog, "", "text", 11, "bold")
        self.lbl_status.configure(textvariable=self.var_status)
        self.lbl_status.pack(side="left")
        self.var_pct = tk.StringVar(value="")
        self.lbl_pct = self._label(prog, "", "sub", 10)
        self.lbl_pct.configure(textvariable=self.var_pct)
        self.lbl_pct.pack(side="right")
        self.bar_canvas = tk.Canvas(outer, height=8, highlightthickness=0, bg=self.BG)
        self.bar_canvas.pack(fill="x", pady=(0, 10))
        self._progress = 0.0

        # ---- 结果区 ----
        res = self._frame(outer)
        res.pack(fill="x")
        self.res_frame = res
        self._label(res, "分离结果", "text", 12, "bold").pack(anchor="w", pady=(0, 6))
        cols = ("track", "file", "size")
        self.tree = ttk.Treeview(res, columns=cols, show="headings", height=4,
                                 selectmode="extended")
        self.tree.heading("track", text="轨道")
        self.tree.heading("file", text="文件")
        self.tree.heading("size", text="大小")
        self.tree.column("track", width=120, anchor="w")
        self.tree.column("file", width=380, anchor="w")
        self.tree.column("size", width=80, anchor="e")
        vs = ttk.Scrollbar(res, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=vs.set)
        vs.pack(side="right", fill="y")
        self.tree.pack(fill="x")
        self.tree.bind("<Double-1>", self.on_result_double)
        self.tree.tag_configure("odd", background=P["card_alt"])

        rbtn = self._frame(res)
        rbtn.pack(fill="x", pady=(8, 0))
        ttk.Button(rbtn, text="试听选中", command=self.play_selected).pack(side="left")
        ttk.Button(rbtn, text="停止", command=self.player.stop).pack(side="left", padx=6)
        ttk.Button(rbtn, text="A/B 对比（选中两条）", command=self.ab_selected).pack(side="left", padx=6)
        ttk.Button(rbtn, text="在访达中显示", command=self.reveal_selected).pack(side="left", padx=6)
        self.lbl_player = self._label(rbtn, "", "sub", 9)
        self.lbl_player.pack(side="right")

        # ---- 日志（默认折叠） ----
        logbar = self._frame(outer)
        logbar.pack(fill="x", pady=(8, 0))
        self.btn_log = ttk.Button(logbar, text="运行日志  ▸", command=self.toggle_log)
        self.btn_log.pack(side="left")
        self.lbl_hint = self._label(logbar, "", "sub", 9)
        self.lbl_hint.pack(side="right")
        self.log_frame = self._frame(outer)
        self.log = tk.Text(self.log_frame, height=7, state="disabled", wrap="none",
                           font=("Menlo", 9))
        ys = ttk.Scrollbar(self.log_frame, orient="vertical", command=self.log.yview)
        self.log.configure(yscrollcommand=ys.set)
        ys.pack(side="right", fill="y")
        self.log.pack(fill="both", expand=True)

        self._draw_head()
        self._draw_progress()
        for k in self.stem_cards:
            self._sync_card(k)

    # ------------------------------------------------------------ 自绘
    def _draw_head(self):
        P = self.theme.p
        c = self.head
        c.delete("all")
        w = c.winfo_width() or 700
        self._round_rect(c, 1, 1, w - 2, 94, 16, fill=P["card"],
                         outline=P["card_border"])
        self._round_rect(c, 20, 22, 72, 72, 26, fill=P["accent"], outline=P["accent"])
        c.create_text(46, 47, text="音", fill=P["accent_fg"],
                      font=("Helvetica", 22, "bold"))
        c.create_text(92, 34, text="音效分离器", anchor="w", fill=P["text"],
                      font=("Helvetica", 19, "bold"))
        c.create_text(92, 64, text="人声 · 伴奏 · 音效   分轨提取，各自成文件",
                      anchor="w", fill=P["sub"], font=("Helvetica", 11))
        self._round_rect(c, w - 176, 30, w - 20, 64, 17,
                         fill=P["chip"], outline=P["card_border"])
        self._head_status = c.create_text(w - 98, 47, text="就绪",
                                          fill=P["text"], font=("Helvetica", 11, "bold"))

    @staticmethod
    def _round_rect(c, x1, y1, x2, y2, r, steps=8, **kw):
        """多边形逼近圆角矩形：直线段笔直、弧线均匀（不用 smooth，避免边缘内凹）。"""
        import math
        r = max(0, min(r, (x2 - x1) / 2, (y2 - y1) / 2))
        pts = []
        for cx, cy, a0 in ((x2 - r, y1 + r, -90), (x2 - r, y2 - r, 0),
                           (x1 + r, y2 - r, 90), (x1 + r, y1 + r, 180)):
            for i in range(steps + 1):
                a = math.radians(a0 + 90.0 * i / steps)
                pts.extend((cx + r * math.cos(a), cy + r * math.sin(a)))
        c.create_polygon(pts, **kw)

    def _draw_progress(self):
        P = self.theme.p
        c = self.bar_canvas
        c.delete("all")
        w = c.winfo_width() or 700
        self._round_rect(c, 0, 0, w, 8, 4, fill=P["chip"], outline="")
        if self._progress > 0:
            ww = max(8, int(w * self._progress / 100))
            self._round_rect(c, 0, 0, ww, 8, 4, fill=P["accent"], outline="")

    def _sync_card(self, key: str):
        P = self.theme.p
        d = self.stem_cards.get(key)
        if d is None:      # 细分乐器无卡片，跳过自绘同步
            return
        on = self.var_stems[key].get()
        bg = P["accent_soft"] if on else P["card_alt"]
        d["frame"].configure(bg=bg,
                             highlightbackground=P["accent"] if on else P["card_border"])
        for w in (d["dot"], d["title"], d["sub"], d["cb"]):
            try:
                w.configure(bg=bg)
            except Exception:
                pass
        d["title"].configure(fg=P["text"])
        d["sub"].configure(fg=P["sub"])
        d["cb"].configure(fg=P["text"], activebackground=bg,
                          activeforeground=P["text"], selectcolor=P["card"])
        c = d["dot"]
        c.delete("all")
        self._round_rect(c, 1, 1, 29, 29, 14,
                         fill=P["accent"] if on else P["chip"], outline="")
        c.create_text(15, 15, text="✓" if on else "·",
                      fill=P["accent_fg"] if on else P["sub"],
                      font=("Helvetica", 15, "bold"))

    def _toggle(self, key: str):
        if self.busy:
            return
        v = self.var_stems[key]
        v.set(not v.get())
        self._sync_card(key)

    def _apply_theme(self):
        """把所有容器/文字刷成当前主题色（ttk 原生控件自行跟随系统）。"""
        P = self.theme.p
        for f in self._tk_frames:
            try:
                f.configure(bg=self.BG)
            except Exception:
                pass
        for lb, key in self._tk_labels:
            try:
                lb.configure(bg=self.BG, fg=P[key])
            except Exception:
                pass
        for cb in self._tk_checks:
            try:
                cb.configure(bg=self.BG, fg=P["text"],
                             activebackground=self.BG, activeforeground=P["text"],
                             selectcolor=P["card"])
            except Exception:
                pass
        try:
            self.outer.configure(bg=self.BG)
            self.head.configure(bg=self.BG)
            self.bar_canvas.configure(bg=self.BG)
            self.sep.configure(bg=P["line"])
        except Exception:
            pass
        self.drop_frame.configure(bg=P["card"], highlightbackground=P["drop_border"])
        self.drop_inner.configure(bg=P["card"])
        self.drop_icon.configure(bg=P["card"])
        self.drop_icon.delete("all")
        self._round_rect(self.drop_icon, 1, 1, 39, 39, 10,
                         fill=P["drop_bg"], outline=P["drop_border"])
        self.drop_icon.create_text(20, 20, text="↥", fill=P["accent"],
                                   font=("Helvetica", 18, "bold"))
        self.lbl_drop_title.configure(bg=P["card"], fg=P["text"])
        self.lbl_drop_sub.configure(bg=P["card"], fg=P["sub"])
        self.log.configure(bg=P["log_bg"], fg=P["log_text"],
                           insertbackground=P["log_text"])
        self.tree.tag_configure("odd", background=P["card_alt"])
        self.btn_start.configure(bg=P["accent"], fg=P["accent_fg"],
                                 activebackground=P["accent"],
                                 activeforeground=P["accent_fg"])
        self._draw_head()
        self._draw_progress()
        for k in self.stem_cards:
            self._sync_card(k)

    def _theme_tick(self):
        if self.theme.refresh():
            self._apply_theme()
            sync_glass_appearance(self.glass, self.theme.dark)
        self.root.after(1200, self._theme_tick)

    def set_hint(self, s: str):
        try:
            self.lbl_hint.configure(text=s)
            self.lbl_player.configure(text=s if "试听" in s or "A/B" in s else "")
        except Exception:
            pass

    def set_status(self, s: str, pct: float | None = None):
        self.var_status.set(s)
        if pct is not None:
            self._progress = max(0.0, min(100.0, pct))
            self.var_pct.set(f"{int(self._progress)}%")
            self._draw_progress()
        try:
            self.head.itemconfigure(self._head_status,
                                    text=s if len(s) <= 12 else s[:11] + "…")
        except Exception:
            pass

    # ------------------------------------------------------------ 交互
    def toggle_detail(self):
        self.detail_open = not self.detail_open
        if self.detail_open:
            self.detail.pack(fill="x", pady=(8, 0))
            self.btn_detail.configure(text="细分乐器  ▾")
        else:
            self.detail.pack_forget()
            self.btn_detail.configure(text="细分乐器  ▸")

    def toggle_log(self):
        self.log_open = not self.log_open
        if self.log_open:
            self.log_frame.pack(fill="both", expand=True, pady=(4, 0))
            self.btn_log.configure(text="运行日志  ▾")
        else:
            self.log_frame.pack_forget()
            self.btn_log.configure(text="运行日志  ▸")

    def on_drop_files(self, files: list[str]):
        p = next((f for f in files if Path(f).exists()), None)
        if p:
            self.set_input(Path(p))

    def logline(self, s: str):
        self.log.configure(state="normal")
        self.log.insert("end", s.rstrip() + "\n")
        self.log.yview_moveto(1.0)
        if int(self.log.index("end-1c").split(".")[0]) > 400:
            self.log.delete("1.0", "150.0")
        self.log.configure(state="disabled")

    def set_input(self, path: Path):
        self.var_path = str(path)
        self.lbl_file.configure(text=path.name)
        i = audio_info(path)
        self.lbl_info.configure(text=(f"{human_size(path.stat().st_size)}"
                                      + (f"  ·  {i}" if i else "")))
        out = path.parent / (path.stem + "_sfx")
        self.var_out.set(f"输出位置：{out}")
        save_recent(str(path))
        self.set_status("已选择文件")

    def pick_file(self):
        if self.busy:
            return
        path = filedialog.askopenfilename(
            title="选择要提取音效的视频或音频",
            filetypes=[
                ("视频/音频", "*.mp4 *.mov *.mkv *.avi *.webm *.m4v *.wav *.mp3 *.m4a *.flac *.aac"),
                ("所有文件", "*.*"),
            ])
        if path:
            self.set_input(Path(path))

    def selected_stems(self) -> str:
        picked = [k for k, v in self.var_stems.items() if v.get()]
        return ",".join(picked) if picked else ",".join(DEFAULT_ON)

    def open_out(self):
        if self.outdir and self.outdir.exists():
            subprocess.run(["open", str(self.outdir)], check=False)

    # ------------------------------------------------------------ 运行
    def start(self):
        if self.busy:
            return
        inp = self.var_path
        if not inp:
            messagebox.showinfo("提示", "请先选择一个视频或音频文件。")
            return
        src = Path(inp)
        if not src.exists():
            messagebox.showerror("错误", f"文件不存在：\n{inp}")
            return
        if src.suffix.lower() in VIDEO_EXT and find_ffmpeg() is None:
            ok = messagebox.askyesno(
                "需要安装 ffmpeg",
                "处理视频需要 ffmpeg（一次性安装，约 20-25MB，\n"
                "装进本程序自己的文件夹，不需要 Homebrew）。\n\n"
                "现在自动下载安装吗？装完会自动开始提取。")
            if not ok:
                return
            self._begin_ff_install()
            return

        self.outdir = src.parent / (src.stem + "_sfx")
        cmd = [sys.executable, str(CORE), str(src), str(self.outdir),
               "--stems", self.selected_stems(),
               "--device", detect_device()]
        if self.var_raw.get():
            cmd.append("--raw")

        self.busy = True
        self.btn_start.configure(state="disabled")
        self.btn_cancel.configure(state="normal")
        self.btn_open.configure(state="disabled")
        self.btn_pick.configure(state="disabled")
        self._progress = 0.0
        self.var_pct.set("0%")
        self._draw_progress()
        self.set_status("启动中…", 0)
        self.logline(f"$ {' '.join(cmd)}")
        if not self.log_open:
            self.toggle_log()

        self.proc = subprocess.Popen(
            cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, bufsize=1, cwd=str(PKG))
        threading.Thread(target=self._reader, daemon=True).start()

    def cancel(self):
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
            self.set_status("正在取消…")

    def _begin_ff_install(self):
        self.busy = True
        self.btn_start.configure(state="disabled")
        self.btn_cancel.configure(state="disabled")
        self.set_status("正在下载 ffmpeg…", 0)
        self.logline("[ffmpeg] 开始自动下载安装…")

        def progress(got: int, total: int) -> None:
            self.q.put(("__FFPROG__", got, total))

        def worker() -> None:
            try:
                path = install_ffmpeg(progress)
                self.q.put(("__FFOK__", str(path)))
            except Exception as e:
                self.q.put(("__FFERR__", str(e)))

        threading.Thread(target=worker, daemon=True).start()

    def _reader(self):
        assert self.proc and self.proc.stdout
        for line in self.proc.stdout:
            self.q.put(line.rstrip())
        self.q.put(("__DONE__", self.proc.wait()))

    def poll(self):
        try:
            while True:
                item = self.q.get_nowait()
                if isinstance(item, tuple):
                    tag = item[0]
                    if tag == "__FFPROG__":
                        got, total = item[1], item[2]
                        pct = min(100.0, 100.0 * got / max(total, 1))
                        self.set_status(
                            f"下载 ffmpeg… {pct:.0f}%（{got/1e6:.1f}/{total/1e6:.1f}MB）", pct)
                    elif tag == "__FFOK__":
                        self.set_status("ffmpeg 安装完成，开始提取…", 100)
                        self.logline(f"[ffmpeg] 安装完成：{item[1]}")
                        self.busy = False
                        self.root.after(200, self.start)
                        return
                    elif tag == "__FFERR__":
                        self.set_status("ffmpeg 安装失败")
                        self.busy = False
                        self.btn_start.configure(state="normal")
                        self.btn_pick.configure(state="normal")
                        messagebox.showerror(
                            "ffmpeg 安装失败",
                            f"自动下载失败：\n{item[1]}\n\n"
                            "请检查网络后重试，或手动运行包里的「安装ffmpeg_Mac.command」。")
                        return
                    else:
                        self._finished(item[1])
                        return
                self._on_line(item)
        except queue.Empty:
            pass
        self.root.after(100, self.poll)

    def _on_line(self, line: str):
        m = PROG_RE.search(line)
        if m:
            done, total = int(m.group(1)), int(m.group(2))
            self.set_status("分离中…", min(100.0, 100.0 * done / max(total, 1)))
            return
        m = STAGE_RE.match(line.strip())
        if m:
            self.set_status(STAGE_NAMES.get(m.group(1), line))
        self.logline(line)

    def _finished(self, code: int):
        self.busy = False
        self.btn_start.configure(state="normal")
        self.btn_cancel.configure(state="disabled")
        self.btn_pick.configure(state="normal")
        self.proc = None
        if code == 0:
            files = sorted(self.outdir.glob("*.wav")) if self.outdir else []
            self.set_status(f"完成 · 导出 {len(files)} 个文件", 100)
            self.btn_open.configure(state="normal")
            self._fill_results(files)
            if files:
                self.open_out()
        elif code in (1, 15, -15, 143):
            self.set_status("已取消" if code != 1 else "失败（详情见日志）")
        else:
            self.set_status(f"失败（退出码 {code}），详情见日志")

    # ------------------------------------------------------------ 结果
    def _fill_results(self, files: list[Path]):
        self.tree.delete(*self.tree.get_children())
        self.result_files = files
        for i, f in enumerate(files):
            name = f.stem
            zh = ""
            for k, z in STEM_ZH.items():
                if name.endswith("_" + z) or name.endswith(z):
                    zh = z
                    break
            self.tree.insert("", "end", iid=str(i),
                             values=(zh or "音频", f.name, human_size(f.stat().st_size)),
                             tags=("odd",) if i % 2 else ())

    def _selected_paths(self) -> list[Path]:
        out = []
        for iid in self.tree.selection():
            try:
                out.append(self.result_files[int(iid)])
            except Exception:
                pass
        return out

    def play_selected(self):
        ps = self._selected_paths()
        if ps:
            self.player.play(ps[0])

    def ab_selected(self):
        ps = self._selected_paths()
        if len(ps) >= 2:
            self.player.ab(ps[0], ps[1])
        else:
            messagebox.showinfo("A/B 对比", "请先按住 Command 选中两条音频，再点 A/B 对比。")

    def reveal_selected(self):
        ps = self._selected_paths()
        if ps:
            subprocess.run(["open", "-R", str(ps[0])], check=False)

    def on_result_double(self, event):
        ps = self._selected_paths()
        if ps:
            self.player.play(ps[0])


def main() -> int:
    root = tk.Tk()
    App(root)
    root.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
