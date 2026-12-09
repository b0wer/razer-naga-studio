"""Lighting through the openrazer kernel driver's sysfs files.

The Naga V2 Pro thumb grid needs model specific quirks that the openrazer
driver already implements, so lighting is delegated to it instead of being
re-implemented here. Zones are offered when the driver has files for them
(the Naga Pro has a logo and a scroll wheel zone). Requires openrazer-driver and membership of the
`openrazer` group.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

ZONES = {
    "logo": ("Логотип", "logo_matrix_effect_", "logo_led_brightness"),
    "scroll": ("Колесо", "scroll_matrix_effect_", "scroll_led_brightness"),
    "thumb": ("Панель на 12 кнопок", "matrix_effect_", "matrix_brightness"),
}

EFFECTS = {
    "static": "Постоянный цвет",
    "breath": "Дыхание",
    "spectrum": "Спектр",
    "wave": "Волна",
    "reactive": "Отклик на нажатие",
    "none": "Выключено",
}


class LightingError(Exception):
    pass


NAGA_EFFECTS = ("static", "breath", "spectrum", "reactive", "none")


@dataclass(frozen=True)
class LightEffect:
    kind: str
    colors: tuple = ()
    speed: int = 2
    direction: int = 1

    def encode(self):
        ids = {"none": 0, "static": 1, "breath": 2, "spectrum": 3, "reactive": 5}
        counts = {"none": (0,), "static": (1,), "breath": (0, 1, 2),
                  "spectrum": (0,), "reactive": (1,)}
        if self.kind not in ids or len(self.colors) not in counts[self.kind]:
            raise LightingError("Неверный режим или количество цветов.")
        if any(len(color) != 3 or any(v not in range(256) for v in color) for color in self.colors):
            raise LightingError("Недопустимое значение RGB.")
        if self.kind == "reactive" and self.speed not in range(1, 5):
            raise LightingError("Недопустимая длительность отклика.")
        count = len(self.colors)
        mode = count if self.kind == "breath" else 0
        duration = self.speed if self.kind == "reactive" else 0
        return bytes([ids[self.kind], mode, duration, count]) + b"".join(bytes(c) for c in self.colors)

    @classmethod
    def decode(cls, data):
        if len(data) < 4:
            return None
        kind = {0: "none", 1: "static", 2: "breath", 3: "spectrum", 5: "reactive"}.get(data[0])
        if kind in ("none", "spectrum"):
            return cls(kind)  # Some zones retain unused bytes from their previous effect.
        if kind not in ("breath", "static", "reactive"):
            return None
        count = data[3]
        if (count > 2 or len(data) < 4 + 3 * count or
            (kind == "breath" and data[1] != count) or
            (kind != "breath" and count != 1) or
            (kind == "reactive" and data[2] not in range(1, 5))):
            return None
        colors = tuple(tuple(data[i:i+3]) for i in range(4, 4 + count * 3, 3))
        return cls(kind, colors, speed=data[2] if kind == "reactive" else 2)


@dataclass
class Lighting:
    sysfs: Path

    @classmethod
    def for_hidraw(cls, hidraw_path: str) -> "Lighting | None":
        node = Path("/sys/class/hidraw") / Path(hidraw_path).name / "device"
        if not (node / "logo_matrix_effect_static").exists():
            return None
        return cls(node)

    def writable(self) -> bool:
        return os.access(self.sysfs / "logo_matrix_effect_static", os.W_OK)

    def zones(self) -> list[str]:
        return [z for z, (_n, prefix, _b) in ZONES.items()
                if (self.sysfs / f"{prefix}static").exists()]

    def effects(self, zone: str) -> list[str]:
        prefix = ZONES[zone][1]
        return [e for e in EFFECTS if (self.sysfs / f"{prefix}{e}").exists()]

    def _write(self, name: str, data: bytes) -> None:
        try:
            (self.sysfs / name).write_bytes(data)
        except PermissionError as exc:
            raise LightingError("No permission to change lighting. Add yourself to the "
                                "'openrazer' group and log in again.") from exc
        except OSError as exc:
            raise LightingError(f"Lighting change failed: {exc}") from exc

    def brightness(self, zone: str) -> int | None:
        try:
            return int((self.sysfs / ZONES[zone][2]).read_text().strip())
        except (OSError, ValueError):
            return None

    def set_brightness(self, zone: str, value: int) -> None:
        self._write(ZONES[zone][2], str(max(0, min(255, value))).encode())

    def set_effect(self, zone: str, effect: str, colors: list[tuple[int, int, int]] = (),
                   speed: int = 2, direction: int = 1) -> None:
        prefix = ZONES[zone][1]
        if effect == "static":
            data = bytes(colors[0])
        elif effect == "breath":
            data = b"".join(bytes(c) for c in colors[:2]) if colors else b"\x01"
        elif effect == "reactive":
            data = bytes([max(1, min(4, speed)), *colors[0]])
        elif effect == "wave":
            data = str(direction).encode()
        else:  # spectrum / none
            data = b"1"
        self._write(f"{prefix}{effect}", data)


class NagaLighting:
    """Extended matrix commands for RZ01-0342, shared by cable and receiver."""
    leds = {"scroll": 1, "logo": 4, "thumb": 5}

    def __init__(self, dev):
        self.dev = dev
        self.levels = {}
        for zone, led in self.leds.items():
            resp = self._command(0x84, bytes([1, led]), 3, check=False)
            if resp.status == 2 and resp.args[:2] == bytes([1, led]):
                self.levels[zone] = resp.args[2]

    def _command(self, command, args, size=None, check=True):
        from .transport import RazerError
        try:
            return self.dev.t.command(0x0f, command, args, size, check=check)
        except (RazerError, OSError) as exc:
            raise LightingError(str(exc)) from exc

    def zones(self):
        return list(self.levels)

    def writable(self):
        return True

    def effects(self, zone):
        return NAGA_EFFECTS

    def brightness(self, zone):
        return self.levels[zone]

    def set_brightness(self, zone, value):
        led = self.leds[zone]
        self._command(4, bytes([1, led, value]))
        if self._command(0x84, bytes([1, led]), 3).args[:3] != bytes([1, led, value]):
            raise LightingError("Мышь вернула другую яркость.")
        self.levels[zone] = value

    def get_effect(self, zone):
        led = self.leds[zone]
        echo = self._command(0x82, bytes([1, led]), 12).args
        if echo[1] != led:
            raise LightingError("Ответ относится к другой зоне подсветки.")
        return echo[2:12]

    def set_effect(self, zone, effect, colors, speed=2, direction=1):
        desired = LightEffect(effect, tuple(tuple(color) for color in colors), speed=speed)
        payload = bytes([1, self.leds[zone]]) + desired.encode()
        self._command(2, payload)
        if LightEffect.decode(self.get_effect(zone)) != LightEffect.decode(desired.encode()):
            raise LightingError("Эффект не совпал при повторном чтении.")
