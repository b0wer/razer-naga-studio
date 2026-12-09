"""Discover the active link without claiming a mouse or waking an idle receiver."""
import asyncio
import os
import sys
from dataclasses import dataclass
from pathlib import Path

from .transport import find_control_interfaces

LABELS = {"cable": "USB-кабель", "receiver": "HyperSpeed · 2,4 ГГц", "bluetooth": "Bluetooth"}
WIRED = {0x008f, 0x00a7}
RADIO = {0x0090, 0x00a8}


@dataclass(frozen=True)
class Connection:
    kind: str
    path: str


async def bluez_connected():
    from dbus_fast import BusType
    from dbus_fast.aio import MessageBus
    from .ble import naga_device
    bus = await MessageBus(bus_type=BusType.SYSTEM).connect()
    try:
        node = await bus.introspect("org.bluez", "/")
        interface = bus.get_proxy_object("org.bluez", "/", node).get_interface("org.freedesktop.DBus.ObjectManager")
        objects = await interface.call_get_managed_objects()
        return [path for path, interfaces in objects.items() if naga_device(
            {k: v.value for k, v in interfaces.get("org.bluez.Device1", {}).items()})]
    finally:
        bus.disconnect()


def choose_connection(usb, bluetooth):
    for kind, paths in (("cable", [p for pid, p in usb if pid in WIRED]),
                        ("bluetooth", list(bluetooth)),
                        ("receiver", [p for pid, p in usb if pid in RADIO])):
        choices = sorted(set(paths))
        if len(choices) > 1:
            raise ValueError("Обнаружено несколько мышей одного типа. Оставьте подключённой нужную.")
        if choices:
            return Connection(kind, choices[0])
    return None


def scan_connection():
    if sys.platform == "darwin":
        from .mac_usb import interfaces
        from .mac_ble import connected_ids
        usb = [(d["product_id"], os.fsdecode(d["path"])) for d in interfaces()]
        return choose_connection(usb, () if any(pid in WIRED for pid, path in usb) else connected_ids())
    usb = [(i.pid, i.path) for i in find_control_interfaces()]
    if any(pid in WIRED for pid, path in usb):
        return choose_connection(usb, ())
    try:
        bt = asyncio.run(asyncio.wait_for(bluez_connected(), 1.4))
    except Exception:
        # Hosts without BlueZ may still expose Bluetooth HID or USB devices.
        bt = [str(node) for node in Path("/sys/bus/hid/devices").glob("0005:*")
              if node.name.upper().startswith(("0005:1532:0092.", "0005:068E:0092."))]
    return choose_connection(usb, bt)
