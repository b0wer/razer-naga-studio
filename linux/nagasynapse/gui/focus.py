"""Track the focused window on KDE Plasma, through a KWin script.

Wayland has no standard way for an application to see which window has focus,
so a small KWin script (assets/kwin-focus.js) reports it over D-Bus. It is
loaded when watching starts and unloaded when it stops.
"""

from __future__ import annotations

from importlib import resources

from PySide6.QtCore import ClassInfo, QObject, Signal, Slot
from PySide6.QtDBus import QDBusConnection, QDBusInterface, QDBusMessage

from ..software_profiles import WindowInfo

SERVICE = "com.arimil.NagaSynapse"
PATH = "/Focus"
INTERFACE = "com.arimil.NagaSynapse.Focus"
SCRIPT_NAME = "nagasynapse-focus"


@ClassInfo({"D-Bus Interface": INTERFACE})
class _Receiver(QObject):
    """The D-Bus object the KWin script calls."""

    def __init__(self, watcher: "FocusWatcher"):
        super().__init__()
        self.watcher = watcher

    @Slot(str, str, str, str, int)
    def WindowActivated(self, caption: str, resource_class: str, resource_name: str,
                        desktop_file: str, pid: int) -> None:
        self.watcher.windowActivated.emit(
            WindowInfo.from_kwin(caption, resource_class, resource_name, desktop_file, pid))


class FocusWatcher(QObject):
    windowActivated = Signal(object)    # WindowInfo (all empty: no window has focus)

    def __init__(self):
        super().__init__()
        self.bus = QDBusConnection.sessionBus()
        self.receiver = _Receiver(self)
        self.running = False
        self.problem = ""                   # why watching isn't possible

    def _kwin(self, path: str = "/Scripting",
              interface: str = "org.kde.kwin.Scripting") -> QDBusInterface:
        return QDBusInterface("org.kde.KWin", path, interface, self.bus)

    def start(self) -> bool:
        if self.running:
            return True
        if not self.bus.isConnected():
            self.problem = "Сеанс D-Bus недоступен."
            return False
        kwin = self._kwin()
        if not kwin.isValid():
            self.problem = "Для автоматического переключения профилей нужна KDE Plasma (KWin)."
            return False
        if not self.bus.registerService(SERVICE):
            self.problem = "Другая копия Naga Studio уже отслеживает активное окно."
            return False
        self.bus.registerObject(PATH, self.receiver,
                                QDBusConnection.RegisterOption.ExportAllSlots)
        # A copy left behind by a crash would still call us; replace it.
        if self._value(kwin.call("isScriptLoaded", SCRIPT_NAME)):
            kwin.call("unloadScript", SCRIPT_NAME)
        script = resources.files("nagasynapse") / "assets" / "kwin-focus.js"
        reply = kwin.call("loadScript", str(script), SCRIPT_NAME)
        script_id = self._value(reply)
        if reply.type() == QDBusMessage.MessageType.ErrorMessage or script_id is None \
                or script_id < 0:
            self.problem = f"KWin не загрузил сценарий отслеживания окна ({reply.errorMessage() or script_id})."
            self._unregister()
            return False
        self._kwin(f"/Scripting/Script{script_id}", "org.kde.kwin.Script").call("run")
        self.running = True
        self.problem = ""
        return True

    def stop(self) -> None:
        if not self.running:
            return
        self._kwin().call("unloadScript", SCRIPT_NAME)
        self._unregister()
        self.running = False

    def _unregister(self) -> None:
        self.bus.unregisterObject(PATH)
        self.bus.unregisterService(SERVICE)

    @staticmethod
    def _value(reply: QDBusMessage):
        args = reply.arguments()
        return args[0] if args else None
