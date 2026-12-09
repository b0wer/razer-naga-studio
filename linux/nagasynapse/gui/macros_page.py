"""MACROS tab: record, edit and store onboard macros."""

from __future__ import annotations

import copy
import json
from pathlib import Path

from PySide6.QtCore import QLocale, Qt, Signal, QSettings
from PySide6.QtGui import QAction
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QDialog, QDialogButtonBox,
                               QFileDialog, QFrame, QHBoxLayout, QInputDialog, QLabel,
                               QLineEdit, QListWidget, QListWidgetItem, QMenu,
                               QMessageBox, QProgressBar, QPushButton, QSpinBox,
                               QVBoxLayout, QWidget)

from ..hid_usage import CONSUMER_KEYS, KEY_NAMES, MODIFIER_BITS
from ..layout import button_label
from ..macros import MOUSE_BUTTON_NAMES, Macro, MacroEvent, delay, key, text_events
from .controller import Controller
from .plate_view import button_name, GRIDS
from .widgets import KeyCaptureEdit, RecordPad, dim, section

TAP_DELAY = 20
SETTINGS_OK = QSettings.Status.NoError


class KeyDialog(QDialog):
    def __init__(self, parent, title: str, allow_modifiers: bool):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setMinimumWidth(380)
        lay = QVBoxLayout(self)
        lay.addWidget(dim("Щёлкните по полю и нажмите клавишу" +
                          (" или сочетание." if allow_modifiers else ".")))
        self.capture = KeyCaptureEdit()
        lay.addWidget(self.capture)
        lay.addWidget(dim("Или выберите из списка"))
        self.combo = QComboBox()
        self.combo.setMaxVisibleItems(18)
        self.combo.addItem("—", 0)
        for usage, name in sorted(KEY_NAMES.items()):
            self.combo.addItem(name, usage)
        lay.addWidget(self.combo)
        self.allow_modifiers = allow_modifiers
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok |
                                   QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        lay.addWidget(buttons)
        self.combo.activated.connect(
            lambda _i: self.capture.set_combo(0, self.combo.currentData() or 0))
        self.capture.captured.connect(
            lambda _m, u: self.combo.setCurrentIndex(max(0, self.combo.findData(u))))
        self.capture.setFocus()

    def result_combo(self) -> tuple[int, int]:
        mods = self.capture.modifiers if self.allow_modifiers else 0
        return mods, self.capture.usage


class MacrosPage(QWidget):
    assignRequested = Signal(int)
    refreshRequested = Signal()
    draftsChanged = Signal()

    def __init__(self, ctl: Controller):
        super().__init__()
        self.ctl = ctl
        self.online = False
        self.hardware_refs = {}
        self.hardware_note = ""
        self.settings = QSettings("nagasynapse", "nagasynapse")
        self.drafts = {}
        try:
            records = json.loads(self.settings.value("macros/drafts", "[]"))
        except (TypeError, ValueError):
            records = []
        for record in records if isinstance(records, list) else ():
            try:
                entry = Macro.from_json(record)
            except (KeyError, TypeError, ValueError, OverflowError):
                continue
            if isinstance(entry.id, int) and entry.id < 0:
                self.drafts[entry.id] = entry
        self.macro: Macro | None = None
        self.saved_json: dict | None = None
        self._last_ts: float | None = None

        root = QHBoxLayout(self)
        root.setContentsMargins(18, 14, 18, 14)
        root.setSpacing(14)

        # ------------------------------------------------ left: macro list
        left = QFrame()
        left.setObjectName("Panel")
        left.setFixedWidth(274)
        ll = QVBoxLayout(left)
        ll.setContentsMargins(14, 14, 14, 14)
        ll.setSpacing(8)
        ll.addWidget(section("Макросы"))
        self.source_note = dim("")
        ll.addWidget(self.source_note)
        self.refresh_btn = QPushButton()
        self.refresh_btn.clicked.connect(self.refreshRequested)
        ll.addWidget(self.refresh_btn)
        self.list = QListWidget()
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.list.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.list.setMinimumHeight(110)
        ll.addWidget(self.list, 1)
        row = QHBoxLayout()
        self.new_btn = QPushButton("Новый")
        self.new_btn.setObjectName("Primary")
        self.dup_btn = QPushButton("Копия")
        self.del_btn = QPushButton("Удалить")
        self.del_btn.setObjectName("Danger")
        for b in (self.new_btn, self.dup_btn, self.del_btn):
            row.addWidget(b)
        ll.addLayout(row)
        row = QHBoxLayout()
        self.import_btn = QPushButton("Импорт…")
        self.export_btn = QPushButton("Экспорт…")
        row.addWidget(self.import_btn)
        row.addWidget(self.export_btn)
        ll.addLayout(row)
        ll.addSpacing(8)
        self.mem_title = section("Память мыши")
        ll.addWidget(self.mem_title)
        self.mem_bar = QProgressBar()
        self.mem_bar.setTextVisible(False)
        self.mem_bar.setFixedHeight(8)
        ll.addWidget(self.mem_bar)
        self.mem_label = dim("", wrap=True)
        ll.addWidget(self.mem_label)
        self.compact_btn = QPushButton("Освободить место")
        self.compact_btn.setToolTip("Освободить место, оставшееся после удаления и изменения макросов")
        ll.addWidget(self.compact_btn)
        root.addWidget(left)

        # ------------------------------------------------ right: editor
        right = QFrame()
        right.setObjectName("Panel")
        rl = QVBoxLayout(right)
        rl.setContentsMargins(14, 14, 14, 14)
        rl.setSpacing(10)
        head = QHBoxLayout()
        self.name = QLineEdit()
        self.name.setPlaceholderText("Название макроса")
        self.name.setMaxLength(48)
        self.name.setStyleSheet("font-size: 13pt; font-weight: 700;")
        head.addWidget(self.name, 1)
        self.id_label = dim("", wrap=False)
        head.addWidget(self.id_label)
        rl.addLayout(head)

        rec = QHBoxLayout()
        self.record_btn = QPushButton("●  Запись")
        self.record_btn.setObjectName("Record")
        self.record_btn.setCheckable(True)
        self.record_btn.setMinimumWidth(96)
        rec.addWidget(self.record_btn)
        rec.addSpacing(10)
        rec.addWidget(QLabel("Паузы"))
        self.delay_mode = QComboBox()
        self.delay_mode.addItems(["Как при записи", "Фиксированные", "Без пауз"])
        rec.addWidget(self.delay_mode)
        self.fixed_delay = QSpinBox()
        self.fixed_delay.setRange(1, 65535)
        self.fixed_delay.setValue(50)
        self.fixed_delay.setSuffix(" мс")
        self.fixed_delay.setMaximumWidth(110)
        rec.addWidget(self.fixed_delay)
        rec.addStretch(1)
        rl.addLayout(rec)
        self.pad = RecordPad()
        rl.addWidget(self.pad)

        tools = QHBoxLayout()
        self.insert_btn = QPushButton("Вставить")
        self.insert_btn.setMenu(self._insert_menu())
        self.edit_btn = QPushButton("Изменить")
        self.up_btn = QPushButton("▲")
        self.down_btn = QPushButton("▼")
        self.remove_btn = QPushButton("Удалить")
        self.remove_btn.setToolTip("Удалить выбранные шаги")
        self.up_btn.setToolTip("Переместить выбранные шаги вверх")
        self.down_btn.setToolTip("Переместить выбранные шаги вниз")
        for arrow in (self.up_btn, self.down_btn):
            arrow.setFixedWidth(32)
            arrow.setStyleSheet("padding-left: 0; padding-right: 0;")
        self.clear_btn = QPushButton("Очистить")
        self.clear_btn.setObjectName("Danger")
        for b in (self.insert_btn, self.edit_btn, self.up_btn, self.down_btn,
                  self.remove_btn):
            tools.addWidget(b)
        tools.addStretch(1)
        tools.addWidget(self.clear_btn)
        rl.addLayout(tools)

        self.steps = QListWidget()
        self.steps.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.steps.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.steps.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.steps.setAlternatingRowColors(True)
        rl.addWidget(self.steps, 1)

        self.summary = dim("")
        rl.addWidget(self.summary)
        self.warning = QLabel()
        self.warning.setObjectName("Warning")
        self.warning.setWordWrap(True)
        rl.addWidget(self.warning)
        self.usage_label = dim("")
        rl.addWidget(self.usage_label)

        bottom = QHBoxLayout()
        bottom.addStretch(1)
        self.assign_btn = QPushButton("Назначить кнопке…")
        self.assign_btn.clicked.connect(lambda: self.assignRequested.emit(self.macro.id))
        bottom.addWidget(self.assign_btn)
        self.revert_btn = QPushButton("Отменить")
        self.save_btn = QPushButton("Записать в мышь")
        self.save_btn.setObjectName("Primary")
        bottom.addWidget(self.revert_btn)
        bottom.addWidget(self.save_btn)
        rl.addLayout(bottom)
        root.addWidget(right, 1)
        self.editor = right

        # ------------------------------------------------ wiring
        self.list.currentItemChanged.connect(self._list_selected)
        self.new_btn.clicked.connect(self.new_macro)
        self.dup_btn.clicked.connect(self._duplicate)
        self.del_btn.clicked.connect(self._delete)
        self.import_btn.clicked.connect(self._import)
        self.export_btn.clicked.connect(self._export)
        self.compact_btn.clicked.connect(self._compact)
        self.record_btn.toggled.connect(self._toggle_record)
        self.pad.recorded.connect(self._recorded)
        self.delay_mode.currentIndexChanged.connect(
            lambda i: self.fixed_delay.setVisible(i == 1))
        self.fixed_delay.setVisible(False)
        self.edit_btn.clicked.connect(self._edit_step)
        self.steps.itemDoubleClicked.connect(lambda _i: self._edit_step())
        self.up_btn.clicked.connect(lambda: self._move(-1))
        self.down_btn.clicked.connect(lambda: self._move(1))
        self.remove_btn.clicked.connect(self._remove)
        self.clear_btn.clicked.connect(self._clear)
        self.save_btn.clicked.connect(self._save)
        self.revert_btn.clicked.connect(self._revert)
        self.name.textEdited.connect(lambda _t: self._changed(rebuild=False))
        ctl.macrosChanged.connect(self.sync_catalogue)
        ctl.flashChanged.connect(self._update_memory)
        ctl.profileLoaded.connect(lambda _s: self._update_summary())
        self.set_connection(False)
        self._set_editor_enabled(False)

    # ---------------------------------------------------------------- list
    def set_connection(self, online):
        if not online and self.online and self.macro and (self.macro.id or 0) > 0:
            # A different mouse can reuse the same hardware ID.
            if self._dirty():
                self.macro.id = None
                self.saved_json = None
            else:
                self.macro = self.saved_json = None
                self.steps.clear()
                self.name.clear()
                self.id_label.clear()
                self._set_editor_enabled(False)
        self.online = online
        margin = 18 if online else 0
        self.layout().setContentsMargins(margin, 14, margin, 14)
        self.hardware_refs = {}
        self.hardware_note = ""
        self.record_btn.setChecked(False)
        self.refresh_btn.setText("Прочитать память мыши" if online else "Найти назначения на мыши")
        self.save_btn.setText("Записать в мышь" if online else "Сохранить черновик")
        self.compact_btn.setVisible(online)
        self.mem_bar.setVisible(online)
        self.mem_title.setVisible(online)
        self.mem_label.setVisible(online)
        self.refresh_list()
        self._update_summary()

    def persist_drafts(self, drafts):
        key = "macros/drafts"
        before = self.settings.value(key, "[]")
        self.settings.setValue(key, json.dumps([m.to_json() for m in drafts.values()], ensure_ascii=False))
        self.settings.sync()
        if self.settings.status() != SETTINGS_OK:
            self.settings.setValue(key, before)
            QMessageBox.warning(self, "Черновики макросов", "Не удалось сохранить черновики на этом компьютере.")
            return False
        self.drafts = drafts
        self.draftsChanged.emit()
        return True

    def entries(self):
        return {**(self.ctl.macros if self.online else {}), **self.drafts}

    def show_hardware_refs(self, bindings, target, *, pending=False, failed=False, unread=0):
        self.hardware_refs = {}
        for slot, action in bindings.items():
            if action.macro_id is not None:
                group = next(title for title, rows in GRIDS.items() if any(slot in row for row in rows))
                self.hardware_refs.setdefault(action.macro_id, []).append(f"{group} · {button_name(slot)}")
        if pending:
            self.hardware_note = f"Читаем назначения профиля {target}…"
        elif failed:
            self.hardware_note = f"Не удалось обновить назначения профиля {target}."
        elif unread:
            self.hardware_note = f"Профиль {target} · не прочитано назначений: {unread}."
        elif self.hardware_refs:
            self.hardware_note = f"Профиль {target} · основной слой."
        else:
            self.hardware_note = f"В основном слое профиля {target} аппаратные макросы не назначены."
        self.refresh_list()

    def refresh_list(self) -> None:
        current = self.macro.id if self.macro else None
        self.list.blockSignals(True)
        self.list.clear()
        for mid, m in sorted(self.entries().items(), key=lambda item: (item[0] < 0, item[1].name.casefold())):
            item = QListWidgetItem(m.name + (" · черновик" if mid < 0 else " · в мыши"))
            duration = QLocale().toString(m.duration_ms() / 1000, "f", 2)
            item.setToolTip(f"{m.name}\nШагов {len(m.events)} · {duration} с")
            item.setData(Qt.ItemDataRole.UserRole, mid)
            self.list.addItem(item)
            if mid == current:
                self.list.setCurrentItem(item)
        if self.online:
            for mid in sorted(self.ctl.unreadable_macros):
                entry = QListWidgetItem(f"Макрос №{mid} · шаги недоступны")
                entry.setFlags(Qt.ItemFlag.ItemIsEnabled)
                self.list.addItem(entry)
            note = "Макросы из памяти мыши и черновики этого компьютера."
            if self.ctl.macro_error:
                note = "Не удалось прочитать список. Нажмите «Прочитать память мыши», чтобы повторить."
                self.source_note.setToolTip(self.ctl.macro_error)
            else:
                self.source_note.setToolTip("")
        else:
            for mid, targets in sorted(self.hardware_refs.items()):
                detail = targets[0] if len(targets) == 1 else f"кнопок: {len(targets)}"
                entry = QListWidgetItem(f"Макрос №{mid} · {detail}")
                entry.setToolTip("\n".join(targets))
                entry.setFlags(Qt.ItemFlag.ItemIsEnabled)
                self.list.addItem(entry)
            note = "Bluetooth показывает назначения. Названия и шаги макросов доступны по USB или HyperSpeed."
            if self.hardware_note:
                note += "\n" + self.hardware_note
            self.source_note.setToolTip("")
        self.source_note.setText(note)
        self.list.blockSignals(False)
        if not self.list.count() and self.macro is None and not self.hardware_note:
            self.list.addItem(QListWidgetItem("Нажмите «Новый», чтобы создать макрос"))
            self.list.item(0).setFlags(Qt.ItemFlag.NoItemFlags)
        has_sel = self.macro is not None and self.macro.id is not None
        self.dup_btn.setEnabled(has_sel)
        self.del_btn.setEnabled(has_sel)
        self.assign_btn.setVisible(bool(self.macro))
        self._update_memory()

    def sync_catalogue(self):
        if (self.online and self.macro and self.macro.id is not None and self.macro.id >= 0
                and not self._dirty() and not self.ctl.macro_error):
            stored = self.ctl.macros.get(self.macro.id)
            if stored is None:
                self.macro = self.saved_json = None
                self.name.clear()
                self.id_label.clear()
                self.steps.clear()
                self._set_editor_enabled(False)
            elif stored.to_json() != self.saved_json:
                self._load(copy.deepcopy(stored))
                return
        self.refresh_list()
        self._update_summary()

    def _update_memory(self) -> None:
        f = self.ctl.flash
        if not self.online or not f:
            self.mem_label.setText("")
            return
        self.mem_bar.setRange(0, f.total)
        self.mem_bar.setValue(f.used + f.recycled)
        used = QLocale().toString(f.used / 1024, "f", 1)
        total = QLocale().toString(f.total / 1024, "f", 0)
        text = f"Занято {used} из {total} КиБ"
        if f.recycled:
            recycled = QLocale().toString(f.recycled / 1024, "f", 1)
            text += f" · Можно освободить {recycled} КиБ"
        self.mem_label.setText(text)
        self.compact_btn.setEnabled(f.recycled > 0)

    def _dirty(self) -> bool:
        if self.macro is None:
            return False
        if self.saved_json is None:
            return bool(self.macro.events)
        return self.macro.to_json() != self.saved_json

    def _confirm_discard(self) -> bool:
        if not self._dirty():
            return True
        answer = QMessageBox.question(
            self, "Несохранённый макрос", "Отменить изменения макроса?",
            QMessageBox.StandardButton.Discard | QMessageBox.StandardButton.Cancel)
        return answer == QMessageBox.StandardButton.Discard

    def _list_selected(self, item, previous) -> None:
        if item is None or item.data(Qt.ItemDataRole.UserRole) is None:
            return
        mid = item.data(Qt.ItemDataRole.UserRole)
        if self.macro is not None and mid == self.macro.id:
            return
        if not self._confirm_discard():
            self.list.blockSignals(True)
            self.list.setCurrentItem(previous)
            self.list.blockSignals(False)
            return
        self.open_macro(mid)

    def open_macro(self, macro_id: int) -> None:
        macro = self.entries().get(macro_id)
        if macro is None:
            return
        self._load(copy.deepcopy(macro))
        for i in range(self.list.count()):
            if self.list.item(i).data(Qt.ItemDataRole.UserRole) == macro_id:
                self.list.blockSignals(True)
                self.list.setCurrentRow(i)
                self.list.blockSignals(False)

    def new_macro(self) -> None:
        if not self._confirm_discard():
            return
        n = len(self.entries()) + 1
        names = {m.name for m in self.entries().values()}
        while f"Макрос {n}" in names:
            n += 1
        self._load(Macro(name=f"Макрос {n}"), saved=False)
        self.list.clearSelection()
        self.name.setFocus()
        self.name.selectAll()

    def _load(self, macro: Macro, saved: bool = True) -> None:
        self.record_btn.setChecked(False)
        self.macro = macro
        self.saved_json = macro.to_json() if saved else None
        self.name.setText(macro.name)
        self.id_label.setText(f"№ {macro.id}" if (macro.id or 0) > 0 else "Черновик")
        self._set_editor_enabled(True)
        self._rebuild_steps()
        self.refresh_list()

    def _set_editor_enabled(self, on: bool) -> None:
        for w in self.editor.findChildren(QWidget):
            w.setEnabled(on)
        if not on:
            self.summary.setText("Выберите макрос слева или нажмите «Новый».")
            self.summary.setEnabled(True)
            self.usage_label.clear()
            self.warning.hide()

    # --------------------------------------------------------------- steps
    def _rebuild_steps(self, select: list[int] | None = None) -> None:
        self.steps.clear()
        if self.macro is None:
            return
        for i, ev in enumerate(self.macro.events):
            item = QListWidgetItem(f"{i + 1:>3}.   {ev.describe()}")
            if ev.type == "delay":
                item.setForeground(Qt.GlobalColor.gray)
            self.steps.addItem(item)
        for row in select or []:
            if 0 <= row < self.steps.count():
                self.steps.item(row).setSelected(True)
                self.steps.setCurrentRow(row)
        if select is None and self.steps.count():
            self.steps.scrollToBottom()
        self._update_summary()

    def _update_summary(self) -> None:
        available = bool(self.macro and self.macro.id is not None and not self._dirty() and
                         (self.online and self.macro.id > 0 or
                          not self.online and self.macro.id < 0 and self.macro.button_shortcut()))
        self.assign_btn.setEnabled(available)
        self.assign_btn.setText("Назначить кнопке…" if self.online else "Назначить сочетание…")
        self.assign_btn.setToolTip("Для последовательности с паузами подключите кабель или приёмник." if not self.online else "")
        if self.macro is None:
            return
        m = self.macro
        try:
            size = len(m.encode())
        except (ValueError, KeyError):
            size = 0
        duration = QLocale().toString(m.duration_ms() / 1000, "f", 2)
        self.summary.setText(f"Шагов {len(m.events)} · {duration} с · {size} байт")
        stuck = m.stuck_keys()
        self.warning.setText("К концу макроса остались нажатыми клавиши " + ", ".join(stuck)
                             if stuck else "")
        self.warning.setVisible(bool(stuck))
        if self.online and (m.id or 0) > 0:
            uses = self.ctl.macro_usage(m.id)
            if uses:
                parts = [f"{self.ctl.profile_title(s)} › {button_label(b)}"
                         f"{' (Hypershift)' if l else ''}" for s, b, l in uses]
                self.usage_label.setText("Назначения · " + "; ".join(parts))
            else:
                self.usage_label.setText("Чтобы связать макрос с кнопкой, нажмите «Назначить кнопке…».")
        else:
            self.usage_label.setText("")

    def _changed(self, rebuild: bool = True, select: list[int] | None = None) -> None:
        if self.macro is None:
            return
        self.macro.name = self.name.text().strip() or "Макрос"
        if rebuild:
            self._rebuild_steps(select)
        else:
            self._update_summary()

    def _insert_at(self) -> int:
        rows = sorted(i.row() for i in self.steps.selectedIndexes())
        return rows[-1] + 1 if rows else len(self.macro.events)

    def _insert(self, events: list[MacroEvent]) -> None:
        if self.macro is None:
            return
        pos = self._insert_at()
        self.macro.events[pos:pos] = events
        self._changed(select=list(range(pos, pos + len(events))))

    def _insert_menu(self) -> QMenu:
        menu = QMenu(self)

        def add(text, fn, parent=menu):
            act = QAction(text, parent)
            act.triggered.connect(fn)
            parent.addAction(act)

        add("Нажатие клавиши…", lambda: self._insert_key("tap"))
        add("Нажать клавишу…", lambda: self._insert_key("down"))
        add("Отпустить клавишу…", lambda: self._insert_key("up"))
        add("Ввести текст…", self._insert_text)
        menu.addSeparator()
        for title, mode in (("Клик мыши", "tap"), ("Нажать кнопку мыши", "down"),
                            ("Отпустить кнопку мыши", "up")):
            sub = menu.addMenu(title)
            for code, name in MOUSE_BUTTON_NAMES.items():
                add(name, lambda _=False, c=code, m=mode: self._insert_mouse(c, m), sub)
        add("Прокрутка вверх", lambda: self._insert([MacroEvent("wheel", 1)]))
        add("Прокрутка вниз", lambda: self._insert([MacroEvent("wheel", -1)]))
        menu.addSeparator()
        add("Пауза…", self._insert_delay)
        sub = menu.addMenu("Мультимедиа")
        for usage, name in CONSUMER_KEYS:
            add(name, lambda _=False, u=usage: self._insert(
                [MacroEvent("media", u, True), delay(TAP_DELAY), MacroEvent("media", u, False)]),
                sub)
        return menu

    def _insert_key(self, mode: str) -> None:
        dlg = KeyDialog(self, {"tap": "Нажатие клавиши", "down": "Нажать клавишу", "up": "Отпустить клавишу"}[mode],
                        allow_modifiers=mode == "tap")
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        mods, usage = dlg.result_combo()
        if not usage:
            return
        if mode == "down":
            self._insert([key(usage, True)])
        elif mode == "up":
            self._insert([key(usage, False)])
        else:
            mod_keys = [u for u, bit in MODIFIER_BITS.items() if mods & bit]
            events = [key(u, True) for u in mod_keys]
            events += [key(usage, True), delay(TAP_DELAY), key(usage, False)]
            events += [key(u, False) for u in reversed(mod_keys)]
            self._insert(events)

    def _insert_text(self) -> None:
        text, ok = QInputDialog.getMultiLineText(
            self, "Ввод текста", "Текст в американской раскладке")
        if ok and text:
            try:
                self._insert(text_events(text, key_delay=10))
            except ValueError as exc:
                QMessageBox.warning(self, "Ввод текста", str(exc))

    def _insert_mouse(self, code: str, mode: str) -> None:
        if mode == "tap":
            self._insert([MacroEvent("mouse", code, True), delay(TAP_DELAY),
                          MacroEvent("mouse", code, False)])
        else:
            self._insert([MacroEvent("mouse", code, mode == "down")])

    def _insert_delay(self) -> None:
        ms, ok = QInputDialog.getInt(self, "Пауза", "Длительность в миллисекундах", 50, 1, 600000)
        if ok:
            self._insert([delay(ms)])

    def _edit_step(self) -> None:
        if self.macro is None:
            return
        row = self.steps.currentRow()
        if row < 0:
            return
        ev = self.macro.events[row]
        if ev.type == "delay":
            ms, ok = QInputDialog.getInt(self, "Пауза", "Длительность в миллисекундах",
                                         int(ev.code), 0, 600000)
            if ok:
                ev.code = ms
        elif ev.type == "key":
            dlg = KeyDialog(self, "Изменить клавишу", allow_modifiers=False)
            dlg.capture.set_combo(0, int(ev.code))
            if dlg.exec() == QDialog.DialogCode.Accepted and dlg.result_combo()[1]:
                ev.code = dlg.result_combo()[1]
        elif ev.type == "mouse":
            names = list(MOUSE_BUTTON_NAMES.values())
            codes = list(MOUSE_BUTTON_NAMES)
            choice, ok = QInputDialog.getItem(self, "Кнопка мыши", "Кнопка", names,
                                              codes.index(ev.code), False)
            if ok:
                ev.code = codes[names.index(choice)]
        elif ev.type == "wheel":
            ticks, ok = QInputDialog.getInt(self, "Прокрутка", "Шаги (+ вверх, − вниз)",
                                            int(ev.code), -127, 127)
            if ok and ticks:
                ev.code = ticks
        elif ev.type == "media":
            names = [n for _u, n in CONSUMER_KEYS]
            usages = [u for u, _n in CONSUMER_KEYS]
            current = usages.index(ev.code) if ev.code in usages else 0
            choice, ok = QInputDialog.getItem(self, "Мультимедиа", "Клавиша", names,
                                              current, False)
            if ok:
                ev.code = usages[names.index(choice)]
        self._changed(select=[row])

    def _move(self, direction: int) -> None:
        if self.macro is None:
            return
        rows = sorted({i.row() for i in self.steps.selectedIndexes()})
        if not rows:
            return
        events = self.macro.events
        if direction < 0 and rows[0] == 0 or direction > 0 and rows[-1] == len(events) - 1:
            return
        order = rows if direction < 0 else list(reversed(rows))
        for r in order:
            events[r], events[r + direction] = events[r + direction], events[r]
        self._changed(select=[r + direction for r in rows])

    def _remove(self) -> None:
        if self.macro is None:
            return
        rows = sorted({i.row() for i in self.steps.selectedIndexes()}, reverse=True)
        for r in rows:
            del self.macro.events[r]
        self._changed(select=[min(rows[-1], len(self.macro.events) - 1)] if rows else None)

    def _clear(self) -> None:
        if self.macro and self.macro.events and QMessageBox.question(
                self, "Очистка макроса", "Удалить все шаги макроса?") == \
                QMessageBox.StandardButton.Yes:
            self.macro.events.clear()
            self._changed()

    # ------------------------------------------------------------ recording
    def _toggle_record(self, on: bool) -> None:
        if on and self.macro is None:
            self.new_macro()
        self.pad.set_recording(on)
        self.record_btn.setText("■  Стоп" if on else "●  Запись")
        self._last_ts = None

    def _recorded(self, type_: str, code, down: bool, ts: float) -> None:
        if self.macro is None:
            return
        events = []
        if self._last_ts is not None:
            mode = self.delay_mode.currentIndex()
            if mode == 0:
                ms = round((ts - self._last_ts) * 1000)
                if ms > 0:
                    events.append(delay(ms))
            elif mode == 1:
                events.append(delay(self.fixed_delay.value()))
        self._last_ts = ts
        if type_ == "wheel":
            events.append(MacroEvent("wheel", int(code)))
        else:
            events.append(MacroEvent(type_, code, down))
        self.macro.events.extend(events)
        self._changed()

    # ---------------------------------------------------------------- save
    def _save(self) -> None:
        if self.macro is None:
            return
        self.record_btn.setChecked(False)
        self.macro.name = self.name.text().strip() or "Макрос"
        try:
            if not self.macro.encode():
                raise ValueError("Добавьте хотя бы один шаг, который выполняет действие или добавляет паузу.")
        except (ValueError, KeyError) as exc:
            QMessageBox.warning(self, "Запись макроса", str(exc))
            return
        macro = copy.deepcopy(self.macro)

        if not self.online:
            if macro.id is None or macro.id >= 0:
                macro.id = min(self.drafts, default=0) - 1
            if self.persist_drafts({**self.drafts, macro.id: macro}):
                self._load(copy.deepcopy(macro))
            return
        draft_id = macro.id if (macro.id or 0) < 0 else None
        if draft_id is not None:
            macro.id = None

        def saved(mid):
            if draft_id is not None:
                self.persist_drafts({mid: draft for mid, draft in self.drafts.items() if mid != draft_id})
            self._load(copy.deepcopy(self.ctl.macros[mid]))

        self.ctl.save_macro(macro, then=saved)

    def _revert(self) -> None:
        if self.macro is None:
            return
        if self.macro.id is not None and self.macro.id in self.entries():
            self._load(copy.deepcopy(self.entries()[self.macro.id]))
        else:
            self.macro.events.clear()
            self._changed()

    def _duplicate(self) -> None:
        if self.macro is None or not self._confirm_discard():
            return
        dup = copy.deepcopy(self.macro)
        dup.id = None
        dup.name = f"{self.macro.name} (копия)"
        self._load(dup, saved=False)
        self.list.clearSelection()

    def _delete(self) -> None:
        if self.macro is None or self.macro.id is None:
            return
        uses = self.ctl.macro_usage(self.macro.id)
        if self.macro.id < 0:
            if QMessageBox.question(self, "Удаление черновика", f"Удалить «{self.macro.name}» с компьютера?") != QMessageBox.StandardButton.Yes:
                return
            if not self.persist_drafts({mid: draft for mid, draft in self.drafts.items() if mid != self.macro.id}):
                return
            self.macro = self.saved_json = None
            self.steps.clear()
            self.name.clear()
            self.id_label.clear()
            self._set_editor_enabled(False)
            self.refresh_list()
            return
        msg = f"Удалить «{self.macro.name}» из памяти мыши?"
        msg += ("\n\nКнопкам с этим макросом вернутся заводские назначения."
                if uses or len(self.ctl.profiles) < len(self.ctl.enabled) else "")
        if QMessageBox.question(self, "Удаление макроса", msg) != QMessageBox.StandardButton.Yes:
            return
        mid = self.macro.id
        self.macro = None
        self.saved_json = None
        self.steps.clear()
        self.name.clear()
        self.id_label.setText("")
        self._set_editor_enabled(False)
        self.ctl.delete_macro(mid)

    def _import(self) -> None:
        if not self._confirm_discard():
            return
        path, _ = QFileDialog.getOpenFileName(self, "Импорт макроса", str(Path.home()),
                                              "Макрос (*.json)")
        if not path:
            return
        try:
            obj = json.loads(Path(path).read_text())
            macro = Macro.from_json(obj)
        except (OSError, ValueError, KeyError, TypeError, OverflowError) as exc:
            QMessageBox.warning(self, "Импорт макроса", f"Не удалось прочитать {path}:\n{exc}")
            return
        macro.id = None
        self._load(macro, saved=False)
        self.list.clearSelection()

    def _export(self) -> None:
        if self.macro is None:
            return
        safe = "".join(c if c.isalnum() or c in "-_ " else "_" for c in self.macro.name)
        path, _ = QFileDialog.getSaveFileName(self, "Экспорт макроса",
                                              str(Path.home() / f"{safe}.json"),
                                              "Макрос (*.json)")
        if path:
            obj = {"format": "nagasynapse-macro", "version": 1, **self.macro.to_json()}
            try:
                Path(path).write_text(json.dumps(obj, indent=2), encoding="utf-8")
            except OSError as exc:
                QMessageBox.warning(self, "Экспорт макроса", f"Не удалось записать {path}.\n{exc}")

    def _compact(self) -> None:
        if QMessageBox.question(
                self, "Освобождение памяти",
                "Освободить место после удаления или изменения макросов?\n\n"
                "Программа создаст резервную копию макросов, затем очистит память и восстановит их. "
                "Во время операции оставьте мышь подключённой.") == QMessageBox.StandardButton.Yes:
            self.ctl.compact_flash()

    def has_unsaved_changes(self) -> bool:
        return self._dirty()
