import AppKit
import QuartzCore

// ============================================================
// SonicPeel —— macOS 原生玻璃界面（正式版）
// 整窗 = 真·NSVisualEffectView 磨砂玻璃（实时透桌面 + 虚化）
// 只有【按钮 / 文字 / 勾选 / 图标 / 虚线框】是实的，面板底色全部透明
// 后台：sfx-separator-pkg/separate.py（三轨）+ diarize_split.py（访谈分人）
// ============================================================

let W: CGFloat = 780
let H: CGFloat = 1080
let PAD: CGFloat = 20
let GAP: CGFloat = 14

func rgb(_ r: CGFloat, _ g: CGFloat, _ b: CGFloat, _ a: CGFloat = 1) -> NSColor {
    return NSColor(calibratedRed: r/255, green: g/255, blue: b/255, alpha: a)
}

let TEXT   = rgb(28, 28, 30)
let SUB    = rgb(96, 96, 102)
let SUB2   = rgb(142, 142, 147)
let ACCENT = rgb(10, 124, 255)
let CHIP   = rgb(236, 236, 241)
let BORDER = rgb(198, 203, 212)
let SEP    = rgb(223, 228, 236)
let DASH   = rgb(10, 124, 255, 0.6)

// ---------- 实色圆角按钮 ----------
class RoundButton: NSButton {
    var onClick: (() -> Void)?
    init(title: String, bg: NSColor, fg: NSColor, radius: CGFloat = 8,
         border: NSColor? = nil, size: CGFloat = 13) {
        super.init(frame: .zero)
        self.title = title
        self.isBordered = false
        self.wantsLayer = true
        self.layer?.cornerRadius = radius
        self.layer?.backgroundColor = bg.cgColor
        if let b = border {
            self.layer?.borderWidth = 1
            self.layer?.borderColor = b.cgColor
        }
        setLabel(title, fg: fg, size: size)
        self.target = self
        self.action = #selector(tap)
    }
    func setLabel(_ s: String, fg: NSColor, size: CGFloat = 13) {
        self.attributedTitle = NSAttributedString(string: s, attributes: [
            .foregroundColor: fg, .font: NSFont.systemFont(ofSize: size, weight: .semibold)
        ])
    }
    func setEnabled(_ on: Bool) {
        super.isEnabled = on
        self.alphaValue = on ? 1.0 : 0.45
    }
    @objc private func tap() { if isEnabled { onClick?() } }
    required init?(coder: NSCoder) { fatalError() }
}

func ghostButton(_ title: String, size: CGFloat = 12) -> RoundButton {
    return RoundButton(title: title, bg: rgb(250, 250, 252), fg: TEXT,
                       border: BORDER, size: size)
}

// ---------- 文字 ----------
func label(_ text: String, _ size: CGFloat, _ color: NSColor, bold: Bool = false) -> NSTextField {
    let tf = NSTextField(labelWithString: text)
    tf.font = NSFont.systemFont(ofSize: size, weight: bold ? .semibold : .regular)
    tf.textColor = color
    tf.backgroundColor = .clear
    tf.isBezeled = false
    tf.drawsBackground = false
    return tf
}

// ---------- 虚线圆角边框 ----------
class DashLayer: CAShapeLayer {}
func dashedBorder(_ view: NSView, color: NSColor, radius: CGFloat, width w: CGFloat = 1.2) {
    view.wantsLayer = true
    let d = DashLayer()
    d.frame = view.bounds
    d.path = CGPath(roundedRect: view.bounds.insetBy(dx: 0.5, dy: 0.5),
                    cornerWidth: radius, cornerHeight: radius, transform: nil)
    d.strokeColor = color.cgColor
    d.fillColor = NSColor.clear.cgColor
    d.lineWidth = w
    d.lineDashPattern = [5, 4]
    view.layer?.addSublayer(d)
}
func refreshDash(_ view: NSView, color: NSColor, radius: CGFloat) {
    guard let layers = view.layer?.sublayers else { return }
    for l in layers {
        (l as? DashLayer).map { d in
            d.frame = view.bounds
            d.path = CGPath(roundedRect: view.bounds.insetBy(dx: 0.5, dy: 0.5),
                            cornerWidth: radius, cornerHeight: radius, transform: nil)
            d.strokeColor = color.cgColor
        }
    }
}

func hLine(in host: NSView, y: CGFloat) {
    let l = NSView(frame: NSRect(x: 0, y: y, width: host.frame.width, height: 1))
    l.wantsLayer = true
    l.layer?.backgroundColor = SEP.cgColor
    l.autoresizingMask = [.width]
    host.addSubview(l)
}

// ---------- 引擎定位 ----------
// 打包态：SonicPeel.app/Contents/Resources/engine/{app,py,cache}
//   app/  = separate.py / diarize_split.py / 随包权重 / ffmpeg / 3D-Speaker
//   py/demucs, py/diarize = 两份自带 CPython 3.11 + 依赖
// 开发态：回退到工程目录里的原环境
struct Engine {
    var appDir: URL            // 工作目录（separate.py 所在）
    var pyDemucs: URL          // 跑分离的解释器
    var pyDiarize: URL         // 跑分人的解释器
    var separateScript: URL
    var diarizeScript: URL
    var cacheDir: URL
    var isBundled: Bool
    var binDir: URL? { isBundled ? appDir.appendingPathComponent("bin") : nil }

    // 子进程环境：模型全走包内，不碰用户 ~/.cache，也不需要联网
    func env() -> [String: String] {
        var e = ProcessInfo.processInfo.environment
        for k in ["PYTHONHOME", "PYTHONPATH", "VIRTUAL_ENV", "PYTHONSTARTUP"] { e.removeValue(forKey: k) }
        e["PYTHONNOUSERSITE"] = "1"
        e["PYTHONDONTWRITEBYTECODE"] = "1"
        if isBundled {
            e["PATH"] = appDir.appendingPathComponent("bin").path + ":/usr/bin:/bin:/usr/sbin:/sbin"
            e["MODELSCOPE_CACHE"] = cacheDir.appendingPathComponent("modelscope").path
            e["MODELSCOPE_LOG_LEVEL"] = "40"
            // 分人模型：直接指向包内缓存目录，3D-Speaker 据此完全离线加载
            e["SONICPEEL_MODEL_CACHE"] = cacheDir
                .appendingPathComponent("modelscope/hub/models").path
            e["TORCH_HOME"] = appDir.appendingPathComponent("hub").path
            e["HF_HOME"] = cacheDir.appendingPathComponent("huggingface").path
            e["XDG_CACHE_HOME"] = cacheDir.path
        }
        return e
    }
}

func engine() -> Engine {
    let res = Bundle.main.resourceURL ?? URL(fileURLWithPath: ".")
    let root = res.appendingPathComponent("engine")
    let pyD = root.appendingPathComponent("py/demucs/bin/python3")
    if FileManager.default.fileExists(atPath: pyD.path) {
        return Engine(appDir: root.appendingPathComponent("app"),
                      pyDemucs: pyD,
                      pyDiarize: root.appendingPathComponent("py/diarize/bin/python3"),
                      separateScript: root.appendingPathComponent("app/separate.py"),
                      diarizeScript: root.appendingPathComponent("app/diarize_split.py"),
                      cacheDir: root.appendingPathComponent("cache"),
                      isBundled: true)
    }
    // 开发态：工程目录里的原环境
    let dev = URL(fileURLWithPath: "/Users/imacpro-12/WorkBuddy/2026-11-30-15-03-55")
    let pkg = dev.appendingPathComponent("sfx-separator-pkg")
    return Engine(appDir: pkg,
                  pyDemucs: pkg.appendingPathComponent(".venv/bin/python"),
                  pyDiarize: dev.appendingPathComponent(".venv-diarize/bin/python"),
                  separateScript: pkg.appendingPathComponent("separate.py"),
                  diarizeScript: dev.appendingPathComponent("diarize_split.py"),
                  cacheDir: dev,
                  isBundled: false)
}

func humanSize(_ n: Int) -> String {
    if n >= 1_000_000 { return String(format: "%.1f MB", Double(n) / 1_000_000) }
    if n >= 1_000 { return String(format: "%.0f KB", Double(n) / 1_000) }
    return "\(n) B"
}

let STEM_ZH = ["人声": "人声", "伴奏（配乐）": "伴奏（配乐）", "音效": "音效",
               "鼓": "鼓", "贝斯": "贝斯", "其他": "其他", "吉他": "吉他", "钢琴": "钢琴"]
func trackName(_ file: String) -> String {
    if file.hasPrefix("说话人"), let r = file.range(of: "_人声") {
        return "说话人 " + file[file.index(file.startIndex, offsetBy: 3)..<r.lowerBound]
    }
    for (suffix, zh) in STEM_ZH.sorted(by: { $0.key.count > $1.key.count }) {
        if file.hasSuffix("_" + suffix + ".wav") || file.hasSuffix(suffix + ".wav") { return zh }
    }
    return "音频"
}

// ============================================================
// 播放器（afplay）
// ============================================================
final class Player {
    private var proc: Process?
    func play(_ url: URL) {
        stop()
        let p = Process()
        p.executableURL = URL(fileURLWithPath: "/usr/bin/afplay")
        p.arguments = [url.path]
        try? p.run()
        proc = p
    }
    func stop() {
        if let p = proc, p.isRunning { p.terminate() }
        proc = nil
    }
    var playing: Bool { return proc?.isRunning ?? false }
}

// ============================================================
// 三轨选项卡（虚线框 + 点击整块切换）
// ============================================================
final class StemTile: NSView {
    let title: String
    let desc: String
    var isOn: Bool = true { didSet { redraw() } }
    private var dash: DashLayer!
    private let dot = NSView()
    private let dotText = label("✓", 13, .white, bold: true)
    private let boxView = NSView()
    private let boxText = label("✓", 9, .white, bold: true)
    private let titleLb: NSTextField
    private let descLb: NSTextField

    init(title: String, desc: String, on: Bool) {
        self.title = title
        self.desc = desc
        titleLb = label(title, 12, TEXT, bold: true)
        descLb = label(desc, 9, SUB)
        super.init(frame: .zero)
        wantsLayer = true
        layer?.backgroundColor = NSColor.clear.cgColor
        dashedBorder(self, color: DASH, radius: 10)
        dash = layer!.sublayers!.first as! DashLayer

        dot.wantsLayer = true
        dot.layer?.cornerRadius = 13
        dot.addSubview(dotText)
        dotText.alignment = .center
        addSubview(dot)
        addSubview(titleLb)
        addSubview(descLb)

        boxView.wantsLayer = true
        boxView.layer?.cornerRadius = 3
        boxView.layer?.borderWidth = 1
        boxView.addSubview(boxText)
        boxText.alignment = .center
        addSubview(boxView)
        let cbt = label("导出此轨", 10, TEXT)
        cbt.frame = NSRect(x: 36, y: 4, width: 100, height: 16)
        addSubview(cbt)

        let click = ClickView()
        click.onClick = { [weak self] in self?.isOn.toggle() }
        addSubview(click)
        redraw()
    }
    override func layout() {
        super.layout()
        let f = bounds
        dash.frame = f
        dash.path = CGPath(roundedRect: f.insetBy(dx: 0.5, dy: 0.5),
                           cornerWidth: 10, cornerHeight: 10, transform: nil)
        dot.frame = NSRect(x: 12, y: f.height - 38, width: 26, height: 26)
        dotText.frame = dot.bounds
        titleLb.frame = NSRect(x: 46, y: f.height - 36, width: f.width - 56, height: 20)
        descLb.frame = NSRect(x: 46, y: f.height - 54, width: f.width - 56, height: 16)
        boxView.frame = NSRect(x: 12, y: 6, width: 13, height: 13)
        boxText.frame = boxView.bounds
        for v in subviews where v is ClickView { v.frame = f }
        redraw()
    }
    private func redraw() {
        dot.layer?.backgroundColor = (isOn ? ACCENT : NSColor.clear).cgColor
        dot.layer?.borderWidth = isOn ? 0 : 1.5
        dot.layer?.borderColor = CHIP.cgColor
        dotText.stringValue = isOn ? "✓" : ""
        boxView.layer?.backgroundColor = (isOn ? ACCENT : NSColor.clear).cgColor
        boxView.layer?.borderColor = (isOn ? ACCENT : CHIP).cgColor
        boxText.stringValue = isOn ? "✓" : ""
        refreshDash(self, color: isOn ? DASH : rgb(160, 166, 178, 0.75), radius: 10)
    }
    required init?(coder: NSCoder) { fatalError() }
}

final class ClickView: NSView {
    var onClick: (() -> Void)?
    override func mouseDown(with event: NSEvent) { onClick?() }
}

// ============================================================
// 主界面
// ============================================================
final class Controller: NSObject, NSApplicationDelegate,
        NSTableViewDataSource, NSTableViewDelegate {

    var window: NSWindow!
    var statusBadgeText: NSTextField!
    var fileInfo: NSTextField!
    var outputInfo: NSTextField!
    var statusText: NSTextField!
    var pctText: NSTextField!
    var barFill: NSView!
    var tiles: [StemTile] = []
    var detailChks: [NSButton] = []
    var detailRow: NSView!
    var detailBtn: RoundButton!
    var cbDiarize: NSButton!
    var spkPopup: NSPopUpButton!
    var cbRaw: NSButton!
    var modeSeg: NSSegmentedControl!
    var modeHint: NSTextField!
    var proChks: [NSButton] = []
    var btnStart: RoundButton!
    var btnCancel: RoundButton!
    var btnOpen: RoundButton!
    var table: NSTableView!
    var logView: NSTextView!
    var logScroll: NSScrollView!
    var logBtn: RoundButton!
    var dropInner: NSView!
    var dropHint: NSTextField!

    let player = Player()
    var inputFile: URL?
    var outdir: URL?
    var proc: Process?
    var busy = false
    var diarizePhase = false
    var pendingDiarize = false
    var pendingPro = false
    var resultFiles: [URL] = []
    var jobStart: Date?
    let eng = engine()
    var back: URL { return eng.appDir }

    // ------------------------------------------------ 启动
    func applicationDidFinishLaunching(_ n: Notification) { }
    // 登录阶段主窗口未显示，禁止因"最后一个窗口关闭"而退出
    func applicationShouldTerminateAfterLastWindowClosed(_ a: NSApplication) -> Bool { return false }
    func application(_ application: NSApplication, openFile filename: String) -> Bool {
        if busy { return false }
        choose(URL(fileURLWithPath: filename))
        return true
    }

    // ------------------------------------------------ UI
    var yTop: CGFloat = 0
    var host: NSView!
    func addSection(height h: CGFloat, build: (NSView) -> Void) -> NSView {
        let s = NSView(frame: NSRect(x: PAD, y: yTop - h, width: W - PAD * 2, height: h))
        s.wantsLayer = true
        s.layer?.backgroundColor = NSColor.clear.cgColor
        yTop = s.frame.minY - GAP
        build(s)
        host.addSubview(s)
        return s
    }

    func buildUI() {
        let content = window.contentView!
        host = NSView(frame: content.bounds)
        host.autoresizingMask = [.width, .height]
        content.addSubview(host)
        yTop = H - 24

        // ---- ① 标题 ----
        _ = addSection(height: 92) { s in
            let icon = NSImageView(frame: NSRect(x: 0, y: 20, width: 52, height: 52))
            if let img = NSImage(named: "AppIcon") ?? NSImage(contentsOfFile:
                Bundle.main.resourcePath! + "/AppIcon.png") {
                icon.image = img
            }
            icon.imageScaling = .scaleProportionallyUpOrDown
            icon.wantsLayer = true
            icon.layer?.cornerRadius = 13
            icon.layer?.masksToBounds = true
            s.addSubview(icon)

            let t = label("SonicPeel", 20, TEXT, bold: true)
            t.frame = NSRect(x: 68, y: 48, width: 360, height: 26); s.addSubview(t)
            let sub = label("人声 · 伴奏 · 音效   分轨提取，可按说话人拆分", 11, SUB)
            sub.frame = NSRect(x: 68, y: 24, width: 460, height: 20); s.addSubview(sub)

            let badge = NSView(frame: NSRect(x: s.frame.width - 176, y: 30,
                                             width: 176, height: 34))
            badge.wantsLayer = true
            badge.layer?.cornerRadius = 17
            badge.layer?.borderWidth = 1
            badge.layer?.borderColor = BORDER.cgColor
            badge.layer?.backgroundColor = rgb(249, 249, 251, 0.92).cgColor
            badge.autoresizingMask = [.minXMargin]
            let bt = label("就绪", 11, TEXT, bold: true)
            bt.frame = badge.bounds.insetBy(dx: 12, dy: 7)
            bt.alignment = .center
            badge.addSubview(bt); s.addSubview(badge)
            self.statusBadgeText = bt
        }

        // ---- ② 投放区 ----
        _ = addSection(height: 104) { s in
            let drop = NSView(frame: NSRect(x: 0, y: 14, width: s.frame.width, height: 76))
            dashedBorder(drop, color: DASH, radius: 10)
            s.addSubview(drop)
            self.dropInner = drop

            let up = label("↥", 22, ACCENT, bold: true)
            up.frame = NSRect(x: 14, y: 24, width: 40, height: 30); up.alignment = .center
            drop.addSubview(up)

            let t = label("把视频或音频拖到这里", 13, TEXT, bold: true)
            t.frame = NSRect(x: 66, y: 44, width: 420, height: 22); drop.addSubview(t)
            let sub = label("或点击右侧选择文件；也可以把文件拖到「SonicPeel.app」图标上", 10, SUB)
            sub.frame = NSRect(x: 66, y: 22, width: 500, height: 18); drop.addSubview(sub)

            let pick = ghostButton("选择文件…")
            pick.frame = NSRect(x: drop.frame.width - 110, y: 22, width: 96, height: 32)
            pick.autoresizingMask = [.minXMargin]
            pick.onClick = { [weak self] in self?.pickFile() }
            drop.addSubview(pick)

            let dv = DropView(frame: drop.bounds)
            dv.onFile = { [weak self] url in self?.choose(url) }
            dv.autoresizingMask = [.width, .height]
            dv.onClick = { [weak self] in self?.pickFile() }
            drop.addSubview(dv, positioned: .below, relativeTo: nil)   // 放到最底层，不挡按钮
        }

        // ---- ③ 导出设置 ----
        _ = addSection(height: 372) { s in
            let f = label("尚未选择文件", 11, SUB)
            f.frame = NSRect(x: 2, y: 344, width: 420, height: 18); s.addSubview(f)
            self.fileInfo = f
            let t = label("导出内容", 12, TEXT, bold: true)
            t.frame = NSRect(x: 2, y: 316, width: 200, height: 20); s.addSubview(t)
            let seg = NSSegmentedControl(labels: ["快档", "精修档"],
                                         trackingMode: .selectOne,
                                         target: self, action: #selector(syncMode))
            seg.selectedSegment = 0
            seg.font = NSFont.systemFont(ofSize: 11)
            seg.frame = NSRect(x: s.frame.width - 200, y: 314, width: 198, height: 26)
            seg.autoresizingMask = [.minXMargin]
            s.addSubview(seg)
            self.modeSeg = seg
            let sub = label("默认导出人声、伴奏、音效三轨；需要更细可展开细分乐器。", 10, SUB)
            sub.frame = NSRect(x: 2, y: 296, width: 520, height: 18); s.addSubview(sub)
            self.modeHint = sub

            let stems = [("人声", "主唱 / 说唱"), ("伴奏（配乐）", "音乐与人声之外的配乐"), ("音效", "动效声 / 环境声")]
            let cw = (s.frame.width - 20) / 3
            for (i, item) in stems.enumerated() {
                let tile = StemTile(title: item.0, desc: item.1, on: true)
                tile.frame = NSRect(x: CGFloat(i) * (cw + 10), y: 176, width: cw, height: 94)
                s.addSubview(tile)
                self.tiles.append(tile)
            }

            let detail = ghostButton("细分乐器  ▸", size: 11)
            detail.frame = NSRect(x: 2, y: 138, width: 110, height: 28); s.addSubview(detail)
            self.detailBtn = detail
            let row = NSView(frame: NSRect(x: 120, y: 138, width: s.frame.width - 130, height: 28))
            row.isHidden = true
            s.addSubview(row)
            self.detailRow = row
            let names = ["鼓", "贝斯", "其他", "吉他", "钢琴"]
            for (i, n) in names.enumerated() {
                let cb = NSButton(checkboxWithTitle: n, target: nil, action: nil)
                cb.state = .off
                cb.font = NSFont.systemFont(ofSize: 11)
                cb.frame = NSRect(x: CGFloat(i) * 90, y: 4, width: 84, height: 20)
                if i >= 3 { cb.isHidden = true }   // 吉他/钢琴只有精修档才有
                row.addSubview(cb)
                self.detailChks.append(cb)
                if i >= 3 { self.proChks.append(cb) }
            }
            detail.onClick = { [weak self] in
                guard let self = self else { return }
                self.detailRow.isHidden.toggle()
                self.detailBtn.setLabel(self.detailRow.isHidden ? "细分乐器  ▸" : "细分乐器  ▾",
                                        fg: TEXT, size: 11)
            }

            let dsep = NSView(frame: NSRect(x: 0, y: 124, width: s.frame.width, height: 1))
            dsep.wantsLayer = true
            dsep.layer?.backgroundColor = SEP.cgColor
            s.addSubview(dsep)

            let dz = NSButton(checkboxWithTitle: "访谈分人：把人声再拆成每位说话人一条轨",
                              target: self, action: #selector(syncDiarize))
            dz.state = .off
            dz.font = NSFont.systemFont(ofSize: 11, weight: .semibold)
            dz.frame = NSRect(x: 2, y: 96, width: 460, height: 22)
            s.addSubview(dz)
            self.cbDiarize = dz

            let dn = label("说话人数", 10, SUB)
            dn.frame = NSRect(x: 2, y: 68, width: 60, height: 18); s.addSubview(dn)
            let pop = NSPopUpButton(frame: NSRect(x: 64, y: 62, width: 84, height: 26))
            for v in ["自动", "2 人", "3 人", "4 人"] { pop.addItem(withTitle: v) }
            pop.isEnabled = false
            s.addSubview(pop)
            self.spkPopup = pop
            let hint = label("只识别到 1 人时，按原来的单人方式导出", 9, SUB2)
            hint.frame = NSRect(x: 158, y: 68, width: 360, height: 18); s.addSubview(hint)
            self.dropHint = hint

            let sep2 = NSView(frame: NSRect(x: 0, y: 56, width: s.frame.width, height: 1))
            sep2.wantsLayer = true
            sep2.layer?.backgroundColor = SEP.cgColor
            s.addSubview(sep2)

            let raw = NSButton(checkboxWithTitle: "音效保留原始电平（默认已放大到可听音量）",
                               target: nil, action: nil)
            raw.state = .off
            raw.font = NSFont.systemFont(ofSize: 10)
            raw.frame = NSRect(x: 2, y: 28, width: 460, height: 20)
            s.addSubview(raw)
            self.cbRaw = raw

            let note = label("分人会自动压掉说话时漏进的背景音乐 / 音效", 9, SUB2)
            note.frame = NSRect(x: 2, y: 8, width: 460, height: 16)
            s.addSubview(note)
        }

        // ---- ④ 控制 ----
        _ = addSection(height: 150) { s in
            let out = label("输出位置：选择文件后自动确定（与文件同目录）", 10, SUB)
            out.frame = NSRect(x: 2, y: 122, width: 620, height: 18); s.addSubview(out)
            self.outputInfo = out

            let start = RoundButton(title: "开始提取", bg: ACCENT, fg: .white, size: 13)
            start.frame = NSRect(x: 2, y: 78, width: 120, height: 36); s.addSubview(start)
            self.btnStart = start
            let cancel = ghostButton("取消")
            cancel.frame = NSRect(x: 130, y: 78, width: 70, height: 36); s.addSubview(cancel)
            cancel.setEnabled(false)
            self.btnCancel = cancel
            let open = ghostButton("打开结果文件夹")
            open.frame = NSRect(x: 208, y: 78, width: 150, height: 36); s.addSubview(open)
            open.setEnabled(false)
            self.btnOpen = open

            start.onClick = { [weak self] in self?.start() }
            cancel.onClick = { [weak self] in self?.cancel() }
            open.onClick = { [weak self] in self?.openOut() }

            let st = label("就绪", 11, TEXT, bold: true)
            st.frame = NSRect(x: 2, y: 40, width: 300, height: 20); s.addSubview(st)
            self.statusText = st
            let pct = label("", 10, SUB)
            pct.frame = NSRect(x: s.frame.width - 62, y: 40, width: 60, height: 18)
            pct.alignment = .right
            s.addSubview(pct)
            self.pctText = pct

            let barBg = NSView(frame: NSRect(x: 2, y: 20, width: s.frame.width - 4, height: 8))
            barBg.wantsLayer = true
            barBg.layer?.cornerRadius = 4
            barBg.layer?.backgroundColor = rgb(232, 236, 243).cgColor
            barBg.autoresizingMask = [.width]
            s.addSubview(barBg)
            let fill = NSView(frame: NSRect(x: 0, y: 0, width: 0, height: 8))
            fill.wantsLayer = true
            fill.layer?.cornerRadius = 4
            fill.layer?.backgroundColor = ACCENT.cgColor
            barBg.addSubview(fill)
            self.barFill = fill
        }

        // ---- ⑤ 分离结果 ----
        _ = addSection(height: 210) { s in
            let t = label("分离结果", 12, TEXT, bold: true)
            t.frame = NSRect(x: 2, y: 182, width: 200, height: 20); s.addSubview(t)

            let sc = NSScrollView(frame: NSRect(x: 2, y: 58, width: s.frame.width - 4, height: 118))
            sc.hasVerticalScroller = true
            sc.borderType = .noBorder
            sc.drawsBackground = false
            let tb = NSTableView(frame: .zero)
            tb.headerView = nil
            tb.backgroundColor = NSColor.clear
            tb.rowHeight = 22
            let c1 = NSTableColumn(identifier: NSUserInterfaceItemIdentifier("a"))
            c1.title = "轨道"; c1.width = 110
            let c2 = NSTableColumn(identifier: NSUserInterfaceItemIdentifier("b"))
            c2.title = "文件"; c2.width = sc.frame.width - 190
            let c3 = NSTableColumn(identifier: NSUserInterfaceItemIdentifier("c"))
            c3.title = "大小"; c3.width = 80
            tb.addTableColumn(c1); tb.addTableColumn(c2); tb.addTableColumn(c3)
            tb.dataSource = self
            tb.delegate = self
            tb.doubleAction = #selector(playRow)
            tb.target = self
            sc.documentView = tb
            s.addSubview(sc)
            self.table = tb

            let play = ghostButton("试听选中", size: 11)
            play.frame = NSRect(x: 2, y: 18, width: 92, height: 28); s.addSubview(play)
            play.onClick = { [weak self] in self?.playSelected() }
            let stop = ghostButton("停止", size: 11)
            stop.frame = NSRect(x: 102, y: 18, width: 60, height: 28); s.addSubview(stop)
            stop.onClick = { [weak self] in self?.player.stop() }
            let open = ghostButton("在访达中显示", size: 11)
            open.frame = NSRect(x: 170, y: 18, width: 120, height: 28); s.addSubview(open)
            open.onClick = { [weak self] in self?.openOut(reveal: true) }
        }

        // ---- ⑥ 运行日志 ----
        _ = addSection(height: 34) { s in
            let btn = ghostButton("运行日志  ▸", size: 11)
            btn.frame = NSRect(x: 2, y: 3, width: 110, height: 26); s.addSubview(btn)
            self.logBtn = btn
            let sc = NSScrollView(frame: NSRect(x: 120, y: 0, width: s.frame.width - 122, height: 0))
            sc.hasVerticalScroller = true
            sc.borderType = .noBorder
            let tv = NSTextView(frame: NSRect(x: 0, y: 0, width: sc.frame.width, height: 0))
            tv.isEditable = false
            tv.font = NSFont.monospacedSystemFont(ofSize: 9, weight: .regular)
            tv.textColor = SUB
            tv.backgroundColor = NSColor.clear
            sc.documentView = tv
            s.addSubview(sc)
            self.logScroll = sc
            self.logView = tv
            var openLog = false
            btn.onClick = { [weak self] in
                guard let self = self else { return }
                openLog.toggle()
                let delta: CGFloat = openLog ? 120 : -120
                self.window.setFrame(
                    NSRect(x: self.window.frame.origin.x,
                           y: self.window.frame.origin.y - delta,
                           width: W, height: self.window.frame.height + delta),
                    display: true, animate: false)
                sc.frame.size.height = max(0, sc.frame.size.height + delta)
                self.logBtn.setLabel(openLog ? "运行日志  ▾" : "运行日志  ▸", fg: TEXT, size: 11)
            }

            // 自动化验证钩子：SONICPEEL_AUTOTEST=<文件路径> 启动即自动跑全链路
            if let p = ProcessInfo.processInfo.environment["SONICPEEL_AUTOTEST"] {
                self.choose(URL(fileURLWithPath: p))
                if ProcessInfo.processInfo.environment["SONICPEEL_AUTOPRO"] != nil {
                    self.modeSeg.selectedSegment = 1
                    self.syncMode()
                }
                if ProcessInfo.processInfo.environment["SONICPEEL_AUTODIA"] != nil {
                    self.cbDiarize.state = .on
                    self.syncDiarize()
                }
                DispatchQueue.main.asyncAfter(deadline: .now() + 0.6) { [weak self] in
                    self?.start()
                }
            }
        }
    }

    // ------------------------------------------------ 选择文件
    func pickFile() {
        let p = NSOpenPanel()
        p.canChooseFiles = true
        p.canChooseDirectories = false
        p.allowsMultipleSelection = false
        p.allowedFileTypes = ["mp4", "mov", "mkv", "avi", "webm", "m4v", "mp3",
                              "wav", "m4a", "aac", "flac", "ogg", "aac"]
        p.message = "选择要分离的视频或音频"
        if p.runModal() == .OK, let u = p.url { choose(u) }
    }

    func choose(_ url: URL) {
        inputFile = url
        outdir = url.deletingLastPathComponent()
            .appendingPathComponent(url.deletingPathExtension().lastPathComponent + "_sfx")
        fileInfo.textColor = TEXT
        fileInfo.stringValue = url.lastPathComponent
        let attr = NSMutableAttributedString(string: "输出位置：\(outdir!.path)", attributes: [
            .font: NSFont.systemFont(ofSize: 10), .foregroundColor: SUB
        ])
        outputInfo.attributedStringValue = attr
        btnStart.setEnabled(true)
        setStatus("就绪 · 已选择文件")
        _ = try? FileManager.default.createDirectory(at: outdir!, withIntermediateDirectories: true)
    }

    // ------------------------------------------------ 状态
    func setStatus(_ s: String, pct: Double? = nil) {
        statusText.stringValue = s
        statusBadgeText.stringValue = s
        if let p = pct {
            pctText.stringValue = "\(Int(p))%"
            let w = barFill.superview?.frame.width ?? 0
            barFill.frame.size.width = max(0, w * CGFloat(p) / 100)
        }
    }

    @objc func syncDiarize() {
        let on = cbDiarize.state == .on
        spkPopup.isEnabled = on
        dropHint.textColor = on ? SUB : SUB2
    }

    // ------------------------------------------------ 开始
    func selectedStems() -> String {
        var s: [String] = []
        if tiles.count == 3 {
            if tiles[0].isOn { s.append("vocals") }
            if tiles[1].isOn { s.append("accompaniment") }
            if tiles[2].isOn { s.append("effects") }
        }
        let extra = ["drums", "bass", "other", "guitar", "piano"]
        for (i, cb) in detailChks.enumerated() where cb.state == .on && !cb.isHidden { s.append(extra[i]) }
        return s.isEmpty ? "vocals,accompaniment,effects" : s.joined(separator: ",")
    }

    var isProMode: Bool { return modeSeg != nil && modeSeg.selectedSegment == 1 }

    @objc func syncMode() {
        let pro = isProMode
        for cb in proChks {
            cb.isHidden = !pro
            if !pro { cb.state = .off }
        }
        modeHint.stringValue = pro
            ? "精修档：BS-RoFormer 人声更干净，分人升级 ERes2NetV2 + 重叠分离；耗时约 3–5 倍。"
            : "默认导出人声、伴奏、音效三轨；需要更细可展开细分乐器。"
    }

    func start() {
        guard !busy, let input = inputFile, let out = outdir else { return }
        if tiles[0].isOn == false && cbDiarize.state == .on {
            tiles[0].isOn = true     // 分人的原料就是人声轨
        }
        busy = true
        btnStart.setEnabled(false)
        btnCancel.setEnabled(true)
        btnOpen.setEnabled(false)
        player.stop()
        resultFiles = []
        table.reloadData()
        logView.string = ""
        jobStart = Date()
        pendingDiarize = cbDiarize.state == .on
        pendingPro = isProMode
        diarizePhase = false

        let sepScript = pendingPro
            ? eng.appDir.appendingPathComponent("pro_separate.py")
            : eng.separateScript
        var args = [sepScript.path,
                    input.path, out.path,
                    "--stems", selectedStems(), "--device", "cpu"]
        if cbRaw.state == .on { args.append("--raw") }
        if pendingDiarize { args.append("--keep-refs") }

        setStatus("启动中…", pct: 0)
        log("引擎：\(eng.isBundled ? "打包内置" : "工程目录")  \(pendingPro ? "精修档" : "快档")  \(eng.appDir.path)")
        run(exe: eng.pyDemucs, args: args, cwd: eng.appDir)
    }

    func run(exe: URL, args: [String], cwd: URL, extraEnv: [String: String] = [:]) {
        let p = Process()
        p.executableURL = exe
        p.arguments = args
        p.currentDirectoryURL = cwd
        p.environment = extraEnv.isEmpty ? eng.env() : eng.env().merging(extraEnv) { $1 }
        let pipe = Pipe()
        p.standardInput = FileHandle.nullDevice   // 子进程不吃 GUI 的 TTY，防止 ffmpeg 交互挂死
        p.standardOutput = pipe
        p.standardError = pipe
        pipe.fileHandleForReading.readabilityHandler = { [weak self] h in
            let data = h.availableData
            if data.isEmpty { h.readabilityHandler = nil; return }
            let s = String(data: data, encoding: .utf8) ?? ""
            DispatchQueue.main.async { self?.handleOutput(s) }
        }
        p.terminationHandler = { [weak self] p in
            DispatchQueue.main.async { self?.finished(Int(p.terminationStatus)) }
        }
        do { try p.run() } catch {
            log("启动失败：\(error.localizedDescription)")
            finished(-1)
            return
        }
        proc = p
    }

    func cancel() {
        if let p = proc, p.isRunning { p.terminate() }
        player.stop()
    }

    private var lineBuf = ""
    func handleOutput(_ chunk: String) {
        lineBuf += chunk
        while let i = lineBuf.firstIndex(of: "\n") {
            let line = String(lineBuf[..<i])
            lineBuf = String(lineBuf[lineBuf.index(after: i)...])
            onLine(line)
        }
    }

    func onLine(_ line: String) {
        log(line)
        if !diarizePhase {
            if let m = line.range(of: #"^\[(\d)/3\]"#, options: .regularExpression) {
                let n = String(line[m.lowerBound...]).prefix(4)
                let names = pendingPro
                    ? ["[1/3]": "提取音效", "[2/3]": "RoFormer 分离人声与伴奏", "[3/3]": "写出音频文件"]
                    : ["[1/3]": "分离人声与伴奏", "[2/3]": "提取音效并清理伴奏", "[3/3]": "写出音频文件"]
                if let nm = names[String(n)] { setStatus(nm + "…") }
                return
            }
            if let r = line.range(of: #"\.\.(\d+)/(\d+)"#, options: .regularExpression) {
                let parts = line[r].dropFirst(2).split(separator: "/")
                if parts.count == 2, let d = Double(parts[0]), let t = Double(parts[1]), t > 0 {
                    setStatus("分离中…", pct: min(100, d / t * 100 * 0.85))
                }
            }
        } else {
            for (tag, base) in ["[1/4]": 86.0, "[2/4]": 89.0, "[3/4]": 92.0, "[4/4]": 95.0] {
                if line.contains(tag) { setStatus("按说话人拆分…", pct: base); return }
            }
            if line.contains("完成。输出目录") { setStatus("按说话人拆分…", pct: 98) }
        }
    }

    func log(_ line: String) {
        logView.textStorage?.append(NSAttributedString(string: line + "\n", attributes: [
            .font: NSFont.monospacedSystemFont(ofSize: 9, weight: .regular),
            .foregroundColor: SUB]))
        logView.scrollToEndOfDocument(nil)
        // 调试：镜像到文件，便于自动化验证时读取
        if let fh = FileHandle(forWritingAtPath: "/tmp/sonicpeel_app.log") {
            _ = try? fh.seekToEnd()
            fh.write((line + "\n").data(using: .utf8)!)
            fh.closeFile()
        }
    }

    // ------------------------------------------------ 收尾
    func finished(_ code: Int) {
        proc = nil
        if !diarizePhase {
            if code == 0 && pendingDiarize {
                diarizePhase = true
                let vocal = outdir!.appendingPathComponent(
                    (inputFile!.deletingPathExtension().lastPathComponent) + "_人声.wav")
                var args = [eng.diarizeScript.path,
                            vocal.path, outdir!.appendingPathComponent(".diarize").path,
                            "--refs-dir", outdir!.path]
                if spkPopup.indexOfSelectedItem > 0 {
                    args += ["--speakers", String(spkPopup.indexOfSelectedItem + 1)]
                }
                if pendingPro { args.append("--mossformer") }
                setStatus("按说话人拆分…", pct: 85)
                run(exe: eng.pyDiarize, args: args, cwd: eng.appDir,
                    extraEnv: pendingPro ? ["SONICPEEL_SV_MODEL": "eres2netv2"] : [:])
                return
            }
            wrapUp(code)
            return
        }
        // 分人阶段结束
        diarizePhase = false
        if code == 0 {
            let dia = outdir!.appendingPathComponent(".diarize")
            var n = 1
            while FileManager.default.fileExists(atPath: dia.appendingPathComponent("说话人\(n).wav").path) {
                let src = dia.appendingPathComponent("说话人\(n).wav")
                let dst = outdir!.appendingPathComponent("说话人\(n)_人声.wav")
                _ = try? FileManager.default.removeItem(at: dst)
                _ = try? FileManager.default.copyItem(at: src, to: dst)
                n += 1
            }
        } else {
            log("分人进程异常退出（\(code)），保留三轨结果")
        }
        wrapUp(code)
    }

    func wrapUp(_ code: Int) {
        // 清掉隐藏中间文件
        if let out = outdir {
            for f in (try? FileManager.default.contentsOfDirectory(atPath: out.path)) ?? [] {
                if f.hasPrefix(".ref_") || f == ".vocal_clean.wav" {
                    _ = try? FileManager.default.removeItem(at: out.appendingPathComponent(f))
                }
            }
        }
        busy = false
        btnStart.setEnabled(true)
        btnCancel.setEnabled(false)
        let files = listResults()
        resultFiles = files
        table.reloadData()
        if code == 0 && !files.isEmpty {
            setStatus("完成 · 导出 \(files.count) 个文件", pct: 100)
            btnOpen.setEnabled(true)
            openOut()
            // 上报一次成功分离（含离线缓存补传）
            let dur = jobStart.map { Date().timeIntervalSince($0) } ?? 0
            Auth.shared.report(kind: "usage", payload: [
                "file_name": inputFile?.lastPathComponent ?? "",
                "duration_sec": Int(dur),
                "file_count": files.count,
                "stems": selectedStems().split(separator: ",").map { String($0) },
                "diarize": cbDiarize.state == .on
            ])
        } else if code == 15 || code == -15 || code == 143 {
            setStatus("已取消")
        } else {
            setStatus("失败（详情见运行日志）")
        }
    }

    func listResults() -> [URL] {
        guard let out = outdir else { return [] }
        let items = (try? FileManager.default.contentsOfDirectory(at: out, includingPropertiesForKeys: nil)) ?? []
        return items.filter { $0.pathExtension.lowercased() == "wav" && !$0.lastPathComponent.hasPrefix(".") }
            .sorted { $0.lastPathComponent < $1.lastPathComponent }
    }

    func openOut(reveal: Bool = false) {
        guard let out = outdir else { return }
        if reveal, let f = resultFiles.first {
            NSWorkspace.shared.activateFileViewerSelecting([f])
        } else {
            NSWorkspace.shared.open(out)
        }
    }

    // ------------------------------------------------ 结果表
    func numberOfRows(in tableView: NSTableView) -> Int { resultFiles.count }

    func tableView(_ tableView: NSTableView, viewFor tableColumn: NSTableColumn?, row: Int) -> NSView? {
        let f = resultFiles[row]
        let text: String
        switch tableColumn?.identifier.rawValue {
        case "a": text = trackName(f.lastPathComponent)
        case "c":
            let sz = (try? f.resourceValues(forKeys: [.fileSizeKey]).fileSize) ?? 0
            text = humanSize(sz)
        default: text = f.lastPathComponent
        }
        let tf = label(text, tableColumn?.identifier.rawValue == "a" ? 11 : 10,
                       tableColumn?.identifier.rawValue == "a" ? TEXT : SUB,
                       bold: tableColumn?.identifier.rawValue == "a")
        tf.lineBreakMode = .byTruncatingMiddle
        return tf
    }

    @objc func playRow() { playSelected() }
    func playSelected() {
        let rows = table.selectedRowIndexes
        guard let r = rows.first, r < resultFiles.count else { return }
        player.play(resultFiles[r])
        setStatus("试听中：\(resultFiles[r].lastPathComponent)")
    }
}

// ============================================================
// 拖放区
// ============================================================
final class DropView: NSView {
    var onFile: ((URL) -> Void)?
    var onClick: (() -> Void)?
    override init(frame: NSRect) {
        super.init(frame: frame)
        registerForDraggedTypes([.fileURL])
    }
    required init?(coder: NSCoder) { fatalError() }
    override func draggingEntered(_ sender: NSDraggingInfo) -> NSDragOperation {
        return .copy
    }
    override func performDragOperation(_ sender: NSDraggingInfo) -> Bool {
        guard let items = sender.draggingPasteboard.readObjects(forClasses: [NSURL.self],
                options: [.urlReadingFileURLsOnly: true]) as? [URL], let u = items.first else {
            return false
        }
        onFile?(u)
        return true
    }
    override func mouseDown(with event: NSEvent) {
        onClick?()   // 点空白处也打开选文件面板
    }
}

// ============================================================
// 窗口与启动
// ============================================================
let app = NSApplication.shared
app.setActivationPolicy(.regular)
app.appearance = NSAppearance(named: .aqua)   // 固定浅色观感，保证文字可读

let window = NSWindow(
    contentRect: NSRect(x: 0, y: 0, width: W, height: H),
    styleMask: [.titled, .closable, .miniaturizable, .fullSizeContentView],
    backing: .buffered, defer: false
)
window.title = "SonicPeel"
window.titlebarAppearsTransparent = true
window.isMovableByWindowBackground = true
window.center()

let content = window.contentView!

// 真·磨砂玻璃铺满整窗
let glass = NSVisualEffectView(frame: content.bounds)
glass.autoresizingMask = [.width, .height]
glass.material = .hudWindow
glass.blendingMode = .behindWindow
glass.state = .active
content.addSubview(glass)

// 彩色磨砂玻璃底纹（半透明叠在真玻璃上：通透同时保证深色文字可读）
let tint = NSImageView(frame: content.bounds)
let tintPath = Bundle.main.resourcePath! + "/glass_bg_panel.png"
tint.image = NSImage(contentsOfFile: tintPath)
tint.imageScaling = .scaleAxesIndependently
tint.alphaValue = 0.82
tint.wantsLayer = true
tint.layer?.cornerRadius = 12
tint.layer?.masksToBounds = true
tint.autoresizingMask = [.width, .height]
content.addSubview(tint)

let ctrl = Controller()
ctrl.window = window
app.delegate = ctrl

// ---- 登录门槛：校验通过才显示主界面 ----
var didBuildUI = false
func showMainUI() {
    if !didBuildUI {
        ctrl.buildUI()
        didBuildUI = true
    }
    window.makeKeyAndOrderFront(nil)
    app.activate(ignoringOtherApps: true)
}
Auth.shared.onAuthenticated = { showMainUI() }
Auth.shared.onRejected = {
    window.orderOut(nil)
    NSApp.terminate(nil)
}
// app.run 后延迟触发，确保主循环与窗口环境就绪
DispatchQueue.main.asyncAfter(deadline: .now() + 0.1) {
    Auth.shared.bootstrap()
}
app.run()
