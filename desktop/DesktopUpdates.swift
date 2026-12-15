import AppKit
import Sparkle

@MainActor
final class DesktopUpdates: NSObject, SPUUserDriver, SPUUpdaterDelegate {
    private lazy var updater = SPUUpdater(hostBundle: .main, applicationBundle: .main, userDriver: self, delegate: self)
    private let defaults = UserDefaults.standard
    private var auto: Bool { defaults.object(forKey: "downloadDesktopUpdates") as? Bool ?? false }
    private let cache = DesktopUpdateCache()
    private var candidate: DesktopUpdateArchive?
    private var ready = false
    private var replay: DesktopUpdateReplay?
    private var status = ""
    private var started = false
    private var busy = false
    private var manual = false
    private var timer: Timer?
    private var applying: DesktopUpdateArchive?
    private var installing = false
    private var blockedInstallation: String?
    private var quitReply: (() -> Void)?
    var publish: (([String: Any]) -> Void)?
    var prepareToInstall: (() async -> String?)?

    func start() {
        do {
            try updater.start()
            started = true
            Task { await cache.removeExpired() }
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
            "action": busy || candidate == nil ? "" : ready ? "install" : "download",
        ])
    }

    func command(_ action: String) {
        switch action {
        case "check": check(manual: true)
        case "auto-on", "auto-off":
            defaults.set(action == "auto-on", forKey: "downloadDesktopUpdates")
            if auto { startDownload() }
        case "download": startDownload()
        case "install": startInstallation()
        default: break
        }
        state()
    }

    private func check(manual: Bool) {
        guard started, !busy, updater.canCheckForUpdates else { return }
        self.manual = manual
        update("正在检查更新…", busy: true)
        updater.checkForUpdates()
    }

    func shouldTerminate(reply: @escaping () -> Void) -> NSApplication.TerminateReply {
        // The Sparkle installer only exists during an explicit installation attempt.
        guard applying != nil, !installing else { return .terminateNow }
        quitReply = reply
        return .terminateLater
    }

    private func startDownload() {
        guard let archive = candidate, !ready, !busy else { return }
        let label = "正在下载 " + archive.displayVersion
        update(label + "…", busy: true)
        Task {
            do {
                try await cache.download(archive) { [weak self = self] received, expected in
                    guard let self, self.busy else { return }
                    let progress = expected > 0
                        ? String(min(100, Int(Double(received) / Double(expected) * 100))) + "%"
                        : ByteCountFormatter.string(fromByteCount: received, countStyle: .file)
                    let message = label + " · " + progress
                    if message != self.status { self.update(message, busy: true) }
                }
                ready = true
                update(archive.displayVersion + " 已就绪")
            } catch {
                NSLog("SparKeeps update download: %@", error as NSError)
                update("下载或签名校验失败，请重试。")
            }
        }
    }

    private func startInstallation() {
        guard let archive = candidate, ready, !busy, updater.canCheckForUpdates else { return }
        applying = archive
        update("正在验证更新包…", busy: true)
        Task {
            do {
                guard await cache.contains(archive) else {
                    ready = false
                    throw DesktopUpdateArchiveError.invalidArchive
                }
                if quitReply != nil {
                    finishInstallationAttempt()
                    return
                }
                let replay = try await DesktopUpdateReplay(file: cache.file, filename: archive.url.lastPathComponent)
                if quitReply != nil {
                    replay.stop()
                    finishInstallationAttempt()
                    return
                }
                self.replay = replay
                updater.checkForUpdates()
            } catch {
                finishInstallationAttempt()
                update("无法读取更新包，请重试。")
            }
        }
    }

    private func finishInstallationAttempt() {
        replay?.stop()
        replay = nil
        applying = nil
        installing = false
        let reply = quitReply
        quitReply = nil
        reply?()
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

    func showUserInitiatedUpdateCheck(cancellation: @escaping () -> Void) {}

    func showUpdateFound(with appcastItem: SUAppcastItem, state: SPUUserUpdateState,
                         reply: @escaping (SPUUserUpdateChoice) -> Void) {
        if state.stage == .installing {
            reply(.skip)
            update("上次更新已取消，请重新检查。")
            return
        }
        let archive = DesktopUpdateArchive(appcastItem)
        if let applying {
            if archive == applying, replay != nil, quitReply == nil {
                reply(.install)
            } else {
                reply(.dismiss)
                if quitReply == nil {
                    candidate = nil
                    ready = false
                    update("可用版本已变化，请重新检查更新。")
                }
            }
            return
        }

        // End the check before starting an independently authorized download.
        reply(.dismiss)
        Task {
            candidate = archive
            ready = false
            guard let archive else {
                await cache.clear()
                update("此更新缺少可验证的下载包，请从发布页获取。")
                return
            }
            ready = await cache.contains(archive)
            if ready {
                update(archive.displayVersion + " 已就绪")
            } else {
                let size = ByteCountFormatter.string(fromByteCount: archive.length, countStyle: .file)
                update("发现新版 " + archive.displayVersion + " · " + size)
                if auto { startDownload() }
            }
        }
    }

    func updater(_ updater: SPUUpdater, willDownloadUpdate item: SUAppcastItem, with request: NSMutableURLRequest) {
        // The appcast still supplies Sparkle's expected build and EdDSA signature.
        // Never fall back to another network download during an installation attempt.
        request.url = replay?.url ?? URL(string: "http://127.0.0.1:0/")!
    }

    func updater(_ updater: SPUUpdater, shouldDownloadReleaseNotesForUpdate item: SUAppcastItem) -> Bool { false }

    func updater(_ updater: SPUUpdater, didFinishUpdateCycleFor updateCheck: SPUUpdateCheck, error: (any Error)?) {
        if applying != nil { finishInstallationAttempt() }
        if let blockedInstallation {
            self.blockedInstallation = nil
            update(blockedInstallation)
        }
    }

    func showUpdateReleaseNotes(with downloadData: SPUDownloadData) {}
    func showUpdateReleaseNotesFailedToDownloadWithError(_ error: any Error) {}

    func showUpdateNotFoundWithError(_ error: any Error, acknowledgement: @escaping () -> Void) {
        candidate = nil
        ready = false
        Task {
            await cache.clear()
            update(manual ? "已是最新版本" : "")
        }
        acknowledgement()
    }

    func showUpdaterError(_ error: any Error, acknowledgement: @escaping () -> Void) {
        let issue = error as NSError
        NSLog("SparKeeps updater: %@ (%ld)", issue.domain, issue.code)
        switch issue.code {
        case 3000, 3001, 3002:
            ready = false
            Task {
                await cache.clear()
                update("更新包校验或解压失败，请重新下载。")
            }
        case 1000, 1002: update("检查更新失败，请稍后重试。")
        default: update("更新失败，请重试，或从发布页下载安装包。")
        }
        acknowledgement()
    }

    func showDownloadInitiated(cancellation: @escaping () -> Void) {}
    func showDownloadDidReceiveExpectedContentLength(_ expectedContentLength: UInt64) {}
    func showDownloadDidReceiveData(ofLength length: UInt64) {}

    func showDownloadDidStartExtractingUpdate() {
        replay?.stop()
        update("正在校验并解压更新…", busy: true)
    }

    func showExtractionReceivedProgress(_ progress: Double) {}

    func showReady(toInstallAndRelaunch reply: @escaping (SPUUserUpdateChoice) -> Void) {
        update("正在检查编辑内容和后台任务…", busy: true)
        Task {
            let reason = quitReply == nil ? await prepareToInstall?() : nil
            if quitReply != nil || reason != nil || applying == nil || prepareToInstall == nil {
                blockedInstallation = reason ?? "更新仍已就绪"
                reply(.skip)
                return
            }
            installing = true
            update("正在安装新版…", busy: true)
            reply(.install)
        }
    }

    func showInstallingUpdate(withApplicationTerminated applicationTerminated: Bool,
                              retryTerminatingApplication: @escaping () -> Void) {
        update("正在安装新版…", busy: true)
    }

    func showUpdateInstalledAndRelaunched(_ relaunched: Bool, acknowledgement: @escaping () -> Void) {
        acknowledgement()
    }

    func dismissUpdateInstallation() {
        state()
    }
}
