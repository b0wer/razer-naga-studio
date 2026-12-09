import SwiftUI

/// Each tile addresses a firmware slot, independently of the currently attached plate.
enum NagaSurface: String, CaseIterable, Identifiable {
    case two = "2 кнопки", six = "6 кнопок", twelve = "12 кнопок", body = "Корпус"
    var id: Self { self }

    var grid: [[Int]] {
        switch self {
        case .two: [[5, 4]]
        case .six: [[80, 81, 82], [85, 84, 83]]
        case .twelve: [[66, 69, 72, 75], [65, 68, 71, 74], [64, 67, 70, 73]]
        case .body: []
        }
    }

    func label(for slot: Int) -> String {
        switch self {
        case .two: slot == 5 ? "Передняя" : "Задняя"
        case .six: String(slot - 79)
        case .twelve: String(slot - 63)
        case .body: ""
        }
    }
}

struct NagaPlatePicker: View {
    @Binding var surface: NagaSurface
    @Binding var selectedSlot: Int
    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            Picker("Панель", selection: $surface) {
                ForEach(NagaSurface.allCases) { surface in Text(surface.rawValue).tag(surface) }
            }
            .pickerStyle(.segmented)
            .accessibilityIdentifier("naga-surface")
            if surface != .body {
                VStack(alignment: .leading, spacing: 5) {
                    ForEach(surface.grid, id: \.self) { row in
                        HStack(spacing: 5) {
                            ForEach(row, id: \.self) { slot in
                                Button {
                                    selectedSlot = slot
                                } label: {
                                    Text(surface.label(for: slot)).font(.system(.body, design: .rounded).bold())
                                        .frame(maxWidth: .infinity, minHeight: 31)
                                        .background(RoundedRectangle(cornerRadius: 6).fill(
                                            slot == selectedSlot ? Color.accentColor.opacity(0.45) : Color.white.opacity(0.10)))
                                }
                                .buttonStyle(.plain)
                                .accessibilityLabel("Кнопка " + surface.label(for: slot))
                                .accessibilityAddTraits(slot == selectedSlot ? .isSelected : [])
                                .accessibilityIdentifier("naga-slot-\(slot)")
                            }
                        }
                    }
                }
                .frame(maxWidth: 330)
            }
        }
        .onChange(of: surface) { _, newSurface in selectedSlot = newSurface.grid.first?.first ?? 1 }
    }
}
