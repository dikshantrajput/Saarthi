// swift-tools-version:5.9
// The Saarthi menu-bar app. Built by scripts/build_app.sh (no Xcode project needed):
//   swift build -c release --package-path macapp --arch arm64
import PackageDescription

let package = Package(
    name: "Saarthi",
    platforms: [.macOS(.v13)],
    targets: [
        .executableTarget(
            name: "Saarthi",
            path: "Sources/Saarthi",
            linkerSettings: [
                .linkedFramework("Carbon"),
                .linkedFramework("ServiceManagement"),
                .linkedFramework("ApplicationServices"),
                .linkedFramework("AVFoundation"),
                .linkedFramework("Speech"),
                .linkedFramework("EventKit"),
            ]
        ),
    ]
)
