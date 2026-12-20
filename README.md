<p align="center"><img src="assets/readme/hero.svg" width="100%" alt="FairTicketMac：macOS 原生 12306 购票辅助客户端，基于 12306FairTicket 引擎"></p>

<p align="center">
<a href="https://github.com/PYFGDUF/FairTicketMac/releases/latest">下载 DMG</a> ·
<a href="#快速开始">快速开始</a> ·
<a href="https://github.com/Tuan-Space/12306FairTicket">原 FairTicket 项目</a>
</p>

**FairTicketMac** 为 12306 购票辅助流程提供 SwiftUI 原生 macOS 界面，集中管理备选车次、乘车人、开始时间与任务状态。

引擎源自 **[Tuan-Space / 12306FairTicket](https://github.com/Tuan-Space/12306FairTicket)**，感谢原作者的工作。本项目提供 macOS 前端、sidecar 集成与应用打包。

![深色模式：备选购物车与任务状态](assets/readme/main-dark.png)

## 为桌面使用打磨

- **有顺序的备选**：站点、车次和席别组成购物车，支持添加、移除与优先级调整。
- **清楚的任务状态**：倒计时、扫码登录、命中候选、运行时间线和结果集中呈现。
- **舒适的阅读**：深浅主题、明确的菜单选中状态，以及设置中的小／中／大三档字号。
- **顺手的输入**：站点建议、独立日历、乘车人列表和座位／铺位偏好。
- **原生桌面体验**：菜单栏入口、键盘快捷键和遵循“减少动态效果”的交互动效。

![浅色模式：座位偏好与可读性层级](assets/readme/preferences-light.png)

<details>
<summary>查看字号设置与新日历</summary>

<p><img src="assets/readme/settings.png" width="460" alt="显示设置：小、中、大三档字号及实时阅读预览"></p>
<p><img src="assets/readme/calendar.png" width="336" alt="日期选择：按月切换、今天入口和键盘选日"></p>

</details>

## 1.1.0 购票流程

请下载 1.1.0 或更新版本，旧版 DMG 不会自动更新。

1. 在车站候选中选择实际上下车站。搜索“广州南站”可匹配“广州南”。按优先顺序添加车次和席别，确认是否接受不限车次。
2. 选择乘车日和任务模式。开始、停止时间均按北京时间当天解释，停止须晚于开始。预查询只观察余票。
3. **仅监控**使用独立的匿名会话，免扫码、不下单。乘车人可留空，默认按一人筛选。若已填写多人，明确的余票数量不足时会跳过。“有”不保证能满足全部人数。发现余票后继续查，直到手动停止、到达停止时间、用完轮次或接口受限。
4. **自动提交**请填写乘车人，核对票种、座席与铺位偏好。检查订单摘要并确认，改动配置后需重新确认。任务会在允许的时间内尝试下单，选座和铺位以官方实际支持为准。
5. 本次打开应用期间，优先核验内存中的登录态。扫码确认后须通过官方会话核验。若倒计时期间需要重新扫码，核对账号与乘车人后重新启动任务。退出应用会清除内存会话。

遇到查询失败请检查网络。若提示接口受限，稍后再试。订单状态不明确时，请先去铁路 12306 核对订单，避免重复提交。

## 快速开始

**系统要求：macOS 26 或更新版本，Apple Silicon（M 系列芯片）。**

1. 从 [Releases](https://github.com/PYFGDUF/FairTicketMac/releases/latest) 下载对应版本的 DMG。
2. 打开 DMG，将 **FairTicketMac.app** 拖入 **Applications**。
3. 添加备选 → 设置日期与时间 → 填写乘车人 → 检查配置 → 确认后开始任务。
4. 按提示扫码登录；成功后前往 12306 官方订单页核对并支付。

程序内置引擎，安装版无需另装 Python。发行包采用 ad-hoc 临时签名，尚未经过 Apple Developer ID 公证；首次打开时可按 macOS 的“隐私与安全性”提示允许打开。

按 **⌘,** 打开设置，选择小、中、大字号；更改即时应用并自动保存。

## 从源码构建

需要支持 macOS 26 SDK 的 Xcode / Swift 6.2 或更新工具链，以及 Python 3.12+（构建内置引擎时使用）。

```bash
git clone https://github.com/PYFGDUF/FairTicketMac.git
cd FairTicketMac
export FAIRTICKET_REPO="$PWD/vendor/12306FairTicket"
./script/build_engine.sh
CONFIG=release ./script/build_and_run.sh --no-launch
open build/FairTicketMac.app
```

构建 DMG：

```bash
./script/package_release.sh
```

## 验证与项目结构

主分支通过 GitHub Actions 运行 Swift 测试、引擎回归、应用打包与离线通信检查。

```bash
swift test
```

| 目录 | 内容 |
| --- | --- |
| `Sources/FairTicketUI` | SwiftUI 界面、主题与显示设置 |
| `Sources/FairTicketKit` | 引擎通讯与模型 |
| `Sources/FairTicketMac` | 应用、窗口与菜单场景 |
| `vendor/12306FairTicket` | 对应集成版本的引擎源码与原始文档 |
| `script` | 构建、内置引擎与 DMG 打包 |

## 来源与声明

- **原项目：[Tuan-Space/12306FairTicket](https://github.com/Tuan-Space/12306FairTicket)**，基础版本 v2.1.0。
- 当前引擎集成快照保留 sidecar 适配及已有本地修复，详见 [NOTICE.md](NOTICE.md)。
- 上游代码、字体与第三方组件归各作者所有，保留各自原有许可及声明；见 [来源说明](NOTICE.md)、[字体许可](docs/licenses/) 与 [上游第三方声明](vendor/12306FairTicket/docs/THIRD_PARTY_NOTICES.md)。
- 本项目为第三方辅助客户端。请使用本人账户正常购票；订单核对与支付请在 12306 官方渠道完成。
