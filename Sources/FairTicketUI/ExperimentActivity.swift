import Foundation

/// An idempotent system-sleep lease. Display sleep remains available.
@MainActor
final class ExperimentActivity {
    private var activity: NSObjectProtocol?
    private let begin: () -> NSObjectProtocol
    private let end: (NSObjectProtocol) -> Void

    init(begin: @escaping () -> NSObjectProtocol = {
        ProcessInfo.processInfo.beginActivity(options: .idleSystemSleepDisabled, reason: "登录态24小时实测")
    }, end: @escaping (NSObjectProtocol) -> Void = { ProcessInfo.processInfo.endActivity($0) }) {
        self.begin = begin
        self.end = end
    }

    func acquire() { if activity == nil { activity = begin() } }
    func release() {
        if let activity { end(activity); self.activity = nil }
    }
}
