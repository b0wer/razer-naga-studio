import XCTest
import OpenSnekCore
import OpenSnekHardware
@testable import OpenSnek

final class NagaPlatePickerTests: XCTestCase {
    func testBluetoothDiscoveryFiltersOtherModelsAndAmbiguousMice() throws {
        let mouse = BLEVendorTransportClient.ConnectedPeripheralSummary(name: "Naga Pro", identifier: UUID())
        let v2 = BLEVendorTransportClient.ConnectedPeripheralSummary(name: "Razer Naga V2 Pro", identifier: UUID())
        let second = BLEVendorTransportClient.ConnectedPeripheralSummary(name: "Razer Naga Pro", identifier: UUID())
        XCTAssertEqual(try BridgeClient.nagaBluetoothDevices([mouse, v2]).map(\.profile_id), [.nagaPro])
        XCTAssertTrue(try BridgeClient.nagaBluetoothDevices([v2]).isEmpty)
        XCTAssertThrowsError(try BridgeClient.nagaBluetoothDevices([mouse, second]))
    }

    func testSurfaceTilesAddressEveryPanelButtonExactlyOnce() {
        let surfaces: [NagaSurface] = [.two, .six, .twelve]
        let tiles = surfaces.flatMap { $0.grid.flatMap { $0 } }
        for profile in [DeviceProfiles.nagaProUSB, DeviceProfiles.nagaProBluetooth] {
            let expected = profile.buttonLayout.visibleSlots.filter { $0.group != "Mouse" }.map(\.slot)
            XCTAssertEqual(tiles.sorted(), expected.sorted())
            XCTAssertTrue(Set(tiles).isSubset(of: Set(profile.buttonLayout.writableSlots)))
        }
        XCTAssertEqual(NagaSurface.six.grid.map { $0.map(NagaSurface.six.label(for:)) }, [["1", "2", "3"], ["6", "5", "4"]])
        XCTAssertEqual(NagaSurface.two.grid, [[5, 4]])
        XCTAssertEqual(NagaSurface.twelve.label(for: 75), "12")
        XCTAssertEqual(NagaSurface.six.label(for: 85), "6")
    }
}
