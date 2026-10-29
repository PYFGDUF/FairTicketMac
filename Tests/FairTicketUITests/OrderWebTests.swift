import Foundation
import Testing
import FairTicketKit
@testable import FairTicketUI

@MainActor
@Suite("订单网页登录接续")
struct OrderWebTests {
    @Test("订单凭据仅交给 HTTPS 官方站点")
    func officialHostsOnly() throws {
        for url in ["https://kyfw.12306.cn/otn/uamauthclient", "https://www.12306.cn/"] {
            #expect(OrderWebPolicy.allows(try #require(URL(string: url))))
        }
        for url in ["http://kyfw.12306.cn/", "https://12306.cn.example.org/", "https://evil12306.cn/", "file:///tmp/order", "https://kyfw.12306.cn:8443/", "https://user:pass@kyfw.12306.cn/"] {
            #expect(!OrderWebPolicy.allows(try #require(URL(string: url))))
        }
    }

    @Test("订单状态保留重试提示，旧引擎兼容缺省能力")
    func orderStatesAndCompatibility() {
        #expect(OrderConnectionState.connecting.isLoading)
        #expect(OrderConnectionState.loadingOrders.isLoading)
        #expect(!OrderConnectionState.ready.isLoading)
        #expect(OrderConnectionState.needsLogin("请重新登录").message == "请重新登录")
        #expect(!OrderConnectionState.unavailable("任务结束后再连接").isLoading)
        #expect(OrderConnectionState.failure(remoteType: "LoginRequired") == .needsLogin("应用登录已失效，请使用网页登录"))
        #expect(OrderConnectionState.failure(remoteType: "TaskRunning") == .unavailable("任务结束后再连接订单登录"))
        #expect(OrderConnectionState.failure(remoteType: "Secret-Remote-Payload").message == "连接登录失败，请重试或使用网页登录")
        #expect(AppModel.preview().capabilities?.orderSession == nil)
    }
}
