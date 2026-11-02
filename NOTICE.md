# 来源与致谢

FairTicketMac 是面向 macOS 的 SwiftUI 前端及应用打包项目。

- 原 FairTicket 项目：[Tuan-Space/12306FairTicket](https://github.com/Tuan-Space/12306FairTicket)
- 上游基础版本：v2.1.0，提交 `35e81e52a9dabe351f83a5c65981dfcd29cdfe18`。
- `vendor/12306FairTicket` 保存本机集成版本的引擎源代码，包括 sidecar 适配及既有本地修复，供对应版本构建使用。原作者署名、组件声明和依赖许可证均保留。
- 原仓库在本次核对时未提供项目级 LICENSE 文件。本仓库未替原作者设定新的项目许可证；上游代码与第三方组件权利归各自作者，使用及分发请参阅其原有声明。
- 本地集成扩展：多账号独立 sidecar、扫码准备、跨进程身份与乘车人占用、设备级请求节流及订单处置恢复；保留上游原有署名与声明。
- 界面字体：Sarasa Gothic SC、JetBrains Mono，许可证见 `docs/licenses/`。
- 此项目为第三方客户端，与中国铁路 12306 官方无隶属关系。请使用本人账户正常购票，订单状态与支付以官方渠道为准。
