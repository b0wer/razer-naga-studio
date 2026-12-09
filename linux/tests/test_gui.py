import asyncio
import os
import unittest
from contextlib import asynccontextmanager
from itertools import combinations
from PySide6.QtCore import QLineF
from PySide6.QtWidgets import QApplication
from nagasynapse.gui.bluetooth import BluetoothPage, GRIDS
from nagasynapse.gui.mouse_canvas import plate_tiles
from nagasynapse.connection import Connection
from nagasynapse.ble import MODEL
from nagasynapse.actions import Action
from nagasynapse import layout

class GuiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("QT_QPA_PLATFORM","offscreen")
        cls.app = QApplication.instance() or QApplication([])
        layout.use_model("naga-pro")

    def test_plate_click_targets(self):
        for group in ["side2","side6","side12"]:
            tiles = plate_tiles(group)
            self.assertEqual({n for n,r in tiles},{b.id for b in MODEL.buttons if b.group==group})
            self.assertFalse(any(a.intersects(b) for i,(n,a) in enumerate(tiles) for _,b in tiles[i+1:]))

    def test_six_physical_positions(self):
        expected = [[80, 81, 82], [85, 84, 83]]
        tiles = sorted(plate_tiles("side6"), key=lambda tile: (tile[1].y(), tile[1].x()))
        self.assertEqual([slot for slot, rect in tiles], expected[0] + expected[1])
        self.assertEqual(GRIDS["6 кнопок"], expected)

    def test_history_shortcuts_match_platform_and_usb_picker(self):
        from nagasynapse.gui.assign import BrowserPage
        from nagasynapse.gui.navigation import history_action, history_label

        for platform, back, forward in [("darwin", "0202082f000000", "02020830000000"),
                                        ("linux", "02020450000000", "0202044f000000")]:
            self.assertEqual(history_action("back", platform).encode().hex(), back)
            self.assertEqual(history_action("forward", platform).encode().hex(), forward)
        editor = BrowserPage()
        editor.load(history_action("forward"))
        self.assertEqual(history_label(editor.action()), "Вперёд в браузере")

    def test_diagram_geometry_and_key_labels(self):
        from nagasynapse.gui.plate_view import PlateView, button_name
        view = PlateView()
        for width in [380, 620]:
            view.resize(width, 260)
            for group, rows in GRIDS.items():
                view.show_group(group)
                self.assertEqual(set(view.tiles), {slot for row in rows for slot in row})
                for slot, tile in view.tiles.items():
                    self.assertEqual(tile.accessibleName(), button_name(slot))
                    self.assertTrue(view.rect().contains(tile.geometry()))
                    self.assertFalse(any(tile.geometry().intersects(other.geometry())
                                         for n,other in view.tiles.items() if n != slot))
                    view.selected_slot(slot)
                    self.assertEqual([k for k,b in view.tiles.items() if b.isChecked()], [slot])

    def test_body_callout_lines_do_not_intersect(self):
        from nagasynapse.gui.plate_view import body_callouts

        callouts = list(body_callouts())
        self.assertCountEqual([slot for slot, _, _ in callouts],
                              [slot for row in GRIDS["Корпус"] for slot in row])
        for (first, _, first_route), (second, _, second_route) in combinations(callouts, 2):
            for start, end in zip(first_route, first_route[1:]):
                for other_start, other_end in zip(second_route, second_route[1:]):
                    intersection, _ = QLineF(start, end).intersects(QLineF(other_start, other_end))
                    self.assertNotEqual(intersection, QLineF.IntersectionType.BoundedIntersection,
                                        f"Callouts for {first} and {second} cross")

    def test_quit_during_connection_closes_pending_handle(self):
        from unittest.mock import MagicMock, patch
        from nagasynapse.gui.controller import Controller

        handle = MagicMock()
        handle.macro_catalogue.return_value = {}, []
        with patch("nagasynapse.gui.controller.NagaDevice.open", return_value=handle):
            controller = Controller()
            controller.connect_device()
            controller.shutdown()
            self.app.processEvents()
            controller.shutdown()
        handle.close.assert_called_once()
        self.assertFalse(controller.connected)

    def test_bluetooth_is_a_page_in_the_main_window(self):
        from unittest.mock import patch
        from nagasynapse.gui.controller import Controller
        from nagasynapse.gui.main_window import MainWindow

        controller = Controller()
        window = MainWindow(controller)
        with patch.object(controller, "run", new=lambda *args, **kwargs: None):
            window.open_bluetooth()
            page = window.bt_page
            self.assertIs(window.outer.currentWidget(), page)
            self.assertFalse(page.isWindow())
            window._connection(False, "No USB cable")
            self.assertIs(window.outer.currentWidget(), page)
            with patch.object(controller, "connect_device"):
                window.route = Connection("bluetooth", "unit")
                page.busy = False
                window.show_route(Connection("receiver", "hid-unit"))
                controller.connect_device.assert_called_once_with("hid-unit")
            self.assertIs(window.outer.currentWidget(), window.disconnected)
            window.open_bluetooth()
            self.assertIs(window.outer.currentWidget(), page)
        controller.shutdown()
        window.deleteLater()

    def test_macro_target_identifies_press_and_requires_confirmation(self):
        from PySide6.QtCore import QEvent, Qt
        from PySide6.QtGui import QKeyEvent
        from nagasynapse.gui.macro_target import MacroTargetDialog

        picker = MacroTargetDialog(None, MODEL, "side6")
        picker.show()
        picker.set_bindings({2: Action.mouse(2), 80: Action.keyboard(0x1E),
                             81: Action.keyboard(0x1F), 64: Action.keyboard(0x1E)})
        self.app.processEvents()
        def press_one():
            event = QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_1, Qt.KeyboardModifier.NoModifier, "1")
            self.app.sendEvent(picker.capture, event)
        press_one()
        self.assertEqual(picker.slot, 80)
        self.assertTrue(picker.confirm.isEnabled())
        self.assertTrue(picker.isVisible())
        picker.set_bindings({80: Action.keyboard(0x1E), 81: Action.keyboard(0x1E)})
        press_one()
        self.assertIsNone(picker.slot)
        self.assertFalse(picker.confirm.isEnabled())
        picker.diagram.tiles[81].click()
        self.assertEqual(picker.slot, 81)
        picker.confirm.click()
        self.assertEqual(picker.result(), 1)

    def test_bluetooth_macro_list_keeps_results_across_bad_button_replies(self):
        from nagasynapse.ble import CommandRejected, decode_binding
        from nagasynapse.gui.controller import Controller
        from nagasynapse.gui.macros_page import MacrosPage

        requests = []

        class FakeMouse:
            async def binding(self, slot, target):
                requests.append((slot, target))
                if slot == 1:
                    return decode_binding(b"", slot, target)
                if slot == 4:
                    raise CommandRejected("Кнопка недоступна.")
                if slot == 11:
                    return Action.macro(1).encode()
                if slot == 75:
                    return Action.macro(7).encode()
                return MODEL.by_id[slot].default

        bindings, unread = asyncio.run(BluetoothPage.scan_profile_bindings(FakeMouse(), 2, 11))
        self.assertEqual(requests[0], (11, 2))
        self.assertEqual(len(requests), len(MODEL.buttons))
        self.assertEqual(unread, 2)

        ctl = Controller()
        editor = MacrosPage(ctl)
        try:
            editor.show_hardware_refs(bindings, 2, unread=unread)
            self.assertEqual(editor.hardware_refs, {1: ["Корпус · DPI +"],
                                                    7: ["12 кнопок · Кнопка 12"]})
            self.assertIn("Макрос №1 · Корпус · DPI +", editor.list.item(0).text())
            editor.show_hardware_refs({11: Action.macro(1)}, 2, pending=True)
            self.assertIn("Макрос №1", editor.list.item(0).text())
            editor.show_hardware_refs({11: Action.macro(1)}, 2, failed=True)
            self.assertIn("Макрос №1", editor.list.item(0).text())
            self.assertIn("Не удалось обновить", editor.source_note.text())
        finally:
            ctl.shutdown()

    def test_read_select_and_save(self):
        class Jobs:
            def run(self,operation,done,failed,**options):
                try:
                    result=operation(None)
                except Exception as exc:
                    failed(exc)
                else:
                    done(result)
        class Fake:
            identity="/unit"
            async def inventory(self): return [1,2]
            async def value(self,k,n): return bytes([1])
            async def exchange(self,k): return bytes([1,4,5])
            async def binding(self,s,t): return self.bindings.get((s,t), MODEL.by_id[s].default)
            async def set_binding(self,s,t,v,b):
                assert await self.binding(s,t)==b
                self.bindings[s,t]=v
        dev=Fake()
        dev.ch=dev
        dev.bindings={}
        @asynccontextmanager
        async def session():
            yield dev
        ui=BluetoothPage(Jobs(),session=session)
        for i,slot in [(2,75),(1,85),(0,4)]:
            ui.surface.setCurrentIndex(i)
            ui.tiles[slot].click()
            ui.target.setCurrentIndex(1)
            ui.action.setCurrentIndex(ui.action.findData(3))
            self.assertTrue(ui.apply.isEnabled(),ui.status.text())
            ui.apply.click()
            self.assertEqual(dev.bindings[(slot,2)],Action.mouse(3).encode())
        from nagasynapse.gui.navigation import history_action
        ui.surface.setCurrentIndex(0)
        ui.tiles[5].click()
        ui.target.setCurrentIndex(0)
        ui.action.setCurrentIndex(ui.action.findData("forward"))
        ui.apply.click()
        self.assertEqual(dev.bindings[(5,1)], history_action("forward").encode())
        self.assertFalse(ui.apply.isEnabled())
        ui.read_current()
        self.assertEqual(ui.action.currentData(), "forward")
        self.assertEqual(ui.current.text(), "Вперёд в браузере")
        self.assertFalse(ui.apply.isEnabled())
        ui.surface.setCurrentIndex(1)
        self.assertEqual(ui.action.currentData(), "key")
        self.assertFalse(ui.apply.isEnabled())  # Firmware uses length 1 for factory keys.
        from nagasynapse.macros import Macro, parse_steps

        ui.set_drafts({-1: Macro("Цифра", parse_steps("4"), -1)})
        ui.assign_draft(75, -1)
        self.assertEqual((ui.surface.currentIndex(), ui.slot), (2, 75))
        self.assertTrue(ui.tiles[75].isChecked())
        self.assertEqual(ui.macro_choice.currentData(), -1)
        self.assertEqual(ui.proposed_binding(), Action.keyboard(0x21).encode())
        ui.close()
