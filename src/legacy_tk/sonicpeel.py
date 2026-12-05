#!/usr/bin/env python3
"""
SonicPeel — 音效 / 人声分离器（macOS 磨砂玻璃界面）

视觉：半透明磨砂玻璃窗口，自动跟随系统浅色/深色；
      卡片浮在玻璃上、系统原生控件、圆角标题卡、自绘进度条。
功能：选择文件 / 窗口内拖入 / 拖到 .app 图标、勾选导出轨、进度与阶段、
      取消、打开结果、结果列表试听（afplay）、A/B 对比、最近文件、日志折叠、
      **访谈分人**（把人声再拆成每位说话人一条轨）。

底层引擎：
  1) separate.py     三轨分离（Demucs 人声/伴奏 + Bandit 音效 + hard 互斥切分）
  2) diarize_split.py 人声按说话人拆分（CAM++ 声纹 + KMeans）
"""
from __future__ import annotations

import json
import queue
import re
import shutil
import subprocess
import sys
import threading
from pathlib import Path

import tkinter as tk
from tkinter import ttk, filedialog, messagebox

# 原型放在工作区根目录，真实依赖在 sfx-separator-pkg/ 子目录
PKG = Path(__file__).resolve().parent
_PKG_DEPS = PKG / "sfx-separator-pkg"
if _PKG_DEPS.is_dir():
    sys.path.insert(0, str(_PKG_DEPS))

from ffmpeg_setup import find_ffmpeg, install as install_ffmpeg

BASE = _PKG_DEPS if _PKG_DEPS.is_dir() else PKG
CORE = BASE / "separate.py"

# 访谈分人（第二段流水线）：使用独立环境里的 3D-Speaker 声纹模型
DIA_PY = PKG / ".venv-diarize" / "bin" / "python"
DIA_SCRIPT = PKG / "diarize_split.py"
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
TILE_H = 94                            # 三轨选项卡高度（虚线框，不填底色）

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
    """磨砂玻璃背景由 Canvas + 预渲染背景图实现（见 _build），此处仅标记成功。"""
    return {"mode": "image"}


def sync_glass_appearance(refs, dark: bool = False):
    pass


# ---------------------------------------------------------------- 拖拽
_DROP_CALLBACK = None


def setup_drop(root: tk.Tk, on_files, panel=None) -> bool:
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
        title = panel.title() if panel is not None else root.title()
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
        # 内部控件用实心卡片色（不跟着背景透），只有卡片外圈透出桌面
        self.BG = self.theme.p["card"]
        self.glass = None
        self.player = Player(root, self.set_hint)
        self.busy = False
        self.log_open = False
        self.result_files: list[Path] = []
        self.var_path = ""
        # 分人流水线状态
        self.pending_diarize = False     # 本次任务是否要接分人
        self.diarize_phase = False       # 当前是否正处于分人阶段
        self._dia_tracks: list[Path] = []
        self._dia_note = ""
        self._head_icon = None

        # ===== 双层窗口：外层玻璃框（半透明透桌面 + 系统标题栏）
        #       + 内层实色内容卡片（承载所有控件，不跟着透） =====
        self.host = root
        root.title("SonicPeel")
        _sh = root.winfo_screenheight()
        root.geometry(f"780x{min(1180, _sh - 100)}")
        root.minsize(700, 760)
        try:
            root.configure(bg="#b9cde8")          # 玻璃色调
            # 注意：macOS 的 Tk 里，内层 Toplevel 的 alpha 会被外层 -alpha 级联，
            # 只要外层设了 0.xx，卡片和文字就会一起发白变虚（实测 panel 报 1.0 也不生效）。
            # 所以这里保持 1.0：玻璃质感由预渲染的 glass_bg 底图提供，换来文字清晰。
            root.attributes("-alpha", 1.0)
        except Exception:
            pass

        # 内层无边框实色窗口，所有控件挂在它上面。
        # macOS 上 -alpha 会级联到子窗口，这里显式设回 1.0 保证卡片完全不透明。
        panel = tk.Toplevel(root)
        panel.overrideredirect(True)
        panel.configure(bg=self.theme.p["card"])
        panel.title("__sfx_content__")
        try:
            panel.attributes("-alpha", 1.0)
        except Exception:
            pass
        self.panel = panel
        self.root = panel   # 后续 _build 等内容都放到实色卡片上

        self._build()
        root.update_idletasks()
        root.update()
        self._place_panel()
        root.bind("<Configure>", lambda e: self._place_panel())
        root.after(80, self._place_panel)

        self.drop_ok = setup_drop(root, self.on_drop_files, panel)
        self._apply_theme()

        root.after(100, self.poll)
        root.after(1200, self._theme_tick)

        for a in sys.argv[1:]:
            if Path(a).exists():
                self.set_input(Path(a).resolve())
                self.start()
                break

    def _place_panel(self, event=None):
        """内层实色卡片对齐到外层玻璃框内，四周留出玻璃边框透出桌面。"""
        try:
            self.host.update_idletasks()
            x = self.host.winfo_x()
            y = self.host.winfo_y()
            w = self.host.winfo_width()
            h = self.host.winfo_height()
            pad = 14          # 玻璃边框宽度（透出桌面）
            top = 32          # 顶部让出系统标题栏
            self.panel.geometry(f"{max(100, w - pad * 2)}x{max(100, h - pad - top - 6)}+{x + pad}+{y + top}")
            # 必须显式置顶：否则内层实色卡片会被外层玻璃框的 alpha 层压住而一起变虚
            self.panel.lift()
            self.panel.attributes("-topmost", True)
        except Exception:
            pass

    # ------------------------------------------------------------ 构建辅助
    @staticmethod
    def _card_png(w, h, radius, fill, outline):
        """生成带真实 alpha 的圆角卡片 PNG（纯 Python，无第三方库）。

        透明 Canvas 的边角在 macOS Tk 会渲染成黑色；带 alpha 的 PNG 则能
        真正透出底层磨砂玻璃，这是实现"卡片实色 + 圆角外透玻璃"的可靠方式。
        """
        import zlib, struct, math
        w = max(int(w), 8); h = max(int(h), 8); radius = max(0, min(int(radius), w//2, h//2))

        def rgb(hexs):
            hexs = hexs.lstrip("#")
            return tuple(int(hexs[i:i+2], 16) for i in (0, 2, 4))
        fc = rgb(fill); oc = rgb(outline)

        def inside(x, y):
            x0, y0, x1, y1 = 0, 0, w - 1, h - 1
            if not (x0 <= x <= x1 and y0 <= y <= y1):
                return -1
            cx = cy = None
            if x < x0 + radius and y < y0 + radius: cx, cy = x0 + radius, y0 + radius
            elif x > x1 - radius and y < y0 + radius: cx, cy = x1 - radius, y0 + radius
            elif x < x0 + radius and y > y1 - radius: cx, cy = x0 + radius, y1 - radius
            elif x > x1 - radius and y > y1 - radius: cx, cy = x1 - radius, y1 - radius
            if cx is None:
                return min(x - x0, x1 - x, y - y0, y1 - y)
            return radius - math.hypot(x - cx, y - cy)

        raw = bytearray()
        for y in range(h):
            raw.append(0)
            for x in range(w):
                d = inside(x, y)
                if d < 0:
                    raw += bytes((0, 0, 0, 0))
                elif d < 1.0:
                    raw += bytes((oc[0], oc[1], oc[2], 255))
                else:
                    raw += bytes((fc[0], fc[1], fc[2], 255))

        def chunk(t, d):
            return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xffffffff)
        png = b"\x89PNG\r\n\x1a\n"
        png += chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 6, 0, 0, 0))
        png += chunk(b"IDAT", zlib.compress(bytes(raw), 6))
        png += chunk(b"IEND", b"")
        return png

    def _card(self, parent, gap=12, radius=14, pad=16):
        """一张实色圆角卡片：透明 Frame（create_window 嵌入）+ PNG 圆角底 + body。

        结构：bg_canvas --create_window--> holder(透明Frame)
                        --pack--> card_label(PNG 圆角底)
                        --place--> body(透明Frame，承载实色控件)
        PNG 的真实 alpha 圆角外透出磨砂玻璃，不发黑。
        返回 body，卡片由 _layout_cards 垂直排布。
        """
        holder = tk.Frame(self.bg_canvas, bg=TRANSPARENT_BG)
        holder._card_gap = gap
        card_label = tk.Label(holder, bd=0, highlightthickness=0, bg=TRANSPARENT_BG)
        card_label.pack(fill="both", expand=True)
        # body 用卡片实色（不透明）：place 的透明 Frame 在 macOS Tk 会渲染成黑
        body = tk.Frame(holder, bg=self.theme.p["card"])
        self._card_photos: dict = getattr(self, "_card_photos", {})

        def redraw(event=None):
            body.update_idletasks()
            w = self.bg_canvas.winfo_width() - 32
            if w < 40:
                w = body.winfo_reqwidth() + pad * 2
            h = body.winfo_reqheight() + pad * 2
            P = self.theme.p
            png = self._card_png(w, h, radius, P["card"], P["card_border"])
            photo = tk.PhotoImage(data=png)
            self._card_photos[card_label] = photo   # 防止被 GC
            card_label.configure(image=photo, width=w, height=h)
            body.place(x=pad, y=pad, width=max(w - pad * 2, 40))
            self._layout_cards()
        body.bind("<Configure>", redraw)
        card_label.after(30, redraw)
        body._card_cvs = card_label
        item = self.bg_canvas.create_window(0, 0, window=holder, anchor="nw")
        self._card_items.append((item, holder))
        self._card_canvases.append((card_label, body, radius, pad))
        self._layout_cards()
        return body

    def _layout_cards(self):
        """把所有卡片按创建顺序垂直排布在玻璃画布上，卡片间留 gap。"""
        y = 14
        cw = max(self.bg_canvas.winfo_width() - 32, 100)
        for item, holder in self._card_items:
            holder.update_idletasks()
            h = holder.winfo_reqheight()
            if h < 20:
                h = 60
            self.bg_canvas.coords(item, 16, y)
            self.bg_canvas.itemconfigure(item, width=cw)
            y += h + getattr(holder, "_card_gap", 12)
        # 标题卡宽度随布局变化，重绘文字与徽章
        if getattr(self, "head", None) is not None:
            self.head.update_idletasks()
            self._draw_head()
        # 重新生成每张卡片的圆角 PNG（宽度/高度随布局变化）
        self._card_photos: dict = getattr(self, "_card_photos", {})
        P = self.theme.p
        for label, body, radius, pad in getattr(self, "_card_canvases", []):
            try:
                body.update_idletasks()
                ch = body.winfo_reqheight() + pad * 2
                png = self._card_png(cw, ch, radius, P["card"], P["card_border"])
                photo = tk.PhotoImage(data=png)
                self._card_photos[label] = photo
                label.configure(image=photo, width=cw, height=ch)
                body.place(x=pad, y=pad, width=max(cw - pad * 2, 40))
            except Exception:
                pass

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
        self._card_canvases = []
        self._card_items = []

        # ===== 磨砂玻璃底图铺满 panel：卡片之间露出玻璃间隙 =====
        bgpath = PKG / "glass_bg_panel.png"
        self._glass_photo = None
        if bgpath.exists():
            try:
                self._glass_photo = tk.PhotoImage(file=str(bgpath))
            except Exception:
                self._glass_photo = None
        self.bg_canvas = tk.Canvas(self.root, highlightthickness=0, bd=0, bg=P["card"])
        self.bg_canvas.place(relx=0, rely=0, relwidth=1, relheight=1)
        if self._glass_photo is not None:
            self._bg_item = self.bg_canvas.create_image(0, 0, image=self._glass_photo,
                                                         anchor="nw")

        # 背景图随画布缩放：保持铺满
        def fit_bg(event=None):
            pass
        self.bg_canvas.bind("<Configure>", lambda e: (self._layout_cards(), fit_bg(e)))

        # ---- ① 标题卡（holder → PNG 圆角底 + 内容画布，圆角外透玻璃） ----
        head_holder = tk.Frame(self.bg_canvas, bg=TRANSPARENT_BG)
        head_holder._card_gap = 12
        head_label = tk.Label(head_holder, bd=0, highlightthickness=0, bg=TRANSPARENT_BG)
        head_label.pack(fill="both", expand=True)
        self.head = tk.Canvas(head_holder, height=96, highlightthickness=0,
                              bg=P["card"])
        self.head.place(x=2, y=2)
        self._head_item = self.bg_canvas.create_window(0, 0, window=head_holder, anchor="nw")
        self._card_items.append((self._head_item, head_holder))
        self._card_canvases.append((head_label, self.head, 16, 24))
        self._layout_cards()

        # ---- ② 文件投放卡 ----
        drop_card = self._card(self.bg_canvas, gap=12, radius=14)
        drop = tk.Frame(drop_card, highlightthickness=0, bg=P["drop_bg"])
        drop.pack(fill="x", padx=2, pady=2)
        self.drop_frame = drop
        inner = tk.Frame(drop, bg=P["drop_bg"])
        inner.pack(fill="both", expand=True, padx=14, pady=12)
        self.drop_inner = inner
        self.drop_icon = tk.Canvas(inner, width=40, height=40,
                                  highlightthickness=0, bg=P["drop_bg"])
        self.drop_icon.pack(side="left", padx=(0, 14))
        self.lbl_drop_title = tk.Label(inner, text="把视频或音频拖到这里",
                                       bg=P["drop_bg"], fg=P["text"],
                                       font=("Helvetica", 13, "bold"), anchor="w")
        self.lbl_drop_title.pack(anchor="w")
        self.lbl_drop_sub = tk.Label(
            inner, text="或点击右侧选择文件；也可以把文件拖到「SonicPeel.app」图标上",
            bg=P["drop_bg"], fg=P["sub"], font=("Helvetica", 10), anchor="w")
        self.lbl_drop_sub.pack(anchor="w", pady=(2, 0))
        self.btn_pick = ttk.Button(inner, text="选择文件…", command=self.pick_file)
        self.btn_pick.pack(side="right", padx=(10, 0))
        for w in (drop, inner, self.lbl_drop_title, self.lbl_drop_sub, self.drop_icon):
            w.bind("<Button-1>", lambda e: self.pick_file() if not self.busy else None)

        # ---- ③ 导出设置卡（文件信息 + 导出内容 + 三轨选择） ----
        seg_card = self._card(self.bg_canvas, gap=12, radius=14)
        seg = tk.Frame(seg_card, bg=TRANSPARENT_BG)
        seg.pack(fill="x")
        self._tk_frames.append(seg)
        self.seg_frame = seg

        info = self._frame(seg)
        info.pack(fill="x", pady=(0, 10))
        self.lbl_file = self._label(info, "尚未选择文件", "text", 11)
        self.lbl_file.pack(side="left")
        self.lbl_info = self._label(info, "", "sub", 10)
        self.lbl_info.pack(side="right")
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
            # 只用一圈虚线框圈出区域：框内不填任何底色，和外层页面是同一块底，连成一片
            cvs = tk.Canvas(cards, height=TILE_H, highlightthickness=0, bd=0,
                            bg=P["card"], cursor="pointinghand")
            cvs.grid(row=0, column=i, sticky="nsew", padx=(0 if i == 0 else 10, 0))
            cards.grid_columnconfigure(i, weight=1)
            self.stem_cards[key] = dict(cvs=cvs, zh=zh, desc=desc)
            cvs.bind("<Button-1>", lambda e, k=key: self._toggle(k))
            cvs.bind("<Configure>", lambda e, k=key: self._sync_card(k))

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

        # ---- 访谈分人（增加的一段流水线，可选） ----
        dsep = tk.Frame(seg, height=1, bg=P["line"])
        dsep.pack(fill="x", pady=(12, 10))

        self.var_diarize = tk.BooleanVar(value=False)
        self.cb_diarize = self._check(
            seg, "访谈分人：把人声再拆成每位说话人一条轨", self.var_diarize,
            command=self._sync_diarize)
        self.cb_diarize.configure(font=("Helvetica", 11, "bold"))
        self.cb_diarize.pack(anchor="w")

        drow = self._frame(seg)
        drow.pack(fill="x", pady=(6, 0))
        self.lbl_diar_n = self._label(drow, "说话人数", "sub", 10)
        self.lbl_diar_n.pack(side="left")
        self.var_spknum = tk.StringVar(value="自动")
        self.om_spknum = ttk.Combobox(drow, textvariable=self.var_spknum,
                                      values=["自动", "2 人", "3 人", "4 人"],
                                      width=7, state="disabled")
        self.om_spknum.pack(side="left", padx=(8, 0))
        self.lbl_diar_hint = self._label(
            drow, "只识别到 1 人时，按原来的单人方式导出", "sub2", 9)
        self.lbl_diar_hint.pack(side="left", padx=(12, 0))
        self._sync_diarize()

        self.sep = tk.Frame(seg, height=1, bg=P["line"])
        self.sep.pack(fill="x", pady=10)
        self.var_raw = tk.BooleanVar(value=False)
        self.cb_raw = self._check(seg, "音效保留原始电平（默认已放大到可听音量）",
                                  self.var_raw)
        self.cb_raw.pack(anchor="w")

        # ---- ④ 控制卡（输出位置 + 操作按钮 + 进度） ----
        ctrl_card = self._card(self.bg_canvas, gap=12, radius=14)
        ctrl = tk.Frame(ctrl_card, bg=TRANSPARENT_BG)
        ctrl.pack(fill="x")
        self._tk_frames.append(ctrl)

        outrow = self._frame(ctrl)
        outrow.pack(fill="x", pady=(0, 10))
        self.var_out = tk.StringVar(value="输出位置：选择文件后自动确定（与文件同目录）")
        self.lbl_out = self._label(outrow, "", "sub", 10)
        self.lbl_out.configure(textvariable=self.var_out)
        self.lbl_out.pack(side="left")

        # ---- 操作按钮 ----
        btn = self._frame(ctrl)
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
        prog = self._frame(ctrl)
        prog.pack(fill="x", pady=(0, 4))
        self.var_status = tk.StringVar(value="就绪")
        self.lbl_status = self._label(prog, "", "text", 11, "bold")
        self.lbl_status.configure(textvariable=self.var_status)
        self.lbl_status.pack(side="left")
        self.var_pct = tk.StringVar(value="")
        self.lbl_pct = self._label(prog, "", "sub", 10)
        self.lbl_pct.configure(textvariable=self.var_pct)
        self.lbl_pct.pack(side="right")
        self.bar_canvas = tk.Canvas(ctrl, height=8, highlightthickness=0, bg=TRANSPARENT_BG)
        self.bar_canvas.pack(fill="x", pady=(4, 2))
        self._progress = 0.0

        # ---- ⑤ 结果卡 ----
        res_card = self._card(self.bg_canvas, gap=12, radius=14)
        res = tk.Frame(res_card, bg=TRANSPARENT_BG)
        res.pack(fill="x")
        self._tk_frames.append(res)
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

        # ---- ⑥ 日志卡（默认折叠） ----
        log_card = self._card(self.bg_canvas, gap=0, radius=14, pad=12)
        logbar = tk.Frame(log_card, bg=TRANSPARENT_BG)
        logbar.pack(fill="x")
        self._tk_frames.append(logbar)
        self.btn_log = ttk.Button(logbar, text="运行日志  ▸", command=self.toggle_log)
        self.btn_log.pack(side="left")
        self.lbl_hint = self._label(logbar, "", "sub", 9)
        self.lbl_hint.pack(side="right")
        self.log_frame = tk.Frame(log_card, bg=TRANSPARENT_BG)
        self._tk_frames.append(self.log_frame)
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
        w = max(c.winfo_width(), 400)
        h = max(c.winfo_height(), 96)
        self._round_rect(c, 0, 0, w, h, 16, fill=P["card"], outline="")
        # 头像：绿黄玻璃波形圆（保持引用，否则 Tk 会回收不显示）
        if self._head_icon is None:
            try:
                raw = tk.PhotoImage(file=str(PKG / "sonicpeel_icon_round.png"))
                self._head_icon = raw.subsample(2) if raw.width() > 52 else raw
            except Exception:
                self._head_icon = False
        if self._head_icon:
            c.create_image(46, 47, image=self._head_icon)
        else:
            self._round_rect(c, 20, 22, 72, 72, 26, fill=P["accent"], outline=P["accent"])
            c.create_text(46, 47, text="S", fill=P["accent_fg"],
                          font=("Helvetica", 22, "bold"))
        c.create_text(92, 34, text="SonicPeel", anchor="w", fill=P["text"],
                      font=("Helvetica", 19, "bold"))
        c.create_text(92, 64, text="人声 · 伴奏 · 音效   分轨提取，可再按说话人拆分",
                      anchor="w", fill=P["sub"], font=("Helvetica", 11))
        self._round_rect(c, w - 176, 30, w - 20, 64, 17,
                         fill=P["chip"], outline=P["card_border"])
        # 重绘时沿用当前状态（否则一改窗口尺寸就退回"就绪"）
        try:
            _cur = self.var_status.get() or "就绪"
        except Exception:
            _cur = "就绪"
        self._head_status = c.create_text(
            w - 98, 47, text=_cur if len(_cur) <= 12 else _cur[:11] + "…",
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

    @staticmethod
    def _dashed_round_rect(c, x1, y1, x2, y2, r, color, width=1.4,
                           dash=5, gap=4, steps=10):
        """圆角虚线框：沿路径手工切段画短线，不填色（保证虚线拐角也连续）。"""
        import math
        r = max(0, min(r, (x2 - x1) / 2, (y2 - y1) / 2))
        pts = []
        for cx, cy, a0 in ((x2 - r, y1 + r, -90), (x2 - r, y2 - r, 0),
                           (x1 + r, y2 - r, 90), (x1 + r, y1 + r, 180)):
            for i in range(steps + 1):
                a = math.radians(a0 + 90.0 * i / steps)
                pts.append((cx + r * math.cos(a), cy + r * math.sin(a)))
        pts.append(pts[0])

        on, remain, run = True, float(dash), []
        for i in range(len(pts) - 1):
            (ax, ay), (bx, by) = pts[i], pts[i + 1]
            seg = math.hypot(bx - ax, by - ay)
            if seg < 1e-9:
                continue
            t = 0.0
            while t < seg - 1e-9:
                step = min(remain, seg - t)
                p0 = (ax + (bx - ax) * t / seg, ay + (by - ay) * t / seg)
                t += step
                p1 = (ax + (bx - ax) * t / seg, ay + (by - ay) * t / seg)
                if on:
                    run.extend(p0)
                    run.extend(p1)
                remain -= step
                if remain <= 1e-9:
                    if on and len(run) >= 4:
                        c.create_line(*run, fill=color, width=width,
                                      capstyle="butt")
                    run = []
                    on = not on
                    remain = float(dash if on else gap)
        if on and len(run) >= 4:
            c.create_line(*run, fill=color, width=width, capstyle="butt")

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
        c = d["cvs"]
        w, h = c.winfo_width(), c.winfo_height()
        if w <= 1 or h <= 1:      # 还没完成布局，等 <Configure> 再来
            return
        on = self.var_stems[key].get()
        c.configure(bg=P["card"])
        c.delete("all")

        # ① 虚线圆角框：只描边、不填色 —— 框内就是页面本身，不做成独立小卡片
        self._dashed_round_rect(c, 1.5, 1.5, w - 1.5, h - 1.5, 10,
                                color=P["accent"] if on else P["card_border"],
                                width=1.4, dash=5, gap=4)

        # ② 左上角圆形勾选标记（实心=已选中，空心=未选）
        cx, cy, r = 27, 27, 11
        if on:
            c.create_oval(cx - r, cy - r, cx + r, cy + r,
                          fill=P["accent"], outline="")
            c.create_text(cx, cy - 1, text="✓", fill=P["accent_fg"],
                          font=("Helvetica", 12, "bold"))
        else:
            c.create_oval(cx - r, cy - r, cx + r, cy + r,
                          fill="", outline=P["chip"], width=1.6)

        # ③ 标题 + 说明
        tx = cx + r + 10
        c.create_text(tx, cy - 7, text=d["zh"], anchor="w", fill=P["text"],
                      font=("Helvetica", 12, "bold"))
        c.create_text(tx, cy + 9, text=d["desc"], anchor="w", fill=P["sub"],
                      font=("Helvetica", 9), width=max(w - tx - 14, 60))

        # ④ 左下角自绘勾选框
        box, by = 14, h - 30
        if on:
            c.create_rectangle(16, by, 16 + box, by + box,
                               fill=P["accent"], outline=P["accent"])
            c.create_text(16 + box / 2, by + box / 2 - 1, text="✓",
                          fill=P["accent_fg"], font=("Helvetica", 9, "bold"))
        else:
            c.create_rectangle(16, by, 16 + box, by + box,
                               fill="", outline=P["chip"], width=1.4)
        c.create_text(16 + box + 7, by + box / 2, text="导出此轨", anchor="w",
                      fill=P["text"], font=("Helvetica", 10))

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
            self.head.configure(bg=P["card"])
            self.bar_canvas.configure(bg=TRANSPARENT_BG)
            self.bg_canvas.configure(bg=P["card"])
            self.sep.configure(bg=P["line"])
        except Exception:
            pass
        # 主题色变化：重建所有圆角卡片 PNG
        self._layout_cards()
        self.drop_frame.configure(bg=P["drop_bg"], highlightbackground=P["drop_border"])
        self.drop_inner.configure(bg=P["drop_bg"])
        self.drop_icon.configure(bg=P["drop_bg"])
        self.drop_icon.delete("all")
        self._round_rect(self.drop_icon, 1, 1, 39, 39, 10,
                         fill=P["drop_bg"], outline=P["drop_border"])
        self.drop_icon.create_text(20, 20, text="↥", fill=P["accent"],
                                   font=("Helvetica", 18, "bold"))
        self.lbl_drop_title.configure(bg=P["drop_bg"], fg=P["text"])
        self.lbl_drop_sub.configure(bg=P["drop_bg"], fg=P["sub"])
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
            P = self.theme.p
            self.BG = P["card"]
            try:
                self.host.configure(bg="#2b3a67" if self.theme.dark else "#b9cde8")
                self.panel.configure(bg=P["card"])
            except Exception:
                pass
            self._apply_theme()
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
    def _sync_diarize(self):
        """分人开关联动：关闭时人数下拉置灰。"""
        on = bool(self.var_diarize.get())
        P = self.theme.p
        try:
            self.om_spknum.configure(state="readonly" if on else "disabled")
            self.lbl_diar_n.configure(fg=P["sub"] if on else P["sub2"])
            self.lbl_diar_hint.configure(fg=P["sub"] if on else P["sub2"])
        except Exception:
            pass

    def spokespersons(self):
        """解析界面上的说话人数：None 表示自动。"""
        s = (self.var_spknum.get() or "").strip()
        m = re.match(r"^(\d+)", s)
        return int(m.group(1)) if m else None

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

        # ---- 访谈分人准备 ----
        self.pending_diarize = bool(self.var_diarize.get())
        self.diarize_phase = False
        self._dia_tracks = []
        self._dia_note = ""
        if self.pending_diarize:
            if not (DIA_PY.exists() and DIA_SCRIPT.exists()):
                self.pending_diarize = False
                messagebox.showwarning(
                    "分人组件缺失",
                    "找不到分人运行环境或脚本，本次只做三轨分离。\n\n"
                    f"{DIA_PY}\n{DIA_SCRIPT}")
            elif not self.var_stems["vocals"].get():
                # 分人的原料就是人声轨，勾了分人必须同时导出人声
                self.var_stems["vocals"].set(True)
                self._sync_card("vocals")
                self.logline("[分人] 已自动勾选「人声」——分人需要先导出人声轨")

        cmd = [sys.executable, str(CORE), str(src), str(self.outdir),
               "--stems", self.selected_stems(),
               "--device", detect_device()]
        if self.var_raw.get():
            cmd.append("--raw")
        if self.pending_diarize:
            # 分人要用 Bandit 的 speech/music/effects 参考，给人声压掉背景残留
            cmd.append("--keep-refs")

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
            if self.diarize_phase:
                # 分人阶段被取消：三轨结果已在磁盘上，直接收尾不再分人
                self.diarize_phase = False
                self.pending_diarize = False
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
        except Exception as e:                 # 单行解析出错不能拖死整个轮询
            self.logline(f"[界面] 输出解析异常：{e}")

        # 兜底：子进程已退出且队列已空，就直接收尾。
        # （不能只依赖 __DONE__ 消息，reader 线程在极端情况下可能来不及投递）
        if self.proc is not None:
            try:
                rc = self.proc.poll()
            except Exception:
                rc = None
            if rc is not None and self.q.empty():
                self._finished(rc)
                return

        self.root.after(100, self.poll)

    def _on_line(self, line: str):
        # 分人阶段：diarize_split.py 用 [n/4] 标阶段
        if self.diarize_phase:
            m4 = re.match(r"^\[(\d)/4\]\s*(.*)$", line.strip())
            if m4:
                msg = (m4.group(2) or "").strip().rstrip(".…")
                self.set_status(msg[:14] or "按说话人拆分…",
                                90 + int(m4.group(1)) * 2)
            self.logline(line)
            return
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
        self.proc = None
        # ---- 阶段一（三轨分离）成功，且本次要求分人 → 接着跑阶段二 ----
        if code == 0 and self.pending_diarize and not self.diarize_phase:
            self._start_diarize()
            return
        # ---- 阶段二（分人）结束 ----
        if self.diarize_phase:
            self.diarize_phase = False
            if code == 0:
                self._diarize_done()
            else:
                self.logline(f"[分人] 分人进程异常退出（{code}），保留三轨结果")
                self._dia_note = "分人失败"
                self.pending_diarize = False
                self._wrap_up()
            return

        self.busy = False
        self.btn_start.configure(state="normal")
        self.btn_cancel.configure(state="disabled")
        self.btn_pick.configure(state="normal")
        if code == 0:
            self._wrap_up()
        elif code in (1, 15, -15, 143):
            self.set_status("已取消" if code != 1 else "失败（详情见日志）")
        else:
            self.set_status(f"失败（退出码 {code}），详情见日志")

    # ------------------------------------------------------------ 访谈分人
    def _start_diarize(self):
        """三轨分离完成后，把人声轨按说话人再拆一次。"""
        self.diarize_phase = True
        try:
            outs = sorted(self.outdir.glob("*_人声.wav")) if self.outdir else []
            if not outs:
                self.logline("[分人] 没有找到人声轨，跳过分人")
                self.diarize_phase = False
                self.pending_diarize = False
                self._dia_note = ""
                self._wrap_up()
                return

            vocal = outs[0]
            spk_dir = self.outdir / ".diarize"     # 点开头，Finder 默认不显示
            # 注意：某些环境下 mkdir(exist_ok=True) 仍会抛 EEXIST，这里显式吞掉
            if not spk_dir.is_dir():
                try:
                    spk_dir.mkdir(parents=True, exist_ok=True)
                except FileExistsError:
                    pass

            cmd = [str(DIA_PY), str(DIA_SCRIPT), str(vocal), str(spk_dir),
                   "--refs-dir", str(self.outdir)]
            n = self.spokespersons()
            if n:
                cmd += ["--speakers", str(n)]

            self.set_status("按说话人拆分…", 90)
            self.btn_start.configure(state="disabled")
            self.btn_cancel.configure(state="normal")
            self.logline(f"$ {' '.join(cmd)}")
            self.proc = subprocess.Popen(
                cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                text=True, bufsize=1, cwd=str(PKG))
            threading.Thread(target=self._reader, daemon=True).start()
        except Exception as e:
            # 分人起不来不能拖死界面：记录后按三轨结果收尾
            self.logline(f"[分人] 启动失败：{type(e).__name__}: {e}")
            self.diarize_phase = False
            self.pending_diarize = False
            self._dia_note = "分人失败"
            self._wrap_up()

    def _diarize_done(self):
        """整理分人结果：>=2 人才额外导出说话人轨，1 人就按原样。"""
        spk_dir = self.outdir / ".diarize" if self.outdir else None
        tracks = sorted(spk_dir.glob("说话人*.wav")) if spk_dir else []
        n = len(tracks)
        self._dia_tracks = []
        if n >= 2:
            for t in tracks:
                dst = self.outdir / f"{t.stem}_人声.wav"
                try:
                    shutil.copy(t, dst)
                    self._dia_tracks.append(dst)
                except Exception as e:
                    self.logline(f"[分人] 复制 {t.name} 失败：{e}")
            self._dia_note = f"分人 {n} 位"
            self.logline(f"[分人] 识别到 {n} 位说话人，已额外导出 "
                         f"{len(self._dia_tracks)} 条说话人音轨（原人声轨保留）")
        elif n == 1:
            self._dia_note = "单人·未拆分"
            self.logline("[分人] 只识别到 1 位说话人，按原来的单人方式导出"
                         "（不额外生成说话人轨）")
        else:
            self._dia_note = "分人失败"
            self.logline("[分人] 没有生成任何说话人音轨，保留三轨结果")
        self.pending_diarize = False
        self._wrap_up()

    def _wrap_up(self):
        """统一收尾：刷新状态、结果列表、打开输出目录。"""
        self.busy = False
        self.btn_start.configure(state="normal")
        self.btn_cancel.configure(state="disabled")
        self.btn_pick.configure(state="normal")
        self.proc = None
        # 清掉分人阶段用的隐藏参考文件（.ref_*.wav / .vocal_clean.wav），别占用户空间
        try:
            if self.outdir:
                for p in self.outdir.glob(".ref_*.wav"):
                    p.unlink(missing_ok=True)
                for p in (self.outdir / ".diarize").glob(".vocal_clean.wav"):
                    p.unlink(missing_ok=True)
        except Exception:
            pass
        files = sorted(self.outdir.glob("*.wav")) if self.outdir else []
        note = getattr(self, "_dia_note", "")
        if note and note.startswith("分人 "):
            self.set_status(f"完成 · {len(files)} 个文件 · {note}", 100)
        else:
            self.set_status(f"完成 · 导出 {len(files)} 个文件", 100)
        self.btn_open.configure(state="normal")
        self._fill_results(files)
        if files:
            self.open_out()

    # ------------------------------------------------------------ 结果
    def _fill_results(self, files: list[Path]):
        self.tree.delete(*self.tree.get_children())
        self.result_files = files
        for i, f in enumerate(files):
            name = f.stem
            ms = re.match(r"^说话人(\d+)_人声$", name)
            if ms:
                zh = f"说话人 {ms.group(1)}"
            else:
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
    # 必须先创建唯一的 Tk 根实例，否则 PhotoImage 会绑定到错误的解释器
    root = tk.Tk()
    # --showcase：垫一个渐变背景窗口，便于评估玻璃质感（仅演示用）
    bg = None
    if "--showcase" in sys.argv:
        bg = tk.Toplevel(root)
        bg.title("__showcase_bg__")
        bg.attributes("-fullscreen", True)
        bg.configure(bg="#dfe9f5")
        cv = tk.Canvas(bg, bg="#dfe9f5", highlightthickness=0)
        cv.pack(fill="both", expand=True)
        sw, sh = bg.winfo_screenwidth(), bg.winfo_screenheight()
        for i in range(0, sh, 4):
            t = i / sh
            r = int(210 + 30*t); g = int(225 + 20*t); b = int(240 + 12*t)
            cv.create_rectangle(0, i, sw, i+4, fill=f"#{r:02x}{g:02x}{b:02x}", outline="")
        for (cx, cy, rad, col) in [(sw*0.28, sh*0.32, 300, "#8fb4e8"),
                                    (sw*0.75, sh*0.60, 360, "#e3a8c4"),
                                    (sw*0.55, sh*0.88, 260, "#9fd8c6")]:
            for k in range(14, 0, -1):
                rr = rad*k/14
                cv.create_oval(cx-rr, cy-rr, cx+rr, cy+rr, fill=col, outline="")
        bg.lower()

    App(root)
    if bg is not None:
        sw, sh = bg.winfo_screenwidth(), bg.winfo_screenheight()
        root.geometry(f"780x940+{(sw-780)//2}+{max(40,(sh-940)//2-20)}")
        root.lift()
        root.attributes("-topmost", True)
    if "--snap" in sys.argv:
        # 整屏截图后按窗口坐标裁剪：透明窗口用 -R 直截会变黑，整屏合成才真实
        def snap():
            root.update_idletasks()
            x, y = root.winfo_x(), root.winfo_y()
            w, h = root.winfo_width(), root.winfo_height()
            print("SNAP", x, y, w, h, flush=True)
            subprocess.run(["screencapture", "-x", "-o", "/tmp/_full.png"],
                           capture_output=True, text=True)
            sc = 2  # Retina 逻辑点 -> 像素
            subprocess.run(["sips", "-c", str(h * sc), str(w * sc),
                            "--cropOffset", str(y * sc), str(x * sc),
                            "/tmp/_full.png", "--out", "/tmp/demo_self.png"],
                           capture_output=True, text=True)
            root.after(300, root.destroy)
        root.after(2200, snap)
    root.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
