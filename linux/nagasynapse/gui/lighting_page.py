"""Lighting editor shared by HID, OpenRazer and Bluetooth."""
import math
from time import monotonic

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QColorDialog, QComboBox, QFormLayout, QFrame, QHBoxLayout,
                               QLabel, QPushButton, QSlider, QVBoxLayout, QWidget)

from ..lighting import EFFECTS, NAGA_EFFECTS, ZONES, LightEffect, Lighting, LightingError, NagaLighting
from .widgets import dim, section


class ColorButton(QPushButton):
    changed = Signal()

    def __init__(self, color, label):
        super().__init__()
        self.setAccessibleName(label)
        self.setToolTip(label)
        self.set_color(QColor(color))
        self.clicked.connect(self.pick)

    def set_color(self, color):
        self.color = color
        self.setText(color.name().upper())
        ink = "#10171b" if color.lightnessF() > .58 or color.greenF() > .72 else "#ffffff"
        self.setStyleSheet(f"background: {color.name()}; color: {ink}; border: 1px solid #788687;")
        self.changed.emit()

    def pick(self):
        color = QColorDialog.getColor(self.color, self, self.accessibleName())
        if color.isValid():
            self.set_color(color)


class EffectEditor(QWidget):
    zoneChanged = Signal()
    applyEffect = Signal()
    applyBrightness = Signal()

    def __init__(self):
        super().__init__()
        self.original = self.level = None
        self.ready = False
        self.trigger = -10.0
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 14, 0, 0)
        title = QLabel("Подсветка")
        title.setObjectName("PageHeading")
        root.addWidget(title)
        card = QFrame()
        card.setObjectName("InspectorCard")
        root.addWidget(card)
        rows = QVBoxLayout(card)
        rows.setContentsMargins(22, 18, 22, 18)
        rows.setSpacing(12)
        form = QFormLayout()
        form.setHorizontalSpacing(16)
        form.setVerticalSpacing(10)
        rows.addLayout(form)
        self.zone = QComboBox()
        self.effect = QComboBox()
        self.effect.setPlaceholderText("Выберите эффект")
        self.mode = QComboBox()
        for count, label in [(1, "Один цвет"), (2, "Два цвета"), (0, "Случайные цвета")]:
            self.mode.addItem(label, count)
        self.speed = QComboBox()
        self.direction = QComboBox()
        for i, label in enumerate(["Короткий", "Средний", "Долгий", "Очень долгий"], 1):
            self.speed.addItem(label, i)
        self.direction.addItem("Вперёд", 1)
        self.direction.addItem("Назад", 2)
        self.colors = QWidget()
        colors = QHBoxLayout(self.colors)
        colors.setContentsMargins(0, 0, 0, 0)
        self.first = ColorButton("#54cf82", "Первый цвет")
        self.second = ColorButton("#488aff", "Второй цвет")
        colors.addWidget(self.first)
        colors.addWidget(self.second)
        colors.addStretch(1)
        for label, widget in [("Зона мыши", self.zone), ("Эффект", self.effect),
                              ("Палитра", self.mode), ("Цвет", self.colors),
                              ("Длительность отклика", self.speed), ("Направление", self.direction)]:
            form.addRow(label, widget)
            widget.setAccessibleName(label)
        self.form = form
        self.preview = QPushButton()
        self.preview.setMinimumHeight(36)
        self.preview.setAccessibleName("Предпросмотр эффекта")
        self.preview.clicked.connect(self.pulse)
        rows.addWidget(self.preview)
        bar = QHBoxLayout()
        self.save = QPushButton("Применить эффект")
        self.save.setObjectName("Primary")
        self.save.clicked.connect(self.applyEffect)
        bar.addStretch()
        bar.addWidget(self.save)
        rows.addLayout(bar)
        rows.addWidget(section("Яркость зоны"))
        levels = QHBoxLayout()
        self.slider = QSlider(Qt.Orientation.Horizontal)
        self.slider.setAccessibleName("Яркость в процентах")
        self.slider.setRange(0, 100)
        self.percent = QLabel()
        self.percent.setMinimumWidth(44)
        self.set_level = QPushButton("Применить яркость")
        self.set_level.clicked.connect(self.applyBrightness)
        levels.addWidget(self.slider)
        levels.addWidget(self.percent)
        levels.addWidget(self.set_level)
        rows.addLayout(levels)
        self.note = dim("")
        rows.addWidget(self.note)
        root.addStretch()
        self.animation = QTimer(self)
        self.animation.setInterval(90)
        self.animation.timeout.connect(self.paint_preview)
        self.zone.currentIndexChanged.connect(self.zoneChanged)
        for combo in (self.effect, self.mode, self.speed, self.direction):
            combo.currentIndexChanged.connect(self.update_controls)
        self.first.changed.connect(self.update_controls)
        self.second.changed.connect(self.update_controls)
        self.slider.valueChanged.connect(self.update_controls)
        self.set_effects(NAGA_EFFECTS)
        self.clear_state()

    def set_zones(self, zones):
        selected = self.zone.currentData()
        self.zone.blockSignals(True)
        self.zone.clear()
        for zone in zones:
            self.zone.addItem(ZONES[zone][0], zone)
        if self.zone.findData(selected) >= 0:
            self.zone.setCurrentIndex(self.zone.findData(selected))
        self.zone.blockSignals(False)

    def set_effects(self, effects):
        self.effect.blockSignals(True)
        self.effect.clear()
        for kind in effects:
            self.effect.addItem(EFFECTS[kind], kind)
        self.effect.setCurrentIndex(-1)
        self.effect.blockSignals(False)

    def clear_state(self):
        self.ready = False
        self.original = self.level = None
        self.effect.setCurrentIndex(-1)
        self.note.setText("Чтение настроек зоны…" if self.zone.count() else "Нет доступных зон подсветки.")
        self.update_controls()

    def load(self, effect, level, note=""):
        self.original, self.level = effect, level
        self.ready = True
        self.effect.setCurrentIndex(self.effect.findData(effect.kind) if effect else -1)
        if effect:
            if effect.kind == "breath":
                self.mode.setCurrentIndex(self.mode.findData(len(effect.colors)))
            for btn, color in zip((self.first, self.second), effect.colors):
                btn.set_color(QColor(*color))
            self.speed.setCurrentIndex(self.speed.findData(effect.speed))
            self.direction.setCurrentIndex(self.direction.findData(effect.direction))
        self.slider.setValue(round(level * 100 / 255) if level is not None else 0)
        self.note.setText(note or ("" if effect else "Текущий эффект не распознан. Можно выбрать новый."))
        self.update_controls()

    def selected(self):
        kind = self.effect.currentData()
        if not kind:
            return None
        count = self.mode.currentData() if kind == "breath" else int(kind in ("static", "reactive"))
        colors = tuple(b.color.getRgb()[:3] for b in (self.first, self.second)[:count])
        return LightEffect(kind, colors, self.speed.currentData() if kind == "reactive" else 2,
                           self.direction.currentData() if kind == "wave" else 1)

    def update_controls(self):
        value = self.selected()
        kind = value.kind if value else None
        self.form.setRowVisible(self.mode, kind == "breath")
        self.form.setRowVisible(self.colors, bool(value and value.colors))
        self.second.setVisible(bool(value and len(value.colors) == 2))
        self.form.setRowVisible(self.speed, kind == "reactive")
        self.form.setRowVisible(self.direction, kind == "wave")
        self.save.setEnabled(bool(self.ready and value and value != self.original))
        self.slider.setEnabled(self.ready and self.level is not None)
        self.percent.setText(f"{self.slider.value()}%" if self.level is not None else "—")
        self.set_level.setEnabled(self.ready and self.level is not None and
                                  self.slider.value() != round(self.level * 100 / 255))
        self.preview.setText("Нажмите для предпросмотра отклика" if kind == "reactive" else "Предпросмотр")
        self.paint_preview()
        if self.isVisible() and kind in ("breath", "wave", "spectrum", "reactive"):
            self.animation.start()
        else:
            self.animation.stop()

    def showEvent(self, event):
        super().showEvent(event)
        self.update_controls()

    def hideEvent(self, event):
        self.animation.stop()
        super().hideEvent(event)

    def pulse(self):
        self.trigger = monotonic()
        self.paint_preview()

    def paint_preview(self):
        value = self.selected()
        now = monotonic()
        shade = QColor("#151f24")
        if value and value.kind != "none":
            c = QColor(*value.colors[0]) if value.colors else QColor.fromHsv(int(now * 45) % 360, 195, 245)
            gain = 1.0
            if value.kind == "breath":
                if len(value.colors) == 2:
                    c = QColor(*value.colors[int(now / 2) % 2])
                gain = (1 - math.cos(now * math.pi)) / 2
            elif value.kind == "reactive":
                gain = max(0, 1 - (now - self.trigger) / (value.speed * .45))
            gain *= self.slider.value() / 100
            shade = QColor.fromRgbF(*[.08 + .74 * gain * v for v in c.getRgbF()[:3]])
        ink = "#10171b" if shade.greenF() > .54 or shade.lightnessF() > .57 else "#f4f5f5"
        self.preview.setStyleSheet(f"background: {shade.name()}; color: {ink}; border: 1px solid #536368;")


class LightingPage(QWidget):
    def __init__(self, ctl, settings):
        super().__init__()
        self.ctl, self.settings = ctl, settings
        self.lighting = None
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 0, 18, 14)
        self.editor = EffectEditor()
        layout.addWidget(self.editor)
        self.editor.zoneChanged.connect(self.read)
        self.editor.applyEffect.connect(self.apply_effect)
        self.editor.applyBrightness.connect(self.apply_brightness)
        ctl.connectionChanged.connect(self.connection)

    def connection(self, connected, _message):
        self.lighting = None
        if connected and self.ctl.dev:
            dev = self.ctl.dev
            try:
                self.lighting = Lighting.for_hidraw(dev.hid.path)
                if not self.lighting and dev.model.key == "naga-pro":
                    self.lighting = NagaLighting(dev)
            except LightingError as exc:
                self.editor.set_zones([])
                self.editor.clear_state()
                self.editor.note.setText(str(exc))
                return
        self.editor.set_zones(self.lighting.zones() if self.lighting else [])
        self.read()

    def read(self):
        ui, driver = self.editor, self.lighting
        ui.clear_state()
        zone = ui.zone.currentData()
        if zone is None or not driver:
            return
        if not driver.writable():
            ui.note.setText("Для настройки через OpenRazer нужен доступ к устройству.")
            return
        ui.set_effects(driver.effects(zone))
        try:
            if isinstance(driver, NagaLighting):
                effect = LightEffect.decode(driver.get_effect(zone))
                ui.load(effect, driver.brightness(zone))
            else:
                key = f"lighting/{zone}/"
                kind = self.settings.value(key + "effect")
                effect = None
                if kind in driver.effects(zone):
                    count = int(self.settings.value(key + "mode", 1)) if kind == "breath" else int(kind in ("static", "reactive"))
                    colors = tuple(QColor(self.settings.value(key + name, default)).getRgb()[:3]
                                   for name, default in (("color1", "#44d62c"), ("color2", "#00a0ff"))[:count])
                    effect = LightEffect(kind, colors, int(self.settings.value(key+"speed", 2)),
                                         int(self.settings.value(key+"direction", 1)))
                ui.load(effect, driver.brightness(zone), "OpenRazer · показан последний выбор приложения." if effect
                        else "OpenRazer · выберите эффект для этой зоны.")
        except LightingError as exc:
            ui.note.setText(str(exc))

    def apply_effect(self):
        ui, driver = self.editor, self.lighting
        zone, effect = ui.zone.currentData(), ui.selected()
        if not driver or not effect or not ui.ready:
            return
        try:
            driver.set_effect(zone, effect.kind, effect.colors, speed=effect.speed, direction=effect.direction)
        except LightingError as exc:
            self.read()
            ui.note.setText(str(exc))
            return
        key = f"lighting/{zone}/"
        self.settings.setValue(key+"effect", effect.kind)
        self.settings.setValue(key+"mode", len(effect.colors))
        self.settings.setValue(key+"speed", effect.speed)
        self.settings.setValue(key+"direction", effect.direction)
        for i, color in enumerate(effect.colors, 1):
            self.settings.setValue(key+f"color{i}", QColor(*color).name())
        ui.original = effect
        ui.update_controls()
        ui.note.setText(f"{ZONES[zone][0]} · эффект применён.")

    def apply_brightness(self):
        ui = self.editor
        raw = round(ui.slider.value() * 255 / 100)
        try:
            self.lighting.set_brightness(ui.zone.currentData(), raw)
        except LightingError as exc:
            ui.note.setText(str(exc))
            return
        ui.level = raw
        ui.update_controls()
        ui.note.setText("Яркость применена.")
