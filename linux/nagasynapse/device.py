"""High level API for the onboard memory of the Razer Naga V2 Pro and Naga Pro."""

from __future__ import annotations

import json
import math
import os
import struct
import tempfile
import time
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Callable

from . import layout
from .actions import Action
from .layout import PLATE_BY_VALUE, PROFILE_SLOTS, POLLING_RATES, default_action
from .macros import MAX_MACRO_BYTES, Macro
from .transport import (DeviceDisconnected, HidrawInfo, HidrawTransport, RazerError, STATUS_FAIL,
                        open_device)

PAGE_SIZE = 256
DEFAULT_DPI_STAGES = (400, 800, 1600, 3200, 6400)
META_MAGIC = b"NSYN\x01"
MAX_NAME_BYTES = 60
LAYERS = (0, 1)  # 0 = standard, 1 = Hypershift

Progress = Callable[[str, float], None]


class FlashFull(RazerError):
    pass


@dataclass
class FlashUsage:
    total: int
    free: int
    recycled: int

    @property
    def used(self) -> int:
        return self.total - self.free - self.recycled


@dataclass
class DeviceInfo:
    name: str
    path: str
    firmware: str
    serial: str
    battery: int | None = None      # percent
    charging: bool | None = None


@dataclass
class ProfileData:
    """Everything stored for one onboard profile."""

    slot: int
    name: str = ""
    bindings: dict[tuple[int, int], Action] = field(default_factory=dict)
    dpi_stages: list[tuple[int, int]] = field(default_factory=list)
    dpi_active: int = 1
    polling_interval: int = 1
    lift_off: int | None = None     # None when the mouse doesn't support it

    def binding(self, button_id: int, layer: int = 0) -> Action:
        return self.bindings.get((button_id, layer), default_action(button_id))

    def copy(self) -> "ProfileData":
        return replace(self, bindings=dict(self.bindings), dpi_stages=list(self.dpi_stages))

    def to_json(self) -> dict:
        return {
            "format": "nagasynapse-profile",
            "version": 1,
            "name": self.name,
            "bindings": [
                {"button": b, "layer": l, **a.to_json()}
                for (b, l), a in sorted(self.bindings.items())
            ],
            "dpi_stages": [list(s) for s in self.dpi_stages],
            "dpi_active": self.dpi_active,
            "polling_rate": POLLING_RATES.get(self.polling_interval, 1000),
            **({"lift_off": self.lift_off} if self.lift_off is not None else {}),
        }

    @classmethod
    def from_json(cls, obj: dict, slot: int = 0) -> "ProfileData":
        if (not isinstance(obj, dict) or obj.get("format") != "nagasynapse-profile"
                or obj.get("version", 1) != 1):
            raise ValueError("Файл не является профилем Naga Studio")
        name, assignments, stages = obj.get("name", ""), obj.get("bindings", []), obj.get("dpi_stages", [])
        if not isinstance(name, str) or not isinstance(assignments, list) or not isinstance(stages, list):
            raise ValueError("Некорректное имя профиля, назначения кнопок или ступени DPI")
        name.encode("utf-8")
        bindings = {}
        for entry in assignments:
            if not isinstance(entry, dict):
                raise ValueError("Некорректное назначение кнопки в профиле")
            button, layer = int(entry["button"]), int(entry["layer"])
            if not 0 <= button <= 0xFF or layer not in LAYERS or (button, layer) in bindings:
                raise ValueError("Недопустимый номер кнопки, слой или повторное назначение в профиле")
            bindings[button, layer] = Action.from_json(entry)
        if len(stages) > 5:
            raise ValueError("В профиле допускается до пяти ступеней DPI")
        if any(not isinstance(stage, list) or len(stage) != 2 or
               not all(type(v) is int and 0 <= v <= 0xFFFF for v in stage) for stage in stages):
            raise ValueError("Некорректные координаты ступени DPI")
        lift_off = int(obj["lift_off"]) if "lift_off" in obj else None
        if lift_off is not None and not 0 <= lift_off <= 0xFFFF:
            raise ValueError("Недопустимая высота отрыва в профиле")
        rate_to_interval = {v: k for k, v in POLLING_RATES.items()}
        return cls(
            slot=slot,
            name=name,
            bindings=bindings,
            dpi_stages=[(x, y) for x, y in stages],
            dpi_active=int(obj.get("dpi_active", 1)),
            polling_interval=rate_to_interval.get(int(obj.get("polling_rate", 1000)), 1),
            lift_off=lift_off,
        )


def decode_profile_package(obj: dict, slot: int = 0) -> tuple[ProfileData, list[Macro]]:
    profile = ProfileData.from_json(obj, slot)
    return profile, decode_macro_package(obj.get("macros", []))


def decode_macro_package(entries: list) -> list[Macro]:
    if not isinstance(entries, list):
        raise ValueError("Некорректный список макросов в профиле")
    macros = [Macro.from_json(entry) for entry in entries]
    ids = {m.id for m in macros}
    if None in ids or any(mid <= 0 for mid in ids) or len(ids) != len(macros):
        raise ValueError("В профиле есть недопустимые или повторяющиеся номера макросов")
    if any(not macro.encode() for macro in macros):
        raise ValueError("В профиле есть пустой макрос")
    return macros


def encode_meta(name: str) -> bytes:
    raw = name.encode("utf-8")[:MAX_NAME_BYTES]
    return META_MAGIC + raw.decode("utf-8", "ignore").encode("utf-8")


def decode_meta(data: bytes | None) -> str | None:
    if data and data.startswith(META_MAGIC):
        return data[len(META_MAGIC):].decode("utf-8", "replace")
    return None


def _pages(nbytes: int) -> int:
    return max(1, math.ceil(nbytes / PAGE_SIZE))


def backup_dir() -> Path:
    base = Path(os.environ.get("XDG_STATE_HOME", Path.home() / ".local" / "state"))
    path = base / "nagasynapse" / "backups"
    path.mkdir(parents=True, exist_ok=True)
    return path


class NagaDevice:
    def __init__(self, transport: HidrawTransport, info: HidrawInfo):
        self.t = transport
        self.hid = info
        # The model's tables; layout's module-level ones are switched by the
        # caller (GUI thread / CLI), since other threads read them.
        self.model = layout.model_for_pid(info.pid)
        self._button_ids: list[int] | None = None
        # What the mouse holds, as far as we know (None = unknown): the active
        # onboard slot, that slot's contents, and the direct profile (slot 0).
        # Kept up to date by the writes below.
        self._active: int | None = None
        self._onboard: ProfileData | None = None
        self._direct: ProfileData | None = None
        self._direct_check: tuple[int, int] | str | None = None

    @classmethod
    def open(cls, path: str | None = None) -> "NagaDevice":
        transport, info = open_device(path)
        return cls(transport, info)

    def close(self) -> None:
        self.t.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def _cmd(self, cls_: int, cid: int, args: bytes = b"", size: int | None = None,
             **kw):
        return self.t.command(cls_, cid, args, size, **kw)

    # ------------------------------------------------------------ general
    def firmware(self) -> str:
        a = self._cmd(0x00, 0x81, size=4).args
        return f"{a[0]}.{a[1]}.{a[2]}"

    def serial(self) -> str:
        return self._cmd(0x00, 0x82, size=16).args[:16].rstrip(b"\0").decode("ascii", "replace")

    def battery(self) -> tuple[int | None, bool | None]:
        try:
            level = self._cmd(0x07, 0x80, size=2).args[1]
            charging = self._cmd(0x07, 0x84, size=2).args[1]
            return round(level * 100 / 255), bool(charging)
        except RazerError:
            return None, None

    def device_info(self) -> DeviceInfo:
        battery, charging = self.battery()
        return DeviceInfo(self.hid.name, self.hid.path, self.firmware(),
                          self.serial(), battery, charging)

    def idle_time(self) -> int:
        """Seconds without movement before the mouse goes to sleep."""
        a = self._cmd(0x07, 0x83, size=2).args
        return (a[0] << 8) | a[1]

    def set_idle_time(self, seconds: int) -> None:
        seconds = max(60, min(900, seconds))
        self._cmd(0x07, 0x03, bytes([seconds >> 8, seconds & 0xFF]))

    def low_battery_threshold(self) -> int:
        """Battery percentage at which the mouse enters low power mode."""
        return round(self._cmd(0x07, 0x81, size=1).args[0] * 100 / 255)

    def set_low_battery_threshold(self, percent: int) -> None:
        value = round(max(5, min(100, percent)) * 255 / 100)
        self._cmd(0x07, 0x01, bytes([value]))

    def button_ids(self) -> list[int]:
        a = self._cmd(0x02, 0x84, size=0x50).args
        return list(a[1:1 + a[0]])

    def buttons(self) -> list[int]:
        """The buttons this mouse has, as it reports them (cached).

        Reading a button the mouse doesn't have fails, so whole-profile reads
        and resets use this list instead of a fixed one."""
        if self._button_ids is None:
            known = [b.id for b in self.model.buttons]
            try:
                self._button_ids = self.button_ids() or known
            except RazerError:
                self._button_ids = known
        return self._button_ids

    def side_plate(self) -> str | None:
        """The attached side plate ("side2", "side6", "side12"), or None if
        no plate is attached or the mouse can't tell (00:b9)."""
        return PLATE_BY_VALUE.get(self._cmd(0x00, 0xB9, size=1).args[0])

    # ----------------------------------------------------------- sensor
    def lift_off(self, slot: int) -> int:
        """Lift-off distance setting (see layout.LIFT_OFF)."""
        a = self._cmd(0x0B, 0x8B, bytes([slot, 0x04]), 4).args
        return (a[2] << 8) | a[3]

    def set_lift_off(self, slot: int, value: int) -> None:
        resp = self._cmd(0x0B, 0x0B, bytes([slot, 0x04, value >> 8, value & 0xFF]),
                         check=False)
        # Resetting to 0 (default) answers "fail" on the Naga Pro but does
        # reset, so trust the read-back.
        if resp.status != 2 and self.lift_off(slot) != value:
            raise RazerError("Не удалось сохранить высоту отрыва", resp.status)

    # ----------------------------------------------------------- profiles
    def profile_slot_count(self) -> int:
        return self._cmd(0x05, 0x8A, size=1).args[0]

    def profiles(self) -> list[int]:
        count = self._cmd(0x05, 0x80, size=1).args[0]
        a = self._cmd(0x05, 0x81, size=1 + count).args
        return sorted(a[1:1 + count])

    def active_profile(self) -> int:
        slot = self._cmd(0x05, 0x84, size=1).args[0]
        self._switched_to(slot)
        return slot

    def set_active_profile(self, slot: int) -> None:
        self._cmd(0x05, 0x04, bytes([slot]))
        self._switched_to(slot)

    def _switched_to(self, slot: int) -> None:
        # Switching profiles reloads slot 0 from flash; reselecting the active
        # profile doesn't.
        if slot != self._active:
            self._active = slot
            self._onboard = self._direct = None

    def create_profile(self, slot: int) -> None:
        if slot not in PROFILE_SLOTS:
            raise ValueError("Номер ячейки профиля должен быть от 1 до 5")
        self._cmd(0x05, 0x02, bytes([slot]))

    def delete_profile(self, slot: int) -> None:
        self._cmd(0x05, 0x03, bytes([slot]))
        if slot == self._active:  # the mouse picks another profile
            self._active = None
            self._onboard = self._direct = None

    def _read_chunked(self, cls_: int, cid: int, head: bytes, head_fmt: str) -> bytes | None:
        """Read profile/macro metadata (0x0588 / 0x068c style)."""
        data = bytearray()
        total = None
        head_len = struct.calcsize(head_fmt)
        while total is None or len(data) < total:
            args = head + struct.pack(">H", len(data))
            resp = self._cmd(cls_, cid, args,
                             head_len + 4 + 64, check=False)
            if resp.status == STATUS_FAIL:
                return None
            if resp.status != 2:
                raise RazerError(f"Не удалось прочитать метаданные ({resp.status})", resp.status)
            off = head_len + 2
            if len(resp.args) < off + 2 or resp.args[:off] != args:
                raise RazerError("Мышь вернула метаданные для другого запроса")
            size = int.from_bytes(resp.args[off:off + 2], "big")
            if total is not None and size != total:
                raise RazerError("Размер метаданных изменился во время чтения")
            total = size
            length = min(64, total - len(data))
            chunk = resp.args[off + 2:off + 2 + length]
            if len(chunk) != length:
                raise RazerError("Мышь вернула неполный фрагмент метаданных")
            data.extend(chunk)
        return bytes(data)

    def _write_chunked(self, cls_: int, cid: int, head: bytes, data: bytes) -> None:
        total = len(data)
        pos = 0
        while pos < total or (total == 0 and pos == 0):
            chunk = data[pos:pos + 64]
            self._cmd(cls_, cid, head + struct.pack(">HH", pos, total) + chunk)
            pos += len(chunk)
            if total == 0:
                break

    def profile_meta(self, slot: int) -> bytes | None:
        return self._read_chunked(0x05, 0x88, bytes([slot]), ">B")

    def profile_name(self, slot: int) -> str | None:
        return decode_meta(self.profile_meta(slot))

    def set_profile_name(self, slot: int, name: str) -> None:
        data = encode_meta(name)
        self.ensure_flash(PAGE_SIZE)
        self._write_chunked(0x05, 0x08, bytes([slot]), data)

    # ----------------------------------------------------------- bindings
    def get_binding(self, slot: int, button: int, layer: int = 0) -> Action:
        resp = self._cmd(0x02, 0x8C, bytes([slot, button, layer]), 10)
        return Action.decode(resp.args[3:10])

    def set_binding(self, slot: int, button: int, layer: int, action: Action) -> None:
        self._cmd(0x02, 0x0C, bytes([slot, button, layer]) + action.encode())
        for data in self._tracked(slot):
            data.bindings[(button, layer)] = action

    def _tracked(self, slot: int) -> list[ProfileData]:
        """The cached copies a write to `slot` changes. The mouse copies
        writes to the active profile into slot 0 as well; writes to slot 0 stay
        in RAM."""
        if slot == 0:
            return [self._direct] if self._direct else []
        if self._active is None:
            self._onboard = self._direct = None
        if slot != self._active:
            return []
        return [d for d in (self._direct, self._onboard) if d]

    # -------------------------------------------------------- performance
    def get_dpi_stages(self, slot: int) -> tuple[list[tuple[int, int]], int]:
        a = self._cmd(0x04, 0x86, bytes([slot]), 38).args
        active, count = a[1], a[2]
        stages = []
        for i in range(min(count, 5)):
            _idx, x, y = struct.unpack(">BHH", a[3 + i * 7:3 + i * 7 + 5])
            stages.append((x, y))
        return stages, active

    def set_dpi_stages(self, slot: int, stages: list[tuple[int, int]], active: int) -> None:
        if not 1 <= len(stages) <= 5:
            raise ValueError("Нужна хотя бы одна ступень DPI, максимум пять")
        active = max(1, min(active, len(stages)))
        top = self.model.dpi_max
        stages = [(max(layout.DPI_MIN, min(top, x)), max(layout.DPI_MIN, min(top, y)))
                  for x, y in stages]
        body = b"".join(struct.pack(">BHHxx", i + 1, x, y) for i, (x, y) in enumerate(stages))
        body = body.ljust(35, b"\0")
        self._cmd(0x04, 0x06, bytes([slot, active, len(stages)]) + body)
        # Make the active stage's DPI the current one as well.
        x, y = stages[active - 1]
        self._cmd(0x04, 0x05, struct.pack(">BHHxx", slot, x, y))
        for data in self._tracked(slot):
            data.dpi_stages, data.dpi_active = list(stages), active

    def get_dpi(self, slot: int) -> tuple[int, int]:
        a = self._cmd(0x04, 0x85, bytes([slot]), 7).args
        return struct.unpack(">HH", a[1:5])

    def get_polling_interval(self, slot: int) -> int:
        return self._cmd(0x00, 0x8E, bytes([slot]), 2).args[1]

    def set_polling_interval(self, slot: int, interval: int) -> None:
        self._cmd(0x00, 0x0E, bytes([slot, interval]))

    # -------------------------------------------------------------- flash
    def flash_usage(self) -> FlashUsage:
        _unknown, total, free, recycled = struct.unpack(
            ">HIII", self._cmd(0x06, 0x8E, size=14).args[:14])
        return FlashUsage(total, free, recycled)

    def reset_flash(self) -> None:
        self._onboard = self._direct = None
        magic = bytes.fromhex("000000020000")
        self._cmd(0x06, 0x0A, magic)
        for _ in range(100):
            if self._cmd(0x06, 0x8A, magic, 6).args[:6] == bytes.fromhex("000002020000"):
                return
            time.sleep(0.1)
        raise RazerError("Очистка памяти не завершилась")

    # ------------------------------------------------------------- macros
    def macro_count(self) -> int:
        return struct.unpack(">H", self._cmd(0x06, 0x80, size=2).args[:2])[0]

    def macro_ids(self) -> list[int]:
        ids: list[int] = []
        total = None
        while total is None or len(ids) < total:
            # response: start index (echo), total count, up to 32 ids
            a = self._cmd(0x06, 0x8B, struct.pack(">H", len(ids)), 68).args
            if len(a) < 68 or int.from_bytes(a[:2], "big") != len(ids):
                raise RazerError("Некорректная страница списка макросов")
            count = int.from_bytes(a[2:4], "big")
            if count > MAX_MACRO_BYTES // PAGE_SIZE or total is not None and count != total:
                raise RazerError("Количество макросов не совпало при чтении страниц")
            total = count
            batch = struct.unpack(">32H", a[4:68])
            ids.extend(batch[:min(32, total - len(ids))])
        if 0 in ids or len(set(ids)) != len(ids):
            raise RazerError("В списке макросов есть недопустимые или повторяющиеся номера")
        return ids

    def macro_meta(self, macro_id: int) -> bytes | None:
        return self._read_chunked(0x06, 0x8C, struct.pack(">H", macro_id), ">H")

    def macro_size(self, macro_id: int) -> int:
        request = struct.pack(">H", macro_id)
        response = self._cmd(0x06, 0x88, request, 6).args
        if len(response) < 6 or response[:2] != request:
            raise RazerError(f"Мышь вернула размер другого макроса вместо №{macro_id}")
        size = int.from_bytes(response[2:6], "big")
        if not 0 < size <= MAX_MACRO_BYTES:
            raise RazerError(f"Недопустимый размер макроса №{macro_id}")
        return size

    def macro_content(self, macro_id: int) -> bytes:
        size = self.macro_size(macro_id)
        data = bytearray()
        while len(data) < size:
            n = min(64, size - len(data))
            request = struct.pack(">HIB", macro_id, len(data), n)
            a = self._cmd(0x06, 0x89, request, 7 + 64).args
            chunk = a[7:7 + n]
            if len(chunk) != n or a[:6] != request[:6]:
                raise RazerError(f"Мышь вернула неполный фрагмент макроса №{macro_id}.")
            data.extend(chunk)
        return bytes(data)

    def read_macro(self, macro_id: int) -> Macro:
        content = self.macro_content(macro_id)
        try:
            name = decode_meta(self.macro_meta(macro_id))
        except DeviceDisconnected:
            raise
        except RazerError:
            name = None
        return Macro.decode(content, name or f"Макрос {macro_id}", macro_id, strict=True)

    def read_macros(self) -> list[Macro]:
        return [self.read_macro(mid) for mid in self.macro_ids()]

    def macro_catalogue(self) -> tuple[dict[int, Macro], list[int]]:
        readable, unreadable = {}, []
        for mid in self.macro_ids():
            try:
                readable[mid] = self.read_macro(mid)
            except DeviceDisconnected:
                raise
            except (RazerError, ValueError):
                unreadable.append(mid)
        return readable, unreadable

    def delete_macro(self, macro_id: int) -> None:
        self._cmd(0x06, 0x03, struct.pack(">H", macro_id))

    def _store_macro(self, macro_id: int, content: bytes, meta: bytes | None) -> None:
        if not content:
            raise ValueError("Макрос пуст")
        self._cmd(0x06, 0x08, struct.pack(">HI", macro_id, len(content)))
        pos = 0
        while pos < len(content):
            chunk = content[pos:pos + 64]
            self._cmd(0x06, 0x09, struct.pack(">HIB", macro_id, pos, len(chunk)) + chunk)
            pos += len(chunk)
        if meta:
            self._write_chunked(0x06, 0x0C, struct.pack(">H", macro_id), meta)

    def next_macro_id(self, taken: list[int] | None = None) -> int:
        used = set(self.macro_ids() if taken is None else taken)
        mid = 1
        while mid in used:
            mid += 1
        return mid

    def write_macro(self, macro: Macro, progress: Progress | None = None) -> int:
        """Store a macro on the mouse (replacing any macro with the same id)."""
        content = macro.encode()
        if not content:
            raise ValueError("В макросе нет шагов")
        meta = encode_meta(macro.name)
        ids = self.macro_ids()
        mid = self.next_macro_id(ids) if macro.id is None else macro.id
        if not 1 <= mid <= 0xFFFF:
            raise ValueError("Недопустимый номер макроса")
        needed = (_pages(len(content)) + _pages(len(meta)) + 1) * PAGE_SIZE
        usage = self.flash_usage()
        original = (self.macro_content(mid), self.macro_meta(mid)) if mid in ids else None
        reclaimable = usage.free + usage.recycled
        exclude = set()
        if reclaimable < needed:
            old_pages = (_pages(len(original[0])) + (_pages(len(original[1])) if original[1] else 0)
                         if original else 0)
            if reclaimable + old_pages * PAGE_SIZE < needed:
                raise FlashFull("Для этого макроса не хватает памяти мыши")
            exclude.add(mid)

        backup = None
        if original:
            with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=backup_dir(),
                                             prefix=f"macro-{mid}-", suffix=".json", delete=False) as file:
                backup = Path(file.name)
                json.dump({"id": mid, "content": original[0].hex(),
                           "meta": original[1].hex() if original[1] else None}, file)
                file.flush()
                os.fsync(file.fileno())
        try:
            if usage.free < needed:
                self.compact_flash(exclude=exclude, progress=progress)
                if self.flash_usage().free < needed:
                    raise FlashFull("Для этого макроса не хватает памяти мыши")
            if original and not exclude:
                self.delete_macro(mid)
            self._store_macro(mid, content, meta)
            if self.macro_content(mid) != content or self.macro_meta(mid) != meta or mid not in self.macro_ids():
                raise RazerError("Макрос не прошёл контрольное чтение")
        except (RazerError, OSError) as exc:
            if original is None:
                raise
            if isinstance(exc, DeviceDisconnected):
                raise DeviceDisconnected(f"{exc}. Предыдущий макрос сохранён в {backup}") from exc
            try:
                self._restore_macro(mid, *original)
            except DeviceDisconnected as recovery:
                raise DeviceDisconnected(f"{recovery}. Предыдущий макрос сохранён в {backup}") from exc
            except (RazerError, OSError) as recovery:
                raise RazerError(f"{exc}. Не удалось восстановить макрос №{mid}: {recovery}. "
                                 f"Резервная копия находится в {backup}") from exc
            raise RazerError(f"{exc}. Предыдущая версия макроса №{mid} восстановлена.") from exc
        if backup:
            try:
                backup.unlink()
            except OSError:
                pass  # The device write already succeeded.
        macro.id = mid
        return mid

    def _restore_macro(self, mid: int, content: bytes, meta: bytes | None) -> None:
        if mid in self.macro_ids():
            try:
                if self.macro_content(mid) == content and self.macro_meta(mid) == meta:
                    return
            except DeviceDisconnected:
                raise
            except RazerError:
                pass  # A partially written macro may not have readable content yet.
            self.delete_macro(mid)
        self._store_macro(mid, content, meta)
        if self.macro_content(mid) != content or self.macro_meta(mid) != meta:
            raise RazerError("Восстановленный макрос не прошёл контрольное чтение")

    def import_profile_macros(self, data: ProfileData, macros: list[Macro],
                              progress: Progress | None = None) -> dict[int, int]:
        referenced = {action.macro_id for action in data.bindings.values() if action.macro_id is not None}
        copied = {macro.id for macro in macros}
        if referenced - copied:
            missing = referenced - copied - set(self.macro_ids())
            if missing:
                ids = ", ".join(str(mid) for mid in sorted(missing))
                raise RazerError(f"В файле и памяти мыши отсутствуют макросы № {ids}")
        mapping = {}
        for macro in macros:
            old = macro.id
            macro.id = None
            mapping[old] = self.write_macro(macro, progress=progress)
        return mapping

    def ensure_flash(self, needed: int) -> None:
        if self.flash_usage().free < needed + PAGE_SIZE:
            self.compact_flash()
            if self.flash_usage().free < needed + PAGE_SIZE:
                raise FlashFull("Память мыши заполнена")

    def compact_flash(self, exclude: set[int] | None = None,
                      progress: Progress | None = None) -> Path:
        """Garbage-collect the macro flash.

        Deleted macros leave "recycled" pages that can only be reused after a
        full flash format, so: back everything up, format, write it all back.
        """
        exclude = exclude or set()
        report = progress or (lambda msg, frac: None)
        report("Создаём резервную копию памяти мыши…", 0.0)
        ids = self.macro_ids()
        if len(ids) != self.macro_count():
            raise RazerError("Список макросов не совпал при проверке. Очистка памяти отменена.")
        macros = []
        for mid in ids:
            content = self.macro_content(mid)
            if len(content) != self.macro_size(mid):
                raise RazerError(f"Не удалось сохранить копию макроса №{mid}. Очистка памяти отменена.")
            macros.append({"id": mid, "meta": (self.macro_meta(mid) or b"").hex(),
                           "content": content.hex(), "dropped": mid in exclude})
        metas = {}
        for slot in self.profiles():
            meta = self.profile_meta(slot)
            if meta:
                metas[slot] = meta.hex()
        backup = backup_dir() / f"flash-{time.strftime('%Y%m%d-%H%M%S')}.json"
        backup.write_text(json.dumps({"macros": macros, "profile_meta": metas}, indent=1))
        for old in sorted(backup_dir().glob("flash-*.json"))[:-20]:
            old.unlink(missing_ok=True)
        report("Очищаем память мыши…", 0.2)
        self.reset_flash()
        total = max(1, len(macros) + len(metas))
        done = 0
        # Profile names first: the firmware still points at their old pages
        # after a format and recycles those pages on rewrite, so this must
        # happen before any macro could be allocated there.
        for slot, meta in metas.items():
            self._write_chunked(0x05, 0x08, bytes([int(slot)]), bytes.fromhex(meta))
            done += 1
            report("Восстанавливаем названия профилей…", 0.2 + 0.8 * done / total)
        for m in macros:
            if m["dropped"]:
                continue
            self._store_macro(m["id"], bytes.fromhex(m["content"]),
                              bytes.fromhex(m["meta"]) or None)
            done += 1
            report("Восстанавливаем макросы…", 0.2 + 0.8 * done / total)
        report("Готово", 1.0)
        return backup

    # ----------------------------------------------------- whole profiles
    def read_profile(self, slot: int, progress: Progress | None = None,
                     button_ids: list[int] | None = None) -> ProfileData:
        report = progress or (lambda msg, frac: None)
        ids = button_ids or self.buttons()
        data = ProfileData(slot=slot)
        data.name = (self.profile_name(slot) or "") if slot else "Direct"
        total = len(ids) * len(LAYERS)
        for n, (layer, button) in enumerate((l, b) for l in LAYERS for b in ids):
            data.bindings[(button, layer)] = self.get_binding(slot, button, layer)
            if n % 6 == 0:
                report(f"Читаем профиль {slot}…", n / total)
        data.dpi_stages, data.dpi_active = self.get_dpi_stages(slot)
        data.polling_interval = self.get_polling_interval(slot)
        try:
            data.lift_off = self.lift_off(slot)
        except RazerError:
            data.lift_off = None
        report("Готово", 1.0)
        return data

    def write_profile(self, slot: int, data: ProfileData,
                      progress: Progress | None = None,
                      previous: ProfileData | None = None,
                      macro_map: dict[int, int] | None = None) -> list[tuple[int, int]]:
        """Write a whole profile. Only changed bindings are sent when
        `previous` is given. `macro_map` remaps macro ids (for imports).

        Bindings for buttons this mouse doesn't have (e.g. a profile from
        another model) are skipped and returned as (button, layer) pairs."""
        report = progress or (lambda msg, frac: None)
        if slot not in self.profiles():
            self.create_profile(slot)
        available = set(self.buttons())
        items = sorted(data.bindings.items())
        skipped = [key for key, _ in items if key[0] not in available]
        items = [(key, action) for key, action in items if key[0] in available]
        for n, ((button, layer), action) in enumerate(items):
            if macro_map and action.macro_id in macro_map:
                times = action.macro_times
                action = Action.macro(macro_map[action.macro_id], action.kind, times)
            if previous and previous.bindings.get((button, layer), None) is not None \
                    and previous.bindings[(button, layer)].same_as(action):
                continue
            self.set_binding(slot, button, layer, action)
            report(f"Записываем профиль {slot}…", n / max(1, len(items)))
        if data.dpi_stages:
            self.set_dpi_stages(slot, data.dpi_stages, data.dpi_active)
        if data.polling_interval:
            self.set_polling_interval(slot, data.polling_interval)
        if data.lift_off is not None and \
                (previous is None or previous.lift_off != data.lift_off):
            try:
                self.set_lift_off(slot, data.lift_off)
            except RazerError:
                pass  # a mouse without lift-off settings
        if data.name and data.name != (previous.name if previous else self.profile_name(slot)):
            self.set_profile_name(slot, data.name)
        report("Готово", 1.0)
        return skipped

    # ------------------------------------------------------ direct profile
    def apply_direct(self, data: ProfileData) -> None:
        """Run the mouse from `data` without storing it: load it into the
        direct profile (slot 0), the RAM copy of the active profile that the
        mouse works from. Only what differs from slot 0 is sent. The mouse
        reloads slot 0 from flash when it switches profiles; restore_direct()
        puts the active profile back without switching."""
        onboard = self.onboard_profile()
        if self._direct is None:
            self._direct = self.read_profile(0)
        available = set(self.buttons())
        for (button, layer), action in sorted(data.bindings.items()):
            current = self._direct.bindings.get((button, layer))
            if button in available and not (current and current.same_as(action)):
                self.set_binding(0, button, layer, action)
        if data.dpi_stages:
            self.set_dpi_stages(0, data.dpi_stages, data.dpi_active)
        # Something that tells slot 0 apart from the flash copy, so a reload
        # (e.g. after sleep) can be noticed.
        self._direct_check = next(
            (key for key, action in sorted(self._direct.bindings.items())
             if key in onboard.bindings and not onboard.bindings[key].same_as(action)),
            "dpi" if self._direct.dpi_stages != onboard.dpi_stages else None)
        if isinstance(self._direct_check, tuple):
            # compare against what the mouse reports, in case it differs from
            # what was written
            self._direct.bindings[self._direct_check] = self.get_binding(0, *self._direct_check)

    def restore_direct(self) -> None:
        """Undo apply_direct(): load the active onboard profile into slot 0."""
        self.apply_direct(self.onboard_profile())
        self._direct_check = None

    def direct_intact(self) -> bool:
        """Whether slot 0 still holds what apply_direct() loaded. False if
        the mouse has since reloaded it from flash, or switched profiles."""
        active, direct, check = self._active, self._direct, self._direct_check
        if self.active_profile() != active or direct is None:
            return False
        if check == "dpi":
            intact = self.get_dpi_stages(0)[0] == direct.dpi_stages
        elif check is not None:
            intact = self.get_binding(0, *check).same_as(direct.bindings[check])
        else:
            intact = True
        if not intact:
            self._direct = None
        return intact

    def onboard_profile(self) -> ProfileData:
        """The active onboard profile (cached)."""
        slot = self.active_profile()
        if self._onboard is None:
            self._onboard = self.read_profile(slot)
        return self._onboard

    def init_profile(self, slot: int, progress: Progress | None = None) -> None:
        """Factory defaults for a new profile: buttons, DPI stages, polling."""
        self.reset_profile_bindings(slot, progress)
        self.set_dpi_stages(slot, [(d, d) for d in DEFAULT_DPI_STAGES], 3)
        self.set_polling_interval(slot, 1)

    def reset_profile_bindings(self, slot: int, progress: Progress | None = None) -> None:
        report = progress or (lambda msg, frac: None)
        # Only buttons with a known factory binding; anything else is left alone.
        known = self.model.by_id
        ids = [b for b in self.buttons() if b in known]
        total = len(ids) * len(LAYERS)
        n = 0
        for layer in LAYERS:
            for button in ids:
                self.set_binding(slot, button, layer, default_action(button, self.model))
                n += 1
                report(f"Сбрасываем профиль {slot}…", n / total)
