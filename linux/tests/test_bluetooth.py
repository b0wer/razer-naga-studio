import unittest
from nagasynapse.ble import Channel, Mouse, ProtocolError, decode_binding, decode_stages, edit_stage, endpoints, SERVICE, WRITE, NOTIFY

TABLE = bytes.fromhex("020501900190019001022003200320030340064006400604800c800c800c050019001900")
PANEL_READ = bytes.fromhex("55000202010100002323000000000000")

class FramingTests(unittest.IsolatedAsyncioTestCase):
    async def test_unsolicited_and_padding(self):
        async def write(frame):
            c.notify(bytes.fromhex("0100000000000003"))
            c.notify(bytes([frame[0],16,0,0,0,0,0,2]) + b"stale bytes!")
            c.notify(PANEL_READ + bytes(4))
        c = Channel(write)
        self.assertEqual(await Mouse(c).binding(85,3), bytes.fromhex("02010023000000"))

    async def test_fragmentation_and_failure(self):
        frames = []
        async def write(frame):
            frames.append(frame)
            if len(frames) == 3:
                c.notify(bytes.fromhex("3000000000000005"))
        c = Channel(write)
        with self.assertRaises(ProtocolError):
            await c.exchange((11,4,1,0),TABLE)
        self.assertEqual([len(f) for f in frames], [8,20,16])

    async def test_stale_or_failed_write(self):
        class Sim:
            async def exchange(self, key, data=b""):
                if key[1] == 4:
                    return b""
                return PANEL_READ
        mouse = Mouse(Sim())
        with self.assertRaisesRegex(ProtocolError,"изменилось"):
            await mouse.set_binding(85,3,bytes(7),bytes(7))
        with self.assertRaisesRegex(ProtocolError,"не совпало"):
            await mouse.set_binding(85,3,bytes(7),PANEL_READ[2::2])

class CodecTests(unittest.TestCase):
    def test_read_shape(self):
        self.assertEqual(decode_binding(PANEL_READ,85,3).hex(),"02010023000000")
        for invalid in [PANEL_READ[:-1],PANEL_READ[1:],PANEL_READ.replace(b"\x55",b"\x54")]:
            with self.assertRaises(ProtocolError):
                decode_binding(invalid,85,3)

    def test_naga_pro_profile_factory_and_custom_reply_formats(self):
        captures = ((1, "01010101010101010000000000000000", "01010100000000"),
                    (0x50, "50010202020200001e1e000000000000", "0202001e000000"),
                    (0x0B, "0b000306030100010100010000000000", "03030001010000"))
        for slot, raw, expected in captures:
            with self.subTest(slot=slot):
                self.assertEqual(decode_binding(bytes.fromhex(raw), slot, 2).hex(), expected)
        with self.assertRaises(ProtocolError):
            decode_binding(bytes.fromhex("01020101010101010000000000000000"), 1, 2)

    def test_dpi_preserves_every_other_stage_and_ids(self):
        self.assertEqual(decode_stages(TABLE)[0],1)
        mutation = edit_stage(TABLE,3,1200,True)
        self.assertEqual(decode_stages(mutation)[0],3)
        self.assertEqual(decode_stages(mutation)[1][3],(1200,1200))
        touched = {0,24,25,26,27}
        for index,b in enumerate(TABLE):
            if index not in touched:
                self.assertEqual(mutation[index], b)
        with self.assertRaises(ProtocolError):
            edit_stage(TABLE[:7],0,100,False)

    def test_bluez_device_service_scope(self):
        objects = {
            "/m":{"org.bluez.Device1":{"Connected":True,"Modalias":"usb:v1532p0092d0202"}},
            "/m/s":{"org.bluez.GattService1":{"Device":"/m","UUID":SERVICE}},
            "/w":{"org.bluez.GattCharacteristic1":{"Service":"/m/s","UUID":WRITE}},
            "/n":{"org.bluez.GattCharacteristic1":{"Service":"/m/s","UUID":NOTIFY}}}
        self.assertEqual(endpoints(objects),("/w","/n"))
        objects["/wrong"] = objects["/m"]
        with self.assertRaises(ProtocolError):
            endpoints(objects)
        del objects["/wrong"]
        objects["/m"]["org.bluez.Device1"]["Modalias"]="usb:v1532p00A9d0202"
        with self.assertRaises(ProtocolError):
            endpoints(objects)
