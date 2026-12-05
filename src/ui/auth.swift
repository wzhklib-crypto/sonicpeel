import AppKit
import Foundation

// ============================================================
// SonicPeel Auth —— 团队登录 / 令牌校验 / 离线缓存补传
// 配套后端：sonicpeel_server/server.py
// 纯 Foundation，零第三方依赖
// ============================================================

// 服务器地址：优先读包内 server.txt，否则默认本地（本地联调用；部署后改 server.txt）
enum AuthConfig {
    static var baseURL: String {
        if let p = Bundle.main.resourcePath {
            let f = p + "/server.txt"
            if let s = try? String(contentsOfFile: f, encoding: .utf8) {
                let t = s.trimmingCharacters(in: .whitespacesAndNewlines)
                if !t.isEmpty { return t }
            }
        }
        return "http://127.0.0.1:8899"
    }
    static let offlineAllowDays: TimeInterval = 30   // 断网时凭本地有效登录状态最多放行天数
}

struct AuthState: Codable {
    var token: String
    var username: String
    var displayName: String
    var verifiedAt: TimeInterval
}

// ------------------------------------------------------------ 本地存储
enum AuthStore {
    static func dir() -> URL {
        let fm = FileManager.default
        let base = fm.urls(for: .applicationSupportDirectory, in: .userDomainMask).first!
        let d = base.appendingPathComponent("SonicPeel", isDirectory: true)
        if !fm.fileExists(atPath: d.path) {
            try? fm.createDirectory(at: d, withIntermediateDirectories: true)
        }
        return d
    }
    static var stateFile: URL { return dir().appendingPathComponent("auth.json") }
    static var pendingFile: URL { return dir().appendingPathComponent("pending_events.json") }

    static func loadState() -> AuthState? {
        guard let d = try? Data(contentsOf: stateFile),
              let s = try? JSONDecoder().decode(AuthState.self, from: d) else { return nil }
        return s
    }
    static func saveState(_ s: AuthState) {
        if let d = try? JSONEncoder().encode(s) { try? d.write(to: stateFile, options: .atomic) }
    }
    static func clearState() { try? FileManager.default.removeItem(at: stateFile) }

    static func loadPending() -> [[String: Any]] {
        guard let d = try? Data(contentsOf: pendingFile),
              let a = try? JSONSerialization.jsonObject(with: d) as? [[String: Any]] else { return [] }
        return a
    }
    static func savePending(_ a: [[String: Any]]) {
        if let d = try? JSONSerialization.data(withJSONObject: a, options: []) {
            try? d.write(to: pendingFile, options: .atomic)
        }
    }
    static func enqueue(_ ev: [String: Any]) {
        var a = loadPending()
        a.append(ev)
        if a.count > 500 { a = Array(a.suffix(500)) }   // 防止无限增长
        savePending(a)
    }
}

// ------------------------------------------------------------ 登录窗口
final class LoginWindow: NSWindowController, NSTextFieldDelegate {
    var onLogin: ((AuthState) -> Void)?
    private var userField: NSTextField!
    private var pwField: NSSecureTextField!
    private var nameField: NSTextField!
    private var nameRow: NSView!
    private var errLabel: NSTextField!
    private var modeButton: NSButton!
    private var mainButton: NSButton!
    private var isRegister = false
    private var busy = false

    convenience init() {
        let w = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 380, height: 390),
                         styleMask: [.titled, .closable, .fullSizeContentView],
                         backing: .buffered, defer: false)
        w.title = "SonicPeel 登录"
        w.titlebarAppearsTransparent = true
        w.isMovableByWindowBackground = true
        w.center()
        self.init(window: w)
        build()
    }

    private func build() {
        let c = window!.contentView!
        c.wantsLayer = true
        c.layer?.backgroundColor = NSColor.windowBackgroundColor.cgColor

        let title = NSTextField(labelWithString: "SonicPeel")
        title.font = NSFont.systemFont(ofSize: 24, weight: .semibold)
        title.frame = NSRect(x: 30, y: 326, width: 320, height: 32)
        c.addSubview(title)

        let sub = NSTextField(labelWithString: "团队内部工具 · 请登录后使用")
        sub.font = NSFont.systemFont(ofSize: 12)
        sub.textColor = .secondaryLabelColor
        sub.frame = NSRect(x: 30, y: 303, width: 320, height: 20)
        c.addSubview(sub)

        // 账号
        let l1 = NSTextField(labelWithString: "账号")
        l1.font = NSFont.systemFont(ofSize: 12); l1.textColor = .secondaryLabelColor
        l1.frame = NSRect(x: 30, y: 272, width: 320, height: 18); c.addSubview(l1)
        userField = NSTextField(frame: NSRect(x: 30, y: 244, width: 320, height: 30))
        userField.placeholderString = "用户名"
        userField.bezelStyle = .roundedBezel
        c.addSubview(userField)

        // 显示名（仅注册）
        nameRow = NSView(frame: NSRect(x: 30, y: 186, width: 320, height: 54))
        let l3 = NSTextField(labelWithString: "显示名（选填）")
        l3.font = NSFont.systemFont(ofSize: 12); l3.textColor = .secondaryLabelColor
        l3.frame = NSRect(x: 0, y: 36, width: 320, height: 18); nameRow.addSubview(l3)
        nameField = NSTextField(frame: NSRect(x: 0, y: 8, width: 320, height: 28))
        nameField.placeholderString = "例如：张三"
        nameField.bezelStyle = .roundedBezel
        nameRow.addSubview(nameField)
        nameRow.isHidden = true
        c.addSubview(nameRow)

        // 密码
        let l2 = NSTextField(labelWithString: "密码")
        l2.font = NSFont.systemFont(ofSize: 12); l2.textColor = .secondaryLabelColor
        l2.frame = NSRect(x: 30, y: 152, width: 320, height: 18); c.addSubview(l2)
        pwField = NSSecureTextField(frame: NSRect(x: 30, y: 124, width: 320, height: 30))
        pwField.placeholderString = "至少 6 位"
        pwField.bezelStyle = .roundedBezel
        pwField.delegate = self
        c.addSubview(pwField)

        errLabel = NSTextField(labelWithString: "")
        errLabel.font = NSFont.systemFont(ofSize: 12)
        errLabel.textColor = .systemRed
        errLabel.frame = NSRect(x: 30, y: 96, width: 320, height: 20)
        c.addSubview(errLabel)

        mainButton = NSButton(frame: NSRect(x: 30, y: 54, width: 200, height: 36))
        mainButton.title = "登 录"
        mainButton.bezelStyle = .rounded
        mainButton.target = self
        mainButton.action = #selector(submit)
        c.addSubview(mainButton)

        modeButton = NSButton(frame: NSRect(x: 238, y: 54, width: 112, height: 36))
        modeButton.title = "注册账号"
        modeButton.bezelStyle = .inline
        modeButton.target = self
        modeButton.action = #selector(toggleMode)
        c.addSubview(modeButton)

        let tip = NSTextField(labelWithString: "首次使用请先点「注册账号」创建账号")
        tip.font = NSFont.systemFont(ofSize: 11)
        tip.textColor = .tertiaryLabelColor
        tip.frame = NSRect(x: 30, y: 22, width: 320, height: 18)
        c.addSubview(tip)
    }

    @objc private func toggleMode() {
        isRegister.toggle()
        nameRow.isHidden = !isRegister
        mainButton.title = isRegister ? "注 册 并 登 录" : "登 录"
        modeButton.title = isRegister ? "已有账号" : "注册账号"
        errLabel.stringValue = ""
    }

    func controlTextDidEndEditing(_ obj: Notification) { submit() }

    @objc private func submit() {
        guard !busy else { return }
        let u = userField.stringValue.trimmingCharacters(in: .whitespacesAndNewlines)
        let p = pwField.stringValue
        guard !u.isEmpty && !p.isEmpty else { errLabel.stringValue = "请填写账号和密码"; return }
        busy = true
        mainButton.isEnabled = false
        errLabel.stringValue = ""
        let reg = isRegister
        let name = nameField.stringValue.trimmingCharacters(in: .whitespacesAndNewlines)

        DispatchQueue.global(qos: .userInitiated).async {
            let r = reg
                ? Auth.shared.apiRegister(u, p, name)
                : Auth.shared.apiLogin(u, p)
            DispatchQueue.main.async {
                self.busy = false
                self.mainButton.isEnabled = true
                if let st = r {
                    self.window?.orderOut(nil)
                    self.onLogin?(st)
                } else {
                    self.errLabel.stringValue = Auth.shared.lastError
                }
            }
        }
    }
}

// ------------------------------------------------------------ Auth 控制器
final class Auth: NSObject {
    static let shared = Auth()

    var onAuthenticated: (() -> Void)?
    var onRejected: (() -> Void)?     // 被停用/删除时（主界面需隐藏）
    private(set) var state: AuthState?
    var lastError = ""

    private var loginWindow: LoginWindow?

    // ---------- 网络 ----------
    private func post(_ path: String, _ body: [String: Any], token: String? = nil) -> [String: Any]? {
        guard let url = URL(string: AuthConfig.baseURL + path) else { lastError = "服务器地址无效"; return nil }
        var req = URLRequest(url: url)
        req.httpMethod = "POST"
        req.setValue("application/json", forHTTPHeaderField: "Content-Type")
        req.timeoutInterval = 8
        if let t = token { req.setValue("Bearer " + t, forHTTPHeaderField: "Authorization") }
        req.httpBody = try? JSONSerialization.data(withJSONObject: body)

        let sem = DispatchSemaphore(value: 0)
        var result: [String: Any]?
        URLSession.shared.dataTask(with: req) { data, resp, err in
            if let d = data, let j = try? JSONSerialization.jsonObject(with: d) as? [String: Any] {
                result = j
            }
            sem.signal()
        }.resume()
        if sem.wait(timeout: .now() + 10) == .timedOut {
            lastError = "连接服务器超时"
            return nil
        }
        return result
    }

    func apiLogin(_ u: String, _ p: String) -> AuthState? {
        guard let r = post("/api/login", ["username": u, "password": p, "client": "mac"]) else {
            if lastError.isEmpty { lastError = "无法连接服务器，请检查网络" }
            return nil
        }
        if r["ok"] as? Bool != true {
            lastError = r["error"] as? String ?? "登录失败"
            return nil
        }
        let tok = r["token"] as? String ?? ""
        let usr = r["user"] as? [String: Any] ?? [:]
        return AuthState(token: tok,
                         username: usr["username"] as? String ?? u,
                         displayName: usr["display_name"] as? String ?? u,
                         verifiedAt: Date().timeIntervalSince1970)
    }

    func apiRegister(_ u: String, _ p: String, _ name: String) -> AuthState? {
        guard let r = post("/api/register", ["username": u, "password": p, "display_name": name]) else {
            if lastError.isEmpty { lastError = "无法连接服务器，请检查网络" }
            return nil
        }
        if r["ok"] as? Bool != true {
            lastError = r["error"] as? String ?? "注册失败"
            return nil
        }
        let tok = r["token"] as? String ?? ""
        let usr = r["user"] as? [String: Any] ?? [:]
        return AuthState(token: tok,
                         username: usr["username"] as? String ?? u,
                         displayName: usr["display_name"] as? String ?? name,
                         verifiedAt: Date().timeIntervalSince1970)
    }

    private func validate(_ tok: String) -> (ok: Bool, hardFail: Bool) {
        guard let r = post("/api/validate", [:], token: tok) else {
            return (false, false)   // 网络问题：非硬性失败
        }
        if r["ok"] as? Bool == true { return (true, false) }
        let e = r["error"] as? String ?? ""
        // 这些是服务器明确拒绝，必须重新登录
        let hard = e.contains("停用") || e.contains("过期") || e.contains("吊销") ||
                   e.contains("无效") || e.contains("缺少") || e.contains("失效")
        return (false, hard)
    }

    // ---------- 启动 ----------
    func bootstrap() {
        DispatchQueue.global(qos: .userInitiated).async {
            if let st = AuthStore.loadState() {
                let v = self.validate(st.token)
                if v.ok {
                    var s = st
                    s.verifiedAt = Date().timeIntervalSince1970
                    AuthStore.saveState(s)
                    self.state = s
                    DispatchQueue.main.async {
                        self.flushPendingAsync()
                        self.onAuthenticated?()
                    }
                    return
                }
                if v.hardFail {
                    AuthStore.clearState()
                    self.state = nil
                    DispatchQueue.main.async { self.showLogin() }
                    return
                }
                // 网络不通：凭本地最近一次成功校验，30 天内离线放行
                let recent = Date().timeIntervalSince1970 - st.verifiedAt <= AuthConfig.offlineAllowDays * 86400
                if recent {
                    self.state = st
                    DispatchQueue.main.async { self.onAuthenticated?() }
                } else {
                    DispatchQueue.main.async { self.showLogin() }
                }
            } else {
                DispatchQueue.main.async { self.showLogin() }
            }
        }
    }

    private func showLogin() {
        let w = LoginWindow()
        w.onLogin = { [weak self] st in
            guard let self = self else { return }
            AuthStore.saveState(st)
            self.state = st
            self.reportLogin()
            self.onAuthenticated?()
        }
        self.loginWindow = w
        w.showWindow(nil)
        NSApp.activate(ignoringOtherApps: true)
    }

    // ---------- 事件上报 ----------
    private func sendEvent(_ ev: [String: Any]) -> Bool {
        guard let st = state else { return false }
        let r = post("/api/event", ["events": [ev]], token: st.token)
        return r?["ok"] as? Bool == true
    }

    func report(kind: String, payload: [String: Any]) {
        var ev = payload
        ev["kind"] = kind
        ev["occurred_at"] = Date().timeIntervalSince1970
        guard state != nil else { return }
        DispatchQueue.global(qos: .utility).async {
            if !self.sendEvent(ev) {
                AuthStore.enqueue(ev)   // 断网：缓存，等联网补传
            } else {
                self.flushPending()
            }
        }
    }

    func reportLogin() {
        report(kind: "login", payload: ["client": "mac", "app": "SonicPeel"])
    }

    private func flushPending() {
        let evs = AuthStore.loadPending()
        guard !evs.isEmpty, let st = state else { return }
        let r = post("/api/event", ["events": evs], token: st.token)
        if r?["ok"] as? Bool == true { AuthStore.savePending([]) }
    }

    func flushPendingAsync() {
        DispatchQueue.global(qos: .utility).async { self.flushPending() }
    }
}
