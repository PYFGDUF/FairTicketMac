import AppKit
import FairTicketKit
import SwiftUI

struct SessionExperimentView: View {
    @ObservedObject var model: AppModel
    @Environment(\.dismiss) private var dismiss

    var body: some View {
        VStack(alignment: .leading, spacing: 16) {
            Text("登录态分钟级实测").font(.title2.bold())
            Text("每 60 秒核验一次现有登录，最长观察 24 小时。实验由本机后台运行，屏幕可正常休眠。")
                .foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
            Divider()
            LabeledContent("账号", value: model.accountName)
            LabeledContent("状态", value: model.sessionExperimentTitle)
            LabeledContent("已完成采样", value: "\(model.sessionExperiment.probeCount) 次")
            TimelineView(.periodic(from: .now, by: 1)) { context in
                let seconds = model.sessionExperiment.isActive
                    ? model.sessionExperiment.t0.map { max(0, context.date.timeIntervalSince1970 - $0) } ?? 0
                    : model.sessionExperiment.elapsedSeconds
                LabeledContent("累计观察", value: Duration.seconds(Int(seconds)).formatted(.time(pattern: .hourMinuteSecond)))
            }
            if let result = model.sessionExperiment.lastResult {
                LabeledContent("最近核验", value: result == "valid" ? "有效" : result == "expired" ? "已失效" : "检查失败")
            }
            if model.sessionExperiment.state == "waiting_login" {
                if let data = model.qrImageData, let image = NSImage(data: data) {
                    Image(nsImage: image).interpolation(.none).resizable().scaledToFit()
                        .frame(width: 220, height: 220).frame(maxWidth: .infinity)
                        .accessibilityLabel("请使用铁路12306手机端扫码确认")
                } else {
                    ProgressView("正在准备新二维码…").frame(maxWidth: .infinity)
                }
            }
            if model.sessionExperiment.state == "expired", let width = model.sessionExperiment.expiryWindowSeconds {
                Text("首次失效位于相邻有效与失效核验之间，实际窗口宽度 \(Int(width)) 秒。")
                    .fixedSize(horizontal: false, vertical: true)
            }
            Text("实验需要重新扫码，运行期间此账号专用于会话核验。停止、失效或结束后将保存本地报告并释放系统唤醒。")
                .font(.callout).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
            Divider()
            HStack {
                if let path = model.sessionExperiment.reportPath {
                    Button("查看报告") { NSWorkspace.shared.open(URL(fileURLWithPath: path)) }
                        .disabled(model.sessionExperiment.isActive)
                }
                Spacer()
                Button("收起") { dismiss() }.keyboardShortcut(.cancelAction)
                if model.sessionExperiment.isActive {
                    Button("停止实验") { Task { await model.stopSessionExperiment() } }
                } else {
                    Button("开始实验并扫码") { Task { await model.startSessionExperiment() } }
                        .disabled(!model.engineState.isReady || model.isRunning || model.needsOrderReview)
                }
            }
        }
        .padding(24).frame(width: 470)
    }
}
