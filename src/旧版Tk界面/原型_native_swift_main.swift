import AppKit
import QuartzCore

// ============================================================
// 音效分离器 —— macOS 原生玻璃界面（方案 B · 通透版）
// 整窗 = 真·NSVisualEffectView 磨砂玻璃（实时透桌面 + 虚化）
// 只有【按钮 / 文字 / 勾选框 / 图标】是实的，其余面板底色全部透明
// ============================================================

let W: CGFloat = 780
let H: CGFloat = 940
let PAD: CGFloat = 20
let GAP: CGFloat = 16

func rgb(_ r: CGFloat, _ g: CGFloat, _ b: CGFloat, _ a: CGFloat = 1) -> NSColor {
    return NSColor(calibratedRed: r/255, green: g/255, blue: b/255, alpha: a)
}

let TEXT   = rgb(28, 28, 30)
let SUB    = rgb(96, 96, 102)
let ACCENT = rgb(10, 124, 255)
let CHIP   = rgb(238, 238, 243)
let BORDER = rgb(198, 203, 212)          // 描边：实色不透明
let SEP    = rgb(223, 228, 236)          // 细分隔线：实色不透明
let DASH   = rgb(10, 124, 255, 0.6)      // 虚线框：与顶部拖拽区一致，保持不变

// ---------- 实色圆角按钮（主按钮实心；其余描边/浅填充） ----------
class RoundButton: NSButton {
    init(title: String, bg: NSColor, fg: NSColor, radius: CGFloat = 8,
         border: NSColor? = nil, fillAlpha: CGFloat = 1) {
        super.init(frame: .zero)
        self.title = title
        self.bezelStyle = .rounded
        self.isBordered = false
        self.wantsLayer = true
        self.layer?.cornerRadius = radius
        self.layer?.backgroundColor = bg.withAlphaComponent(fillAlpha).cgColor
        if let b = border {
            self.layer?.borderWidth = 1
            self.layer?.borderColor = b.cgColor
        }
        self.attributedTitle = NSAttributedString(string: title, attributes: [
            .foregroundColor: fg, .font: NSFont.systemFont(ofSize: 13, weight: .semibold)
        ])
    }
    required init?(coder: NSCoder) { fatalError() }
}

// ---------- 次要按钮：实色浅填充 + 描边（完全不透明） ----------
func ghostButton(_ title: String) -> RoundButton {
    return RoundButton(title: title, bg: rgb(250, 250, 252), fg: TEXT, border: BORDER, fillAlpha: 1)
}

// ---------- 实色圆角块（图标圆 / 勾选圆） ----------
class DotView: NSView {
    init(fill: NSColor, radius: CGFloat) {
        super.init(frame: .zero)
        wantsLayer = true
        layer?.cornerRadius = radius
        layer?.masksToBounds = true
        layer?.backgroundColor = fill.cgColor
    }
    required init?(coder: NSCoder) { fatalError() }
}

// ---------- 透明区块（内容直接浮在玻璃上） ----------
class Section: NSView {
    override init(frame frameRect: NSRect) {
        super.init(frame: frameRect)
        wantsLayer = true
        layer?.backgroundColor = NSColor.clear.cgColor
    }
    required init?(coder: NSCoder) { fatalError() }
}

// ---------- 文字（实的） ----------
func label(_ text: String, _ size: CGFloat, _ color: NSColor, bold: Bool = false) -> NSTextField {
    let tf = NSTextField(labelWithString: text)
    tf.font = NSFont.systemFont(ofSize: size, weight: bold ? .semibold : .regular)
    tf.textColor = color
    tf.backgroundColor = .clear
    tf.isBezeled = false
    tf.drawsBackground = false
    return tf
}

// ---------- 虚线圆角边框（投放区暗示，非实底） ----------
func dashedBorder(_ view: NSView, color: NSColor, radius: CGFloat) {
    view.wantsLayer = true
    let d = CAShapeLayer()
    d.frame = view.bounds
    d.path = CGPath(roundedRect: view.bounds.insetBy(dx: 0.5, dy: 0.5),
                    cornerWidth: radius, cornerHeight: radius, transform: nil)
    d.strokeColor = color.cgColor
    d.fillColor = NSColor.clear.cgColor
    d.lineWidth = 1.2
    d.lineDashPattern = [5, 4]
    view.layer?.addSublayer(d)
}

// ---------- 分隔线（玻璃高光） ----------
func hLine(in host: NSView, y: CGFloat) {
    let l = NSView(frame: NSRect(x: 0, y: y, width: host.frame.width, height: 1))
    l.wantsLayer = true
    l.layer?.backgroundColor = SEP.cgColor
    host.addSubview(l)
}

func vLine(in host: NSView, x: CGFloat, y: CGFloat, h: CGFloat) {
    let l = NSView(frame: NSRect(x: x, y: y, width: 1, height: h))
    l.wantsLayer = true
    l.layer?.backgroundColor = SEP.cgColor
    host.addSubview(l)
}

// ============================================================
// 窗口
// ============================================================
let app = NSApplication.shared
app.setActivationPolicy(.regular)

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
glass.wantsLayer = true
content.addSubview(glass)

// 彩色磨砂玻璃底纹（半透明叠在真玻璃上，保证干净通透 + 深色文字可读）
let tintPath = "/Users/imacpro-12/WorkBuddy/2026-11-30-15-03-55/glass_bg_panel.png"
let tint = NSImageView(frame: content.bounds)
tint.image = NSImage(contentsOfFile: tintPath)
tint.imageScaling = .scaleAxesIndependently
tint.alphaValue = 0.9          // 隐约透出真玻璃/桌面
tint.wantsLayer = true
tint.layer?.cornerRadius = 12
tint.layer?.masksToBounds = true
tint.autoresizingMask = [.width, .height]
content.addSubview(tint)

// 内容容器（自身透明）
let stackHost = NSView(frame: content.bounds)
stackHost.autoresizingMask = [.width, .height]
content.addSubview(stackHost)

var yTop: CGFloat = H - 24
func addSection(height h: CGFloat, build: (Section) -> Void) -> Section {
    let s = Section(frame: NSRect(x: PAD, y: yTop - h, width: W - PAD * 2, height: h))
    yTop = s.frame.minY - GAP
    build(s)
    hLine(in: s, y: 2)
    stackHost.addSubview(s)
    return s
}

// ---------- ① 标题 ----------
addSection(height: 92) { s in
    let iconPath = "/Users/imacpro-12/WorkBuddy/2026-11-30-15-03-55/sonicpeel_icon.jpg"
    let icon = NSImageView(frame: NSRect(x: 0, y: 20, width: 52, height: 52))
    icon.image = NSImage(contentsOfFile: iconPath)
    icon.imageScaling = .scaleProportionallyUpOrDown
    icon.wantsLayer = true
    icon.layer?.cornerRadius = 13
    icon.layer?.masksToBounds = true
    s.addSubview(icon)

    let t = label("SonicPeel", 20, TEXT, bold: true)
    t.frame = NSRect(x: 68, y: 48, width: 360, height: 26); s.addSubview(t)
    let sub = label("人声 · 伴奏 · 音效   分轨提取，各自成文件", 11, SUB)
    sub.frame = NSRect(x: 68, y: 24, width: 460, height: 20); s.addSubview(sub)

    let badge = NSView(frame: NSRect(x: s.frame.width - 156, y: 30, width: 156, height: 34))
    badge.wantsLayer = true
    badge.layer?.cornerRadius = 17
    badge.layer?.borderWidth = 1
    badge.layer?.borderColor = BORDER.cgColor
    badge.layer?.backgroundColor = rgb(249, 249, 251).cgColor
    let bt = label("就绪", 11, TEXT, bold: true)
    bt.frame = NSRect(x: 0, y: 8, width: 156, height: 20); bt.alignment = .center
    badge.addSubview(bt); s.addSubview(badge)
}

// ---------- ② 投放区 ----------
addSection(height: 104) { s in
    let drop = NSView(frame: NSRect(x: 0, y: 14, width: s.frame.width, height: 76))
    dashedBorder(drop, color: DASH, radius: 10)
    s.addSubview(drop)

    let up = label("↥", 22, ACCENT, bold: true)
    up.frame = NSRect(x: 14, y: 24, width: 40, height: 30); up.alignment = .center
    drop.addSubview(up)

    let t = label("把视频或音频拖到这里", 13, TEXT, bold: true)
    t.frame = NSRect(x: 66, y: 40, width: 400, height: 22); drop.addSubview(t)
    let sub = label("或点击右侧选择文件；也可以把文件拖到「SonicPeel.app」图标上", 10, SUB)
    sub.frame = NSRect(x: 66, y: 20, width: 520, height: 18); drop.addSubview(sub)

    let btn = ghostButton("选择文件…")
    btn.frame = NSRect(x: drop.frame.width - 110, y: 20, width: 96, height: 32)
    drop.addSubview(btn)
}

// ---------- ③ 导出设置 ----------
addSection(height: 300) { s in
    let f = label("尚未选择文件", 11, SUB)
    f.frame = NSRect(x: 2, y: 268, width: 300, height: 18); s.addSubview(f)
    let t = label("导出内容", 12, TEXT, bold: true)
    t.frame = NSRect(x: 2, y: 240, width: 200, height: 20); s.addSubview(t)
    let sub = label("默认导出人声、伴奏、音效三轨；需要更细可展开细分乐器。", 10, SUB)
    sub.frame = NSRect(x: 2, y: 218, width: 600, height: 18); s.addSubview(sub)

    let stems = [("人声", "主唱 / 说唱"), ("伴奏（配乐）", "音乐与人声之外的配乐"), ("音效", "动效声 / 环境声")]
    let cw = (s.frame.width - 16) / 3
    for (i, item) in stems.enumerated() {
        let x = CGFloat(i) * (cw + 8)

        // 独立圆角虚线框（样式与顶部拖拽区完全一致）
        let box = NSView(frame: NSRect(x: x, y: 88, width: cw, height: 122))
        dashedBorder(box, color: DASH, radius: 10)
        s.addSubview(box)

        let dot = DotView(fill: ACCENT, radius: 14)
        dot.frame = NSRect(x: 12, y: 82, width: 28, height: 28)
        let dt = label("✓", 15, .white, bold: true)
        dt.frame = NSRect(x: 0, y: 5, width: 28, height: 20); dt.alignment = .center
        dot.addSubview(dt); box.addSubview(dot)

        let st = label(item.0, 12, TEXT, bold: true)
        st.frame = NSRect(x: 12, y: 54, width: cw - 20, height: 22); box.addSubview(st)
        let ss = label(item.1, 9, SUB)
        ss.frame = NSRect(x: 12, y: 32, width: cw - 20, height: 20); box.addSubview(ss)

        let cb = NSButton(checkboxWithTitle: "导出此轨", target: nil, action: nil)
        cb.state = .on
        cb.frame = NSRect(x: 12, y: 6, width: cw - 20, height: 20)
        cb.font = NSFont.systemFont(ofSize: 10)
        box.addSubview(cb)
    }

    let detail = ghostButton("细分乐器  ▸")
    detail.frame = NSRect(x: 2, y: 50, width: 110, height: 28); s.addSubview(detail)
    let raw = NSButton(checkboxWithTitle: "音效保留原始电平（默认已放大到可听音量）", target: nil, action: nil)
    raw.frame = NSRect(x: 2, y: 18, width: 420, height: 20)
    raw.font = NSFont.systemFont(ofSize: 10)
    s.addSubview(raw)
}

// ---------- ④ 控制 ----------
addSection(height: 150) { s in
    let out = label("输出位置：选择文件后自动确定（与文件同目录）", 10, SUB)
    out.frame = NSRect(x: 2, y: 122, width: 560, height: 18); s.addSubview(out)

    let start = RoundButton(title: "开始提取", bg: ACCENT, fg: .white)
    start.frame = NSRect(x: 2, y: 78, width: 120, height: 36); s.addSubview(start)
    let cancel = ghostButton("取消")
    cancel.frame = NSRect(x: 130, y: 78, width: 70, height: 36); s.addSubview(cancel)
    let open = ghostButton("打开结果文件夹")
    open.frame = NSRect(x: 208, y: 78, width: 140, height: 36); s.addSubview(open)

    let st = label("就绪", 11, TEXT, bold: true)
    st.frame = NSRect(x: 2, y: 36, width: 200, height: 20); s.addSubview(st)
    let barBg = NSView(frame: NSRect(x: 2, y: 18, width: s.frame.width - 4, height: 8))
    barBg.wantsLayer = true
    barBg.layer?.cornerRadius = 4
    barBg.layer?.backgroundColor = rgb(232, 236, 243).cgColor
    s.addSubview(barBg)
}

// ---------- ⑤ 分离结果 ----------
addSection(height: 150) { s in
    let t = label("分离结果", 12, TEXT, bold: true)
    t.frame = NSRect(x: 2, y: 124, width: 200, height: 20); s.addSubview(t)

    for (title, x, w) in [("轨道", 6, 120), ("文件", 160, 380), ("大小", 600, 80)] {
        let h = label(title, 11, SUB, bold: true)
        h.frame = NSRect(x: x, y: 94, width: w, height: 18); s.addSubview(h)
    }
    hLine(in: s, y: 88)

    let play = ghostButton("试听选中")
    play.frame = NSRect(x: 2, y: 52, width: 90, height: 28); s.addSubview(play)
    let stop = ghostButton("停止")
    stop.frame = NSRect(x: 100, y: 52, width: 60, height: 28); s.addSubview(stop)
    let ab = ghostButton("A/B 对比（选中两条）")
    ab.frame = NSRect(x: 168, y: 52, width: 180, height: 28); s.addSubview(ab)
}

window.makeKeyAndOrderFront(nil)
app.activate(ignoringOtherApps: true)

// 截图：按窗口 ID 精确截取窗口本身（含玻璃合成）
DispatchQueue.main.asyncAfter(deadline: .now() + 1.5) {
    let winID = String(window.windowNumber)
    let t1 = Process()
    t1.launchPath = "/usr/sbin/screencapture"
    t1.arguments = ["-x", "-o", "-l", winID, "/tmp/native_swift_win.png"]
    t1.launch(); t1.waitUntilExit()
    let t2 = Process()
    t2.launchPath = "/usr/sbin/screencapture"
    t2.arguments = ["-x", "-o", "/tmp/native_swift_full.png"]
    t2.launch(); t2.waitUntilExit()
    DispatchQueue.main.asyncAfter(deadline: .now() + 0.3) {
        app.terminate(nil)
    }
}

app.run()
