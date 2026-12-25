import AppKit
import ServiceManagement
import WebKit

@MainActor
final class Lingganku: NSObject, NSApplicationDelegate, WKNavigationDelegate, WKUIDelegate, WKDownloadDelegate, WKScriptMessageHandler {
    private let testBuild = Bundle.main.object(forInfoDictionaryKey: "SparKeepsUpdateTest") as? Bool == true
    func webView(_ webView: WKWebView, runJavaScriptConfirmPanelWithMessage message: String,
                 initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping (Bool) -> Void) {
        guard frame.isMainFrame, let url = frame.request.url, url.host == panelURL.host,
              url.port == panelURL.port, url.scheme == panelURL.scheme else {
            completionHandler(false)
            return
        }
        let alert = NSAlert()
        alert.messageText = message
        alert.addButton(withTitle: "取消")
        alert.addButton(withTitle: "确认")
        alert.beginSheetModal(for: window) { response in
            completionHandler(response == .alertSecondButtonReturn)
        }
    }

    private var defaultPort: Int { testBuild ? 18765 : 8765 }
    private var panelPort: Int?
    private var panelURL: URL { localURL(port: panelPort ?? defaultPort) }
    private let localSession: URLSession = {
        let configuration = URLSessionConfiguration.ephemeral
        configuration.connectionProxyDictionary = [
            "HTTPEnable": 0, "HTTPSEnable": 0, "SOCKSEnable": 0,
            "ProxyAutoConfigEnable": 0, "ProxyAutoDiscoveryEnable": 0,
        ]
        return URLSession(configuration: configuration)
    }()
    private let label = "com.madsgao.lingganku.service"
    private var service: SMAppService { .agent(plistName: "\(label).plist") }
    private var serviceTarget: String { "gui/\(getuid())/\(label)" }
    private let window = NSWindow(
        contentRect: NSRect(x: 0, y: 0, width: 1320, height: 860),
        styleMask: [.titled, .closable, .miniaturizable, .resizable],
        backing: .buffered, defer: false)
    private let status = NSTextField(labelWithString: "正在打开灵感库…")
    private let web = WKWebView()
    private let loginMenu = NSMenuItem(title: "登录 Mac 后在后台运行", action: #selector(toggleLogin), keyEquivalent: "")
    private var foregroundService: Process?
    private var foregroundPortFile: URL?
    private var waitingForForegroundExit = false
    private let updates = DesktopUpdates()
    private var loading = false
    private var loaded = false

    func applicationDidFinishLaunching(_ notification: Notification) {
        let menu = NSMenu()
        let application = NSMenuItem()
        application.submenu = NSMenu(title: "灵感库")
        application.submenu?.addItem(loginMenu)
        application.submenu?.addItem(withTitle: "检查更新…", action: #selector(checkUpdates), keyEquivalent: "")
        application.submenu?.addItem(withTitle: "源码与许可证", action: #selector(openSource), keyEquivalent: "")
        application.submenu?.addItem(withTitle: "重新加载面板", action: #selector(reload), keyEquivalent: "r")
        application.submenu?.addItem(withTitle: "停止后台服务并退出", action: #selector(stopAndQuit), keyEquivalent: "")
        application.submenu?.addItem(.separator())
        application.submenu?.addItem(withTitle: "退出灵感库", action: #selector(NSApplication.terminate(_:)), keyEquivalent: "q")
        menu.addItem(application)

        let edit = NSMenuItem()
        edit.submenu = NSMenu(title: "编辑")
        edit.submenu?.addItem(withTitle: "撤销", action: Selector(("undo:")), keyEquivalent: "z")
        edit.submenu?.addItem(withTitle: "剪切", action: #selector(NSText.cut(_:)), keyEquivalent: "x")
        edit.submenu?.addItem(withTitle: "复制", action: #selector(NSText.copy(_:)), keyEquivalent: "c")
        edit.submenu?.addItem(withTitle: "粘贴", action: #selector(NSText.paste(_:)), keyEquivalent: "v")
        edit.submenu?.addItem(withTitle: "全选", action: #selector(NSText.selectAll(_:)), keyEquivalent: "a")
        menu.addItem(edit)

        let windows = NSMenuItem()
        windows.submenu = NSMenu(title: "窗口")
        windows.submenu?.addItem(withTitle: "关闭窗口", action: #selector(NSWindow.performClose(_:)), keyEquivalent: "w")
        windows.submenu?.addItem(withTitle: "最小化", action: #selector(NSWindow.performMiniaturize(_:)), keyEquivalent: "m")
        menu.addItem(windows)
        NSApp.windowsMenu = windows.submenu
        NSApp.mainMenu = menu

        window.title = "灵感库"
        window.minSize = NSSize(width: 720, height: 520)
        window.isReleasedWhenClosed = false
        window.center()
        window.setFrameAutosaveName("Lingganku")
        web.navigationDelegate = self
        web.uiDelegate = self
        web.configuration.userContentController.add(self, name: "desktopUpdates")
        updates.publish = { [weak self] state in
            guard let self, let data = try? JSONSerialization.data(withJSONObject: state) else { return }
            let json = String(decoding: data, as: UTF8.self)
            self.web.evaluateJavaScript("window.renderDesktopUpdate?.(" + json + ")")
        }
        updates.prepareToInstall = { [weak self] attempt in
            guard let self else { return "请重新打开灵感库后重试。" }
            return await self.prepareToInstall(attempt)
        }
        updates.preparationCancelled = { [weak self] attempt in
            self?.web.evaluateJavaScript("void window.cancelDesktopUpdate?.('\(attempt)')")
        }
        updates.installationConfirmed = { [weak self] in
            guard let self, !self.testBuild, self.service.status == .enabled else { return }
            _ = self.launchctl(["kill", "SIGTERM", self.serviceTarget])
        }
        showStatus("正在打开灵感库…")
        if testBuild {
            window.orderBack(nil)
        } else {
            window.makeKeyAndOrderFront(nil)
            NSApp.activate(ignoringOtherApps: true)
        }

        if !testBuild && !UserDefaults.standard.bool(forKey: "configuredBackgroundService") {
            UserDefaults.standard.set(true, forKey: "configuredBackgroundService")
            if service.status != .enabled && service.status != .requiresApproval {
                do { try service.register() }
                catch { NSLog("无法注册灵感库后台服务 %@", error as NSError) }
            }
        }
        loginMenu.isHidden = testBuild
        updateMenu()
        startPanel()
        updates.start()
    }

    func applicationDidBecomeActive(_ notification: Notification) { updateMenu() }

    func applicationShouldHandleReopen(_ sender: NSApplication, hasVisibleWindows: Bool) -> Bool {
        window.makeKeyAndOrderFront(nil)
        if !loaded { startPanel() }
        return true
    }

    @objc private func openSource() {
        NSWorkspace.shared.open(URL(string: "https://github.com/MadsGao/SparKeeps")!)
    }

    @objc private func checkUpdates() {
        window.makeKeyAndOrderFront(nil)
        web.evaluateJavaScript("if (!document.querySelector('#early-support')?.open) window.openSupportDialog?.()")
        updates.command("check")
    }

    func userContentController(_ userContentController: WKUserContentController, didReceive message: WKScriptMessage) {
        guard message.frameInfo.isMainFrame, let url = message.frameInfo.request.url, isPanel(url),
              let action = message.body as? String else { return }
        updates.command(action)
    }

    private func prepareToInstall(_ attempt: String) async -> String? {
        do {
            let result = try await web.callAsyncJavaScript(
                "return (await window.prepareDesktopUpdate(attempt)) ?? true", arguments: ["attempt": attempt], in: nil, contentWorld: .page
            )
            if let reason = result as? String { return reason }
            guard result as? Bool == true else { return "无法确认后台任务状态，请重试。" }
        } catch {
            return "请打开已登录的灵感库窗口后重试。"
        }

        return nil
    }

    func applicationShouldTerminate(_ sender: NSApplication) -> NSApplication.TerminateReply {
        let decision = updates.shouldTerminate()
        guard decision == .terminateNow, !updates.installationCommitted,
              let process = foregroundService, process.isRunning else { return decision }
        if !waitingForForegroundExit {
            waitingForForegroundExit = true
            showStatus("正在关闭灵感库后台服务…")
            process.terminate()
            Task {
                for _ in 0..<80 {
                    if !process.isRunning { break }
                    try? await Task.sleep(for: .milliseconds(100))
                }
                waitingForForegroundExit = false
                if process.isRunning {
                    showStatus("后台服务仍在关闭，请稍后再退出。")
                } else {
                    sender.terminate(nil)
                }
            }
        }
        return .terminateCancel
    }

    func applicationWillTerminate(_ notification: Notification) {
        if let process = foregroundService, process.isRunning { process.terminate() }
        removeForegroundPortFile()
    }

    private func updateMenu() {
        loginMenu.state = service.status == .enabled ? .on : .off
        loginMenu.title = service.status == .requiresApproval
            ? "在系统设置中允许后台运行…" : "登录 Mac 后在后台运行"
    }

    @objc private func toggleLogin() {
        do {
            switch service.status {
            case .enabled:
                try service.unregister()
                reload()
            case .requiresApproval:
                SMAppService.openSystemSettingsLoginItems()
            default:
                if let process = foregroundService, process.isRunning { process.terminate() }
                try service.register()
                if service.status == .requiresApproval { SMAppService.openSystemSettingsLoginItems() }
                reload()
            }
            updateMenu()
        } catch {
            present("无法更改后台运行设置", error.localizedDescription)
        }
    }

    @objc private func reload() {
        loaded = false
        startPanel()
    }

    @objc private func stopAndQuit() {
        let alert = NSAlert()
        alert.messageText = "停止灵感库后台服务？"
        alert.informativeText = "正在执行的任务会中断，Agent 将暂时无法投递。重新打开灵感库即可恢复。"
        alert.addButton(withTitle: "停止并退出")
        alert.addButton(withTitle: "取消")
        guard alert.runModal() == .alertFirstButtonReturn else { return }
        if service.status == .enabled && !launchctl(["kill", "SIGTERM", serviceTarget]) && foregroundService == nil {
            present("无法停止后台服务", "请在系统设置的「登录项与扩展」中检查灵感库。")
            return
        }
        NSApp.terminate(nil)
    }

    private func present(_ title: String, _ detail: String) {
        let alert = NSAlert()
        alert.messageText = title
        alert.informativeText = detail
        alert.runModal()
    }

    private func showStatus(_ message: String) {
        let content = NSView()
        status.removeFromSuperview()
        status.stringValue = message
        status.translatesAutoresizingMaskIntoConstraints = false
        content.addSubview(status)
        NSLayoutConstraint.activate([
            status.centerXAnchor.constraint(equalTo: content.centerXAnchor),
            status.centerYAnchor.constraint(equalTo: content.centerYAnchor)
        ])
        window.contentView = content
    }

    private func launchctl(_ arguments: [String]) -> Bool {
        let process = Process()
        process.executableURL = URL(fileURLWithPath: "/bin/launchctl")
        process.arguments = arguments
        process.standardOutput = FileHandle.nullDevice
        process.standardError = FileHandle.nullDevice
        do { try process.run() } catch { return false }
        process.waitUntilExit()
        return process.terminationStatus == 0
    }

    private func removeForegroundPortFile() {
        guard let file = foregroundPortFile else { return }
        try? FileManager.default.removeItem(at: file.deletingLastPathComponent())
        foregroundPortFile = nil
    }

    private func startForegroundService() throws {
        if foregroundService?.isRunning == true { return }
        removeForegroundPortFile()
        let directory = FileManager.default.temporaryDirectory.appendingPathComponent("lingganku-\(UUID())", isDirectory: true)
        try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: false,
                                                attributes: [.posixPermissions: 0o700])
        let portFile = directory.appendingPathComponent("port")
        foregroundPortFile = portFile
        let process = Process()
        process.executableURL = Bundle.main.resourceURL?.appendingPathComponent("service.sh")
        var environment = ProcessInfo.processInfo.environment
        environment["LGK_DESKTOP_PORT"] = String(defaultPort)
        environment["LGK_DESKTOP_PORT_FILE"] = portFile.path
        if testBuild {
            let support = FileManager.default.homeDirectoryForCurrentUser
                .appendingPathComponent("Library/Application Support/SparKeeps Update Test").path
            environment["LGK_DESKTOP_SUPPORT"] = support
        }
        process.environment = environment
        do {
            try process.run()
            foregroundService = process
        } catch {
            removeForegroundPortFile()
            throw error
        }
    }

    private func startPanel() {
        guard !loading else { return }
        loading = true
        Task {
            defer { loading = false }
            do {
                let activePort = panelPort ?? defaultPort
                if await serviceState(port: activePort) != .current {
                    showStatus("正在启动灵感库…")
                    guard let port = try await startService() else {
                        showStatus("灵感库服务没有启动。按 ⌘R 重试，或检查「登录项与扩展」。需要恢复时，请从 SparKeeps 发布页下载已验证的旧版。")
                        return
                    }
                    panelPort = port
                }
                if window.contentView !== web { window.contentView = web }
                let destination = web.url.flatMap { isPanel($0) ? $0 : nil } ?? panelURL
                web.load(URLRequest(url: destination, cachePolicy: .reloadIgnoringLocalCacheData))
                loaded = true
            } catch {
                showStatus("无法启动灵感库。按 ⌘R 重试。")
            }
        }
    }

    private func startService() async throws -> Int? {
        let primary = await serviceState(port: defaultPort)
        if primary == .current { return defaultPort }
        if !testBuild && primary != .otherService {
            let legacy = "gui/\(getuid())/com.madsgao.framewise.desktop"
            let background = service.status == .enabled
            if primary == .olderBuild {
                if !launchctl(["kickstart", "-k", legacy]) && background {
                    _ = launchctl(["kickstart", "-k", serviceTarget])
                }
            } else if background {
                _ = launchctl(["kickstart", serviceTarget])
            }
            if background || primary == .olderBuild {
                for _ in 0..<30 {
                    let state = await serviceState(port: defaultPort)
                    if state == .current { return defaultPort }
                    if state == .otherService { break }
                    try await Task.sleep(for: .milliseconds(300))
                }
            }
        }
        try startForegroundService()
        for _ in 0..<40 {
            guard foregroundService?.isRunning == true else {
                removeForegroundPortFile()
                return await serviceState(port: defaultPort) == .current ? defaultPort : nil
            }
            if let file = foregroundPortFile,
               let value = try? String(contentsOf: file, encoding: .utf8),
               let port = Int(value), (1...65535).contains(port),
               await serviceState(port: port) == .current {
                return port
            }
            try await Task.sleep(for: .milliseconds(300))
        }
        return nil
    }

    private enum ServiceState { case unavailable, otherService, olderBuild, current }

    private func localURL(port: Int) -> URL { URL(string: "http://127.0.0.1:\(port)/")! }

    private func serviceState(port: Int) async -> ServiceState {
        let url = localURL(port: port).appendingPathComponent("healthz")
        let request = URLRequest(url: url, cachePolicy: .reloadIgnoringLocalCacheData, timeoutInterval: 1)
        guard let (data, response) = try? await localSession.data(for: request) else { return .unavailable }
        guard let http = response as? HTTPURLResponse, http.statusCode == 200, http.url == url,
              let health = (try? JSONSerialization.jsonObject(with: data)) as? [String: Any],
              health["service"] as? String == "lingganku", health["ok"] as? Bool == true else { return .otherService }
        let build = Bundle.main.object(forInfoDictionaryKey: "CFBundleVersion") as? String
        return build != nil && health["build"] as? String == build ? .current : .olderBuild
    }

    func webView(_ webView: WKWebView, decidePolicyFor navigationAction: WKNavigationAction,
                 decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
        guard let url = navigationAction.request.url else { decisionHandler(.cancel); return }
        if navigationAction.shouldPerformDownload && (isPanel(url) || url.scheme == "blob") {
            decisionHandler(.download)
        } else if isPanel(url) || url.scheme == "about" ||
                    (navigationAction.targetFrame?.isMainFrame == false && isOfficialPlayer(url)) {
            decisionHandler(.allow)
        } else {
            if ["https", "http"].contains(url.scheme ?? ""), navigationAction.targetFrame?.isMainFrame != false {
                NSWorkspace.shared.open(url)
            }
            decisionHandler(.cancel)
        }
    }

    private func isOfficialPlayer(_ url: URL) -> Bool {
        guard url.scheme == "https", url.user == nil, url.password == nil,
              url.port == nil || url.port == 443 else { return false }
        return (url.host == "open.douyin.com" && url.path == "/player/video") ||
               (url.host == "player.bilibili.com" && url.path == "/player.html")
    }

    private func isPanel(_ url: URL) -> Bool {
        url.host == panelURL.host && url.port == panelURL.port && url.scheme == panelURL.scheme
    }

    func webView(_ webView: WKWebView, createWebViewWith configuration: WKWebViewConfiguration,
                 for navigationAction: WKNavigationAction, windowFeatures: WKWindowFeatures) -> WKWebView? {
        if let url = navigationAction.request.url, isPanel(url) { webView.load(navigationAction.request) }
        return nil
    }

    func webView(_ webView: WKWebView, runOpenPanelWith parameters: WKOpenPanelParameters,
                 initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping ([URL]?) -> Void) {
        let panel = NSOpenPanel()
        panel.allowsMultipleSelection = parameters.allowsMultipleSelection
        panel.canChooseDirectories = parameters.allowsDirectories
        panel.beginSheetModal(for: window) { response in
            completionHandler(response == .OK ? panel.urls : nil)
        }
    }

    func webView(_ webView: WKWebView, navigationAction: WKNavigationAction, didBecome download: WKDownload) {
        download.delegate = self
    }

    func download(_ download: WKDownload, decideDestinationUsing response: URLResponse, suggestedFilename: String,
                  completionHandler: @escaping (URL?) -> Void) {
        let panel = NSSavePanel()
        panel.nameFieldStringValue = suggestedFilename
        panel.beginSheetModal(for: window) { result in
            completionHandler(result == .OK ? panel.url : nil)
        }
    }

    func webView(_ webView: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!, withError error: Error) {
        if (error as NSError).code == NSURLErrorCancelled { return }
        loaded = false
        showStatus("无法打开灵感库面板。按 ⌘R 重试。")
    }
}

@main
struct Main {
    @MainActor static func main() {
        let app = NSApplication.shared
        let delegate = Lingganku()
        app.setActivationPolicy(.regular)
        app.delegate = delegate
        app.run()
    }
}
