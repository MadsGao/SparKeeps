import AppKit
import Sparkle

@MainActor
final class DesktopUpdates: NSObject, SPUUserDriver {
    private lazy var updater = SPUUpdater(hostBundle: .main, applicationBundle: .main, userDriver: self, delegate: nil)
    private let defaults = UserDefaults.standard
    private var auto: Bool { defaults.object(forKey: "downloadDesktopUpdates") as? Bool ?? true }
    private var download: ((SPUUserUpdateChoice) -> Void)?
    private var install: ((SPUUserUpdateChoice) -> Void)?
    private var bytes: UInt64 = 0
    private var expectedBytes: UInt64 = 0
    private var version = ""
    private var status = ""
    private var started = false
    private var busy = false
    private var manual = false
    private var timer: Timer?
    var publish: (([String: Any]) -> Void)?
    var prepareToInstall: (() async -> String?)?
    var installationRequested = false

    func start() {
        do {
            try updater.start()
            started = true
            timer = Timer.scheduledTimer(withTimeInterval: 4 * 60 * 60, repeats: true) { [weak self] _ in
                Task { @MainActor in self?.check(manual: false) }
            }
            check(manual: false)
        } catch {
            status = "无法启动更新器，请从发布页下载新版。"
        }
        state()
    }

    func state() {
        publish?([
            "version": Bundle.main.object(forInfoDictionaryKey: "CFBundleShortVersionString") as? String ?? "",
            "status": status, "auto": auto, "busy": busy || !started,
            "action": busy ? "" : install != nil ? "install" : download != nil ? "download" : "",
        ])
    }

    func command(_ action: String) {
        switch action {
        case "check": check(manual: true)
        case "auto-on", "auto-off":
            defaults.set(action == "auto-on", forKey: "downloadDesktopUpdates")
            if auto { startDownload() }
        case "download": startDownload()
        case "install":
            guard let reply = install, !busy else { return }
            update("正在检查编辑内容和后台任务…", busy: true)
            Task {
                if let reason = await prepareToInstall?() {
                    update(reason)
                    return
                }
                installationRequested = true
                install = nil
                update("正在安装新版…", busy: true)
                reply(.install)
            }
        default: break
        }
        state()
    }

    func check(manual: Bool) {
        guard started, !busy, updater.canCheckForUpdates, download == nil, install == nil else { state(); return }
        self.manual = manual
        // The custom user driver owns download and install decisions.
        updater.checkForUpdates()
    }

    func cancelPendingInstallation() {
        guard !installationRequested, let reply = install else { return }
        install = nil
        reply(.skip)
    }

    private func startDownload() {
        guard let reply = download else { return }
        download = nil
        update("正在下载 " + version + "…", busy: true)
        reply(.install)
    }

    private func update(_ message: String, busy: Bool = false) {
        self.busy = busy
        status = message
        state()
    }

    func show(_ request: SPUUpdatePermissionRequest,
                                     reply: @escaping (SUUpdatePermissionResponse) -> Void) {
        reply(SUUpdatePermissionResponse(automaticUpdateChecks: false, sendSystemProfile: false))
    }

    func showUserInitiatedUpdateCheck(cancellation: @escaping () -> Void) {
        update("正在检查更新…", busy: true)
    }

    func showUpdateFound(with appcastItem: SUAppcastItem, state: SPUUserUpdateState,
                         reply: @escaping (SPUUserUpdateChoice) -> Void) {
        version = appcastItem.displayVersionString
        if state.stage == .installing {
            showReady(toInstallAndRelaunch: reply)
            return
        }
        download = reply
        if auto {
            startDownload()
        } else {
            let size = appcastItem.contentLength > 0 && appcastItem.contentLength <= UInt64(Int64.max)
                ? " · " + ByteCountFormatter.string(fromByteCount: Int64(appcastItem.contentLength), countStyle: .file) : ""
            update("发现新版 " + version + size)
        }
    }

    func showUpdateReleaseNotes(with downloadData: SPUDownloadData) {}
    func showUpdateReleaseNotesFailedToDownloadWithError(_ error: any Error) {}

    func showUpdateNotFoundWithError(_ error: any Error, acknowledgement: @escaping () -> Void) {
        update(manual ? "已是最新版本" : "")
        acknowledgement()
    }

    func showUpdaterError(_ error: any Error, acknowledgement: @escaping () -> Void) {
        let issue = error as NSError
        NSLog("SparKeeps updater: %@ (%ld)", issue.domain, issue.code)
        download = nil
        install = nil
        let message: String
        switch issue.code {
        case 2001: message = "下载失败，请重新检查更新。"
        case 3000, 3001, 3002: message = "更新包校验或解压失败，请重新检查更新。"
        case 1000, 1002: message = "检查更新失败，请稍后重试。"
        default: message = "更新失败，请重试，或从发布页下载安装包。"
        }
        update(message)
        acknowledgement()
    }

    func showDownloadInitiated(cancellation: @escaping () -> Void) {
        bytes = 0
        expectedBytes = 0
        update("正在下载 " + version + "…", busy: true)
    }

    func showDownloadDidReceiveExpectedContentLength(_ expectedContentLength: UInt64) {
        expectedBytes = expectedContentLength
    }

    func showDownloadDidReceiveData(ofLength length: UInt64) {
        bytes += length
        if expectedBytes > 0 {
            let percentage = min(100, Int(Double(bytes) / Double(expectedBytes) * 100))
            let message = "正在下载 " + version + " · " + String(percentage) + "%"
            if message != status { update(message, busy: true) }
        }
    }

    func showDownloadDidStartExtractingUpdate() {
        update("正在校验并解压更新…", busy: true)
    }

    func showExtractionReceivedProgress(_ progress: Double) {}

    func showReady(toInstallAndRelaunch reply: @escaping (SPUUserUpdateChoice) -> Void) {
        install = reply
        update(version + " 已就绪")
    }

    func showInstallingUpdate(withApplicationTerminated applicationTerminated: Bool,
                              retryTerminatingApplication: @escaping () -> Void) {
        update("正在安装新版…", busy: true)
    }

    func showUpdateInstalledAndRelaunched(_ relaunched: Bool, acknowledgement: @escaping () -> Void) {
        acknowledgement()
    }

    func dismissUpdateInstallation() {
        download = nil
        install = nil
        busy = false
        state()
    }
}
