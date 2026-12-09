"""Main application window."""

from __future__ import annotations

from PySide6.QtCore import QSettings, Qt, QTimer
from PySide6.QtWidgets import (QApplication, QButtonGroup, QComboBox, QDialog, QHBoxLayout, QLabel,
                               QMainWindow, QMenu, QMessageBox, QProgressBar, QPushButton,
                               QStackedWidget, QStatusBar, QSystemTrayIcon, QVBoxLayout,
                               QWidget)

from ..actions import PROFILE_COLORS
from .. import layout
from ..connection import LABELS, scan_connection
from time import monotonic
from ..layout import PROFILE_COLOR_HEX
from ..software_profiles import is_software
from . import theme
from .controller import Controller
from .customize import CustomizePage
from .lighting_page import LightingPage
from .macros_page import MacrosPage
from .macro_target import MacroTargetDialog
from .performance import PerformancePage
from .profiles_page import ProfilesPage
from .widgets import ElidedLabel, dim, dot_icon


class DisconnectedPage(QWidget):
    def __init__(self, refresh):
        super().__init__()
        lay = QVBoxLayout(self)
        lay.addStretch(2)
        title = QLabel("Поиск Razer Naga Pro")
        title.setObjectName("PanelTitle")
        title.setStyleSheet("font-size: 18pt;")
        title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lay.addWidget(title)
        self.detail = dim("Проверяем USB, HyperSpeed и Bluetooth…")
        self.detail.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lay.addWidget(self.detail)
        row = QHBoxLayout()
        row.addStretch(1)
        retry = QPushButton("Обновить")
        retry.clicked.connect(refresh)
        row.addWidget(retry)
        row.addStretch(1)
        lay.addLayout(row)
        lay.addStretch(3)


class MainWindow(QMainWindow):
    TABS = ["Кнопки", "Сенсор и питание", "Подсветка", "Макросы", "Профили"]

    def __init__(self, ctl: Controller):
        super().__init__()
        self.ctl = ctl
        self.bt_page = None
        self.usb_message = ""
        self.route = None
        self.scanning = False
        self.last_bt_attempt = 0
        self.monitor = QTimer(self)
        self.monitor.setInterval(2200)
        self.monitor.timeout.connect(self.scan)
        self.settings = QSettings("nagasynapse", "nagasynapse")
        self.setWindowTitle("Naga Studio")
        self.resize(1180, 740)
        self.setMinimumSize(880, 610)

        root = QWidget()
        root.setObjectName("Root")
        self.setCentralWidget(root)
        lay = QVBoxLayout(root)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)

        # ------------------------------------------------------ header
        header = QWidget()
        header.setObjectName("Header")
        hl = QVBoxLayout(header)
        hl.setContentsMargins(18, 12, 18, 0)
        hl.setSpacing(8)
        top = QHBoxLayout()
        top.setSpacing(12)
        brand = QLabel("Naga Studio")
        brand.setObjectName("Brand")
        top.addWidget(brand)
        col = QVBoxLayout()
        col.setSpacing(2)
        self.device_name = QLabel("Razer Naga Pro")
        self.device_name.setObjectName("DeviceName")
        col.addWidget(self.device_name)
        self.device_status = ElidedLabel("USB / 2,4 ГГц · поиск")
        self.device_status.setObjectName("Dim")
        col.addWidget(self.device_status)
        top.addLayout(col, 1)
        self.bluetooth_btn = QPushButton("↻")
        self.bluetooth_btn.setAccessibleName("Проверить подключение")
        self.bluetooth_btn.setToolTip("Проверить подключение")
        self.bluetooth_btn.setFixedWidth(39)
        self.bluetooth_btn.setStyleSheet("font-size: 15px; padding-left: 0; padding-right: 0;")
        self.bluetooth_btn.clicked.connect(self.rescan)
        top.addWidget(self.bluetooth_btn)
        self.profile_label = QLabel("Профиль")
        top.addWidget(self.profile_label)
        self.profile_combo = QComboBox()
        self.profile_combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.profile_combo.setMinimumContentsLength(12)
        self.profile_combo.setMinimumWidth(140)
        self.profile_combo.setMaximumWidth(228)
        top.addWidget(self.profile_combo)
        self.active_label = QLabel()
        top.addWidget(self.active_label)
        self.activate_btn = QPushButton("Активировать")
        self.activate_btn.setToolTip("Сделать профиль активным на мыши")
        top.addWidget(self.activate_btn)
        hl.addLayout(top)
        tabs = QHBoxLayout()
        tabs.setSpacing(4)
        self.tab_group = QButtonGroup(self)
        for i, name in enumerate(self.TABS):
            b = QPushButton(name)
            b.setObjectName("Tab")
            b.setCheckable(True)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            self.tab_group.addButton(b, i)
            tabs.addWidget(b)
        tabs.addStretch(1)
        hl.addLayout(tabs)
        lay.addWidget(header)

        # ------------------------------------------------------ pages
        self.outer = QStackedWidget()
        self.disconnected = DisconnectedPage(self.scan)
        self.outer.addWidget(self.disconnected)
        self.pages = QStackedWidget()
        self.customize = CustomizePage(ctl, self.settings)
        self.performance = PerformancePage(ctl)
        self.lighting = LightingPage(ctl, self.settings)
        self.macros = MacrosPage(ctl)
        self.macro_host = QWidget()
        box = QVBoxLayout(self.macro_host)
        box.setContentsMargins(0, 0, 0, 0)
        box.addWidget(self.macros)
        self.profiles = ProfilesPage(ctl)
        for page in (self.customize, self.performance, self.lighting, self.macro_host,
                     self.profiles):
            self.pages.addWidget(page)
        self.outer.addWidget(self.pages)
        lay.addWidget(self.outer, 1)

        # ------------------------------------------------------ status bar
        bar = QStatusBar()
        self.setStatusBar(bar)
        self.progress = QProgressBar()
        self.progress.setFixedWidth(220)
        self.progress.setFixedHeight(10)
        self.progress.setTextVisible(False)
        self.progress.setRange(0, 1000)
        self.progress.hide()
        self.busy_label = dim("", wrap=False)
        bar.addPermanentWidget(self.busy_label)
        bar.addPermanentWidget(self.progress)

        # ------------------------------------------------------ wiring
        self.tab_group.idClicked.connect(self.pages.setCurrentIndex)
        self.tab_group.button(0).setChecked(True)
        self.profile_combo.activated.connect(self._profile_chosen)
        self.activate_btn.clicked.connect(lambda: ctl.activate_profile(ctl.current_slot))
        self.customize.openMacros.connect(self._open_macros)
        self.macros.assignRequested.connect(self.choose_macro_button)
        self.macros.refreshRequested.connect(self.refresh_macros)
        self.macros.draftsChanged.connect(self.refresh_drafts)
        self.profiles.editRequested.connect(self._edit_profile)
        ctl.connectionChanged.connect(self._connection)
        ctl.infoChanged.connect(self._info)
        ctl.profilesChanged.connect(self._profiles)
        ctl.currentSlotChanged.connect(lambda _s: self._profiles())
        ctl.busyChanged.connect(self._busy)
        ctl.progress.connect(self._progress)
        ctl.status.connect(lambda msg: self.statusBar().showMessage(msg, 6000))
        ctl.error.connect(self._error)
        self._connection(False, "Проверяем USB, HyperSpeed и Bluetooth…")

        # With a tray icon, closing the window keeps the app running so that
        # profiles keep following the focused application.
        self.tray = None
        self._quitting = False
        if QSystemTrayIcon.isSystemTrayAvailable():
            self.tray = QSystemTrayIcon(QApplication.windowIcon(), self)
            self.tray.setToolTip("Naga Studio")
            menu = QMenu(self)
            menu.addAction("Открыть Naga Studio", self.show_window)
            menu.addSeparator()
            menu.addAction("Завершить работу", self.quit)
            self.tray.setContextMenu(menu)
            self.tray.activated.connect(
                lambda reason: reason == QSystemTrayIcon.ActivationReason.Trigger
                and self.show_window())
            self.tray.show()
            QApplication.instance().setQuitOnLastWindowClosed(False)

    # -------------------------------------------------------------- slots
    def start_detection(self):
        if self.ctl.device_path:
            self.ctl.connect_device()
            return
        self.ctl.auto_detection = True
        self.monitor.start()
        self.scan()

    def rescan(self):
        self.last_bt_attempt = 0
        self.scan()

    def scan(self):
        if self.ctl.device_path:
            self.ctl.connect_device()
            return
        if self.scanning or self.ctl._connecting or self.ctl.busy or (self.bt_page and self.bt_page.busy):
            return
        self.scanning = True
        def done(route):
            self.scanning = False
            if self.ctl.busy or (self.bt_page and self.bt_page.busy):
                return
            self.show_route(route)
        def failed(exc):
            self.scanning = False
            self.show_route(None)
            self.disconnected.detail.setText(str(exc))
        self.ctl.run(lambda _: scan_connection(), done, failed, needs_device=False, quiet=True)

    def show_route(self, route):
        changed = route != self.route
        self.route = route
        dev = self.ctl.dev
        if dev and (not route or route.kind == "bluetooth" or route.path != dev.hid.path):
            self.ctl._lost_device("Способ подключения изменился.")
        if route and route.kind == "bluetooth":
            if changed or not self.bt_page or (not self.bt_page.identity and monotonic() - self.last_bt_attempt > 10):
                self.last_bt_attempt = monotonic()
                self.open_bluetooth()
            return
        if changed and self.bt_page and self.outer.currentWidget() is self.bt_page:
            self.bt_page.identity = None
            self.bt_page.clear_binding_cache()
            self.outer.setCurrentWidget(self.disconnected)
        if route:
            if not self.ctl.connected:
                self._connection(False, "Приёмник подключён. Ожидание ответа мыши…" if route.kind == "receiver"
                                 else "Обнаружен USB-кабель. Чтение мыши…")
                self.ctl.connect_device(route.path)
        elif changed or not self.ctl.connected:
            self._connection(False, "Разбудите мышь или подключите её по USB, HyperSpeed или Bluetooth.")

    def open_bluetooth(self):
        import sys
        from .bluetooth import BluetoothPage
        if self.bt_page is None:
            if sys.platform == "darwin":
                from ..mac_ble import macos_session
                self.bt_page = BluetoothPage(self.ctl, self, session=macos_session)
            else:
                self.bt_page = BluetoothPage(self.ctl, self)
            self.bt_macro_host = QWidget()
            box = QVBoxLayout(self.bt_macro_host)
            box.setContentsMargins(0, 0, 0, 0)
            self.bt_page.tabs.addTab(self.bt_macro_host, "Макросы")
            self.bt_page.macroEditorRequested.connect(lambda: self._open_macros(None))
            self.bt_page.set_drafts(self.macros.drafts)
            self.outer.addWidget(self.bt_page)
            self.bt_page.tabs.currentChanged.connect(self._read_bt_macros_on_open)
            self.bt_page.connectedReady.connect(self._read_bt_macros_on_open)
        elif not self.bt_page.busy:
            self.bt_page.discover()
        was_macro = self.pages.currentWidget() is self.macro_host
        self.bt_macro_host.layout().addWidget(self.macros)
        self.macros.set_connection(False)
        self.outer.setCurrentWidget(self.bt_page)
        if was_macro:
            self.bt_page.tabs.setCurrentWidget(self.bt_macro_host)
        self.bluetooth_btn.hide()
        self.device_status.setText("Режим Bluetooth")
        self.device_name.setText("Razer Naga Pro")
        self.setWindowTitle("Naga Studio — Bluetooth")
        self._usb_controls(False)

    def _usb_controls(self, visible):
        for widget in (self.profile_label, self.profile_combo, self.active_label, self.activate_btn,
                       *self.tab_group.buttons()):
            widget.setVisible(visible)

    def _connection(self, connected: bool, message: str) -> None:
        self.usb_message = message
        if self.bt_page is not None and self.outer.currentWidget() is self.bt_page:
            return
        if connected:
            self.macro_host.layout().addWidget(self.macros)
            self.macros.set_connection(True)
            if self.bt_page and self.bt_page.tabs.currentWidget() is self.bt_macro_host:
                self.tab_group.button(self.pages.indexOf(self.macro_host)).setChecked(True)
                self.pages.setCurrentWidget(self.macro_host)
        elif self.macros.online:
            self.macros.set_connection(False)
        self.outer.setCurrentWidget(self.pages if connected else self.disconnected)
        self.setWindowTitle("Naga Studio")
        self.bluetooth_btn.setVisible(connected)
        self._usb_controls(connected)
        if not connected:
            self.disconnected.detail.setText(message or "Проверяем USB, HyperSpeed и Bluetooth…")
            self.device_status.setText("Поиск мыши…")
            self.active_label.setText("")

    def _info(self) -> None:
        if self.bt_page is not None and self.outer.currentWidget() is self.bt_page:
            return
        self.setWindowTitle(f"Naga Studio — {layout.MODEL.name}")
        info = self.ctl.info
        if not info:
            return
        self.device_name.setText(layout.MODEL.name)
        parts = [LABELS['cable' if self.ctl.dev.hid.pid in (0x008f, 0x00a7) else 'receiver'],
                 f"Прошивка {info.firmware}"]
        if info.battery is not None:
            parts.append(f"Заряд {info.battery}%" + (" ⚡" if info.charging else ""))
        self.device_status.setText(" · ".join(parts))

    def _profiles(self) -> None:
        if self.bt_page is not None and self.outer.currentWidget() is self.bt_page:
            return
        ctl = self.ctl
        self.profile_combo.blockSignals(True)
        self.profile_combo.clear()
        for slot in ctl.enabled:
            self.profile_combo.addItem(dot_icon(PROFILE_COLOR_HEX[slot]),
                                       f"{slot} · {ctl.profile_title(slot)}", slot)
        if len(ctl.software):
            self.profile_combo.insertSeparator(self.profile_combo.count())
            for profile in ctl.software:
                self.profile_combo.addItem(dot_icon(theme.SOFTWARE),
                                           f"{ctl.profile_title(profile.id)}  · на компьютере",
                                           profile.id)
        idx = self.profile_combo.findData(ctl.current_slot)
        self.profile_combo.setCurrentIndex(max(0, idx))
        self.profile_combo.blockSignals(False)
        in_use = ctl.in_use
        if ctl.current_slot == in_use:
            self.active_label.setText("● Активен на мыши")
            self.active_label.setToolTip("")
            self.activate_btn.hide()
        else:
            if is_software(in_use):
                self.active_label.setText("● Другой профиль")
                self.active_label.setToolTip(f"Действует профиль «{ctl.profile_title(in_use)}»")
            else:
                color = PROFILE_COLORS.get(in_use, "")
                self.active_label.setText(f"● Активен №{in_use}")
                self.active_label.setToolTip(color)
            self.activate_btn.show()
        if self.tray:
            self.tray.setToolTip(f"Naga Studio — {ctl.profile_title(in_use)}"
                                 if ctl.connected else "Naga Studio")
        self.customize.panel.set_profile_names(ctl.names)

    def _profile_chosen(self, index: int) -> None:
        slot = self.profile_combo.itemData(index)
        if slot is not None:
            self.ctl.set_current_slot(slot)

    def _edit_profile(self, slot: int) -> None:
        self.ctl.set_current_slot(slot)
        self.tab_group.button(0).setChecked(True)
        self.pages.setCurrentIndex(0)

    def _open_macros(self, macro_id) -> None:
        if self.bt_page and self.outer.currentWidget() is self.bt_page:
            self.bt_page.tabs.setCurrentWidget(self.bt_macro_host)
        else:
            index = self.pages.indexOf(self.macro_host)
            self.tab_group.button(index).setChecked(True)
            self.pages.setCurrentIndex(index)
        if macro_id is None:
            self.macros.new_macro()
        else:
            self.macros.open_macro(macro_id)

    def refresh_drafts(self):
        if self.bt_page:
            self.bt_page.set_drafts(self.macros.drafts)

    def _read_bt_macros_on_open(self, _index=None):
        bt = self.bt_page
        if self.outer.currentWidget() is bt and bt.tabs.currentWidget() is self.bt_macro_host:
            self.refresh_macros()

    def refresh_macros(self):
        bt = self.bt_page if self.outer.currentWidget() is self.bt_page else None
        if bt:
            target = bt.target.currentData()
            if bt.identity and target and not bt.busy:
                known = bt.observed_bindings(target)
                first_slot = bt.slot
                self.macros.show_hardware_refs(known, target, pending=True)

                def done(result):
                    bindings, unread = result
                    self.macros.show_hardware_refs(bt.remember_bindings(target, bindings), target,
                                                   unread=unread, failed=not bindings and bool(unread))

                bt.run(lambda dev: bt.scan_profile_bindings(dev, target, first_slot), done,
                       lambda _: self.macros.show_hardware_refs(known, target, failed=True))
        elif self.ctl.connected:
            self.ctl.refresh_macros()

    def choose_macro_button(self, mid):
        bt = self.bt_page if self.outer.currentWidget() is self.bt_page else None
        device = self.ctl.dev
        identity = bt.identity if bt else None
        destination = bt.target.currentData() if bt else self.ctl.current_slot
        if (bt and (not identity or bt.busy)) or (not bt and device is None):
            return
        if bt:
            from ..ble import MODEL
            model = MODEL
        else:
            model = device.model
        dialog = MacroTargetDialog(self, model, None if bt else self.ctl.plate)
        waiting = True

        def loaded(bindings):
            if waiting:
                dialog.set_bindings(bindings)

        def loaded_bluetooth(result):
            if waiting:
                bindings, unread = result
                if bindings:
                    dialog.set_bindings(bindings, incomplete=bool(unread))
                else:
                    dialog.unavailable()

        def failed(_):
            if waiting:
                dialog.unavailable()

        def disconnected(connected, message):
            if not connected:
                failed(message)

        def read(dev):
            return {button: dev.get_binding(0, button) for button in dev.buttons()
                    if button in model.by_id}

        def start():
            if not waiting:
                return
            if bt:
                first_slot = bt.slot
                if not bt.run(lambda dev: bt.read_active_bindings(dev, first_slot), loaded_bluetooth, failed):
                    failed(None)
            else:
                self.ctl.run(read, loaded, failed, quiet=True)

        self.ctl.connectionChanged.connect(disconnected)
        try:
            QTimer.singleShot(0, start)
            accepted = dialog.exec() == QDialog.DialogCode.Accepted
        finally:
            waiting = False
            self.ctl.connectionChanged.disconnect(disconnected)
        slot = dialog.slot
        dialog.deleteLater()
        if not accepted or slot is None:
            return
        if bt:
            if bt.identity == identity and bt.target.currentData() == destination and not bt.busy:
                bt.assign_draft(slot, mid)
        else:
            if self.ctl.dev is not device or self.ctl.current_slot != destination:
                return
            self.tab_group.button(0).setChecked(True)
            self.pages.setCurrentIndex(0)
            self.customize.edit_button(slot, self.customize.layer)
            self.customize.panel.cats.setCurrentIndex(self.customize.panel.cats.findData("macro"))
            self.customize.panel.macro_page.select_macro(mid)

    def _busy(self, busy: bool) -> None:
        self.busy_label.setText("Обработка…" if busy else "")
        if not busy:
            self.progress.hide()
        for page in (self.customize.panel, self.performance, self.profiles):
            page.setEnabled(not busy)
        self.macros.save_btn.setEnabled(not busy and self.macros.macro is not None)

    def _progress(self, msg: str, frac: float) -> None:
        if frac >= 1:
            self.progress.hide()
            return
        self.progress.show()
        self.progress.setValue(int(frac * 1000))
        self.busy_label.setText(msg)

    def _error(self, message: str) -> None:
        QMessageBox.warning(self, "Naga Studio", message)

    def show_window(self) -> None:
        self.show()
        self.raise_()
        self.activateWindow()

    def quit(self) -> None:
        self._quitting = True
        self.close()

    def _keep_running(self) -> bool:
        """Closing the window only hides it while profiles follow the
        focused application."""
        ctl = self.ctl
        return (self.tray is not None and not self._quitting and ctl.watcher.running
                and ctl.software.auto_switch and any(p.apps for p in ctl.software))

    def closeEvent(self, ev) -> None:
        if self._keep_running():
            ev.ignore()
            self.hide()
            if not self.settings.value("tray_hint_shown", False, type=bool):
                self.settings.setValue("tray_hint_shown", True)
                self.tray.showMessage(
                    "Naga Studio", "Naga Studio продолжает переключать профили. Чтобы завершить работу, "
                    "откройте меню значка приложения.")
            return
        self._quitting = False
        if self.macros.has_unsaved_changes() and QMessageBox.question(
                self, "Несохранённый макрос",
                "Выйти без сохранения изменений макроса?") \
                != QMessageBox.StandardButton.Yes:
            ev.ignore()
            return
        self.ctl.shutdown()
        ev.accept()
        QApplication.instance().quit()
