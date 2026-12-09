"""Naga Pro RZ01-0342 Bluetooth vendor protocol, independent of hidraw.

Transport framing is documented by OpenSnek. A 20-byte header may contain
stale bytes after offset 8. Naga returns the actual value in later frames.
"""
import asyncio
from contextlib import asynccontextmanager
import fcntl
import os
from pathlib import Path
import re
import struct

from .layout import MODELS

SERVICE = "52401523-f97c-7f90-0e7f-6c6f4e36db1c"
WRITE = "52401524-f97c-7f90-0e7f-6c6f4e36db1c"
NOTIFY = "52401525-f97c-7f90-0e7f-6c6f4e36db1c"
MODEL = MODELS["naga-pro"]
PANELS = {b.id for b in MODEL.buttons if b.group.startswith("side")}


class ProtocolError(RuntimeError):
    pass


class BindingReplyError(ProtocolError):
    """The request completed, but its reply cannot be used for this button."""


class CommandRejected(ProtocolError):
    """The mouse explicitly declined a request; the channel remains usable."""


class Channel:
    """One request at a time per notification stream, including its readback."""
    def __init__(self, write):
        self.write = write
        self.inbox = asyncio.Queue()
        self.req = 0x30
        self.lock = asyncio.Lock()
        self.failed = False

    def notify(self, frame):
        self.inbox.put_nowait(bytes(frame))

    async def exchange(self, key, data=b""):
        async with self.lock:
            if self.failed:
                raise ProtocolError("Требуется повторное подключение Bluetooth.")
            req = self.req
            self.req = (req + 1) % 256
            while not self.inbox.empty():
                self.inbox.get_nowait()
            try:
                async with asyncio.timeout(8):
                    await self.write(bytes([req, len(data), 0, 0]) + bytes(key))
                    for pos in range(0, len(data), 20):
                        await self.write(data[pos:pos + 20])
                    while True:
                        hdr = await self.inbox.get()
                        if len(hdr) >= 8 and hdr[0] == req and hdr[2:7] == bytes(5):
                            break
                    if hdr[7] != 2:
                        raise CommandRejected(f"Мышь отклонила запрос {bytes(key).hex()} (0x{hdr[7]:02x}).")
                    size = hdr[1]
                    body = bytearray()
                    while len(body) < size:
                        body.extend(await self.inbox.get())
                    return bytes(body[:size])
            except (TimeoutError, OSError, asyncio.CancelledError):
                self.failed = True
                raise


def decode_binding(payload, slot, target):
    # Naga Pro uses both values here. Factory assignments can carry 0x01
    # while customized assignments commonly carry 0x00 in the same format.
    if len(payload) == 16 and payload[0] == slot and payload[1] in (0, 1):
        return payload[2::2]
    if len(payload) == 10 and payload[:3] == bytes([target, slot, 0]):
        return payload[3:]
    if len(payload) == 9 and payload[:2] == bytes([slot, 0]):
        return payload[2:]
    raise BindingReplyError("Ответ относится к другой кнопке или имеет неизвестный формат.")


class Mouse:
    def __init__(self, channel):
        self.ch = channel

    async def binding(self, slot, target=1):
        if slot not in MODEL.by_id or target not in range(1, 6):
            raise ValueError("Неизвестная кнопка или профиль.")
        reply = await self.ch.exchange((8, 0x84, target, slot))
        return decode_binding(reply, slot, target)

    async def set_binding(self, slot, target, block, expected):
        if len(block) != 7:
            raise ValueError("Неверный размер назначения.")
        before = await self.binding(slot, target)
        if before != expected:
            raise ProtocolError("Назначение изменилось. Считайте его ещё раз.")
        if before != block:
            await self.ch.exchange((8, 4, target, slot), bytes([target, slot, 0]) + block)
        if await self.binding(slot, target) != block:
            raise ProtocolError("Назначение не совпало при проверке. Считайте кнопку ещё раз.")

    async def value(self, key, length):
        data = await self.ch.exchange(key)
        if len(data) != length:
            raise ProtocolError(f"Неверная длина ответа для {bytes(key).hex()}.")
        return data

    async def update(self, read_key, write_key, data, expected):
        current = await self.value(read_key, len(expected))
        if current != expected:
            raise ProtocolError("Настройка изменилась. Повторите чтение.")
        await self.ch.exchange(write_key, data)
        if await self.value(read_key, len(expected)) != data[:len(expected)]:
            raise ProtocolError("Значение не совпало при повторном чтении.")

    async def inventory(self):
        raw = await self.ch.exchange((3, 0x80, 0, 0))
        return sorted({v for v in raw if 1 <= v <= 5})


def decode_stages(data):
    if len(data) not in (36, 37, 38) or not 1 <= data[1] <= 5:
        raise ProtocolError("Мышь вернула неполную таблицу DPI.")
    ids = [data[2 + 7 * i] for i in range(data[1])]
    pairs = [struct.unpack_from("<HH", data, 3 + 7*i) for i in range(data[1])]
    if len(set(ids)) != len(ids) or data[0] not in ids or any(
        not 100 <= x <= 20000 or not 100 <= y <= 20000 for x, y in pairs
    ):
        raise ProtocolError("Неизвестный формат ступеней DPI.")
    return ids.index(data[0]), pairs


def edit_stage(data, index, dpi, activate):
    _, pairs = decode_stages(data)
    if not 0 <= index < len(pairs) or not 100 <= dpi <= 20000:
        raise ValueError("Недопустимая ступень или значение DPI.")
    result = bytearray(data.ljust(38, b"\0"))
    offset = 2 + index * 7
    struct.pack_into("<HH", result, offset + 1, dpi, dpi)
    if activate:
        result[0] = result[offset]
    return bytes(result)


def naga_device(props):
    if not props.get("Connected"):
        return False
    alias = props.get("Modalias", "").lower()
    if alias:
        return re.fullmatch(r"(?:usb|bluetooth):v(?:1532|068e)p0092d[0-9a-f]{4}", alias) is not None
    return props.get("Name", "").strip().casefold() in {"naga pro", "razer naga pro"}


def endpoints(objects):
    mice = [path for path, ifaces in objects.items() if naga_device(ifaces.get("org.bluez.Device1", {}))]
    if len(mice) != 1:
        raise ProtocolError("Подключите одну Razer Naga Pro в настройках Bluetooth.")
    services = {path for path, obj in objects.items()
                if (p := obj.get("org.bluez.GattService1", {})).get("Device") == mice[0]
                and p.get("UUID", "").lower() == SERVICE}
    chars = {p["UUID"].lower(): path for path, obj in objects.items()
             if (p := obj.get("org.bluez.GattCharacteristic1", {})).get("Service") in services}
    if WRITE not in chars or NOTIFY not in chars:
        raise ProtocolError("BlueZ ещё не обнаружил сервис настройки. Разбудите мышь и повторите.")
    return chars[WRITE], chars[NOTIFY]


@asynccontextmanager
async def bluez_session():
    """Borrow the already-connected system HID link. Never disconnect the mouse."""
    from dbus_fast import BusType, Variant
    from dbus_fast.aio import MessageBus
    runtime = os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"
    lock = os.open(Path(runtime) / "naga-studio-ble.lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    try:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise ProtocolError("Другая операция Bluetooth ещё выполняется.") from None
        bus = await MessageBus(bus_type=BusType.SYSTEM).connect()
        try:
            async def interface(path, name):
                node = await bus.introspect("org.bluez", path)
                return bus.get_proxy_object("org.bluez", path, node).get_interface(name)
            manager = await interface("/", "org.freedesktop.DBus.ObjectManager")
            managed = await manager.call_get_managed_objects()
            objects = {path: {i: {k: v.value for k, v in props.items()}
                              for i, props in ifaces.items()} for path, ifaces in managed.items()}
            write_path, notify_path = endpoints(objects)
            write = await interface(write_path, "org.bluez.GattCharacteristic1")
            notify = await interface(notify_path, "org.bluez.GattCharacteristic1")
            props = await interface(notify_path, "org.freedesktop.DBus.Properties")
            channel = Channel(lambda data: write.call_write_value(data, {"type": Variant("s", "request")}))
            def changed(name, changes, invalidated):
                if name == "org.bluez.GattCharacteristic1" and "Value" in changes:
                    channel.notify(changes["Value"].value)
            props.on_properties_changed(changed)
            await notify.call_start_notify()
            try:
                mouse = Mouse(channel)
                mouse.identity = notify_path.split("/service")[0]
                yield mouse
            finally:
                await notify.call_stop_notify()
        finally:
            bus.disconnect()
    finally:
        os.close(lock)
