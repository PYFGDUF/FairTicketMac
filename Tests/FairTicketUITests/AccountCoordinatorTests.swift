import Foundation
import Testing
import FairTicketKit
@testable import FairTicketUI

@MainActor
@Suite("多账号运行")
struct AccountCoordinatorTests {
    private func folder() throws -> URL {
        let url = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        try FileManager.default.createDirectory(at: url, withIntermediateDirectories: true)
        return url
    }

    @Test("账号名称、选择和独立草稿可以恢复")
    func persistence() throws {
        let root = try folder()
        defer { try? FileManager.default.removeItem(at: root) }
        let manager = AccountCoordinator(directory: root, acquireLock: false)
        let a = try #require(manager.selectedAccount)
        a.model.settings = ["train_date": .string("2030-01-01")]
        manager.rename(a, to: "甲账号")
        manager.addAccount()
        let b = try #require(manager.selectedAccount)
        b.model.settings = ["train_date": .string("2030-01-02")]
        manager.save()
        let restored = AccountCoordinator(directory: root, acquireLock: false)
        #expect(restored.accounts.count == 2)
        #expect(restored.selectedID == b.id)
        #expect(restored.accounts[0].model.accountName == "甲账号")
        #expect(restored.accounts[0].model.string("train_date") == "2030-01-01")
        #expect(restored.accounts[1].model.string("train_date") == "2030-01-02")
        #expect(!restored.canAddAccount)
    }

    @Test("切换账号保留后台二维码和订单归属")
    func backgroundState() throws {
        let root = try folder()
        defer { try? FileManager.default.removeItem(at: root) }
        let manager = AccountCoordinator(directory: root, acquireLock: false)
        let a = try #require(manager.selectedAccount)
        manager.addAccount()
        let b = try #require(manager.selectedAccount)
        a.model.apply(RuntimeEvent(rawKind: "account_identity", data: ["label": .string("甲")]))
        a.model.apply(RuntimeEvent(rawKind: "order_success", data: ["order_id": .string("synthetic-order-a")]))
        #expect(b.model.accountIdentity.isEmpty)
        #expect(b.model.orderID == nil)
        manager.select(a)
        #expect(manager.selectedAccount?.model.orderID == "synthetic-order-a")
    }

    @Test("未知订单占用在关闭结果后持续保留")
    func uncertainOrder() {
        let model = AppModel.preview(scenario: .running)
        model.apply(RuntimeEvent(rawKind: "order_disposition", data: ["state": .string("unknown")]))
        model.acknowledgeOutcome()
        #expect(model.needsOrderReview)
        #expect(model.orderDisposition == "unknown")
    }

    @Test("登录结束回到空闲并保留登录身份")
    func loginCompletion() {
        let model = AppModel.preview(scenario: .login)
        model.apply(RuntimeEvent(rawKind: "account_identity", data: ["label": .string("甲")]))
        model.apply(RuntimeEvent(rawKind: "exit", data: ["operation": .string("login"),
                                                        "exit_code": .number(0),
                                                        "order_disposition": .string("safe")]))
        #expect(!model.isRunning)
        #expect(!model.outcomeNeedsReview)
        #expect(model.accountIdentity == "甲")
    }

    @Test("损坏账号文件保留原始内容")
    func damagedFile() throws {
        let root = try folder()
        defer { try? FileManager.default.removeItem(at: root) }
        let file = root.appendingPathComponent("accounts.json")
        let data = Data("damaged synthetic document".utf8)
        try data.write(to: file)
        let manager = AccountCoordinator(directory: root, acquireLock: false)
        manager.addAccount()
        manager.save()
        #expect(manager.errorMessage != nil)
        #expect(manager.accounts.isEmpty)
        #expect(try Data(contentsOf: file) == data)
    }

    @Test("同目录第二个主管实例保持阻断")
    func singleCoordinator() throws {
        let root = try folder()
        defer { try? FileManager.default.removeItem(at: root) }
        let first = AccountCoordinator(directory: root)
        let second = AccountCoordinator(directory: root)
        #expect(first.accounts.count == 1)
        #expect(second.accounts.isEmpty)
        #expect(second.errorMessage != nil)
        withExtendedLifetime(first) {}
    }
    @Test("主动关闭后的退出回调保持安静")
    func deliberateShutdown() async {
        let model = AppModel.preview(scenario: .running)
        await model.shutdown()
        model.handleEngineExit(code: 0)
        model.apply(RuntimeEvent(rawKind: "exit", data: ["exit_code": .number(0)]))
        #expect(model.engineState == .idle)
        #expect(!model.isRunning)
        #expect(!model.outcomeNeedsReview)
    }

}
