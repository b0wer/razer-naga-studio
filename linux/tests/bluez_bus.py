"""Integration check across a private D-Bus, using Naga Pro notification frames.

Run under dbus-run-session with DBUS_SYSTEM_BUS_ADDRESS=DBUS_SESSION_BUS_ADDRESS.
"""
import asyncio
from dbus_fast import BusType, PropertyAccess
from dbus_fast.aio import MessageBus
from dbus_fast.service import ServiceInterface, dbus_property, method
from nagasynapse.ble import bluez_session, SERVICE, WRITE, NOTIFY

DEVICE="/org/bluez/hci0/dev_11_22_33_44_55_66"
SERVICE_PATH=DEVICE+"/service0010"

class Device(ServiceInterface):
    def __init__(self):
        super().__init__("org.bluez.Device1")

    @dbus_property(access=PropertyAccess.READ)
    def Connected(self) -> "b": return True

    @dbus_property(access=PropertyAccess.READ)
    def Modalias(self) -> "s": return "usb:v1532p0092d0202"

class Service(ServiceInterface):
    def __init__(self):
        super().__init__("org.bluez.GattService1")
    @dbus_property(access=PropertyAccess.READ)
    def UUID(self) -> "s": return SERVICE
    @dbus_property(access=PropertyAccess.READ)
    def Device(self) -> "o": return DEVICE

class Characteristic(ServiceInterface):
    def __init__(self, uuid, exchange):
        super().__init__("org.bluez.GattCharacteristic1")
        self.uuid, self.exchange = uuid, exchange
        self.notifying=False
        self.value=b""
    @dbus_property(access=PropertyAccess.READ)
    def UUID(self) -> "s": return self.uuid
    @dbus_property(access=PropertyAccess.READ)
    def Service(self) -> "o": return SERVICE_PATH
    @dbus_property(access=PropertyAccess.READ)
    def Value(self) -> "ay": return self.value
    @method()
    def StartNotify(self): self.notifying=True
    @method()
    def StopNotify(self): self.notifying=False
    @method()
    def WriteValue(self, val: "ay", options: "a{sv}"):
        assert self.uuid==WRITE and options["type"].value=="request"
        self.exchange(bytes(val))
    def send(self,data):
        assert self.notifying
        self.value=data
        self.emit_properties_changed({"Value":data})

async def main():
    bus=await MessageBus(bus_type=BusType.SYSTEM).connect()
    await bus.request_name("org.bluez")
    original=bytes.fromhex("01010500000000")
    state=original
    header=None
    lamp=bytes.fromhex("03000000000000000000")
    def accept(frame):
        nonlocal header,state,lamp
        if header is not None:
            if header[4:] == bytes([16,3,0,4]):
                assert len(frame)==10
                lamp=frame
            else:
                assert frame[:3]==bytes([1,5,0]) and len(frame)==10
                state=frame[3:]
            notify.send(bytes([header[0],0,0,0,0,0,0,2])+bytes(12))
            header=None
        elif frame[4:]==bytes([16,131,0,4]):
            notify.send(bytes([frame[0],10,0,0,0,0,0,2])+bytes(12))
            notify.send(lamp)
        elif frame[5] in (3,4):
            header=frame
        else:
            assert frame[4:]==bytes([8,132,1,5])
            notify.send(bytes([frame[0],16,0,0,0,0,0,2])+b"x"*12)
            notify.send(bytes([5,0])+bytes(x for b in state for x in (b,b))+bytes(4))
    notify=Characteristic(NOTIFY,None)
    bus.export("/",ServiceInterface("test.Root"))
    bus.export(DEVICE,Device())
    bus.export(SERVICE_PATH,Service())
    bus.export(SERVICE_PATH+"/char0011",Characteristic(WRITE,accept))
    bus.export(SERVICE_PATH+"/char0012",notify)
    try:
        from nagasynapse.connection import bluez_connected
        assert await bluez_connected()==[DEVICE]
        async with bluez_session() as mouse:
            read, write=(16,131,0,4),(16,3,0,4)
            light=await mouse.value(read,10)
            desired=bytes.fromhex("02020002ff000000ff00")
            await mouse.update(read,write,desired,light)
            await mouse.update(read,write,light,desired)
            before=await mouse.binding(5)
            assert before==original
            new=bytes.fromhex("0202006b000000")
            await mouse.set_binding(5,1,new,before)
            await mouse.set_binding(5,1,before,new)
        assert state==original and not notify.notifying
        print("BlueZ D-Bus discovery, StartNotify, WriteValue, readback and StopNotify passed")
    finally:
        bus.disconnect()
if __name__=="__main__":
    asyncio.run(main())
