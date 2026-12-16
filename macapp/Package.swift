// swift-tools-version:5.9
// The Macpilot menu-bar app. Built by scripts/build_app.sh (no Xcode project needed):
//   swift build -c release --package-path macapp --arch arm64
import PackageDescription

let package = Package(
    name: "Macpilot",
    platforms: [.macOS(.v13)],
    targets: [
        .executableTarget(
            name: "Macpilot",
            path: "Sources/Macpilot",
            linkerSettings: [
                .linkedFramework("Carbon"),
                .linkedFramework("ServiceManagement"),
                .linkedFramework("ApplicationServices"),
            ]
        ),
    ]
)
