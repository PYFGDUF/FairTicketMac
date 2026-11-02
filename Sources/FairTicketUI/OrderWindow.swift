import AppKit
import FairTicketKit
import SwiftUI
import WebKit

/// Only official railway pages receive the transient login credential.
enum OrderWebPolicy {
    static let orders = URL(string: "https://kyfw.12306.cn/otn/view/train_order.html")!
    static let login = URL(string: "https://kyfw.12306.cn/otn/resources/login.html")!
    static func allows(_ url: URL) -> Bool {
        guard url.scheme == "https", url.user == nil, url.password == nil,
              url.port == nil || url.port == 443,
              let host = url.host?.lowercased() else { return false }
        return host == "12306.cn" || host.hasSuffix(".12306.cn")
    }
}

enum OrderConnectionState: Equatable {
    case connecting, loadingOrders, ready, needsLogin(String), unavailable(String)
    var message: String {
        switch self {
        case .connecting: return "正在连接 12306 登录…"
        case .loadingOrders: return "正在打开待支付订单…"
        case .ready: return "12306 订单页面"
        case .needsLogin(let message), .unavailable(let message): return message
        }
    }
    var isLoading: Bool { self == .connecting || self == .loadingOrders }
    static func failure(remoteType: String?) -> Self {
        switch remoteType {
        case "LoginRequired": return .needsLogin("应用登录已失效，请使用网页登录")
        case "TaskRunning": return .unavailable("任务结束后再连接订单登录")
        default: return .needsLogin("连接登录失败，请重试或使用网页登录")
        }
    }
}

@MainActor
final class OrderWindowController: NSWindowController, NSWindowDelegate, ObservableObject, WKNavigationDelegate {
    @Published private(set) var state: OrderConnectionState = .connecting
    let webView: WKWebView
    private weak var model: AppModel?
    private weak var returnWindow: NSWindow?
    private var connection: Task<Void, Never>?
    private var generation = UUID()
    private var shouldBridge = false
    var onClose: (() -> Void)?

    init(model: AppModel) {
        self.model = model
        let previousWindow = NSApp.keyWindow
        let configuration = WKWebViewConfiguration()
        configuration.websiteDataStore = .nonPersistent()
        webView = WKWebView(frame: .zero, configuration: configuration)
        let window = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 1280, height: 780),
                              styleMask: [.titled, .closable, .miniaturizable, .resizable], backing: .buffered, defer: false)
        super.init(window: window)
        returnWindow = previousWindow
        window.title = model.accountName.isEmpty ? "12306 待支付订单" : "\(model.accountName) · 12306 订单"
        window.minSize = NSSize(width: 800, height: 580)
        window.isReleasedWhenClosed = false
        window.delegate = self
        window.contentView = NSHostingView(rootView: OrderWindowView(controller: self).ticketTextPreferences())
        window.center()
        webView.navigationDelegate = self
        webView.allowsBackForwardNavigationGestures = true
    }
    required init?(coder: NSCoder) { fatalError("init(coder:) has not been implemented") }

    func present() {
        showWindow(nil)
        window?.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps: true)
        reconnect()
    }

    func reconnect() {
        guard let model else { return }
        guard !model.isRunning else {
            state = .unavailable("任务结束后再连接订单登录")
            return
        }
        connection?.cancel()
        generation = UUID()
        shouldBridge = model.capabilities?.orderSession == true
        state = shouldBridge ? .connecting : .needsLogin("请在此窗口登录 12306 后查看订单")
        webView.stopLoading()
        webView.load(URLRequest(url: OrderWebPolicy.login))
    }

    func manualLogin() {
        connection?.cancel()
        generation = UUID()
        shouldBridge = false
        state = .needsLogin("请使用铁路 12306 App 扫码登录")
        webView.load(URLRequest(url: OrderWebPolicy.login))
    }

    func windowWillClose(_ notification: Notification) {
        connection?.cancel()
        generation = UUID()
        webView.stopLoading()
        webView.navigationDelegate = nil
        webView.loadHTMLString("", baseURL: nil)
        window?.contentView = nil
        let store = webView.configuration.websiteDataStore
        store.removeData(ofTypes: WKWebsiteDataStore.allWebsiteDataTypes(), modifiedSince: .distantPast) {}
        returnWindow?.makeKeyAndOrderFront(nil)
        onClose?()
    }

    func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
        guard let url = webView.url, OrderWebPolicy.allows(url) else { return }
        if shouldBridge && url.host == "kyfw.12306.cn" && url.path == OrderWebPolicy.login.path {
            shouldBridge = false
            let current = generation
            connection = Task { [weak self] in
                guard let self, let model = self.model else { return }
                do {
                    let ticket = try await model.prepareOrderSession()
                    guard !Task.isCancelled, current == self.generation, !model.isRunning else { return }
                    let result = try await webView.callAsyncJavaScript("""
                        const response = await fetch('/otn/uamauthclient', {
                            method: 'POST', credentials: 'include', signal: AbortSignal.timeout(12000),
                            headers: {'Content-Type': 'application/x-www-form-urlencoded'},
                            body: new URLSearchParams({tk: ticket}).toString()
                        });
                        const payload = await response.json();
                        return String(payload.result_code);
                        """, arguments: ["ticket": ticket], in: nil, contentWorld: .page)
                    guard !Task.isCancelled, current == self.generation else { return }
                    guard result as? String == "0" else {
                        self.state = .needsLogin("登录接续已失效，请重新连接或使用网页登录")
                        return
                    }
                    self.state = .loadingOrders
                    webView.load(URLRequest(url: OrderWebPolicy.orders))
                } catch {
                    guard !Task.isCancelled, current == self.generation else { return }
                    // Never surface a JS/network error containing the request body.
                    if case SidecarClient.ClientError.remote(let type, _) = error {
                        self.state = .failure(remoteType: type)
                    } else {
                        self.state = .failure(remoteType: nil)
                    }
                }
            }
        } else if url.path == OrderWebPolicy.orders.path {
            state = .ready
        } else if url.path == OrderWebPolicy.login.path {
            state = .needsLogin("请在此窗口登录 12306 后查看订单")
        } else if !state.isLoading && url.path.contains("index") {
            // A manual sign-in normally lands on the account home page.
            webView.load(URLRequest(url: OrderWebPolicy.orders))
        }
    }

    func webView(_ webView: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!, withError error: Error) {
        navigationFailed(error)
    }
    func webView(_ webView: WKWebView, didFail navigation: WKNavigation!, withError error: Error) {
        navigationFailed(error)
    }
    private func navigationFailed(_ error: Error) {
        guard (error as NSError).code != NSURLErrorCancelled else { return }
        state = .unavailable("订单页面加载失败，请检查网络后重试")
    }
    func webViewWebContentProcessDidTerminate(_ webView: WKWebView) {
        state = .unavailable("订单页面已退出，请重新连接登录")
    }
    func webView(_ webView: WKWebView, decidePolicyFor navigationAction: WKNavigationAction,
                 decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
        guard let url = navigationAction.request.url, OrderWebPolicy.allows(url) else {
            decisionHandler(.cancel)
            return
        }
        if navigationAction.targetFrame == nil {
            decisionHandler(.cancel)
            webView.load(navigationAction.request)
        } else {
            decisionHandler(.allow)
        }
    }
}

private struct OrderWebView: NSViewRepresentable {
    let webView: WKWebView
    func makeNSView(context: Context) -> WKWebView { webView }
    func updateNSView(_ nsView: WKWebView, context: Context) {}
}

private struct OrderWindowView: View {
    @ObservedObject var controller: OrderWindowController
    var body: some View {
        VStack(spacing: 0) {
            HStack(spacing: 12) {
                if controller.state.isLoading { ProgressView().controlSize(.small) }
                Text(controller.state.message).font(Theme.ui(14))
                Spacer()
                Button("重新连接登录") { controller.reconnect() }.disabled(controller.state.isLoading)
                Button("网页登录") { controller.manualLogin() }
                Button("在浏览器中打开") { NSWorkspace.shared.open(OrderWebPolicy.orders) }
            }
            .padding(14)
            Divider()
            OrderWebView(webView: controller.webView)
        }
    }
}
