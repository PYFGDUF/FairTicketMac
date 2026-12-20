import Foundation
import Testing
@testable import FairTicketUI

@Suite("应用资源")
struct FairTicketResourcesTests {
    @Test("从打包应用的 Contents/Resources 读取字体")
    func packagedResources() throws {
        let app = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString + ".app")
        defer { try? FileManager.default.removeItem(at: app) }
        let fonts = app.appendingPathComponent("Contents/Resources/FairTicketMac_FairTicketUI.bundle/Fonts")
        try FileManager.default.createDirectory(at: fonts, withIntermediateDirectories: true)
        let font = fonts.appendingPathComponent("Test.ttf")
        try Data().write(to: font)

        let host = try #require(Bundle(url: app))
        let bundle = try #require(FairTicketResources.resolve(in: host))
        let url = bundle.url(forResource: "Test", withExtension: "ttf", subdirectory: "Fonts")
        #expect(url?.resolvingSymlinksInPath() == font.resolvingSymlinksInPath())
    }

    @Test("应用缺少资源包时不会回退到构建目录")
    func missingResources() throws {
        let app = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString + ".app")
        defer { try? FileManager.default.removeItem(at: app) }
        try FileManager.default.createDirectory(
            at: app.appendingPathComponent("Contents/Resources"), withIntermediateDirectories: true
        )
        let host = try #require(Bundle(url: app))
        #expect(FairTicketResources.resolve(in: host) == nil)
    }
}
