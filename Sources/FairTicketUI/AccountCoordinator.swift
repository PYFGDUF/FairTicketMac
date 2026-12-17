import Combine
import Darwin
import FairTicketKit
import Foundation

struct SavedAccount: Codable, Identifiable {
    var id: UUID
    var name: String
    var settings: [String: JSONValue]
}

private struct AccountDocument: Codable {
    var version = 1
    var selected: UUID
    var accounts: [SavedAccount]
}

@MainActor
public final class ManagedAccount: Identifiable {
    public let id: UUID
    public let model: AppModel
    public let ui = UIState()

    var name: String { model.accountName }

    init(saved: SavedAccount, root: URL, experimentEnabled: Bool = false) throws {
        id = saved.id
        let directory = root.appendingPathComponent("accounts/\(saved.id.uuidString)")
        try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true,
                                               attributes: [.posixPermissions: 0o700])
        var configuration = SidecarClient.Configuration()
        configuration.environment = [
            "FAIRTICKET_DATA_DIR": directory.path,
            "FAIRTICKET_COORDINATOR_DIR": root.appendingPathComponent("coordination").path,
            "FAIRTICKET_ACCOUNT_ID": saved.id.uuidString,
            "FAIRTICKET_SESSION_EXPERIMENT": experimentEnabled ? "1" : "0",
            "FAIRTICKET_EXPERIMENT_BUILD_ID": Bundle.main.object(forInfoDictionaryKey: "FairTicketExperimentBuildID") as? String ?? "development",
        ]
        model = AppModel(client: SidecarClient(configuration: configuration),
                         savedSettings: saved.settings.isEmpty ? nil : saved.settings,
                         accountName: saved.name, managedAccount: true)
    }

    var snapshot: SavedAccount { SavedAccount(id: id, name: name, settings: model.settings) }
}

/// Owns account runtimes for the full application lifetime, including background
/// accounts while another account is selected. Backend SQLite transactions own
/// cross-process identity reservations, pacing and durable order disposition.
@MainActor
public final class AccountCoordinator: ObservableObject {
    @Published public private(set) var accounts: [ManagedAccount] = []
    @Published public var selectedID: UUID? { didSet { save() } }
    @Published var errorMessage: String?
    @Published private(set) var isShuttingDown = false
    private let directory: URL
    private var subscriptions: [UUID: Set<AnyCancellable>] = [:]
    private var lockDescriptor: Int32 = -1
    private var loaded = false

    public var selectedAccount: ManagedAccount? { accounts.first { $0.id == selectedID } ?? accounts.first }
    public var runningCount: Int { accounts.filter { $0.model.isRunning }.count }
    var canAddAccount: Bool { loaded && accounts.count < 2 }

    public init(directory: URL? = nil, acquireLock: Bool = true) {
        self.directory = directory ?? FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0]
            .appendingPathComponent("FairTicketMac")
        do {
            try FileManager.default.createDirectory(at: self.directory, withIntermediateDirectories: true,
                                                   attributes: [.posixPermissions: 0o700])
            if acquireLock {
                lockDescriptor = open(self.directory.appendingPathComponent("coordinator.lock").path,
                                      O_CREAT | O_RDWR, mode_t(0o600))
                guard lockDescriptor >= 0, flock(lockDescriptor, LOCK_EX | LOCK_NB) == 0 else {
                    throw CocoaError(.fileLocking)
                }
            }
            let file = self.directory.appendingPathComponent("accounts.json")
            let document: AccountDocument
            if FileManager.default.fileExists(atPath: file.path) {
                document = try JSONDecoder().decode(AccountDocument.self, from: Data(contentsOf: file))
                guard document.version == 1, (1...2).contains(document.accounts.count),
                      Set(document.accounts.map(\.id)).count == document.accounts.count else {
                    throw CocoaError(.fileReadCorruptFile)
                }
            } else {
                let first = SavedAccount(id: UUID(), name: "账号 1", settings: [:])
                document = AccountDocument(selected: first.id, accounts: [first])
            }
            accounts = try document.accounts.enumerated().map { index, saved in
                try ManagedAccount(saved: saved, root: self.directory,
                                   experimentEnabled: index == 0 && Bundle.main.object(forInfoDictionaryKey: "FairTicketSessionExperimentEnabled") as? Bool == true)
            }
            selectedID = accounts.contains { $0.id == document.selected } ? document.selected : accounts.first?.id
            for account in accounts { observe(account) }
            loaded = true
            save()
        } catch {
            errorMessage = "账号数据加载失败，请检查应用是否已打开，或保留原数据后检查账号文件。\n\(error.localizedDescription)"
        }
    }

    deinit {
        if lockDescriptor >= 0 { close(lockDescriptor) }
    }

    func select(_ account: ManagedAccount) { selectedID = account.id }

    func addAccount() {
        guard canAddAccount else { return }
        do {
            let saved = SavedAccount(id: UUID(), name: "账号 \(accounts.count + 1)", settings: [:])
            let account = try ManagedAccount(saved: saved, root: directory)
            accounts.append(account)
            observe(account)
            selectedID = account.id
            save()
        } catch { errorMessage = error.localizedDescription }
    }

    func rename(_ account: ManagedAccount, to name: String) {
        let trimmed = name.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else { return }
        account.model.accountName = String(trimmed.prefix(40))
        save()
    }

    func remove(_ account: ManagedAccount) async {
        guard accounts.count > 1, !account.model.isRunning else { return }
        // Connect before removal to restore any durable order hold for an account
        // that has not yet been selected in this application session.
        await account.model.connect()
        guard account.model.engineState.isReady, !account.model.isRunning, !account.model.needsOrderReview else {
            errorMessage = "请先连接此账号并完成订单核对，再移除账号"
            return
        }
        // Remove from the visible list before suspending so another action cannot
        // restart the runtime during its shutdown.
        subscriptions[account.id] = nil
        accounts.removeAll { $0.id == account.id }
        if selectedID == account.id { selectedID = accounts.first?.id }
        save()
        await account.model.shutdown()
    }

    public func stopAll() async {
        for account in accounts where account.model.isRunning { await account.model.stopTask() }
    }

    public func shutdown() async {
        isShuttingDown = true
        save()
        for account in accounts { await account.model.shutdown() }
    }

    private func observe(_ account: ManagedAccount) {
        var tokens = Set<AnyCancellable>()
        let model = account.model
        let changes = [model.$runState.map { _ in () }.eraseToAnyPublisher(),
                       model.$engineState.map { _ in () }.eraseToAnyPublisher(),
                       model.$accountName.map { _ in () }.eraseToAnyPublisher(),
                       model.$accountIdentity.map { _ in () }.eraseToAnyPublisher(),
                       model.$orderDisposition.map { _ in () }.eraseToAnyPublisher(),
                       model.$isPreparingLogin.map { _ in () }.eraseToAnyPublisher(),
                       model.$sessionExperiment.map { _ in () }.eraseToAnyPublisher()]
        Publishers.MergeMany(changes).receive(on: RunLoop.main).sink { [weak self] in
            self?.objectWillChange.send()
        }.store(in: &tokens)
        model.$settings.dropFirst().debounce(for: .milliseconds(300), scheduler: RunLoop.main)
            .sink { [weak self] _ in self?.save() }.store(in: &tokens)
        subscriptions[account.id] = tokens
    }

    func save() {
        guard loaded, let selectedID else { return }
        do {
            let document = AccountDocument(selected: selectedID, accounts: accounts.map(\.snapshot))
            let data = try JSONEncoder().encode(document)
            let file = directory.appendingPathComponent("accounts.json")
            try data.write(to: file, options: [.atomic])
            try FileManager.default.setAttributes([.posixPermissions: 0o600], ofItemAtPath: file.path)
        } catch { errorMessage = "账号设置保存失败：\(error.localizedDescription)" }
    }
}
