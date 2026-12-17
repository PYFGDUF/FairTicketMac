import Foundation

public struct SessionExperimentSnapshot: Decodable, Equatable, Sendable {
    public var state: String
    public var runID: String?
    public var probeCount: Int
    public var elapsedSeconds: Double
    public var reportPath: String?
    public var reason: String?
    public var t0: Double?
    public var lastCheckedAt: Double?
    public var lastResult: String?
    public var expiryWindowSeconds: Double?

    public var isActive: Bool { ["waiting_login", "observing"].contains(state) }
    public static let idle = SessionExperimentSnapshot(state: "idle", probeCount: 0, elapsedSeconds: 0)
    public static let waiting = SessionExperimentSnapshot(state: "waiting_login", probeCount: 0, elapsedSeconds: 0)

    enum CodingKeys: String, CodingKey {
        case state, reason
        case runID = "run_id", probeCount = "probe_count", elapsedSeconds = "elapsed_seconds"
        case reportPath = "report_path", t0 = "t0_at", lastCheckedAt = "last_checked_at"
        case lastResult = "last_result", expiryWindowSeconds = "expiry_window_seconds"
    }
}
