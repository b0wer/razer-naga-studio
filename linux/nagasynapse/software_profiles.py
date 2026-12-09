"""Software profiles: profiles kept on the computer instead of on the mouse.

While one is in use it is loaded into the mouse's direct profile (slot 0, see
NagaDevice.apply_direct), so there's no limit on how many there are and
switching between them doesn't write to flash. Each can be linked to
applications, so it's used while one of them has focus.
"""

from __future__ import annotations

import json
import os
import tempfile
import time
from dataclasses import dataclass, field
from fnmatch import fnmatchcase
from pathlib import Path

from .device import ProfileData

# Software profile ids start here, well clear of the onboard slots (1-5).
SOFTWARE_BASE = 100
TITLE_PREFIX = "title:"
# Names a compatibility layer gives every program it runs, so they don't say
# which program it is. Proton's window class is steam_app_<SteamAppId>, or
# steam_proton when it's started outside Steam (Bottles, Lutris, ...).
GENERIC_NAMES = {"steam_proton", "steam_app_0", "steam_app_default",
                 "wine", "wine64", "wine-preloader", "wine64-preloader"}


def is_software(slot: int) -> bool:
    return slot >= SOFTWARE_BASE


def config_dir() -> Path:
    base = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config"))
    return base / "nagasynapse"


@dataclass(frozen=True)
class WindowInfo:
    """The focused window, as KWin describes it."""

    caption: str = ""
    resource_class: str = ""
    resource_name: str = ""
    desktop_file: str = ""
    pid: int = 0
    executable: str = ""    # file name of /proc/<pid>/exe
    command: str = ""       # file name of argv[0]; the .exe for Wine programs

    @classmethod
    def from_kwin(cls, caption: str, resource_class: str, resource_name: str,
                  desktop_file: str, pid: int) -> "WindowInfo":
        exe_path = executable = command = ""
        if pid > 0:
            try:
                exe_path = os.readlink(f"/proc/{pid}/exe")
                executable = os.path.basename(exe_path)
            except OSError:
                pass
            try:
                argv0 = Path(f"/proc/{pid}/cmdline").read_bytes().split(b"\0", 1)[0]
                argv0 = argv0.decode("utf-8", "replace").strip()
                # Chromium-based programs rewrite argv[0] to hold their whole
                # command line, so the last "/" may be in an argument.
                if exe_path and argv0.startswith(exe_path):
                    argv0 = exe_path
                command = argv0.replace("\\", "/").rsplit("/", 1)[-1]
            except OSError:
                pass
        return cls(caption, resource_class, resource_name, desktop_file, pid,
                   executable, command)

    def names(self) -> list[str]:
        """Everything an application pattern is matched against."""
        names = []
        for name in (self.desktop_file, self.resource_class, self.resource_name,
                     self.executable, self.command):
            if name and name not in names:
                names.append(name)
        return names

    @property
    def label(self) -> str:
        """The name to link a profile to this application with: the first one
        that isn't shared by every program run the same way."""
        names = self.names()
        return next((n for n in names if n.lower() not in GENERIC_NAMES),
                    names[0] if names else "")


def pattern_matches(pattern: str, window: WindowInfo) -> bool:
    """Case-insensitive, with * and ? wildcards. "title:" patterns match the
    window title; others match the application's names."""
    pattern = pattern.strip().lower()
    if not pattern:
        return False
    if pattern.startswith(TITLE_PREFIX):
        pattern = pattern[len(TITLE_PREFIX):].strip()
        return bool(pattern) and fnmatchcase(window.caption.lower(), pattern)
    return any(fnmatchcase(name.lower(), pattern) for name in window.names())


@dataclass
class SoftwareProfile:
    id: int
    data: ProfileData
    apps: list[str] = field(default_factory=list)

    def matches(self, window: WindowInfo) -> bool:
        return any(pattern_matches(p, window) for p in self.apps)


class SoftwareProfiles:
    """The software profiles, saved in software-profiles.json. When several
    match a window, the first one wins."""

    FORMAT = "nagasynapse-software-profiles"

    def __init__(self, path: Path | None = None):
        self.path = path or config_dir() / "software-profiles.json"
        self.profiles: list[SoftwareProfile] = []
        self.auto_switch = True

    def __iter__(self):
        return iter(self.profiles)

    def __len__(self) -> int:
        return len(self.profiles)

    def __contains__(self, pid: int) -> bool:
        return any(p.id == pid for p in self.profiles)

    def get(self, pid: int) -> SoftwareProfile | None:
        return next((p for p in self.profiles if p.id == pid), None)

    def match(self, window: WindowInfo | None) -> SoftwareProfile | None:
        if window is None:
            return None
        return next((p for p in self.profiles if p.matches(window)), None)

    def add(self, data: ProfileData, apps: list[str] | None = None) -> SoftwareProfile:
        pid = max((p.id for p in self.profiles), default=SOFTWARE_BASE - 1) + 1
        data.slot = pid
        profile = SoftwareProfile(pid, data, list(apps or []))
        self.profiles.append(profile)
        return profile

    def remove(self, pid: int) -> None:
        self.profiles = [p for p in self.profiles if p.id != pid]

    # --------------------------------------------------------------- file
    def load(self) -> None:
        """Read the file. A file that can't be read is moved aside (so the
        next save doesn't overwrite it) and ValueError is raised."""
        try:
            raw = self.path.read_bytes()
        except FileNotFoundError:
            return
        try:
            obj = json.loads(raw)
            if not isinstance(obj, dict) or obj.get("format") != self.FORMAT or obj.get("version", 1) != 1:
                raise ValueError("неизвестный формат списка профилей компьютера")
            auto_switch = obj.get("auto_switch", True)
            if type(auto_switch) is not bool:
                raise ValueError("некорректное состояние автоматического переключения")
            entries = obj.get("profiles", [])
            if not isinstance(entries, list):
                raise ValueError("некорректный список профилей компьютера")
            profiles, ids = [], set()
            for entry in entries:
                pid = int(entry["id"])
                if not is_software(pid) or pid in ids:
                    raise ValueError(f"некорректный номер профиля {pid}")
                ids.add(pid)
                data = ProfileData.from_json(entry["profile"], pid)
                apps = entry.get("apps", [])
                if not isinstance(apps, list) or not all(isinstance(app, str) for app in apps):
                    raise ValueError(f"некорректный список приложений в профиле {pid}")
                profiles.append(SoftwareProfile(pid, data, apps))
        except (ValueError, KeyError, TypeError, OverflowError) as exc:
            aside = self.path.with_name(f"{self.path.name}.bad-{time.time_ns()}")
            self.path.replace(aside)
            raise ValueError(f"Не удалось прочитать профили компьютера ({exc}). Копия сохранена в {aside}") from exc
        self.profiles, self.auto_switch = profiles, auto_switch

    def save(self) -> None:
        obj = {
            "format": self.FORMAT, "version": 1,
            "auto_switch": self.auto_switch,
            "profiles": [{"id": p.id, "apps": p.apps, "profile": p.data.to_json()}
                         for p in self.profiles],
        }
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = None
        try:
            with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=self.path.parent,
                                             prefix=f".{self.path.name}-", delete=False) as file:
                tmp = Path(file.name)
                json.dump(obj, file, indent=1)
                file.flush()
                os.fsync(file.fileno())
            tmp.replace(self.path)
        finally:
            if tmp and tmp.exists():
                tmp.unlink()
