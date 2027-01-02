// swift-tools-version: 5.9
import PackageDescription

let package = Package(
    name: "boxdeck_players",
    platforms: [.tvOS("15.0")],
    products: [.library(name: "boxdeck-players", targets: ["boxdeck_players"])],
    dependencies: [.package(name: "FlutterFramework", path: "../FlutterFramework")],
    targets: [
        .target(name: "boxdeck_players", dependencies: ["VlcCore", .product(name: "FlutterFramework", package: "FlutterFramework")], path: "Sources/boxdeck_players",
                linkerSettings: [.linkedFramework("AVFoundation"), .linkedFramework("CoreVideo")]),
        .target(name: "VlcCore", dependencies: ["TVVLCKit"], path: "Sources/VlcCore", publicHeadersPath: "include",
                cSettings: [.headerSearchPath("libvlc")]), // the library's own headers, put there by build.sh
        // put there by build.sh
        .binaryTarget(name: "TVVLCKit", path: "TVVLCKit.xcframework"),
    ]
)
