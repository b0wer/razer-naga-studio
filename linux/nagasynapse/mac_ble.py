"""Bluetooth configuration over the system's existing macOS mouse connection."""
import asyncio
from contextlib import asynccontextmanager
import plistlib
import subprocess

from .ble import Channel, Mouse, NOTIFY, ProtocolError, SERVICE, WRITE


def connected_ids():
    try:
        data = subprocess.check_output(["/usr/sbin/ioreg", "-r", "-c", "IOHIDDevice", "-a"],
                                       timeout=3, stderr=subprocess.DEVNULL)
        rows = plistlib.loads(data)
    except (OSError, subprocess.SubprocessError, ValueError):
        return set()
    return {str(r["PhysicalDeviceUniqueID"]).lower() for r in rows
            if r.get("VendorID") in (0x1532, 0x068e) and r.get("ProductID") == 0x0092
            and "bluetooth" in r.get("Transport", "").lower() and r.get("PhysicalDeviceUniqueID")}


@asynccontextmanager
async def macos_session():
    from bleak import BleakClient
    from bleak.backends.corebluetooth.CentralManagerDelegate import CentralManagerDelegate
    from bleak.backends.device import BLEDevice
    from bleak.exc import BleakBluetoothNotAvailableError
    from CoreBluetooth import CBUUID

    identifiers = connected_ids()
    if len(identifiers) != 1:
        raise ProtocolError("Подключите одну Naga Pro по Bluetooth. Отсоедините кабель и переведите переключатель в BT.")
    manager = CentralManagerDelegate()
    try:
        await asyncio.wait_for(manager.wait_until_ready(), timeout=12)
    except BleakBluetoothNotAvailableError as exc:
        raise ProtocolError(f"Проверьте Bluetooth и разрешение Naga Studio в настройках macOS. {exc}") from exc
    service = CBUUID.UUIDWithString_(SERVICE)
    peripherals = manager.central_manager.retrieveConnectedPeripheralsWithServices_([service])
    matches = [p for p in peripherals if str(p.identifier().UUIDString()).lower() in identifiers]
    if len(matches) != 1:
        raise ProtocolError("Сервис Bluetooth ещё недоступен. Разбудите мышь и нажмите «Обновить».")
    peripheral = matches[0]
    identifier = str(peripheral.identifier().UUIDString())
    device = BLEDevice(identifier, peripheral.name(), (peripheral, manager))
    async with BleakClient(device, services=[SERVICE], timeout=12) as client:
        channel = Channel(lambda frame: client.write_gatt_char(WRITE, frame, response=True))
        await client.start_notify(NOTIFY, lambda _, frame: channel.notify(frame))
        mouse = Mouse(channel)
        mouse.identity = identifier
        try:
            yield mouse
        finally:
            await client.stop_notify(NOTIFY)
