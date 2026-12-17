import Foundation
import Testing
import FairTicketKit
@testable import FairTicketUI

@MainActor
@Suite("登录态实验")
struct SessionExperimentTests {
    @Test("唤醒申请与释放幂等")
    func wakeLease() {
        var starts = 0
        var ends = 0
        let lease = ExperimentActivity(begin: { starts += 1; return NSObject() }, end: { _ in ends += 1 })
        lease.acquire(); lease.acquire()
        lease.release(); lease.release()
        #expect(starts == 1)
        #expect(ends == 1)
    }

    @Test("实验锁定账号并在结束时释放唤醒")
    func experimentLifecycle() throws {
        let model = AppModel()
        var releases = 0
        model.experimentActivity = ExperimentActivity(begin: { NSObject() }, end: { _ in releases += 1 })
        model.experimentActivity.acquire()
        model.applySessionExperiment(.waiting)
        #expect(model.isRunning)
        #expect(model.sessionExperimentTitle == "等待扫码")
        let snapshot = try JSONDecoder().decode(SessionExperimentSnapshot.self, from: Data("""
        {"state":"expired","probe_count":3,"elapsed_seconds":120,"expiry_window_seconds":60}
        """.utf8))
        model.applySessionExperiment(snapshot)
        #expect(!model.isRunning)
        #expect(releases == 1)
        #expect(model.sessionExperimentTitle == "已失效")
    }

    @Test("关闭与引擎退出清理实验唤醒")
    func shutdown() async {
        let model = AppModel()
        var releases = 0
        model.experimentActivity = ExperimentActivity(begin: { NSObject() }, end: { _ in releases += 1 })
        model.experimentActivity.acquire()
        model.applySessionExperiment(.waiting)
        model.handleEngineExit(code: 1)
        #expect(releases == 1)
        #expect(model.sessionExperiment.state == "interrupted")
        #expect(!model.isRunning)
        await model.shutdown()
        #expect(releases == 1)
    }
}
