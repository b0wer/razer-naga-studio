"""Single-window Bluetooth editor. Each edit compares the device value before writing."""
import asyncio
import logging
import sys
from PySide6.QtCore import QSettings, Signal

from PySide6.QtWidgets import (QCheckBox, QComboBox, QFormLayout,
                               QFrame, QHBoxLayout, QLabel, QPushButton, QScrollArea, QSpinBox, QTabBar,
                               QTabWidget, QVBoxLayout, QWidget)

from ..actions import Action, Kind
from ..ble import (MODEL, BindingReplyError, CommandRejected, ProtocolError, bluez_session,
                   decode_stages, edit_stage)
from ..lighting import LightEffect, NagaLighting
from .lighting_page import EffectEditor
from .assign import KeyboardPage
from .navigation import BROWSER_LABELS, history_action, history_label
from .plate_view import GRIDS, PlateView, button_name
from .widgets import TesterStrip, section, hline




class BluetoothPage(QWidget):
    macroEditorRequested = Signal()
    connectedReady = Signal()

    def __init__(self, ctl, parent=None, session=bluez_session):
        super().__init__(parent)
        self.ctl, self.session = ctl, session
        self.shortcut_drafts = {}
        self.pending_macro = None
        self.slot, self.before, self.settings_before = 5, None, None
        self.identity, self.busy = None, False
        self._binding_identity = None
        self._observed_bindings: dict[int, dict[int, Action]] = {}
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 14, 18, 14)
        layout.setSpacing(12)
        header = QHBoxLayout()
        self.status = QLabel("Подключите мышь в настройках Bluetooth.")
        self.status.setObjectName("ConnectionLine")
        self.status.setWordWrap(True)
        header.addWidget(self.status, 1)
        self.refresh = QPushButton("Обновить")
        self.refresh.setToolTip("Прочитать настройки с мыши")
        self.refresh.clicked.connect(self.discover)
        header.addWidget(self.refresh)
        layout.addLayout(header)
        self.tabs = QTabWidget()
        self.tabs.setObjectName("EditorTabs")
        self.tabs.setDocumentMode(True)
        self.tabs.tabBar().setDrawBase(False)
        layout.addWidget(self.tabs, 1)

        buttons = QWidget()
        box = QVBoxLayout(buttons)
        box.setContentsMargins(0, 16, 0, 0)
        box.setSpacing(12)
        controls = QHBoxLayout()
        heading = QLabel("Назначения кнопок")
        heading.setObjectName("PageHeading")
        controls.addWidget(heading)
        controls.addStretch()
        controls.addWidget(QLabel("Профиль мыши"))
        self.target = QComboBox()
        self.target.setAccessibleName("Профиль мыши")
        controls.addWidget(self.target)
        box.addLayout(controls)
        columns = QHBoxLayout()
        columns.setSpacing(14)
        box.addLayout(columns, 1)

        diagram = QFrame()
        diagram.setObjectName("DiagramCard")
        artwork = QVBoxLayout(diagram)
        artwork.setContentsMargins(16, 16, 16, 16)
        artwork.setSpacing(10)
        artwork.addWidget(section("Сменная панель"))
        self.surface = QTabBar()
        self.surface.setObjectName("PlateChoice")
        self.surface.setAccessibleName("Выбор панели")
        self.surface.setExpanding(False)
        self.surface.setDrawBase(False)
        for group in GRIDS:
            self.surface.addTab(group)
        self.prefs = QSettings("nagasynapse", "nagasynapse")
        group = self.prefs.value("bluetooth/plate", "2 кнопки")
        self.surface.setCurrentIndex(list(GRIDS).index(group) if group in GRIDS else 0)
        artwork.addWidget(self.surface)
        self.figure = PlateView()
        self.figure.selected.connect(self.select)
        artwork.addWidget(self.figure, 1)
        self.orientation = QLabel()
        self.orientation.setObjectName("FigureCaption")
        artwork.addWidget(self.orientation)
        artwork.addWidget(TesterStrip())
        columns.addWidget(diagram, 3)

        inspector = QFrame()
        inspector.setObjectName("InspectorCard")
        panel = QVBoxLayout(inspector)
        panel.setContentsMargins(16, 16, 16, 16)
        panel.setSpacing(10)
        panel.addWidget(section("Выбранная кнопка"))
        self.button_title = QLabel()
        self.button_title.setObjectName("CardHeading")
        self.button_title.setWordWrap(True)
        panel.addWidget(self.button_title)
        panel.addWidget(section("В памяти мыши"))
        self.current = QLabel()
        self.current.setWordWrap(True)
        self.current.setObjectName("CurrentAction")
        panel.addWidget(self.current)
        panel.addWidget(hline())
        panel.addWidget(section("Назначить действие"))
        action_form = QWidget()
        action_layout = QVBoxLayout(action_form)
        action_layout.setContentsMargins(0, 0, 0, 0)
        action_layout.setSpacing(8)
        self.action = QComboBox()
        self.action.setAccessibleName("Назначить действие")
        for label, value in [("Оставить текущее", "keep"), *[(label, key) for key, label in BROWSER_LABELS.items()],
                             ("Клавиша или сочетание", "key"), ("Сочетание из макроса", "macro"), ("Заводское назначение", "default"),
                             ("Левый клик", 1), ("Правый клик", 2), ("Кнопка мыши 4", 4), ("Кнопка мыши 5", 5), ("Средний клик", 3),
                             ("Прокрутка вверх", 9), ("Прокрутка вниз", 10), ("Отключить", "off")]:
            self.action.addItem(label, value)
        action_layout.addWidget(self.action)
        self.keyboard = KeyboardPage(compact=True)
        action_layout.addWidget(self.keyboard)
        self.macro_controls = QWidget()
        picks = QVBoxLayout(self.macro_controls)
        picks.setContentsMargins(0, 0, 0, 0)
        self.macro_choice = QComboBox()
        self.macro_choice.setAccessibleName("Черновики с одним сочетанием или кликом")
        self.macro_choice.setPlaceholderText("Выберите сохранённый черновик")
        macro_editor = QPushButton("Редактор…")
        macro_editor.setAccessibleName("Открыть редактор макросов")
        macro_editor.clicked.connect(self.macroEditorRequested)
        hint = QLabel("Один клик или сочетание")
        hint.setWordWrap(True)
        picks.addWidget(self.macro_choice)
        options = QHBoxLayout()
        options.addWidget(hint, 1)
        options.addWidget(macro_editor)
        picks.addLayout(options)
        self.macro_choice.currentIndexChanged.connect(self.edit_changed)
        action_layout.addWidget(self.macro_controls)
        self.shortcut = QLabel()
        self.shortcut.setWordWrap(True)
        self.shortcut.setObjectName("ShortcutNote")
        action_layout.addWidget(self.shortcut)
        action_layout.addStretch(1)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(action_form)
        panel.addWidget(scroll, 1)
        self.apply = QPushButton("Сохранить на мышь")
        self.apply.setMinimumHeight(38)
        self.apply.setObjectName("Primary")
        panel.addWidget(self.apply)
        self.action.currentIndexChanged.connect(self.edit_changed)
        self.keyboard.changed.connect(self.edit_changed)
        columns.addWidget(inspector, 2)
        self.tabs.addTab(buttons, "Кнопки")
        settings = QWidget()
        options = QVBoxLayout(settings)
        options.setContentsMargins(0, 16, 0, 0)
        options.setSpacing(14)
        settings_heading = QLabel("Параметры мыши")
        settings_heading.setObjectName("PageHeading")
        options.addWidget(settings_heading)
        card = QFrame()
        card.setObjectName("InspectorCard")
        fields = QVBoxLayout(card)
        fields.setContentsMargins(22, 20, 22, 20)
        fields.setSpacing(16)
        self.feature = QTabBar()
        self.feature.setObjectName("PlateChoice")
        self.feature.setAccessibleName("Настраиваемый параметр")
        self.feature.setExpanding(False)
        self.feature.setDrawBase(False)
        for label, feature in [("Чувствительность", "dpi"), ("Таймер сна", "sleep")]:
            self.feature.setTabData(self.feature.addTab(label), feature)
        fields.addWidget(self.feature)
        fields.addWidget(hline())
        form = QFormLayout()
        form.setSpacing(14)
        fields.addLayout(form)
        self.stage = QComboBox()
        self.spin = QSpinBox()
        self.activate = QCheckBox("Сделать ступень активной")
        for title, widget in [("Ступень", self.stage), ("Значение", self.spin)]:
            form.addRow(title, widget)
        form.addRow(self.activate)
        self.form = form
        self.save = QPushButton("Записать настройку")
        self.save.setObjectName("Primary")
        fields.addWidget(self.save)
        options.addWidget(card)
        options.addStretch(1)
        self.tabs.addTab(settings, "Сенсор и питание")
        self.lights = EffectEditor()
        self.tabs.addTab(self.lights, "Подсветка")
        self.light_before = None
        self.lights.zoneChanged.connect(self.read_light)
        self.lights.applyEffect.connect(lambda: self.write_light(False))
        self.lights.applyBrightness.connect(lambda: self.write_light(True))
        self.surface.currentChanged.connect(self.draw)
        self.target.currentIndexChanged.connect(self.read_current)
        self.apply.clicked.connect(self.write_binding)
        self.save.clicked.connect(self.write_setting)
        self.tabs.currentChanged.connect(self.reload)
        self.feature.currentChanged.connect(self.read_setting)
        self.stage.currentIndexChanged.connect(self.show_stage)
        self.draw()
        self.edit_changed()
        self.read_setting()
        self.discover()

    def run(self, operation, success, failure=None):
        if self.busy:
            return False
        self.busy = True
        self.tabs.setEnabled(False)
        self.refresh.setEnabled(False)
        self.status.setText("Обмен с мышью…")
        async def run():
            async with asyncio.timeout(35), self.session() as dev:
                if self.identity and self.identity != dev.identity:
                    raise ProtocolError("Подключена другая мышь. Нажмите «Обновить».")
                return await operation(dev)
        def finish():
            self.busy = False
            self.tabs.setEnabled(True)
            self.refresh.setEnabled(True)
        def ok(value):
            finish()
            self.status.setText(self.summary)
            success(value)
        def failed(exc):
            logging.getLogger(__name__).warning("Bluetooth: %s", exc)
            finish()
            if isinstance(exc, (TimeoutError, OSError)):
                self.identity = None  # let connection discovery run again
            self.pending_macro = None
            self.before = self.settings_before = None
            if self.tabs.currentWidget() is self.lights:
                self.light_before = None
                self.lights.clear_state()
                self.lights.note.setText("Нажмите «Обновить», чтобы повторить чтение.")
            self.apply.setEnabled(False)
            self.save.setEnabled(False)
            self.status.setText(str(exc) or "Мышь не ответила. Разбудите её и повторите чтение.")
            if failure:
                failure(exc)
        self.ctl.run(lambda _: asyncio.run(run()), ok, failed, needs_device=False, quiet=True)
        return True

    def discover(self):
        if self.busy:
            return
        previous_target = self.target.currentData()
        self.identity = None
        self.summary = ""
        async def read(dev):
            targets = await dev.inventory()
            if not targets:
                raise ProtocolError("Мышь не вернула список профилей. Нажмите «Обновить».")
            try:
                active = (await dev.value((3, 0x82, 0, 0), 1))[0]
            except ProtocolError:
                active = None
            try:
                percent = (await dev.value((5, 0x81, 0, 1), 1))[0] * 100 // 255
            except ProtocolError:
                percent = None
            try:
                zones = await dev.ch.exchange((16, 0x80, 0, 1))
            except ProtocolError:
                zones = b""
            return dev.identity, targets, active, percent, zones
        def ready(result):
            self.identity, targets, active, percent, zones = result
            same_mouse = self.identity == self._binding_identity
            if not same_mouse:
                self._observed_bindings.clear()
                self._binding_identity = self.identity
            status = ["Подключено"]
            if percent is not None:
                status.append(f"заряд {percent}%")
            if active in targets:
                status.append(f"активный профиль {active}")
            self.summary = " · ".join(status)
            self.status.setText(self.summary)
            self.target.blockSignals(True)
            self.target.clear()
            for target in targets:
                self.target.addItem(str(target), target)
            selected = previous_target if same_mouse and previous_target in targets else active
            self.target.setCurrentIndex(max(0, self.target.findData(selected)))
            self.target.blockSignals(False)
            self.lights.set_zones([name for name, led in NagaLighting.leds.items() if led in zones])
            self.reload()
            self.connectedReady.emit()
        self.run(read, ready)

    def draw(self, _index=None, *, slot=None):
        group = self.surface.tabText(self.surface.currentIndex())
        self.prefs.setValue("bluetooth/plate", group)
        self.figure.show_group(group)
        self.tiles = self.figure.tiles
        self.orientation.setText("Вид сверху" if group == "Корпус" else "← Передняя часть мыши     ·     Вид слева")
        self.select(GRIDS[group][0][0] if slot is None else slot)

    def select(self, slot):
        self.slot = slot
        self.figure.selected_slot(slot)
        self.button_title.setText(button_name(slot))
        self.read_current()

    def reload(self):
        if self.tabs.currentIndex() == 0:
            self.read_current()
        elif self.tabs.currentIndex() == 1:
            self.read_setting()
        elif self.tabs.currentWidget() is self.lights:
            self.read_light()

    def read_light(self):
        ui = self.lights
        self.light_before = None
        ui.clear_state()
        zone = ui.zone.currentData()
        if not self.identity or not zone or self.tabs.currentWidget() is not ui:
            return
        led = NagaLighting.leds[zone]
        async def read(dev):
            return (await dev.value((16, 131, 0, led), 10),
                    await dev.value((16, 133, 1, led), 1))
        def show(values):
            block, level = values
            self.light_before = block
            ui.load(LightEffect.decode(block), level[0])
        self.run(read, show)

    def write_light(self, brightness):
        ui = self.lights
        if self.light_before is None or not ui.ready:
            return
        led = NagaLighting.leds[ui.zone.currentData()]
        if brightness:
            read, write = (16, 133, 1, led), (16, 5, 1, led)
            before, new = bytes([ui.level]), bytes([round(ui.slider.value() * 255 / 100)])
        else:
            read, write = (16, 131, 0, led), (16, 3, 0, led)
            before, new = self.light_before, ui.selected().encode().ljust(10, bytes(1))
        def done(_):
            if brightness:
                ui.level = new[0]
            else:
                self.light_before = new
                ui.original = LightEffect.decode(new)
            ui.update_controls()
            ui.note.setText("Яркость проверена на мыши." if brightness else "Эффект проверен на мыши.")
        self.run(lambda dev: dev.update(read, write, new, before), done)

    def read_current(self):
        self.before = None
        self.apply.setEnabled(False)
        self.current.setText("Назначение ещё не прочитано.")
        target = self.target.currentData()
        if not self.identity or not target:
            return
        slot = self.slot
        def show(block):
            self.before = block
            logging.getLogger(__name__).info("Bluetooth read binding: profile %d, button %d, %s", target, slot, block.hex())
            action = Action.decode(block)
            self.remember_bindings(target, {slot: action})
            self.current.setText(self.describe(action))
            choice = "keep"
            if action.kind == Kind.KEYBOARD:
                choice = next((d for d in BROWSER_LABELS if history_action(d) == action), "key")
            elif action.kind == Kind.MOUSE and self.action.findData(action.data[0]) >= 0:
                choice = action.data[0]
            elif action.kind == Kind.DISABLED:
                choice = "off"
            self.keyboard.load(action)
            self.action.setCurrentIndex(self.action.findData(choice))
            self.edit_changed()
            if self.pending_macro is not None:
                mid, self.pending_macro = self.pending_macro, None
                self.select_macro(mid)
        self.run(lambda dev: dev.binding(slot, target), show)

    def set_drafts(self, drafts):
        self.shortcut_drafts = {mid: m for mid, m in drafts.items() if m.button_shortcut()}
        selected = self.macro_choice.currentData()
        self.macro_choice.blockSignals(True)
        self.macro_choice.clear()
        for mid, m in sorted(self.shortcut_drafts.items()):
            self.macro_choice.addItem(m.name, mid)
        self.macro_choice.setCurrentIndex(self.macro_choice.findData(selected))
        self.macro_choice.blockSignals(False)
        self.edit_changed()

    def select_macro(self, mid):
        self.macro_choice.setCurrentIndex(self.macro_choice.findData(mid))
        self.action.setCurrentIndex(self.action.findData("macro"))
        self.edit_changed()

    def assign_draft(self, slot, mid):
        group = next(title for title, rows in GRIDS.items() if any(slot in row for row in rows))
        self.surface.blockSignals(True)
        self.surface.setCurrentIndex(list(GRIDS).index(group))
        self.surface.blockSignals(False)
        self.tabs.blockSignals(True)
        self.tabs.setCurrentIndex(0)
        self.tabs.blockSignals(False)
        self.pending_macro = mid
        self.draw(slot=slot)

    async def read_active_bindings(self, dev, first_slot):
        target = (await dev.value((3, 0x82, 0, 0), 1))[0]
        return await self.scan_profile_bindings(dev, target, first_slot)

    def clear_binding_cache(self):
        self._observed_bindings.clear()

    def observed_bindings(self, target):
        return self._observed_bindings.get(target, {}).copy()

    def remember_bindings(self, target, bindings):
        self._observed_bindings.setdefault(target, {}).update(bindings)
        return self.observed_bindings(target)

    @staticmethod
    async def scan_profile_bindings(dev, target, first_slot):
        slots = [first_slot, *(button.id for button in MODEL.buttons if button.id != first_slot)]
        bindings = {}
        for slot in slots:
            try:
                bindings[slot] = Action.decode(await dev.binding(slot, target))
            except (BindingReplyError, CommandRejected) as exc:
                logging.getLogger(__name__).info("Bluetooth profile %d, button %d: %s", target, slot, exc)
            except (TimeoutError, OSError):
                # This channel cannot safely read any further replies.
                if not bindings:
                    raise
                break
        return bindings, len(slots) - len(bindings)

    def describe(self, action):
        if action.macro_id is not None:
            return f"Аппаратный макрос ID {action.macro_id} · USB / HyperSpeed"
        label = history_label(action)
        if label:
            return label
        if action.kind == Kind.MOUSE:
            index = self.action.findData(action.data[0])
            if index >= 0:
                return self.action.itemText(index)
        return "Отключено" if action.kind == Kind.DISABLED else action.describe()

    def proposed_binding(self):
        kind = self.action.currentData()
        if kind == "macro":
            mid = self.macro_choice.currentData()
            draft = self.shortcut_drafts.get(mid)
            return draft.button_shortcut().encode() if draft else None
        if kind == "keep":
            return None
        if kind == "default":
            return MODEL.by_id[self.slot].default
        if kind == "key":
            action = self.keyboard.action()
            return action.encode() if action else None
        if kind in BROWSER_LABELS:
            return history_action(kind).encode()
        return (Action.disabled() if kind == "off" else Action.mouse(kind)).encode()

    def edit_changed(self):
        kind = self.action.currentData()
        self.keyboard.setVisible(kind == "key")
        self.macro_controls.setVisible(kind == "macro")
        if kind in BROWSER_LABELS:
            keys = (("⌘ [", "⌘ ]") if sys.platform == "darwin" else ("Alt + ←", "Alt + →"))
            self.shortcut.setText("Сочетание клавиш   " + keys[kind == "forward"])
        else:
            self.shortcut.clear()
        self.shortcut.setVisible(bool(self.shortcut.text()))
        new = self.proposed_binding()
        self.apply.setEnabled(self.before is not None and new is not None and
                              Action.decode(new) != Action.decode(self.before))

    def write_binding(self):
        new = self.proposed_binding()
        if new is None or self.before is None:
            return
        if self.slot == 1 and new != MODEL.by_id[1].default:
            from PySide6.QtWidgets import QMessageBox
            if QMessageBox.question(self, "Левая кнопка", "Изменить основной щелчок мыши?",
                                    QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
                return
        def done(_):
            self.before = new
            action = Action.decode(new)
            self.remember_bindings(target, {slot: action})
            self.current.setText(self.describe(action))
            self.status.setText(self.summary + "    ·    Сохранено и проверено")
            self.edit_changed()
        slot, target, before = self.slot, self.target.currentData(), self.before
        self.run(lambda dev: dev.set_binding(slot, target, new, before), done)

    def read_setting(self):
        kind = self.feature.tabData(self.feature.currentIndex())
        for widget in (self.stage, self.activate):
            self.form.setRowVisible(widget, kind == "dpi")
        self.settings_before = None
        self.save.setEnabled(False)
        if not self.identity or self.tabs.currentIndex() != 1:
            return
        read, write = ((11, 132, 1, 0), (11, 4, 1, 0)) if kind == "dpi" else ((5, 132, 0, 0), (5, 4, 0, 0))
        self.keys = read, write
        async def read_value(dev):
            if kind == "dpi":
                data = await dev.ch.exchange(read)
                decode_stages(data)
                return data
            return await dev.value(read, 2)
        def show(data):
            self.settings_before = data
            if kind == "dpi":
                active, pairs = decode_stages(data)
                self.stage.blockSignals(True)
                self.stage.clear()
                self.stage.addItems([f"{i+1} · {x} DPI" for i,(x,y) in enumerate(pairs)])
                self.stage.setCurrentIndex(active)
                self.stage.blockSignals(False)
                self.show_stage()
            else:
                self.spin.setRange(60, 900)
                self.spin.setSuffix(" с")
                self.spin.setValue(int.from_bytes(data, "little"))
            self.save.setEnabled(True)
        self.run(read_value, show)

    def show_stage(self):
        if self.settings_before is None:
            return
        active, pairs = decode_stages(self.settings_before)
        index = self.stage.currentIndex()
        if 0 <= index < len(pairs):
            self.spin.setRange(100, 20000)
            self.spin.setSuffix(" DPI")
            self.spin.setValue(pairs[index][0])
            self.activate.setChecked(index == active)

    def write_setting(self):
        before = self.settings_before
        kind = self.feature.tabData(self.feature.currentIndex())
        if kind == "dpi":
            data = edit_stage(before, self.stage.currentIndex(), self.spin.value(), self.activate.isChecked())
        else:
            data = self.spin.value().to_bytes(len(before), "little")
        def done(_):
            self.settings_before = data[:len(before)]
            self.status.setText("Настройка записана и проверена.")
        self.run(lambda dev: dev.update(*self.keys, data, before), done)
