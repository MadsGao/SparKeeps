import CryptoKit
import Foundation
import Network
import Sparkle

enum DesktopUpdateArchiveError: Error {
    case invalidArchive
    case listenerUnavailable
}

struct DesktopUpdateArchive: Equatable, Sendable {
    let build: String
    let displayVersion: String
    let url: URL
    let length: Int64
    let signature: Data

    init?(_ item: SUAppcastItem) {
        guard let url = item.fileURL, let length = Int64(exactly: item.contentLength), length > 0,
              let enclosure = item.propertiesDictionary["enclosure"] as? [String: String],
              let encoded = enclosure["sparkle:edSignature"], let signature = Data(base64Encoded: encoded),
              signature.count == 64,
              url.scheme == "https" || (url.scheme == "http" && url.host == "127.0.0.1") else { return nil }
        self.build = item.versionString
        self.displayVersion = item.displayVersionString
        self.url = url
        self.length = length
        self.signature = signature
    }
}

actor DesktopUpdateCache {
    private let directory = FileManager.default.urls(for: .cachesDirectory, in: .userDomainMask)[0]
        .appendingPathComponent(Bundle.main.bundleIdentifier ?? "com.madsgao.lingganku")
        .appendingPathComponent("DesktopUpdateArchive", isDirectory: true)
    private let publicKey = (Bundle.main.object(forInfoDictionaryKey: "SUPublicEDKey") as? String)
        .flatMap { Data(base64Encoded: $0) }
        .flatMap { try? Curve25519.Signing.PublicKey(rawRepresentation: $0) }
    private let lifetime: TimeInterval = 10 * 24 * 60 * 60

    nonisolated var file: URL { directory.appendingPathComponent("archive") }

    func removeExpired() {
        let attributes = try? file.resourceValues(forKeys: [.contentModificationDateKey])
        guard let modified = attributes?.contentModificationDate,
              (0..<lifetime).contains(Date().timeIntervalSince(modified)) else {
            clear()
            return
        }
    }

    func contains(_ archive: DesktopUpdateArchive) -> Bool {
        removeExpired()
        if valid(file, for: archive) { return true }
        clear()
        return false
    }

    private func valid(_ file: URL, for archive: DesktopUpdateArchive) -> Bool {
        guard let publicKey, let values = try? file.resourceValues(forKeys: [.isRegularFileKey, .fileSizeKey]),
              values.isRegularFile == true, Int64(values.fileSize ?? -1) == archive.length,
              let contents = try? Data(contentsOf: file, options: .mappedIfSafe) else { return false }
        return publicKey.isValidSignature(archive.signature, for: contents)
    }

    func clear() {
        try? FileManager.default.removeItem(at: file)
    }

    func download(_ archive: DesktopUpdateArchive,
                  progress: @escaping @MainActor @Sendable (Int64, Int64) -> Void) async throws {
        let manager = FileManager.default
        try manager.createDirectory(at: directory, withIntermediateDirectories: true,
                                    attributes: [.posixPermissions: 0o700])
        let temporary = try manager.url(for: .itemReplacementDirectory, in: .userDomainMask,
                                        appropriateFor: directory, create: true)
        defer { try? manager.removeItem(at: temporary) }
        let staging = temporary.appendingPathComponent("archive")

        let configuration = URLSessionConfiguration.ephemeral
        configuration.requestCachePolicy = .reloadIgnoringLocalCacheData
        try await withCheckedThrowingContinuation { (continuation: CheckedContinuation<Void, any Error>) in
            let transfer = DesktopUpdateDownload(staging: staging, length: archive.length,
                                                 publish: progress, completion: continuation)
            let session = URLSession(configuration: configuration, delegate: transfer, delegateQueue: nil)
            session.downloadTask(with: archive.url).resume()
        }
        guard valid(staging, for: archive) else { throw DesktopUpdateArchiveError.invalidArchive }
        if manager.fileExists(atPath: file.path) {
            _ = try manager.replaceItemAt(file, withItemAt: staging, options: .usingNewMetadataOnly)
        } else {
            try manager.moveItem(at: staging, to: file)
        }
    }
}

private final class DesktopUpdateDownload: NSObject, URLSessionDownloadDelegate, Sendable {
    let staging: URL
    let length: Int64
    let publish: @MainActor @Sendable (Int64, Int64) -> Void
    let completion: CheckedContinuation<Void, any Error>

    init(staging: URL, length: Int64, publish: @escaping @MainActor @Sendable (Int64, Int64) -> Void,
         completion: CheckedContinuation<Void, any Error>) {
        self.staging = staging
        self.length = length
        self.publish = publish
        self.completion = completion
    }

    func urlSession(_ session: URLSession, downloadTask: URLSessionDownloadTask, didFinishDownloadingTo location: URL) {
        guard (downloadTask.response as? HTTPURLResponse)?.statusCode == 200 else { return }
        try? FileManager.default.moveItem(at: location, to: staging)
    }

    func urlSession(_ session: URLSession, task: URLSessionTask, didCompleteWithError error: (any Error)?) {
        session.finishTasksAndInvalidate()
        if let error { completion.resume(throwing: error) }
        else { completion.resume() }
    }

    func urlSession(_ session: URLSession, downloadTask: URLSessionDownloadTask, didWriteData bytesWritten: Int64,
                    totalBytesWritten: Int64, totalBytesExpectedToWrite: Int64) {
        let expected = totalBytesExpectedToWrite > 0 ? totalBytesExpectedToWrite : length
        Task { @MainActor in publish(totalBytesWritten, expected) }
    }
}

// Sparkle's downloader accepts only HTTP(S) URLs. Serve the verified local bytes
// through a private loopback listener during the explicit install attempt.
final class DesktopUpdateReplay {
    let url: URL
    private let listener: NWListener

    init(file: URL, filename: String) async throws {
        let suffix = URL(fileURLWithPath: filename).pathExtension.lowercased()
        guard suffix == "dmg" || suffix == "zip" else { throw DesktopUpdateArchiveError.invalidArchive }
        let path = "/" + UUID().uuidString + "/update." + suffix
        let bytes = try Data(contentsOf: file, options: .mappedIfSafe)
        let parameters = NWParameters.tcp
        parameters.requiredLocalEndpoint = .hostPort(host: "127.0.0.1", port: .any)
        let listener = try NWListener(using: parameters)
        let queue = DispatchQueue(label: "com.madsgao.lingganku.update-replay")
        listener.newConnectionHandler = { connection in
            connection.start(queue: queue)
            queue.asyncAfter(deadline: .now() + 60) { connection.cancel() }
            Self.receiveRequest(connection, path: path, bytes: bytes)
        }
        let port: NWEndpoint.Port
        do {
            port = try await withCheckedThrowingContinuation { continuation in
                listener.stateUpdateHandler = { state in
                    switch state {
                    case .ready:
                        listener.stateUpdateHandler = nil
                        if let port = listener.port { continuation.resume(returning: port) }
                        else { continuation.resume(throwing: DesktopUpdateArchiveError.listenerUnavailable) }
                    case .failed(let error):
                        listener.stateUpdateHandler = nil
                        continuation.resume(throwing: error)
                    default: break
                    }
                }
                listener.start(queue: queue)
            }
        } catch {
            listener.cancel()
            throw error
        }
        self.listener = listener
        self.url = URL(string: "http://127.0.0.1:" + String(port.rawValue) + path)!
    }

    func stop() { listener.cancel() }

    private static func receiveRequest(_ connection: NWConnection, path: String, bytes: Data,
                                       buffer: Data = Data()) {
        connection.receive(minimumIncompleteLength: 1, maximumLength: 4096) { content, _, ended, error in
            guard error == nil, let content else { connection.cancel(); return }
            let request = buffer + content
            guard request.count <= 8192 else { connection.cancel(); return }
            guard let end = request.range(of: Data("\r\n\r\n".utf8)) else {
                if ended { connection.cancel() }
                else { receiveRequest(connection, path: path, bytes: bytes, buffer: request) }
                return
            }
            let header = String(decoding: request[..<end.lowerBound], as: UTF8.self)
            let line = header.components(separatedBy: "\r\n").first
            guard line == "GET \(path) HTTP/1.1" || line == "GET \(path) HTTP/1.0" else {
                connection.cancel()
                return
            }
            let response = "HTTP/1.1 200 OK\r\nContent-Length: \(bytes.count)\r\nConnection: close\r\n\r\n"
            connection.send(content: Data(response.utf8), completion: .contentProcessed { error in
                guard error == nil else { connection.cancel(); return }
                connection.send(content: bytes, contentContext: .finalMessage, isComplete: true,
                                completion: .contentProcessed { _ in connection.cancel() })
            })
        }
    }
}
