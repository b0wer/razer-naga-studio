"""PROFILES tab: the five onboard profile slots, and software profiles."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QCheckBox, QFileDialog, QFrame, QGridLayout, QHBoxLayout,
                               QInputDialog, QLabel, QMenu, QMessageBox, QPushButton,
                               QScrollArea, QVBoxLayout, QWidget)

from ..actions import PROFILE_COLORS
from ..layout import PROFILE_COLOR_HEX, PROFILE_SLOTS
from . import theme
from .apps_dialog import AppLinkDialog
from .controller import Controller
from .widgets import ElidedLabel, dim, section


def ask_name(parent, title: str, default: str) -> str | None:
    name, ok = QInputDialog.getText(parent, title, "Название профиля", text=default)
    name = name.strip()
    return name if ok and name else None


class SlotCard(QFrame):
    def __init__(self, page: "ProfilesPage", slot: int):
        super().__init__()
        self.page = page
        self.slot = slot
        self.setObjectName("Card")
        self.setMinimumHeight(170)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 14, 16, 14)
        head = QHBoxLayout()
        dot = QLabel("●")
        dot.setStyleSheet(f"color: {PROFILE_COLOR_HEX[slot]}; font-size: 14pt;")
        head.addWidget(dot)
        head.addWidget(section(f"Ячейка {slot} · {PROFILE_COLORS[slot]}"))
        head.addStretch(1)
        self.badge = QLabel()
        head.addWidget(self.badge)
        lay.addLayout(head)
        self.name = ElidedLabel()
        self.name.setObjectName("PanelTitle")
        lay.addWidget(self.name)
        self.detail = dim("")
        lay.addWidget(self.detail)
        lay.addStretch(1)
        self.buttons = QHBoxLayout()
        lay.addLayout(self.buttons)
        self.edit_btn = QPushButton("Настроить")
        self.edit_btn.setObjectName("Primary")
        self.activate_btn = QPushButton("Активировать")
        self.more_btn = QPushButton("Действия")
        self.create_btn = QPushButton("Создать профиль")
        self.create_btn.setObjectName("Primary")
        self.import_btn = QPushButton("Импорт…")
        for b in (self.edit_btn, self.activate_btn, self.more_btn, self.create_btn,
                  self.import_btn):
            self.buttons.addWidget(b)
        self.buttons.addStretch(1)
        self.edit_btn.clicked.connect(lambda: page.editRequested.emit(slot))
        self.activate_btn.clicked.connect(lambda: page.ctl.activate_profile(slot))
        self.create_btn.clicked.connect(lambda: page.create(slot))
        self.import_btn.clicked.connect(lambda: page.import_into(slot))
        menu = QMenu(self)
        menu.addAction("Переименовать…", lambda: page.rename(slot))
        self.copy_menu = menu.addMenu("Копировать в")
        menu.addAction("Экспорт…", lambda: page.export(slot))
        menu.addAction("Заменить из файла…", lambda: page.import_into(slot))
        menu.addSeparator()
        menu.addAction("Сбросить назначения кнопок", lambda: page.reset(slot))
        menu.addAction("Удалить профиль", lambda: page.delete(slot))
        self.more_btn.setMenu(menu)

    def refresh(self) -> None:
        ctl = self.page.ctl
        enabled = self.slot in ctl.enabled
        active = enabled and ctl.active == self.slot
        self.setProperty("active", active)
        self.style().unpolish(self)
        self.style().polish(self)
        if enabled:
            self.name.setText(ctl.profile_title(self.slot))
            self.badge.setText("АКТИВЕН" if active else "")
            self.badge.setObjectName("Accent")
            self.badge.style().unpolish(self.badge)
            self.badge.style().polish(self.badge)
            editing = self.slot == ctl.current_slot
            if active and ctl.in_use_software is not None:
                state = "Активен в памяти мыши. Сейчас действует профиль компьютера. "
            else:
                state = "Действует сейчас. " if active else "В памяти мыши. "
            self.detail.setText(state + ("Открыт для настройки." if editing else ""))
        else:
            self.name.setText("Свободная ячейка")
            self.badge.setText("")
            self.detail.setText("Создайте профиль или импортируйте его из файла.")
        for w in (self.edit_btn, self.activate_btn, self.more_btn):
            w.setVisible(enabled)
        # The active slot can be activated again to leave a software profile.
        self.activate_btn.setEnabled(not active or ctl.in_use_software is not None)
        for w in (self.create_btn, self.import_btn):
            w.setVisible(not enabled)
        self.copy_menu.clear()
        for other in PROFILE_SLOTS:
            if other != self.slot:
                label = f"Ячейка {other} ({PROFILE_COLORS[other]})"
                if other in ctl.enabled:
                    label += f" · заменит {ctl.profile_title(other)}"
                self.copy_menu.addAction(label, lambda o=other: self.page.duplicate(self.slot, o))


class SoftwareCard(QFrame):
    def __init__(self, page: "ProfilesPage", sid: int):
        super().__init__()
        ctl = page.ctl
        profile = ctl.software.get(sid)
        in_use = ctl.in_use_software == sid
        self.setObjectName("Card")
        self.setProperty("active", in_use)
        self.setMinimumHeight(150)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 14, 16, 14)
        head = QHBoxLayout()
        dot = QLabel("●")
        dot.setStyleSheet(f"color: {theme.SOFTWARE}; font-size: 14pt;")
        head.addWidget(dot)
        head.addWidget(section("На компьютере"))
        head.addStretch(1)
        badge = QLabel("ДЕЙСТВУЕТ" if in_use else "")
        badge.setObjectName("Accent")
        head.addWidget(badge)
        lay.addLayout(head)
        name = ElidedLabel(ctl.profile_title(sid))
        name.setObjectName("PanelTitle")
        lay.addWidget(name)
        apps = ", ".join(profile.apps)
        lay.addWidget(dim((f"Приложения: {apps}." if apps else "Приложения не привязаны.")
                          + (" Открыт для настройки." if sid == ctl.current_slot else "")))
        lay.addStretch(1)
        buttons = QGridLayout()
        edit = QPushButton("Настроить")
        edit.setObjectName("Primary")
        use = QPushButton("Включить")
        use.setEnabled(not in_use)
        use.setToolTip("Загрузить профиль до переключения в другое приложение")
        link = QPushButton("Приложения…")
        more = QPushButton("Действия")
        for i, button in enumerate((edit, use, link, more)):
            buttons.addWidget(button, i // 2, i % 2)
        for col in range(2):
            buttons.setColumnStretch(col, 1)
        lay.addLayout(buttons)
        edit.clicked.connect(lambda: page.editRequested.emit(sid))
        use.clicked.connect(lambda: ctl.activate_profile(sid))
        link.clicked.connect(lambda: page.link_apps(sid))
        menu = QMenu(self)
        menu.addAction("Переименовать…", lambda: page.rename_software(sid))
        menu.addAction("Скопировать", lambda: page.create_software(copy_from=sid))
        menu.addAction("Экспорт…", lambda: page.export(sid))
        menu.addSeparator()
        menu.addAction("Сбросить назначения кнопок", lambda: page.reset(sid))
        menu.addAction("Удалить профиль", lambda: page.delete_software(sid))
        more.setMenu(menu)


class ProfilesPage(QWidget):
    editRequested = Signal(int)

    def __init__(self, ctl: Controller):
        super().__init__()
        self.ctl = ctl
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        outer.addWidget(scroll)
        content = QWidget()
        scroll.setWidget(content)
        root = QVBoxLayout(content)
        root.setContentsMargins(18, 14, 18, 14)
        root.setSpacing(14)
        head = QHBoxLayout()
        col = QVBoxLayout()
        col.addWidget(section("Профили в памяти мыши"))
        col.addWidget(dim("В памяти мыши помещается до пяти профилей. Кнопка снизу переключает их, "
                          "а цвет индикатора показывает активный профиль."))
        head.addLayout(col, 1)
        self.backup_btn = QPushButton("Резервная копия…")
        head.addWidget(self.backup_btn, 0, Qt.AlignmentFlag.AlignTop)
        root.addLayout(head)
        grid = QGridLayout()
        grid.setSpacing(14)
        self.cards = []
        for i, slot in enumerate(PROFILE_SLOTS):
            card = SlotCard(self, slot)
            grid.addWidget(card, i // 2, i % 2)
            self.cards.append(card)
        for col in range(2):
            grid.setColumnStretch(col, 1)
        root.addLayout(grid)

        root.addSpacing(16)
        head = QHBoxLayout()
        col = QVBoxLayout()
        col.addWidget(section("Профили на компьютере"))
        col.addWidget(dim("Эти профили хранятся на компьютере и загружаются в мышь на время работы. "
                          "В KDE Plasma их можно привязать к приложениям и переключать автоматически, "
                          "пока запущена Naga Studio."))
        head.addLayout(col, 1)
        self.import_soft_btn = QPushButton("Импорт…")
        head.addWidget(self.import_soft_btn, 0, Qt.AlignmentFlag.AlignTop)
        self.new_soft_btn = QPushButton("Новый профиль компьютера")
        self.new_soft_btn.setObjectName("Primary")
        head.addWidget(self.new_soft_btn, 0, Qt.AlignmentFlag.AlignTop)
        root.addLayout(head)
        row = QHBoxLayout()
        self.auto = QCheckBox("Переключать профиль вместе с активным приложением")
        row.addWidget(self.auto)
        row.addSpacing(16)
        self.focus_label = ElidedLabel()
        self.focus_label.setObjectName("Dim")
        row.addWidget(self.focus_label, 1)
        root.addLayout(row)
        self.soft_grid = QGridLayout()
        self.soft_grid.setSpacing(14)
        for col in range(2):
            self.soft_grid.setColumnStretch(col, 1)
        root.addLayout(self.soft_grid)
        self.soft_empty = dim("Пока нет профилей компьютера.")
        root.addWidget(self.soft_empty)
        root.addStretch(1)
        self.soft_cards: list[SoftwareCard] = []

        self.backup_btn.clicked.connect(self.backup)
        self.new_soft_btn.clicked.connect(lambda: self.create_software())
        self.import_soft_btn.clicked.connect(self.import_software)
        self.auto.toggled.connect(ctl.set_auto_switch)
        ctl.profilesChanged.connect(self.refresh)
        ctl.currentSlotChanged.connect(lambda _s: self.refresh())
        ctl.focusChanged.connect(self._focus_changed)
        self.refresh()
        self._focus_changed()

    def refresh(self) -> None:
        for card in self.cards:
            card.refresh()
        for card in self.soft_cards:
            card.deleteLater()
        self.soft_cards = [SoftwareCard(self, p.id) for p in self.ctl.software]
        for i, card in enumerate(self.soft_cards):
            self.soft_grid.addWidget(card, i // 2, i % 2)
        self.soft_empty.setVisible(not self.soft_cards)

    def _focus_changed(self) -> None:
        ctl = self.ctl
        self.auto.blockSignals(True)
        self.auto.setChecked(ctl.software.auto_switch)
        self.auto.blockSignals(False)
        self.auto.setEnabled(ctl.watcher.running)
        if not ctl.watcher.running:
            text = ctl.watcher.problem
        elif ctl.focus is None:
            text = "Нет активного приложения."
        else:
            match = ctl.software.match(ctl.focus)
            text = (f"Последнее активное приложение · {ctl.focus.label or ctl.focus.caption}"
                    + (f" → {ctl.profile_title(match.id)}" if match else ""))
        self.focus_label.setText(text)

    # --------------------------------------------------- software profiles
    def create_software(self, copy_from: int | None = None) -> None:
        if copy_from is None:
            sources = [(f"Копия {self.ctl.profile_title(s)} · ячейка {s}", s)
                       for s in self.ctl.enabled]
            sources += [(f"Копия {self.ctl.profile_title(p.id)}", p.id)
                        for p in self.ctl.software]
            options = ["Заводские настройки"] + [label for label, _ in sources]
            choice, ok = QInputDialog.getItem(self, "Новый профиль компьютера", "Исходный профиль",
                                              options, 0, False)
            if not ok:
                return
            idx = options.index(choice)
            copy_from = sources[idx - 1][1] if idx > 0 else None
            default = "Новый профиль"
        else:
            default = f"{self.ctl.profile_title(copy_from)} (копия)"
        name = ask_name(self, "Новый профиль компьютера", default)
        if name:
            self.ctl.create_software(name, copy_from)

    def rename_software(self, sid: int) -> None:
        name = ask_name(self, "Переименовать профиль", self.ctl.profile_title(sid))
        if name:
            self.ctl.rename_software(sid, name)

    def delete_software(self, sid: int) -> None:
        if QMessageBox.question(self, "Удалить профиль",
                                f"Удалить профиль компьютера {self.ctl.profile_title(sid)}?") \
                == QMessageBox.StandardButton.Yes:
            self.ctl.delete_software(sid)

    def link_apps(self, sid: int) -> None:
        dialog = AppLinkDialog(self.ctl, sid, self)
        if dialog.exec():
            self.ctl.set_software_apps(sid, dialog.patterns())

    def import_software(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Импорт профиля", str(Path.home()),
                                              "Профиль Naga (*.json)")
        if path:
            self.ctl.import_software(path)

    def create(self, slot: int) -> None:
        options = ["Заводские настройки"] + [
            f"Копия {self.ctl.profile_title(s)} · ячейка {s}" for s in self.ctl.enabled]
        choice, ok = QInputDialog.getItem(self, "Создать профиль", "Исходный профиль", options, 0,
                                          False)
        if not ok:
            return
        name = ask_name(self, "Создать профиль", f"Профиль {slot}")
        if not name:
            return
        idx = options.index(choice)
        copy_from = self.ctl.enabled[idx - 1] if idx > 0 else None
        self.ctl.create_profile(slot, name, copy_from)

    def rename(self, slot: int) -> None:
        name = ask_name(self, "Переименовать профиль", self.ctl.profile_title(slot))
        if name:
            self.ctl.rename_profile(slot, name)

    def duplicate(self, src: int, dst: int) -> None:
        if dst in self.ctl.enabled and QMessageBox.question(
                self, "Копирование профиля",
                f"Заменить профиль «{self.ctl.profile_title(dst)}» в ячейке {dst} копией "
                f"{self.ctl.profile_title(src)}?") != QMessageBox.StandardButton.Yes:
            return
        name = ask_name(self, "Копирование профиля", f"{self.ctl.profile_title(src)} (копия)")
        if not name:
            return
        if dst in self.ctl.enabled:
            def work(dev):
                data = dev.read_profile(src, progress=self.ctl.report_progress)
                data.name = name
                dev.write_profile(dst, data, progress=self.ctl.report_progress)

            def done(_):
                self.ctl.profiles.pop(dst, None)
                self.ctl.names[dst] = name
                self.ctl.onboard_written(dst)
                self.ctl.refresh_profiles(lambda: self.ctl.set_current_slot(dst))

            self.ctl.run(work, done)
        else:
            self.ctl.create_profile(dst, name, copy_from=src)

    def reset(self, slot: int) -> None:
        if QMessageBox.question(self, "Заводские настройки",
                                f"Восстановить заводские назначения кнопок профиля {self.ctl.profile_title(slot)} "
                                "?") == QMessageBox.StandardButton.Yes:
            self.ctl.reset_profile(slot)

    def delete(self, slot: int) -> None:
        if len(self.ctl.enabled) <= 1:
            QMessageBox.information(self, "Удалить профиль",
                                    "В памяти мыши должен остаться хотя бы один профиль.")
            return
        if QMessageBox.question(self, "Удалить профиль",
                                f"Удалить {self.ctl.profile_title(slot)} из памяти мыши?") \
                == QMessageBox.StandardButton.Yes:
            self.ctl.delete_profile(slot)

    def export(self, slot: int) -> None:
        safe = "".join(c if c.isalnum() or c in "-_ " else "_"
                       for c in self.ctl.profile_title(slot))
        path, _ = QFileDialog.getSaveFileName(
            self, "Экспорт профиля", str(Path.home() / f"{safe}.nagaprofile.json"),
            "Профиль Naga (*.json)")
        if path:
            self.ctl.export_profile(slot, path)

    def import_into(self, slot: int) -> None:
        if slot in self.ctl.enabled and QMessageBox.question(
                self, "Импорт профиля",
                f"Заменить {self.ctl.profile_title(slot)} профилем из файла?") \
                != QMessageBox.StandardButton.Yes:
            return
        path, _ = QFileDialog.getOpenFileName(self, "Импорт профиля", str(Path.home()),
                                              "Профиль Naga (*.json)")
        if path:
            self.ctl.import_profile(slot, path)

    def backup(self) -> None:
        path, _ = QFileDialog.getSaveFileName(
            self, "Резервная копия профилей и макросов",
            str(Path.home() / "naga-v2-pro-backup.json"), "Резервная копия (*.json)")
        if path:
            self.ctl.backup_all(path)
