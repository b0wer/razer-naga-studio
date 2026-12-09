import os
import unittest
from contextlib import asynccontextmanager
from unittest.mock import patch

from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication
from nagasynapse.actions import Action
from nagasynapse.ble import MODEL, Mouse
from nagasynapse.connection import Connection, choose_connection
from nagasynapse.gui.bluetooth import BluetoothPage
from nagasynapse.gui.controller import Controller
from nagasynapse.gui.macros_page import MacrosPage
from nagasynapse.lighting import LightEffect, LightingError
from nagasynapse.macros import Macro, parse_steps


class ProtocolTests(unittest.TestCase):
    def test_active_transport(self):
        usb = [(0x0090, "rx"), (0x008f, "cable")]
        self.assertEqual(choose_connection(usb, ["paired"]), Connection("cable", "cable"))
        self.assertEqual(choose_connection(usb[:1], ["paired"]), Connection("bluetooth", "paired"))
        self.assertEqual(choose_connection(usb[:1], []), Connection("receiver", "rx"))
        self.assertIsNone(choose_connection([], []))
        with self.assertRaises(ValueError):
            choose_connection([(0x8f, "a"), (0x8f, "b")], [])

    def test_device_frames(self):
        for raw, kind, count in [
            ("0301280100ff0000ff00", "spectrum", 0), ("02000000000000000000", "breath", 0),
            ("020100011ca063000000", "breath", 1), ("020200021ca063aabbcc", "breath", 2),
            ("050002011c5070000000", "reactive", 1), ("00000000000000000000", "none", 0),
            ("01000001338066000000", "static", 1)]:
            value = LightEffect.decode(bytes.fromhex(raw))
            self.assertEqual((value.kind, len(value.colors)), (kind, count))
            self.assertEqual(LightEffect.decode(value.encode()), value)
        self.assertIsNone(LightEffect.decode(bytes.fromhex("020200020000")))
        with self.assertRaises(LightingError):
            LightEffect("reactive", ((11, 22, 33),), 8).encode()

    def test_bluetooth_shortcuts(self):
        for spec, expected in [("ctrl+c", Action.keyboard(6, 1)), ("click:back", Action.mouse(4)),
                               ("4, 100ms, 7", None), ("+shift", None), ("+a,+b,-a,-b", None)]:
            self.assertEqual(Macro(events=parse_steps(spec)).button_shortcut(), expected)


class GuiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        cls.app = QApplication.instance() or QApplication([])

    def test_bluetooth_effect_workflow(self):
        class Jobs:
            def run(self, fn, done, fail, **kwargs):
                try:
                    value = fn(None)
                except Exception as exc:
                    fail(exc)
                else:
                    done(value)
        class Channel:
            def __init__(self):
                self.states = {zone: bytes.fromhex("03000000000000000000") for zone in (1, 4, 5)}
                self.levels = {zone: bytes([191]) for zone in self.states}
                self.writes = []
            async def exchange(self, key, data=b""):
                group, command, target, zone = key
                if group == 16 and command in (3, 5):
                    self.writes.append((key, data))
                    (self.states if command == 3 else self.levels)[zone] = data
                    return b""
                if group == 16 and command in (131,133):
                    return (self.states if command == 131 else self.levels)[zone]
                if group == 8:
                    return bytes([target, zone, 0]) + MODEL.by_id[zone].default
                return bytes([1,4,5]) if group == 16 else bytes([1])
        channel = Channel()
        dev = Mouse(channel)
        dev.identity = "test"
        @asynccontextmanager
        async def session():
            yield dev
        page = BluetoothPage(Jobs(), session=session)
        page.tabs.setCurrentWidget(page.lights)
        ui = page.lights
        ui.zone.setCurrentIndex(ui.zone.findData("logo"))
        ui.effect.setCurrentIndex(ui.effect.findData("breath"))
        ui.mode.setCurrentIndex(ui.mode.findData(2))
        ui.save.click()
        self.assertEqual(channel.writes[-1][0], (16,3,0,4))
        self.assertEqual(channel.states[4], ui.selected().encode().ljust(10,b"\x00"))
        self.assertFalse(ui.save.isEnabled())
        self.assertEqual(channel.levels[4], bytes([191]))
        ui.slider.setValue(20)
        ui.set_level.click()
        self.assertEqual(channel.levels[4], bytes([51]))
        ui.zone.setCurrentIndex(ui.zone.findData("scroll"))
        self.assertEqual(ui.effect.currentData(), "spectrum")
        self.assertEqual(ui.slider.value(), 75)
        ui.effect.setCurrentIndex(ui.effect.findData("reactive"))
        channel.states[1] = bytes(10)
        ui.save.click()
        self.assertIn("изменилась",page.status.text())
        self.assertFalse(ui.save.isEnabled())
        self.assertEqual(len(channel.writes), 2)
        page.close()

    def test_edit_draft_then_publish(self):
        import tempfile
        with tempfile.TemporaryDirectory() as temp:
            prefs = QSettings(temp + "/macro.ini", QSettings.Format.IniFormat)
            ctl = Controller()
            with patch("nagasynapse.gui.macros_page.QSettings", return_value=prefs):
                editor = MacrosPage(ctl)
                editor.new_macro()
                editor.name.setText("Цифры")
                editor._insert(parse_steps("4, 100ms, 7"))
                editor._save()
                mid = editor.macro.id
                self.assertLess(mid,0)
                self.assertFalse(editor.assign_btn.isEnabled())
                other = MacrosPage(ctl)
                other.open_macro(mid)
                self.assertEqual(other.macro.encode(), editor.macro.encode())
                other.set_connection(True)
                def save(macro, then):
                    self.assertIsNone(macro.id)
                    macro.id = 11
                    ctl.macros[11] = macro
                    then(11)
                with patch.object(ctl, "save_macro", side_effect=save):
                    other._save()
                self.assertEqual(other.macro.id,11)
                self.assertNotIn(mid, other.drafts)
                self.assertTrue(other.assign_btn.isEnabled())
            ctl.shutdown()
