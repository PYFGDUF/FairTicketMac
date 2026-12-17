import AppKit
import FairTicketKit
import SwiftUI

public struct AccountsRootView: View {
    @ObservedObject private var coordinator: AccountCoordinator
    @State private var renaming: ManagedAccount?
    @State private var proposedName = ""
    @Environment(\.colorScheme) private var scheme

    public init(coordinator: AccountCoordinator) { self.coordinator = coordinator }

    public var body: some View {
        VStack(spacing: 0) {
            accountBar
            if let account = coordinator.selectedAccount {
                ContentView()
                    .environmentObject(account.model)
                    .environmentObject(account.ui)
                    .id(account.id)
            } else {
                ContentUnavailableView("账号数据需要检查", systemImage: "person.crop.circle.badge.exclamationmark",
                                       description: Text(coordinator.errorMessage ?? "请重新打开应用"))
            }
        }
        .tint(Theme.brand)
        .disabled(coordinator.isShuttingDown)
        .sheet(item: $renaming) { account in
            VStack(alignment: .leading, spacing: 16) {
                Text("账号名称").font(.headline)
                TextField("名称", text: $proposedName).textFieldStyle(.roundedBorder)
                HStack {
                    Spacer()
                    Button("取消") { renaming = nil }.keyboardShortcut(.cancelAction)
                    Button("保存") {
                        coordinator.rename(account, to: proposedName)
                        renaming = nil
                    }
                    .keyboardShortcut(.defaultAction)
                    .disabled(proposedName.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
                }
            }.padding(24).frame(width: 340)
        }
        .alert("账号管理", isPresented: Binding(get: { coordinator.errorMessage != nil },
                                            set: { if !$0 { coordinator.errorMessage = nil } })) {
            Button("好", role: .cancel) { coordinator.errorMessage = nil }
        } message: { Text(coordinator.errorMessage ?? "") }
    }

    private var accountBar: some View {
        HStack(spacing: 12) {
            Image(systemName: "person.2.fill").foregroundStyle(Theme.brand)
                .accessibilityHidden(true)
            ForEach(coordinator.accounts) { account in
                AccountTab(account: account, selected: coordinator.selectedAccount?.id == account.id,
                           canRemove: coordinator.accounts.count > 1, onSelect: { coordinator.select(account) }, onRename: {
                    proposedName = account.name
                    renaming = account
                }, onRemove: { Task { await coordinator.remove(account) } })
            }
            Button { coordinator.addAccount() } label: {
                Label("添加账号", systemImage: "plus")
            }
            .disabled(!coordinator.canAddAccount)
            Spacer(minLength: 4)
            Text("\(coordinator.runningCount) 个账号运行中")
                .font(Theme.ui(13)).foregroundStyle(Theme.textSecondary(scheme))
            Button("停止全部") { Task { await coordinator.stopAll() } }
                .disabled(coordinator.runningCount == 0)
        }
        .padding(.horizontal, 20).padding(.vertical, 10)
        .background(Theme.card(scheme))
        .overlay(alignment: .bottom) { Divider() }
    }
}

private struct AccountTab: View {
    let account: ManagedAccount
    let selected: Bool
    let canRemove: Bool
    let onSelect: () -> Void
    let onRename: () -> Void
    let onRemove: () -> Void
    @ObservedObject private var model: AppModel
    @Environment(\.colorScheme) private var scheme
    @State private var showsExperiment = false
    @State private var confirmsReview = false
    @State private var confirmsRemoval = false

    init(account: ManagedAccount, selected: Bool, canRemove: Bool, onSelect: @escaping () -> Void,
         onRename: @escaping () -> Void, onRemove: @escaping () -> Void) {
        self.account = account
        self.selected = selected
        self.canRemove = canRemove
        self.onSelect = onSelect
        self.onRename = onRename
        self.onRemove = onRemove
        _model = ObservedObject(wrappedValue: account.model)
    }

    var body: some View {
        HStack(spacing: 6) {
            Button(action: onSelect) {
                VStack(alignment: .leading, spacing: 2) {
                    Text(model.accountName).font(Theme.ui(14, .semibold)).lineLimit(1).help(model.accountName)
                    Text(status).font(Theme.ui(12)).foregroundStyle(Theme.textSecondary(scheme))
                        .lineLimit(1)
                }
                .frame(minWidth: 96, alignment: .leading)
                .contentShape(Rectangle())
            }
            .buttonStyle(.plain)
            .accessibilityAddTraits(selected ? .isSelected : [])
            Menu {
                if model.sessionExperimentEnabled {
                    Button("登录态实测…") { showsExperiment = true }
                    Divider()
                }
                if model.engineState.isReady && !model.isRunning {
                    Button(model.accountIdentity.isEmpty ? "扫码登录" : "检查登录") {
                        onSelect()
                        Task { await model.prepareLogin() }
                    }.disabled(model.needsOrderReview)
                    Button("切换登录身份") {
                        onSelect()
                        Task { await model.resetSession(); await model.prepareLogin() }
                    }.disabled(model.needsOrderReview)
                }
                Button("打开此账号订单") { model.openOrders() }
                    .disabled(!model.engineState.isReady || model.isRunning)
                if model.needsOrderReview {
                    Button("确认已核对订单…") { confirmsReview = true }
                        .disabled(model.isRunning)
                }
                Divider()
                Button("重命名…", action: onRename)
                Button("移除账号…", role: .destructive) { confirmsRemoval = true }
                    .disabled(!canRemove || model.isRunning || model.needsOrderReview)
            } label: { Image(systemName: "ellipsis.circle").font(.system(size: 16)) }
                .menuStyle(.borderlessButton).fixedSize()
                .accessibilityLabel("\(model.accountName)的操作")
        }
        .padding(.horizontal, 12).padding(.vertical, 6)
        .background(selected ? Theme.brand.opacity(0.12) : Color.clear, in: RoundedRectangle(cornerRadius: 9))
        .overlay(RoundedRectangle(cornerRadius: 9).strokeBorder(selected ? Theme.brand.opacity(0.5) : Theme.hairline(scheme)))
        .sheet(isPresented: $showsExperiment) { SessionExperimentView(model: model) }
        .alert("确认订单核对", isPresented: $confirmsReview) {
            Button("返回", role: .cancel) {}
            Button("已核对，解除占用") { Task { await model.acknowledgeOrders() } }
        } message: {
            Text("请先在此账号的 12306 官方订单页确认已提交、待支付与候补订单，并处理相关行程。确认后将允许相关乘车人再次启动任务。")
        }
        .alert("移除\(model.accountName)？", isPresented: $confirmsRemoval) {
            Button("保留", role: .cancel) {}
            Button("移除", role: .destructive, action: onRemove)
        } message: { Text("此账号将从列表移除，已保存的运行文件保留在本机。") }
    }

    private var status: String {
        if model.sessionExperiment.isActive { return model.sessionExperimentTitle }
        if model.isPreparingLogin { return "正在扫码登录" }
        if model.isRunning { return model.phase?.title ?? "准备中" }
        if model.needsOrderReview { return "请核对订单" }
        if !model.accountIdentity.isEmpty { return model.accountIdentity }
        switch model.engineState {
        case .ready: return "等待扫码"
        case .connecting: return "连接中"
        case .failed: return "连接待恢复"
        case .idle: return "选择后连接"
        }
    }
}

public struct AccountsMenuBar: View {
    @ObservedObject var coordinator: AccountCoordinator
    @Environment(\.openWindow) private var openWindow
    public init(coordinator: AccountCoordinator) { self.coordinator = coordinator }

    public var body: some View {
        Text("\(coordinator.runningCount) 个账号运行中")
        ForEach(coordinator.accounts) { account in
            Menu(account.name) {
                Button("显示此账号") {
                    coordinator.select(account)
                    openWindow(id: FairTicketWindow.mainID)
                    NSApp.activate(ignoringOtherApps: true)
                }
                Button("停止任务") { Task { await account.model.stopTask() } }
                    .disabled(!account.model.isRunning)
                Button("打开订单") { account.model.openOrders() }
                    .disabled(!account.model.engineState.isReady || account.model.isRunning)
            }
        }
        Divider()
        Button("停止全部任务") { Task { await coordinator.stopAll() } }
            .disabled(coordinator.runningCount == 0)
        Button("打开主窗口") { openWindow(id: FairTicketWindow.mainID); NSApp.activate(ignoringOtherApps: true) }
        Button("退出 FairTicket") { NSApp.terminate(nil) }
    }
}
