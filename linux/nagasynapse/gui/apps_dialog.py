"""Choose the applications a software profile is used for."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QComboBox, QDialog, QDialogButtonBox, QHBoxLayout,
                               QLineEdit, QListWidget, QListWidgetItem, QPushButton,
                               QVBoxLayout)

from .controller import Controller
from .widgets import dim


class AppLinkDialog(QDialog):
    def __init__(self, ctl: Controller, sid: int, parent=None):
        super().__init__(parent)
        self.ctl = ctl
        self.setWindowTitle(f"Приложения профиля {ctl.profile_title(sid)}")
        self.setMinimumWidth(560)
        lay = QVBoxLayout(self)
        lay.addWidget(dim(
            "Профиль действует, пока активно одно из указанных приложений. "
            "Поиск идёт по файлу запуска, классу окна и имени программы без учёта регистра. "
            "Символы * и ? задают шаблон, например "
            "steam_app_*. Префикс title: ищет по заголовку окна, "
            "например title:*YouTube*. При нескольких совпадениях "
            "применяется первый профиль из списка."))

        self.list = QListWidget()
        for pattern in ctl.software.get(sid).apps:
            self._add_item(pattern)
        lay.addWidget(self.list, 1)

        row = QHBoxLayout()
        self.recent = QComboBox()
        self.recent.setMinimumWidth(320)
        row.addWidget(self.recent, 1)
        self.add_recent = QPushButton("Добавить")
        row.addWidget(self.add_recent)
        lay.addLayout(row)

        row = QHBoxLayout()
        self.pattern = QLineEdit()
        self.pattern.setPlaceholderText("Имя или шаблон, например firefox или *.exe")
        row.addWidget(self.pattern, 1)
        self.add_pattern = QPushButton("Добавить")
        row.addWidget(self.add_pattern)
        self.remove = QPushButton("Удалить")
        row.addWidget(self.remove)
        lay.addLayout(row)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok
                                   | QDialogButtonBox.StandardButton.Cancel)
        lay.addWidget(buttons)

        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        self.add_recent.clicked.connect(
            lambda: self._add_item(self.recent.currentData() or ""))
        self.add_pattern.clicked.connect(self._add_typed)
        self.pattern.returnPressed.connect(self._add_typed)
        self.remove.clicked.connect(
            lambda: [self.list.takeItem(self.list.row(i)) for i in self.list.selectedItems()])
        ctl.focusChanged.connect(self._fill_recent)
        self._fill_recent()

    def _fill_recent(self) -> None:
        current = self.recent.currentData()
        self.recent.clear()
        if not self.ctl.recent_windows:
            self.recent.addItem(self.ctl.watcher.problem or
                                "Откройте приложение, чтобы оно появилось здесь", None)
        for window in self.ctl.recent_windows:
            caption = window.caption if len(window.caption) <= 60 else window.caption[:59] + "…"
            self.recent.addItem(f"{window.label} — {caption}" if caption else window.label,
                                window.label)
            self.recent.setItemData(self.recent.count() - 1,
                                    "Имя для сопоставления ·" + ", ".join(window.names()),
                                    Qt.ItemDataRole.ToolTipRole)
        index = self.recent.findData(current)
        self.recent.setCurrentIndex(max(0, index))
        self.add_recent.setEnabled(bool(self.ctl.recent_windows))

    def _add_typed(self) -> None:
        self._add_item(self.pattern.text())
        self.pattern.clear()

    def _add_item(self, pattern: str) -> None:
        pattern = pattern.strip()
        if not pattern or pattern in self.patterns():
            return
        item = QListWidgetItem(pattern)
        item.setFlags(item.flags() | Qt.ItemFlag.ItemIsEditable)
        self.list.addItem(item)

    def patterns(self) -> list[str]:
        out = []
        for i in range(self.list.count()):
            text = self.list.item(i).text().strip()
            if text and text not in out:
                out.append(text)
        return out

    def done(self, result: int) -> None:
        self.ctl.focusChanged.disconnect(self._fill_recent)
        super().done(result)
