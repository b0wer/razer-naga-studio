"""Application state + device access on a background thread."""

from __future__ import annotations

import os
import traceback
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Callable

from PySide6.QtCore import QObject, QSocketNotifier, QTimer, Signal

from .. import layout
from ..actions import Action
from ..device import (DEFAULT_DPI_STAGES, LAYERS, DeviceInfo, FlashUsage, NagaDevice,
                      ProfileData, decode_profile_package)
from ..layout import PLATE_BY_VALUE, default_action, use_model
from ..macros import Macro
from ..software_profiles import SoftwareProfiles, WindowInfo, is_software
from ..transport import (DeviceDisconnected, DeviceNotFound, RazerError,
                         find_event_interface)
from .focus import FocusWatcher


_PLATE_UNCHANGED = object()   # poll results for the side plate
_PLATE_QUERY_FAILED = object()
PLATE_QUERY_MAX_FAILURES = 3
RECENT_WINDOWS = 15
SWITCH_DELAY_MS = 250         # let alt-tab settle before switching profiles


def _window_key(window: WindowInfo | None) -> tuple:
    return (window.pid, window.resource_class) if window else ()


class _Bridge(QObject):
    done = Signal(object, object, object, bool)  # callback, result, error, quiet
    progress = Signal(str, float)


class Controller(QObject):
    connectionChanged = Signal(bool, str)
    infoChanged = Signal()
    profilesChanged = Signal()
    profileLoaded = Signal(int)
    bindingChanged = Signal(int, int, int)      # slot, button, layer
    performanceChanged = Signal(int)
    macrosChanged = Signal()
    flashChanged = Signal()
    busyChanged = Signal(bool)
    progress = Signal(str, float)
    status = Signal(str)
    error = Signal(str)
    currentSlotChanged = Signal(int)
    plateChanged = Signal(object)   # "side2" / "side6" / "side12", or None
    focusChanged = Signal()         # focused window, recent windows, watcher state

    def __init__(self, device_path: str | None = None):
        super().__init__()
        import sys
        if sys.platform == "darwin":
            from ..mac_usb import prepare_hid
            prepare_hid()
        self.auto_detection = False
        self.device_path = device_path
        self.dev: NagaDevice | None = None
        self.info: DeviceInfo | None = None
        self.enabled: list[int] = []
        self.active: int = 1
        self.names: dict[int, str] = {}
        self.profiles: dict[int, ProfileData] = {}
        self.macros: dict[int, Macro] = {}
        self.unreadable_macros: list[int] = []
        self.macro_error: str | None = None
        self.flash: FlashUsage | None = None
        self.power: tuple[int, int] | None = None   # idle seconds, low battery %
        self.current_slot: int = 1
        self.plate: str | None = None        # attached side plate, if the mouse reports it
        self.plate_supported = False         # the mouse reports its plate (query or events)
        self._plate_query = False            # poll 00:b9
        self._plate_query_failures = 0
        self._plate_seq = 0                  # bumped by every plate event
        self._event_fd = -1
        self._event_notifier: QSocketNotifier | None = None
        self._pending = 0
        self._connecting = False
        self._closing = False
        self._opening_device: NagaDevice | None = None

        # Software profiles (ids from SOFTWARE_BASE up). current_slot can be one.
        self.software = SoftwareProfiles()
        try:
            self.software.load()
        except (OSError, ValueError) as exc:
            QTimer.singleShot(0, lambda msg=str(exc): self.error.emit(msg))
        self.in_use_software: int | None = None  # loaded into the mouse's slot 0
        self._wanted: int | None = None          # what the last queued switch loads
        self._manual_for: tuple | None = None    # window a profile was picked by hand for
        self.focus: WindowInfo | None = None     # the focused window (other than ours)
        self.recent_windows: list[WindowInfo] = []
        self.watcher = FocusWatcher()
        self.watcher.windowActivated.connect(self._window_activated)
        self._switch = QTimer(self)
        self._switch.setSingleShot(True)
        self._switch.setInterval(SWITCH_DELAY_MS)
        self._switch.timeout.connect(self._follow_focus)

        self._pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="naga")
        self._bridge = _Bridge()
        self._bridge.done.connect(self._dispatch)
        self._bridge.progress.connect(self.progress)

        self._reconnect = QTimer(self)
        self._reconnect.setInterval(2000)
        self._reconnect.timeout.connect(self.connect_device)
        self._battery = QTimer(self)
        self._battery.setInterval(3000)
        self._battery.timeout.connect(self._poll)
        self._ticks = 0
        self._poll_failures = 0

    # ----------------------------------------------------------- plumbing
    @property
    def connected(self) -> bool:
        return self.dev is not None

    @property
    def busy(self) -> bool:
        return self._pending > 0

    def report_progress(self, msg: str, frac: float) -> None:
        """Thread-safe progress callback for long device operations."""
        self._bridge.progress.emit(msg, frac)

    def run(self, fn: Callable[[NagaDevice], Any],
            on_done: Callable[[Any], None] | None = None,
            on_error: Callable[[Exception], None] | None = None,
            needs_device: bool = True, quiet: bool = False) -> None:
        """Run fn(device) on the worker thread; callbacks run on the GUI thread.

        quiet jobs (background polling) don't mark the app as busy."""
        if self._closing:
            return
        if needs_device and self.dev is None:
            if not quiet:
                self.error.emit("Мышь не подключена.")
            return
        if not quiet:
            self._pending += 1
            if self._pending == 1:
                self.busyChanged.emit(True)
        dev = self.dev

        def job():
            try:
                result = fn(dev)
            except Exception as exc:  # noqa: BLE001 - forwarded to the UI
                if not isinstance(exc, RazerError):
                    traceback.print_exc()
                self._bridge.done.emit(None, None, (on_error, exc), quiet)
            else:
                self._bridge.done.emit(on_done, result, None, quiet)

        self._pool.submit(job)

    def _dispatch(self, callback, result, err, quiet) -> None:
        if self._closing:
            return
        if not quiet:
            self._pending -= 1
            if self._pending == 0:
                self.busyChanged.emit(False)
        if err is not None:
            on_error, exc = err
            if isinstance(exc, DeviceDisconnected):
                self._lost_device(str(exc))
                return
            if on_error:
                on_error(exc)
            else:
                self.error.emit(str(exc))
            return
        if callback:
            callback(result)

    def shutdown(self) -> None:
        if self._closing:
            return
        self._closing = True
        self.watcher.stop()
        self._switch.stop()
        self._stop_events()
        self._reconnect.stop()
        self._battery.stop()
        self._pool.shutdown(wait=True)
        # The worker may have opened a handle while its GUI callback was queued.
        if self._opening_device is not None:
            self._opening_device.close()
            self._opening_device = None
        if self.dev:
            if self._wanted is not None or self.in_use_software is not None:
                # Leave the mouse on its onboard profile. The worker has
                # stopped, so this can run here.
                try:
                    self.dev.restore_direct()
                except (RazerError, OSError):
                    pass
            self.dev.close()
            self.dev = None

    # --------------------------------------------------------- connection
    def connect_device(self, detected_path=None) -> None:
        if self._closing or self.dev is not None or self._connecting:
            return
        self._connecting = True
        path = self.device_path or detected_path

        def work(_):
            dev = NagaDevice.open(path)
            try:
                info = dev.device_info()
                enabled = dev.profiles()
                active = dev.active_profile()
                names = {slot: dev.profile_name(slot) or "" for slot in enabled}
                catalogue = self._read_macro_catalogue(dev)
                try:
                    flash = dev.flash_usage()
                except DeviceDisconnected:
                    raise
                except RazerError:
                    flash = None
                try:
                    power = (dev.idle_time(), dev.low_battery_threshold())
                except RazerError:
                    power = None
                try:
                    plate = (True, dev.side_plate())
                except RazerError:
                    plate = (False, None)
            except Exception:
                dev.close()
                raise
            self._opening_device = dev
            return dev, info, enabled, active, names, catalogue, flash, power, plate

        def done(result):
            self._opening_device = None
            self._connecting = False
            (self.dev, self.info, self.enabled, self.active, self.names,
             catalogue, self.flash, self.power, plate) = result
            self.macros, self.unreadable_macros, self.macro_error = catalogue
            # Switch the shared button tables here, on the GUI thread that reads them.
            use_model(self.dev.model.key)
            self.plate_supported, self.plate = plate
            self._plate_query = self.plate_supported
            self._plate_query_failures = 0
            self._reconnect.stop()
            self._poll_failures = 0
            self._battery.start()
            self.profiles.clear()
            self.in_use_software = self._wanted = None
            if is_software(self.current_slot) and self.current_slot in self.software:
                pass
            elif self.active in self.enabled:
                self.current_slot = self.active
            else:
                self.current_slot = self.enabled[0] if self.enabled else 1
            self.connectionChanged.emit(True, "")
            self.infoChanged.emit()
            self.profilesChanged.emit()
            self.macrosChanged.emit()
            self.flashChanged.emit()
            self.plateChanged.emit(self.plate)
            self._watch_events()
            self.currentSlotChanged.emit(self.current_slot)
            self.load_profile(self.current_slot)
            self._connected_follow()

        def failed(exc):
            self._connecting = False
            msg = str(exc)
            if isinstance(exc, PermissionError) or "Permission" in msg:
                msg = ("Нет доступа к мыши. Установите правило udev "
                       "из руководства и переподключите мышь.")
            elif not isinstance(exc, DeviceNotFound):
                msg = f"Нет связи с мышью. {msg}"
            self.connectionChanged.emit(False, msg)
            if not self.auto_detection and not self._reconnect.isActive():
                self._reconnect.start()

        self.run(work, done, failed, needs_device=False, quiet=True)

    def _lost_device(self, msg: str) -> None:
        if self.dev is None:
            return
        dev, self.dev = self.dev, None

        def close():
            try:
                dev.close()
            except OSError:
                pass

        # Close on the worker thread so it cannot race an in-flight command.
        self._pool.submit(close)
        self._stop_events()
        self.profiles.clear()
        self.in_use_software = self._wanted = None
        self._battery.stop()
        self.connectionChanged.emit(False, msg or "Мышь отключена.")
        if not self.auto_detection:
            self._reconnect.start()

    # ------------------------------------------------- mouse notifications
    def _watch_events(self) -> None:
        """Listen for the mouse's own notifications, so a side-plate swap
        shows at once instead of on the next poll."""
        self._stop_events()
        path = find_event_interface(self.dev.hid) if self.dev else None
        if not path:
            return
        try:
            self._event_fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_CLOEXEC)
        except OSError:
            return
        self._event_notifier = QSocketNotifier(self._event_fd, QSocketNotifier.Type.Read, self)
        self._event_notifier.activated.connect(self._read_events)

    def _stop_events(self) -> None:
        if self._event_notifier is not None:
            self._event_notifier.setEnabled(False)
            self._event_notifier.deleteLater()
            self._event_notifier = None
        if self._event_fd >= 0:
            os.close(self._event_fd)
            self._event_fd = -1

    def _read_events(self, *_args) -> None:
        while self._event_fd >= 0:
            try:
                data = os.read(self._event_fd, 64)
            except BlockingIOError:
                return
            except OSError:  # unplugged; the command channel notices too
                self._stop_events()
                return
            if len(data) >= 3 and data[0] == 0x05 and data[1] == 0x0E:
                plate = PLATE_BY_VALUE.get(data[2])
                self.plate_supported = True
                self._plate_seq += 1  # newer than any poll already in flight
                if plate != self.plate:
                    self.plate = plate
                    self.plateChanged.emit(plate)

    def _poll(self) -> None:
        """Track changes made on the mouse itself (profile button, side plate,
        battery)."""
        if not self.dev or self.busy:
            return
        self._ticks += 1
        with_battery = self._ticks % 20 == 0
        with_plate = self._plate_query
        seq = self._plate_seq
        software = self.in_use_software

        def work(dev):
            intact = dev.direct_intact() if software is not None else True
            active = dev.active_profile()
            battery = dev.battery() if with_battery else None
            plate = _PLATE_UNCHANGED
            if with_plate:
                # A failing plate query must not cost this tick's other updates.
                try:
                    plate = dev.side_plate()
                except RazerError:
                    plate = _PLATE_QUERY_FAILED
            return intact, active, battery, plate

        def done(result):
            self._poll_failures = 0
            intact, active, battery, plate = result
            if active != self.active:
                self.active = active
                if self.in_use_software is not None:
                    # Switched on the mouse (profile button): that reloads
                    # slot 0. Keep the choice while this window has focus.
                    self.in_use_software = self._wanted = None
                    self._manual_for = _window_key(self.focus)
                    self.status.emit(f"Мышь переключилась на «{self.profile_title(active)}»")
                self.profilesChanged.emit()
            elif not intact and software is not None and \
                    self.in_use_software == self._wanted == software:
                # The mouse reloaded slot 0 from flash by itself (e.g. after
                # sleeping); load the software profile again.
                self.use_software(software, quiet=True)
            if plate is _PLATE_QUERY_FAILED:
                self._plate_query_failures += 1
                if self._plate_query_failures >= PLATE_QUERY_MAX_FAILURES:
                    self._plate_query = False  # stop asking; plate events still work
            elif plate is not _PLATE_UNCHANGED:
                self._plate_query_failures = 0
                # Skip the result if a plate event arrived while this poll ran.
                if seq == self._plate_seq and plate != self.plate:
                    self.plate = plate
                    self.plateChanged.emit(plate)
            if battery and self.info:
                self.info.battery, self.info.charging = battery
                self.infoChanged.emit()

        def failed(exc):
            if self.dev and self.dev.hid.pid in (0x0090, 0x00a8):
                self._poll_failures += 1
                if self._poll_failures >= 2:
                    self._lost_device("Приёмник подключён. Ожидание ответа мыши…")
        self.run(work, done, failed, quiet=True)

    # ----------------------------------------------------------- profiles
    def profile_title(self, slot: int) -> str:
        if is_software(slot):
            profile = self.software.get(slot)
            return (profile.data.name if profile else "") or "Профиль компьютера"
        return self.names.get(slot) or f"Профиль {slot}"

    def profile_data(self, slot: int) -> ProfileData | None:
        """A loaded onboard profile, or a software profile."""
        if is_software(slot):
            profile = self.software.get(slot)
            return profile.data if profile else None
        return self.profiles.get(slot)

    @property
    def in_use(self) -> int:
        """The profile the mouse runs: a software profile, or the active slot."""
        return self.in_use_software if self.in_use_software is not None else self.active

    def set_current_slot(self, slot: int) -> None:
        if is_software(slot) and slot not in self.software:
            return
        if slot == self.current_slot and self.profile_data(slot) is not None:
            return
        self.current_slot = slot
        self.currentSlotChanged.emit(slot)
        if self.profile_data(slot) is None:
            self.load_profile(slot)
        else:
            self.profileLoaded.emit(slot)

    def load_profile(self, slot: int) -> None:
        if is_software(slot):
            self.profileLoaded.emit(slot)
            return

        def work(dev):
            return dev.read_profile(slot, progress=self.report_progress)

        def done(data: ProfileData):
            data.name = self.names.get(slot, data.name)
            self.profiles[slot] = data
            self.profileLoaded.emit(slot)

        self.run(work, done)

    def refresh_profiles(self, then: Callable[[], None] | None = None) -> None:
        def work(dev):
            enabled = dev.profiles()
            return enabled, dev.active_profile(), \
                {s: dev.profile_name(s) or "" for s in enabled}, dev.flash_usage()

        def done(result):
            self.enabled, self.active, self.names, self.flash = result
            for slot in list(self.profiles):
                if slot not in self.enabled:
                    del self.profiles[slot]
            self.profilesChanged.emit()
            self.flashChanged.emit()
            if not is_software(self.current_slot) and \
                    self.current_slot not in self.enabled and self.enabled:
                self.set_current_slot(self.active if self.active in self.enabled
                                      else self.enabled[0])
            if then:
                then()

        self.run(work, done)

    def activate_profile(self, slot: int) -> None:
        """Switch the mouse to a profile by hand. While the same window keeps
        focus, automatic switching leaves it alone."""
        self._manual_for = _window_key(self.focus)
        if is_software(slot):
            self.use_software(slot)
            return

        def work(dev):
            if dev.active_profile() == slot:
                dev.restore_direct()  # leave a software profile
            else:
                dev.set_active_profile(slot)
            return dev.active_profile()

        def done(active):
            self.active = active
            self.in_use_software = self._wanted = None
            self.profilesChanged.emit()
            self.status.emit(f"Активирован профиль «{self.profile_title(slot)}»")

        self._wanted = None
        self.run(work, done)

    def onboard_written(self, slot: int) -> None:
        """The mouse copies writes to the active profile into slot 0; put the
        software profile in use back."""
        if slot == self.active and self._wanted is not None:
            self.use_software(self._wanted, quiet=True)

    def create_profile(self, slot: int, name: str, copy_from: int | None = None) -> None:
        def work(dev):
            dev.create_profile(slot)
            if copy_from:
                src = dev.read_profile(copy_from, progress=self.report_progress)
                src.name = name
                dev.write_profile(slot, src, progress=self.report_progress)
            else:
                dev.init_profile(slot, progress=self.report_progress)
                if name:
                    dev.set_profile_name(slot, name)

        def done(_):
            self.profiles.pop(slot, None)
            self.status.emit(f"Создан профиль «{name or f'Профиль {slot}'}»")
            self.refresh_profiles(lambda: self.set_current_slot(slot))

        self.run(work, done)

    def delete_profile(self, slot: int) -> None:
        def work(dev):
            dev.delete_profile(slot)

        def done(_):
            self.profiles.pop(slot, None)
            self.status.emit(f"Удалён профиль №{slot}")
            self.refresh_profiles()

        self.run(work, done)

    def rename_profile(self, slot: int, name: str) -> None:
        def work(dev):
            dev.set_profile_name(slot, name)
            return dev.flash_usage()

        def done(flash):
            self.names[slot] = name
            if slot in self.profiles:
                self.profiles[slot].name = name
            self.flash = flash
            self.profilesChanged.emit()
            self.flashChanged.emit()
            self.status.emit(f"Профиль №{slot} переименован в «{name}»")

        self.run(work, done)

    def reset_profile(self, slot: int) -> None:
        def work(dev):
            dev.reset_profile_bindings(slot, progress=self.report_progress)

        def done(_):
            self.status.emit(f"Восстановлены кнопки профиля «{self.profile_title(slot)}»")
            self.onboard_written(slot)
            self.load_profile(slot)

        if is_software(slot):
            data = self.software.get(slot).data
            data.bindings = {(b.id, layer): default_action(b.id)
                             for b in layout.BUTTONS for layer in LAYERS}
            if self._save_software():
                if self._wanted == slot:
                    self.use_software(slot, quiet=True)
                self.status.emit(f"Восстановлены кнопки профиля «{self.profile_title(slot)}»")
                self.profileLoaded.emit(slot)
            return
        self.run(work, done)

    def write_profile_data(self, slot: int, data: ProfileData,
                           macro_map: dict[int, int] | None = None,
                           then: Callable[[], None] | None = None) -> None:
        def work(dev):
            dev.write_profile(slot, data, progress=self.report_progress,
                              macro_map=macro_map)

        def done(_):
            self.profiles.pop(slot, None)
            if data.name:
                self.names[slot] = data.name
            self.onboard_written(slot)
            self.refresh_profiles(lambda: (self.load_profile(slot), then and then()))

        self.run(work, done)

    # ----------------------------------------------------------- bindings
    def set_binding(self, slot: int, button: int, layer: int, action: Action) -> None:
        if is_software(slot):
            bindings = self.software.get(slot).data.bindings
            key = (button, layer)
            before = bindings.get(key)
            bindings[key] = action
            if self._save_software():
                if self._wanted == slot:
                    self.run(lambda dev: dev.set_binding(0, button, layer, action), quiet=True)
                self.bindingChanged.emit(slot, button, layer)
                self.status.emit("Сохранено в профиле компьютера")
            elif before is None:
                bindings.pop(key)
            else:
                bindings[key] = before
            return

        def work(dev):
            dev.set_binding(slot, button, layer, action)
            return dev.get_binding(slot, button, layer)

        def done(stored: Action):
            if slot in self.profiles:
                self.profiles[slot].bindings[(button, layer)] = stored
            self.bindingChanged.emit(slot, button, layer)
            if not stored.same_as(action):
                self.error.emit("Мышь вернула другое назначение. В редакторе показано прочитанное значение.")
                return
            self.status.emit("Записано в память мыши и проверено")
            self.onboard_written(slot)

        self.run(work, done)

    # -------------------------------------------------------- performance
    def set_dpi_stages(self, slot: int, stages: list[tuple[int, int]], active: int) -> None:
        if is_software(slot):
            data = self.software.get(slot).data
            before = data.dpi_stages, data.dpi_active
            data.dpi_stages, data.dpi_active = list(stages), max(1, min(active, len(stages)))
            if self._save_software():
                if self._wanted == slot:
                    self.run(lambda dev: dev.set_dpi_stages(0, stages, active), quiet=True)
                self.performanceChanged.emit(slot)
                self.status.emit("Чувствительность сохранена в профиле компьютера")
            else:
                data.dpi_stages, data.dpi_active = before
            return

        def work(dev):
            dev.set_dpi_stages(slot, stages, active)
            return dev.get_dpi_stages(slot)

        def done(result):
            if slot in self.profiles:
                self.profiles[slot].dpi_stages, self.profiles[slot].dpi_active = result
            self.performanceChanged.emit(slot)
            self.status.emit("Чувствительность сохранена")
            self.onboard_written(slot)

        self.run(work, done)

    def set_lift_off(self, slot: int, value: int) -> None:
        def work(dev):
            dev.set_lift_off(slot, value)
            return dev.lift_off(slot)

        def done(stored):
            if slot in self.profiles:
                self.profiles[slot].lift_off = stored
            self.performanceChanged.emit(slot)
            self.status.emit("Высота отрыва сохранена")

        self.run(work, done)

    def set_polling(self, slot: int, interval: int) -> None:
        def work(dev):
            dev.set_polling_interval(slot, interval)
            return dev.get_polling_interval(slot)

        def done(value):
            if slot in self.profiles:
                self.profiles[slot].polling_interval = value
            self.performanceChanged.emit(slot)
            self.status.emit("Частота опроса сохранена")

        self.run(work, done)

    def set_power(self, idle_seconds: int, low_battery: int) -> None:
        def work(dev):
            dev.set_idle_time(idle_seconds)
            dev.set_low_battery_threshold(low_battery)
            return dev.idle_time(), dev.low_battery_threshold()

        def done(power):
            self.power = power
            self.status.emit("Настройки питания сохранены")

        self.run(work, done)

    # ------------------------------------------------------------- macros
    @staticmethod
    def _read_macro_catalogue(dev):
        try:
            macros, unreadable = dev.macro_catalogue()
            return macros, unreadable, None
        except DeviceDisconnected:
            raise
        except RazerError as exc:
            return {}, [], str(exc)

    def refresh_macros(self) -> None:
        def done(result):
            macros, unreadable, self.macro_error = result
            if self.macro_error is None:
                self.macros, self.unreadable_macros = macros, unreadable
            self.macrosChanged.emit()

        self.run(self._read_macro_catalogue, done)

    def macro_names(self) -> dict[int, str]:
        return {mid: m.name for mid, m in self.macros.items()}

    def macro_usage(self, macro_id: int) -> list[tuple[int, int, int]]:
        """(slot, button, layer) of loaded and software profiles that use a macro."""
        uses = []
        profiles = [*self.profiles.items(), *((p.id, p.data) for p in self.software)]
        for slot, data in profiles:
            for (button, layer), action in data.bindings.items():
                if action.macro_id == macro_id:
                    uses.append((slot, button, layer))
        return uses

    def save_macro(self, macro: Macro, then: Callable[[int], None] | None = None) -> None:
        def work(dev):
            mid = dev.write_macro(macro, progress=self.report_progress)
            return mid, dev.read_macro(mid), dev.flash_usage()

        def done(result):
            mid, stored, flash = result
            self.macros[mid] = stored
            self.flash = flash
            self.macrosChanged.emit()
            self.flashChanged.emit()
            self.status.emit(f"Макрос «{stored.name}» записан в мышь")
            if then:
                then(mid)

        self.run(work, done)

    def delete_macro(self, macro_id: int) -> None:
        """Delete a macro and reset every button (in any profile) bound to it."""
        cached = {slot: dict(data.bindings) for slot, data in self.profiles.items()}

        def work(dev):
            changed = []
            for slot in dev.profiles():
                if slot in cached:
                    bindings = cached[slot]
                else:
                    bindings = dev.read_profile(slot, progress=self.report_progress).bindings
                for (button, layer), action in bindings.items():
                    if action.macro_id == macro_id:
                        dev.set_binding(slot, button, layer, default_action(button, dev.model))
                        changed.append((slot, button, layer))
            dev.delete_macro(macro_id)
            return changed, dev.flash_usage()

        def done(result):
            changed, flash = result
            self.macros.pop(macro_id, None)
            self.flash = flash
            for profile in self.software:
                for (button, layer), action in profile.data.bindings.items():
                    if action.macro_id == macro_id:
                        profile.data.bindings[(button, layer)] = default_action(button)
                        changed.append((profile.id, button, layer))
            if any(is_software(slot) for slot, _b, _l in changed):
                self._save_software()
            for slot, button, layer in changed:
                if slot in self.profiles:
                    self.profiles[slot].bindings[(button, layer)] = default_action(button)
                self.bindingChanged.emit(slot, button, layer)
            if self._wanted is not None:
                # slot 0 got the onboard changes, or still uses the macro
                self.use_software(self._wanted, quiet=True)
            self.macrosChanged.emit()
            self.flashChanged.emit()
            self.status.emit("Макрос удалён")

        self.run(work, done)

    def compact_flash(self) -> None:
        def work(dev):
            path = dev.compact_flash(progress=self.report_progress)
            return path, dev.flash_usage()

        def done(result):
            path, self.flash = result
            self.flashChanged.emit()
            self.status.emit(f"Место освобождено. Резервная копия — {path}")

        self.run(work, done)

    # -------------------------------------------------- software profiles
    def _save_software(self) -> bool:
        try:
            self.software.save()
        except OSError as exc:
            self.error.emit(f"Не удалось сохранить профили компьютера. {exc}")
            return False
        return True

    def use_software(self, sid: int | None, quiet: bool = False) -> None:
        """Load a software profile into the mouse (None: go back to the
        active onboard profile). Nothing is written to flash."""
        profile = self.software.get(sid) if sid is not None else None
        if sid is not None and profile is None:
            return
        data = profile.data.copy() if profile else None
        self._wanted = sid

        def work(dev):
            if data is None:
                dev.restore_direct()
            else:
                dev.apply_direct(data)

        def done(_):
            self.in_use_software = sid
            self.profilesChanged.emit()
            self.status.emit(f"Действует профиль {self.profile_title(sid)}" if sid is not None else
                             f"Возвращён профиль {self.profile_title(self.active)}")

        def failed(exc):
            if self._wanted == sid:
                self._wanted = self.in_use_software
            if quiet:
                self.status.emit(f"Не удалось переключить профиль. {exc}")
            else:
                self.error.emit(str(exc))

        self.run(work, done, failed, quiet=quiet)

    def create_software(self, name: str, copy_from: int | None = None) -> None:
        """A new software profile: factory defaults, or a copy of a profile."""
        def add(data: ProfileData) -> None:
            data.name = name
            data.lift_off = None  # slot 0 runs on the onboard profile's settings
            profile = self.software.add(data)
            if self._save_software():
                self.status.emit(f"Создан профиль {name}")
                self.profilesChanged.emit()
                self.set_current_slot(profile.id)
            else:
                self.software.remove(profile.id)

        if copy_from is None:
            add(ProfileData(
                slot=0,
                bindings={(b.id, layer): default_action(b.id)
                          for b in layout.BUTTONS for layer in LAYERS},
                dpi_stages=[(d, d) for d in DEFAULT_DPI_STAGES], dpi_active=3))
        elif is_software(copy_from):
            add(self.software.get(copy_from).data.copy())
        else:
            self.run(lambda dev: dev.read_profile(copy_from, progress=self.report_progress),
                     add)

    def rename_software(self, sid: int, name: str) -> None:
        data = self.software.get(sid).data
        before, data.name = data.name, name
        if self._save_software():
            self.profilesChanged.emit()
            self.status.emit(f"Профиль компьютера переименован в «{name}»")
        else:
            data.name = before

    def delete_software(self, sid: int) -> None:
        title = self.profile_title(sid)
        before = self.software.profiles
        self.software.remove(sid)
        if not self._save_software():
            self.software.profiles = before
            return
        if self._wanted == sid:
            self.use_software(None, quiet=True)
        if self.current_slot == sid:
            self.set_current_slot(self.active)
        self.profilesChanged.emit()
        self.status.emit(f"Удалён профиль {title}")
        self._switch.start()

    def set_software_apps(self, sid: int, apps: list[str]) -> None:
        profile = self.software.get(sid)
        before, profile.apps = profile.apps, apps
        if self._save_software():
            self.profilesChanged.emit()
            self._switch.start()
        else:
            profile.apps = before

    def set_auto_switch(self, on: bool) -> None:
        before = self.software.auto_switch
        self.software.auto_switch = on
        if not self._save_software():
            self.software.auto_switch = before
            self.focusChanged.emit()
            return
        self._manual_for = None
        if on:
            self._follow_focus()
        elif self._wanted is not None:
            self.use_software(None, quiet=True)
        self.focusChanged.emit()

    def import_software(self, path: str) -> None:
        """Import a profile file as a new software profile. Its macros are
        stored on the mouse, which the profile's buttons play them from."""
        import json
        from pathlib import Path

        try:
            data, macros = decode_profile_package(json.loads(Path(path).read_text()))
        except (OSError, ValueError, KeyError, TypeError, OverflowError) as exc:
            self.error.emit(f"Не удалось прочитать {path}. {exc}")
            return

        def work(dev):
            macro_map = dev.import_profile_macros(data, macros, progress=self.report_progress)
            return macro_map, {m.id: dev.read_macro(m.id) for m in macros}, dev.flash_usage()

        def done(result):
            macro_map, new_macros, self.flash = result
            for key, action in data.bindings.items():
                if action.macro_id in macro_map:
                    data.bindings[key] = Action.macro(macro_map[action.macro_id], action.kind,
                                                      action.macro_times)
            data.lift_off = None
            data.name = data.name or Path(path).name.split(".")[0]
            profile = self.software.add(data)
            if not self._save_software():
                self.software.remove(profile.id)
                return
            self.macros.update(new_macros)
            self.macrosChanged.emit()
            self.flashChanged.emit()
            self.profilesChanged.emit()
            self.status.emit(f"Из {Path(path).name} создан профиль компьютера")
            self.set_current_slot(profile.id)

        self.run(work, done)

    # ------------------------------------------------------- focus tracking
    def watch_focus(self) -> None:
        self.watcher.start()
        self.focusChanged.emit()

    def _window_activated(self, window: WindowInfo) -> None:
        if window.pid == os.getpid():
            return  # our own window: keep things as they are while editing
        focus = window if window.names() or window.caption else None
        if _window_key(focus) != _window_key(self.focus):
            self._manual_for = None
        self.focus = focus
        if focus and focus.label:
            self.recent_windows = [focus] + [w for w in self.recent_windows
                                             if w.label != focus.label][:RECENT_WINDOWS - 1]
        self.focusChanged.emit()
        self._switch.start()

    def _follow_focus(self) -> None:
        """Use the software profile linked to the focused application, or the
        onboard profile if there is none."""
        if not self.software.auto_switch or self.dev is None or self._manual_for is not None:
            return
        match = self.software.match(self.focus)
        target = match.id if match else None
        if target != self._wanted:
            self.use_software(target, quiet=True)

    def _connected_follow(self) -> None:
        """After connecting: slot 0 may still hold a software profile from
        before (the app quit without restoring it), so set it either way."""
        if not len(self.software):
            return
        match = self.software.match(self.focus) if self.software.auto_switch else None
        self.use_software(match.id if match else None, quiet=True)

    # ------------------------------------------------------ import/export
    def export_profile(self, slot: int, path: str) -> None:
        import json
        from pathlib import Path

        software = self.profile_data(slot).copy() if is_software(slot) else None

        def work(dev):
            if software is not None:
                data = software
            else:
                data = dev.read_profile(slot, progress=self.report_progress)
                data.name = self.names.get(slot, data.name)
            obj = data.to_json()
            ids = dev.macro_ids()
            used = sorted({a.macro_id for a in data.bindings.values()
                           if a.macro_id is not None and a.macro_id in ids})
            obj["macros"] = [dev.read_macro(mid).to_json() for mid in used]
            Path(path).write_text(json.dumps(obj, indent=2))
            return len(used)

        def done(n):
            self.status.emit(f"Экспортирован профиль {self.profile_title(slot)} "
                             f"({n} macro{'s' if n != 1 else ''}) to {path}")

        self.run(work, done)

    def import_profile(self, slot: int, path: str) -> None:
        import json
        from pathlib import Path

        try:
            data, macros = decode_profile_package(json.loads(Path(path).read_text()), slot)
        except (OSError, ValueError, KeyError, TypeError, OverflowError) as exc:
            self.error.emit(f"Не удалось прочитать {path}. {exc}")
            return

        def work(dev):
            macro_map = dev.import_profile_macros(data, macros, progress=self.report_progress)
            skipped = dev.write_profile(slot, data, progress=self.report_progress,
                                        macro_map=macro_map)
            return {m.id: dev.read_macro(m.id) for m in macros}, dev.flash_usage(), skipped

        def done(result):
            new_macros, self.flash, skipped = result
            self.macros.update(new_macros)
            self.profiles.pop(slot, None)
            if data.name:
                self.names[slot] = data.name
            self.macrosChanged.emit()
            self.flashChanged.emit()
            note = (f" ({len(skipped)} bindings for buttons this mouse doesn't have "
                    "were skipped)" if skipped else "")
            self.status.emit(f"Файл {Path(path).name} импортирован в профиль №{slot}{note}")
            self.onboard_written(slot)
            self.refresh_profiles(lambda: self.set_current_slot(slot))

        self.run(work, done)

    def backup_all(self, path: str) -> None:
        import json
        from pathlib import Path

        def work(dev):
            obj = {
                "format": "nagasynapse-backup", "version": 1,
                "active": dev.active_profile(),
                "profiles": {},
                "macros": [m.to_json() for m in dev.read_macros()],
            }
            for slot in dev.profiles():
                data = dev.read_profile(slot, progress=self.report_progress)
                data.name = dev.profile_name(slot) or ""
                obj["profiles"][str(slot)] = data.to_json()
            Path(path).write_text(json.dumps(obj, indent=2))
            return len(obj["profiles"]), len(obj["macros"])

        def done(result):
            self.status.emit(f"Копия сохранена в {path} · профилей {result[0]}, макросов {result[1]}")

        self.run(work, done)
