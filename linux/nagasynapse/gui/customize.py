"""CUSTOMIZE tab: button assignments."""

from __future__ import annotations

from PySide6.QtCore import QSettings, Signal
from PySide6.QtWidgets import (QFrame, QHBoxLayout, QLabel, QMessageBox, QPushButton,
                               QVBoxLayout, QWidget)

from .. import layout
from ..actions import Action, Kind, MouseFn
from ..layout import BUTTONS_BY_ID, default_action
from .assign import AssignPanel
from .controller import Controller
from .mouse_canvas import MouseCanvas
from .plate_view import PlateView, GRIDS
from .widgets import Segmented, TesterStrip

PLATES = ["side2", "side6", "side12"]
PLATE_LABELS = ["2 кнопки", "6 кнопок", "12 кнопок"]


class CustomizePage(QWidget):
    openMacros = Signal(object)  # macro id to edit, or None for a new macro

    def __init__(self, ctl: Controller, settings: QSettings):
        super().__init__()
        self.ctl = ctl
        self.settings = settings
        self.layer = 0

        root = QVBoxLayout(self)
        root.setContentsMargins(18, 14, 18, 14)
        root.setSpacing(10)

        bar = QHBoxLayout()
        self.layer_seg = Segmented(["Основной", "Hypershift"])
        self.layer_seg.buttons[1].setProperty("hypershift", True)
        bar.addWidget(self.layer_seg)
        bar.addSpacing(18)

        self.plate_seg = Segmented([*PLATE_LABELS, "Корпус"])
        bar.addWidget(self.plate_seg)
        bar.addSpacing(12)
        self.hint = QLabel()
        self.hint.setWordWrap(True)
        bar.addWidget(self.hint, 1)
        self.reset_btn = QPushButton("Заводские настройки")
        self.reset_btn.setToolTip("Восстановить заводские назначения всех кнопок этого профиля")
        bar.addWidget(self.reset_btn)
        root.addLayout(bar)

        body = QHBoxLayout()
        body.setSpacing(14)
        left = QVBoxLayout()
        self.canvas = MouseCanvas()
        self.canvas.describe = self._describe
        left.addWidget(self.canvas, 1)
        self.drawing_card = QFrame()
        self.drawing_card.setObjectName("DiagramCard")
        drawing_layout = QVBoxLayout(self.drawing_card)
        self.figure = PlateView()
        self.figure.selected.connect(self._select)
        drawing_layout.addWidget(self.figure, 1)
        self.caption = QLabel()
        self.caption.setObjectName("FigureCaption")
        drawing_layout.addWidget(self.caption)
        left.addWidget(self.drawing_card, 1)
        self.drawing_card.hide()
        self.tester = TesterStrip()
        left.addWidget(self.tester)
        body.addLayout(left, 1)
        self.panel = AssignPanel()
        body.addWidget(self.panel)
        root.addLayout(body, 1)

        # Until the mouse says which plate is attached, show none.
        self.plate_seg.clear()
        self.canvas.plate = None

        self.layer_seg.changed.connect(self._set_layer)
        self.plate_seg.changed.connect(lambda index: self._set_plate(index, remember=True))
        self.canvas.buttonSelected.connect(self._select)
        self.panel.applyRequested.connect(self._apply)
        self.panel.createMacroRequested.connect(lambda: self.openMacros.emit(None))
        self.panel.editMacroRequested.connect(self.openMacros.emit)
        self.reset_btn.clicked.connect(self._reset_all)
        ctl.profileLoaded.connect(self._profile_loaded)
        ctl.bindingChanged.connect(self._binding_changed)
        ctl.macrosChanged.connect(self._macros_changed)
        ctl.profilesChanged.connect(lambda: self.panel.set_profile_names(ctl.names))
        ctl.currentSlotChanged.connect(lambda _s: self.refresh())
        ctl.plateChanged.connect(self._plate_attached)
        ctl.connectionChanged.connect(self._connection_changed)
        self._update_hint()

    # ------------------------------------------------------------ helpers
    @property
    def data(self):
        return self.ctl.profile_data(self.ctl.current_slot)

    def _describe(self, button: int) -> tuple[str, bool]:
        data = self.data
        if data is None:
            return ("Чтение…", False)
        action = data.binding(button, self.layer)
        return (action.describe(self.ctl.macro_names()),
                not action.same_as(default_action(button)))

    def refresh(self) -> None:
        self.canvas.update()
        self._update_hint()
        if self.canvas.selected is not None and self.data is not None:
            self.panel.edit(self.canvas.selected, self.layer,
                            self.data.binding(self.canvas.selected, self.layer))

    def _update_hint(self) -> None:
        data = self.data
        if self.layer == 0:
            self.hint.setText("")
            return
        has_key = data is not None and any(
            a.kind == Kind.HYPERSHIFT for (b, l), a in data.bindings.items() if l == 0)
        if has_key:
            self.hint.setObjectName("Dim")
            self.hint.setText("Эти действия работают при удержании кнопки Hypershift.")
        else:
            self.hint.setObjectName("Warning")
            self.hint.setText("Сначала назначьте Hypershift одной из кнопок "
                              "основного слоя.")
        self.hint.style().unpolish(self.hint)
        self.hint.style().polish(self.hint)

    # ------------------------------------------------------------- events
    def _set_layer(self, layer: int) -> None:
        self.layer = layer
        self.canvas.hypershift = bool(layer)
        self.refresh()

    def _set_plate(self, index: int, remember: bool = False) -> None:
        plate = PLATES[index] if index < len(PLATES) else None
        self.canvas.plate = plate
        if remember and plate:
            self.settings.setValue("side_plate", plate)
        graphic = layout.MODEL.key == "naga-pro"
        self.drawing_card.setVisible(graphic)
        self.canvas.setVisible(not graphic)
        if graphic:
            group = PLATE_LABELS[index] if plate else "Корпус"
            self.figure.show_group(group)
            caption = "← Передняя часть мыши     ·     Вид слева" if plate else "Вид сверху"
            if plate and self.ctl.plate_supported and self.ctl.plate == plate:
                caption += "     ·     Панель установлена"
            self.caption.setText(caption)
            if self.canvas.selected not in self.figure.tiles:
                self.canvas.selected = GRIDS[group][0][0]
            self.figure.selected_slot(self.canvas.selected)
            self.refresh()
        else:
            sel = BUTTONS_BY_ID.get(self.canvas.selected)
            if sel is not None and sel.group.startswith("side") and sel.group != plate:
                self.canvas.selected = None
                self.panel.clear_selection()
            self.canvas.update()

    def _connection_changed(self, connected: bool, _msg: str) -> None:
        # The connected model decides the drawing and the available actions.
        # A button selected on another model may not exist on this one.
        if self.canvas.selected is not None and self.canvas.selected not in BUTTONS_BY_ID:
            self.canvas.selected = None
            self.panel.clear_selection()
        self.plate_seg.buttons[3].setVisible(layout.MODEL.key == "naga-pro")
        self.panel.update_categories()
        self.canvas.update()

    def _plate_attached(self, plate: str | None) -> None:
        """The mouse reported its side plate: mark it and show it. With no
        plate attached, nothing is selected or drawn."""
        reported = plate if self.ctl.plate_supported else None
        for i, button in enumerate(self.plate_seg.buttons[:3]):
            attached = PLATES[i] == reported
            button.setText(PLATE_LABELS[i])
            button.setToolTip("Установлена на мыши" if attached else "")
        if not self.ctl.plate_supported:
            # The mouse can't tell: show the plate picked last time (12-button
            # if none was picked yet).
            saved = self.settings.value("side_plate", "side12")
            index = PLATES.index(saved) if saved in PLATES else PLATES.index("side12")
            self.plate_seg.set_index(index)
            self._set_plate(index)
            return
        if plate in PLATES:
            self.plate_seg.set_index(PLATES.index(plate))
            self._set_plate(PLATES.index(plate))
        else:
            if layout.MODEL.key == "naga-pro":
                self.plate_seg.set_index(3)
                self._set_plate(3)
                return
            self.plate_seg.clear()
            self.canvas.plate = None
            sel = BUTTONS_BY_ID.get(self.canvas.selected)
            if sel is not None and sel.group.startswith("side"):
                self.canvas.selected = None
                self.panel.clear_selection()
            self.canvas.update()

    def _select(self, button: int) -> None:
        self.canvas.selected = button
        self.figure.selected_slot(button)
        if self.data is None:
            return
        self.panel.edit(button, self.layer, self.data.binding(button, self.layer))

    def _profile_loaded(self, slot: int) -> None:
        if slot == self.ctl.current_slot:
            self.refresh()

    def _binding_changed(self, slot: int, button: int, layer: int) -> None:
        if slot == self.ctl.current_slot:
            self.refresh()

    def _macros_changed(self) -> None:
        self.panel.set_macros(self.ctl.macro_names())
        self.canvas.update()

    def _apply(self, button: int, layer: int, action: Action) -> None:
        data = self.data
        if data is None:
            return
        if button == 0x01 and layer == 0 and not (
                action.kind == Kind.MOUSE and action.data[:1] == bytes([MouseFn.LEFT])):
            others = [b for (b, l), a in data.bindings.items()
                      if l == 0 and b != 0x01 and a.kind == Kind.MOUSE
                      and a.data[:1] == bytes([MouseFn.LEFT])]
            if not others:
                answer = QMessageBox.warning(
                    self, "Заменить левый щелчок?",
                    "Левый щелчок больше не назначен ни одной кнопке. "
                    "Для отмены понадобится другая мышь или командная строка.\n\n"
                    "Продолжить?",
                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                    QMessageBox.StandardButton.No)
                if answer != QMessageBox.StandardButton.Yes:
                    return
        self.ctl.set_binding(self.ctl.current_slot, button, layer, action)

    def _reset_all(self) -> None:
        slot = self.ctl.current_slot
        answer = QMessageBox.question(
            self, "Заводские настройки",
            f"Сбросить все кнопки профиля "
            f"{self.ctl.profile_title(slot)} на основном слое и на слое Hypershift?")
        if answer == QMessageBox.StandardButton.Yes:
            self.ctl.reset_profile(slot)

    def edit_button(self, button: int, layer: int = 0) -> None:
        self.layer_seg.set_index(layer)
        self._set_layer(layer)
        if button not in BUTTONS_BY_ID:
            return  # e.g. a macro bound to a button this mouse doesn't have
        group = BUTTONS_BY_ID[button].group
        if group in PLATES:
            self.plate_seg.set_index(PLATES.index(group))
            self._set_plate(PLATES.index(group))
        elif layout.MODEL.key == "naga-pro":
            self.plate_seg.set_index(3)
            self._set_plate(3)
        self._select(button)
        self.canvas.update()
