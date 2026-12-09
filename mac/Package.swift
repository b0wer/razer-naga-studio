// swift-tools-version: 6.2
import PackageDescription

let package = Package(
    name: "NagaStudio", platforms: [.macOS(.v14)],
    targets: [
        .target(name: "OpenSnekCore"),
        .target(name: "OpenSnekProtocols", dependencies: ["OpenSnekCore"]),
        .target(name: "OpenSnekHardware", dependencies: ["OpenSnekCore", "OpenSnekProtocols"]),
        .target(name: "OpenSnekAppSupport", dependencies: ["OpenSnekCore", "OpenSnekHardware"]),
        .executableTarget(name: "OpenSnek", dependencies: ["OpenSnekCore", "OpenSnekProtocols", "OpenSnekHardware", "OpenSnekAppSupport"], exclude: ["Services/SparkleSoftwareUpdateInstaller.swift"]),
        .executableTarget(name: "OpenSnekProbe", dependencies: ["OpenSnekCore", "OpenSnekProtocols", "OpenSnekHardware"]),
        .testTarget(name: "OpenSnekTests", dependencies: ["OpenSnek", "OpenSnekCore", "OpenSnekProtocols", "OpenSnekHardware", "OpenSnekAppSupport"])
    ]
)
