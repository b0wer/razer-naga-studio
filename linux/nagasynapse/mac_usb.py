"""Non-exclusive macOS HID feature reports on the Naga's mouse interface."""
import ctypes
import os
from pathlib import Path
import tempfile
import threading

from .transport import (DeviceDisconnected, DeviceNotFound, HidrawInfo, HidrawTransport,
                        REPORT_LEN, RAZER_VID, SUPPORTED_DEVICES)


def prepare_hid():
    """Keep the HID manager on the main run loop through application shutdown."""
    import hid
    api = ctypes.CDLL(hid.__file__)
    shared_access = api.hid_darwin_set_open_exclusive
    shared_access.argtypes = [ctypes.c_int]
    shared_access.restype = None
    shared_access(0)
    if api.hid_init() != 0:
        raise DeviceNotFound("Не удалось запустить подсистему HID.")


def interfaces():
    import hid
    return [d for d in hid.enumerate(RAZER_VID, 0)
               if d["product_id"] in (0x008F, 0x0090) and d["interface_number"] == 0
               and (d["usage_page"], d["usage"]) == (1, 2)]


def open_mouse(path=None):
    import hid
    prepare_hid()
    entries = [d for d in interfaces() if not path or os.fsdecode(d["path"]) == path]
    if len(entries) != 1:
        raise DeviceNotFound("Подключите одну Naga Pro по USB или через приёмник 2,4 ГГц.")
    entry = entries[0]
    dev = hid.device()
    try:
        dev.open_path(entry["path"])
    except OSError as exc:
        raise DeviceNotFound("Для кабеля и приёмника macOS требует «Мониторинг ввода». Разрешите доступ Naga Studio и откройте приложение заново.") from exc
    pid = entry["product_id"]
    info = HidrawInfo(os.fsdecode(entry["path"]), RAZER_VID, pid, 0, SUPPORTED_DEVICES[pid][0])
    return MacFeatureTransport(dev, info), info


class MacFeatureTransport(HidrawTransport):
    def __init__(self, handle, info):
        self.handle = handle
        self.path = info.path
        self.transaction_id = 0x1f
        self._lock = threading.RLock()
        self.trace = False
        try:
            self._lock_fd = os.open(Path(tempfile.gettempdir()) / f"naga-studio-{info.path}.lock",
                                    os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
        except BaseException:
            handle.close()
            raise
        self.fd = self._lock_fd

    def _set_feature(self, report):
        try:
            written = self.handle.send_feature_report(b"\0" + report)
        except OSError as exc:
            raise DeviceDisconnected(f"Ошибка отправки HID: {exc}") from exc
        if written not in (REPORT_LEN, REPORT_LEN + 1):
            raise DeviceDisconnected("Передан неполный HID-отчёт.")

    def _get_feature(self):
        try:
            data = bytes(self.handle.get_feature_report(0, REPORT_LEN + 1))
        except OSError as exc:
            raise DeviceDisconnected(f"Ошибка чтения HID: {exc}") from exc
        if len(data) == REPORT_LEN + 1 and data[0] == 0:
            data = data[1:]
        if len(data) != REPORT_LEN:
            raise DeviceDisconnected("Получен неполный HID-отчёт.")
        return data

    def close(self):
        if self.fd >= 0:
            self.fd = -1
            self.handle.close()
            os.close(self._lock_fd)
