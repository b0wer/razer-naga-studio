"""Choose an assignment target from the mouse's output or its button diagram."""

from PySide6.QtCore import QEvent, Qt, Signal
from PySide6.QtWidgets import QComboBox, QDialog, QDialogButtonBox, QTabBar, QVBoxLayout

from ..actions import Action, Kind, MouseFn
from ..hid_usage import MODIFIER_BITS
from ..layout import SIDE_PLATES
from .plate_view import GRIDS, PlateView, button_name
from .widgets import KeyCaptureEdit, dim, hid_from_key_event

PLATES = {"2 кнопки": "side2", "6 кнопок": "side6", "12 кнопок": "side12"}
MOUSE_INPUT = {
    Qt.MouseButton.LeftButton: MouseFn.LEFT,
    Qt.MouseButton.RightButton: MouseFn.RIGHT,
    Qt.MouseButton.MiddleButton: MouseFn.MIDDLE,
    Qt.MouseButton.BackButton: MouseFn.BACK,
    Qt.MouseButton.ForwardButton: MouseFn.FORWARD,
}
MODIFIERS = ((Qt.KeyboardModifier.ControlModifier, 1),
             (Qt.KeyboardModifier.ShiftModifier, 2),
             (Qt.KeyboardModifier.AltModifier, 4),
             (Qt.KeyboardModifier.MetaModifier, 8))
# The OS reports modifier families, even when the mouse sends the right-hand key.
MODIFIER_USAGES = {usage: 0xE0 + (usage - 0xE0) % 4 for usage in MODIFIER_BITS}


def input_signature(action):
    if action.kind in (Kind.MOUSE, Kind.DOUBLE_CLICK, Kind.MOUSE_TURBO):
        return Kind.MOUSE, action.data[:1]
    if action.kind in (Kind.KEYBOARD, Kind.KEYBOARD_TURBO):
        mask, usage = action.data[:2]
        return Kind.KEYBOARD, bytes([(mask | mask >> 4) & 15, MODIFIER_USAGES.get(usage, usage)])
    return None


class ButtonCaptureEdit(KeyCaptureEdit):
    observed = Signal(object)
    PROMPT = "Нажмите кнопку мыши или прокрутите колесо"

    def __init__(self):
        super().__init__()
        self.setAccessibleName("Определить кнопку мыши по нажатию")
        self.captured.connect(self._keyboard_input)

    def focusInEvent(self, event):
        super().focusInEvent(event)
        self.setPlaceholderText(self.PROMPT)

    def event(self, event):
        if event.type() == QEvent.Type.KeyPress and event.key() in (
                Qt.Key.Key_Escape, Qt.Key.Key_Tab, Qt.Key.Key_Backtab):
            return False
        return super().event(event)

    def _keyboard_input(self, mask, usage):
        if usage:
            self.observed.emit(Action.keyboard(usage, mask))

    def keyPressEvent(self, event):
        # Some platforms expose a chord's modifiers on the main event only.
        if not event.isAutoRepeat():
            usage = hid_from_key_event(event)
            if usage and usage not in MODIFIER_BITS:
                mask = sum(bit for flag, bit in MODIFIERS if event.modifiers() & flag)
                self._keyboard_input(mask | self._mask(), usage)
                return
        super().keyPressEvent(event)

    def mousePressEvent(self, event):
        if not self.hasFocus():
            self.setFocus()
        elif event.button() in MOUSE_INPUT:
            self.observed.emit(Action.mouse(MOUSE_INPUT[event.button()]))
        event.accept()

    def wheelEvent(self, event):
        delta = event.angleDelta()
        if delta.y():
            action = MouseFn.WHEEL_UP if delta.y() > 0 else MouseFn.WHEEL_DOWN
        elif delta.x():
            action = MouseFn.WHEEL_LEFT if delta.x() > 0 else MouseFn.WHEEL_RIGHT
        else:
            return
        self.observed.emit(Action.mouse(action))
        event.accept()


class MacroTargetDialog(QDialog):
    def __init__(self, parent, model, attached_plate):
        super().__init__(parent)
        self.setWindowTitle("Назначение макроса")
        self.resize(650, 435)
        self.model = model
        self.attached_plate = attached_plate
        self.bindings = None
        self.incomplete = False
        self.loading = True
        self.slot = None

        root = QVBoxLayout(self)
        root.setContentsMargins(18, 18, 18, 18)
        root.setSpacing(10)
        root.addWidget(dim("Нажмите кнопку на мыши, чтобы определить её по текущему назначению. "
                           "Цель также можно выбрать на схеме."))
        self.capture = ButtonCaptureEdit()
        self.capture.setEnabled(False)
        self.capture.observed.connect(self.identify)
        root.addWidget(self.capture)
        self.feedback = dim("Читаем текущие назначения мыши…")
        root.addWidget(self.feedback)
        self.diagram = None
        self.fallback = None
        if model.key == "naga-pro":
            self.groups = QTabBar()
            self.groups.setObjectName("PlateChoice")
            self.groups.setExpanding(False)
            self.groups.setDrawBase(False)
            for title in GRIDS:
                self.groups.addTab(title)
            root.addWidget(self.groups)
            self.diagram = PlateView()
            self.diagram.selected.connect(self.select_slot)
            root.addWidget(self.diagram, 1)
            self.groups.currentChanged.connect(self.draw)
            start = next((title for title, plate in PLATES.items() if plate == attached_plate), "Корпус")
            self.groups.setCurrentIndex(list(GRIDS).index(start))
            self.draw()
        else:
            self.fallback = QComboBox()
            self.fallback.setAccessibleName("Кнопка мыши")
            self.fallback.setPlaceholderText("Выберите кнопку")
            for button in model.buttons:
                group = SIDE_PLATES.get(button.group, "Корпус")
                self.fallback.addItem(f"{group} · {button_name(button.id)}", button.id)
            self.fallback.setCurrentIndex(-1)
            self.fallback.activated.connect(lambda _: self.select_slot(self.fallback.currentData()))
            root.addWidget(self.fallback)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok |
                                   QDialogButtonBox.StandardButton.Cancel)
        self.confirm = buttons.button(QDialogButtonBox.StandardButton.Ok)
        self.confirm.setText("Продолжить")
        self.confirm.setEnabled(False)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        root.addWidget(buttons)

    def draw(self):
        self.diagram.show_group(self.groups.tabText(self.groups.currentIndex()))
        self.diagram.selected_slot(self.slot)

    def set_bindings(self, bindings, *, incomplete=False):
        self.bindings = bindings
        self.incomplete = incomplete
        self.loading = False
        self.confirm.setEnabled(self.slot is not None)
        self.capture.setEnabled(True)
        self.capture.setFocus()
        self.capture.setText(self.capture.PROMPT)
        if self.slot is None:
            hint = "Для боковых кнопок выберите установленную панель." if not self.attached_plate else ""
            self.feedback.setText(f"Ожидание нажатия. {hint}".strip())

    def unavailable(self, _error=None):
        self.loading = False
        self.confirm.setEnabled(self.slot is not None)
        if self.slot is None:
            self.feedback.setText("Не удалось прочитать текущие назначения. Выберите кнопку на схеме.")

    def identify(self, observed):
        if self.bindings is None:
            return
        self.capture.setText(observed.describe())
        plate = self.attached_plate
        if not plate and self.diagram:
            plate = PLATES.get(self.diagram.group)
        signature = input_signature(observed)
        eligible = {button.id for button in self.model.buttons
                    if not plate or not button.group.startswith("side") or button.group == plate}
        matches = [slot for slot in eligible & self.bindings.keys()
                   if signature is not None and input_signature(self.bindings[slot]) == signature]
        if len(matches) == 1:
            self.select_slot(matches[0])
            if self.incomplete and eligible - self.bindings.keys():
                self.feedback.setText(f"Вероятная кнопка «{button_name(matches[0])}». "
                                      "Часть назначений недоступна. Сверьте выбор перед продолжением.")
            return
        self.slot = None
        self.confirm.setEnabled(False)
        if self.diagram:
            self.diagram.selected_slot(None)
        if matches:
            self.feedback.setText("Несколько кнопок имеют одинаковое назначение. Уточните кнопку на схеме.")
        else:
            self.feedback.setText("Кнопку не удалось определить. Проверьте выбранную панель или укажите кнопку на схеме.")

    def select_slot(self, slot):
        self.slot = slot
        if self.diagram:
            group = next(title for title, rows in GRIDS.items() if any(slot in row for row in rows))
            self.groups.setCurrentIndex(list(GRIDS).index(group))
            self.diagram.selected_slot(slot)
        elif self.fallback:
            self.fallback.setCurrentIndex(self.fallback.findData(slot))
        self.feedback.setText(f"Выбрана кнопка «{button_name(slot)}».")
        self.confirm.setEnabled(not self.loading)
