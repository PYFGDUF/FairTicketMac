import Foundation

enum FairTicketResources {
    static let bundle = resolve(in: .main)

    static func resolve(in host: Bundle) -> Bundle? {
        // SwiftPM tools and tests use the generated accessor. In a packaged app
        // it checks the .app root and the build machine's path, then traps.
        guard host.bundleURL.pathExtension == "app" else { return Bundle.module }

        // Both packaging scripts copy the UI bundle into Contents/Resources.
        guard let url = host.url(forResource: "FairTicketMac_FairTicketUI", withExtension: "bundle")
        else { return nil }
        return Bundle(url: url)
    }
}
