"""Regression cases for corrupt inputs, incomplete exchanges and failed writes."""

import json
import struct
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication, QMessageBox

from nagasynapse.actions import Action
from nagasynapse.ble import MODEL, CommandRejected
from nagasynapse.device import FlashFull, FlashUsage, NagaDevice, ProfileData, decode_profile_package, encode_meta
from nagasynapse.gui.bluetooth import BluetoothPage
from nagasynapse.gui.controller import Controller
from nagasynapse.gui.macros_page import MacrosPage
from nagasynapse.macros import Macro, MacroEvent, parse_steps
from nagasynapse.software_profiles import SoftwareProfiles
from nagasynapse.transport import DeviceDisconnected, HidrawInfo, RazerError


class ImportTests(unittest.TestCase):
    def test_invalid_macros_are_rejected_before_render_or_write(self):
        for obj in ([], 5, {"name": []}, {"id": "1"}, {"events": {}},
                    {"events": [{"type": "key", "code": 256}]},
                    {"events": [{"type": "mouse", "code": []}]},
                    {"events": [{"type": "key", "code": 4, "down": "false"}]},
                    {"events": [{"type": "media", "code": 65536}]},
                    {"events": [{"type": "system", "code": -1, "down": False}]},
                    {"events": [{"type": "wheel", "code": 10**30}]},
                    {"events": [{"type": "delay", "code": 10**30}]}):
            with self.subTest(obj=obj), self.assertRaises(ValueError):
                Macro.from_json(obj)

    def test_profile_package_rejects_malformed_and_duplicate_records(self):
        profile = ProfileData(2).to_json()
        assignment = {"button": 11, "layer": 0, "kind": 2, "data": "0004"}
        macro = Macro("Пример", parse_steps("a"), 1).to_json()
        for obj in (None, [], {**profile, "name": 9}, {**profile, "version": 2},
                    {**profile, "bindings": [assignment, assignment]},
                    {**profile, "bindings": [{**assignment, "layer": 2}]},
                    {**profile, "bindings": [{**assignment, "data": "01"}]},
                    {**profile, "lift_off": 65536}, {**profile, "dpi_stages": [[800, 800]] * 6},
                    {**profile, "macros": {}}, {**profile, "macros": [macro, macro]}):
            with self.subTest(obj=obj), self.assertRaises(ValueError):
                decode_profile_package(obj)
        _, macros = decode_profile_package({**profile, "bindings": [assignment], "macros": [macro]})
        self.assertEqual(macros[0].to_json(), macro)

    def test_cli_validates_the_entire_profile_before_publishing_a_macro(self):
        from nagasynapse.cli import _import_profile

        dev = SimpleNamespace(write_macro=lambda *args, **kwargs: self.fail("device write"))
        macro = Macro("Пример", parse_steps("a"), 1).to_json()
        with self.assertRaises(ValueError):
            _import_profile(dev, {"format": "bad", "macros": [macro]}, 1)


class FlashTests(unittest.TestCase):
    def device(self, command=None):
        info = HidrawInfo("simulated", 0x1532, 0x008F, 0, "Razer Naga Pro")
        return NagaDevice(SimpleNamespace(command=command), info)

    def test_invalid_or_changing_catalogue_never_looks_valid(self):
        entries = [
            [struct.pack(">34H", 1, 0, *([0] * 32))],
            [struct.pack(">34H", 0, 2, 1, 1, *([0] * 30))],
            [struct.pack(">34H", 0, 33, *range(1, 33)),
             struct.pack(">34H", 32, 34, 33, 34, *([0] * 30))],
            [struct.pack(">34H", 0, 4096, *([0] * 32))],
        ]
        for pages in entries:
            with self.subTest(pages=len(pages)), self.assertRaises(RazerError):
                replies = iter(pages)
                self.device(lambda *_args: SimpleNamespace(args=next(replies))).macro_ids()

    def test_invalid_macro_size_and_mismatched_fragment_stop_reading(self):
        for size in (0, 0xFFFFFFFF):
            with self.subTest(size=size), self.assertRaises(RazerError):
                self.device(lambda *_args: SimpleNamespace(args=struct.pack(">HI", 3, size))).macro_content(3)
        dev = self.device(lambda *_args: SimpleNamespace(args=struct.pack(">HIB", 4, 0, 2) + b"ab"))
        with patch.object(dev, "macro_size", return_value=2), self.assertRaises(RazerError):
            dev.macro_content(3)

    def test_import_of_missing_macro_reference_does_not_start_writing(self):
        dev = self.device()
        profile = ProfileData(1, bindings={(11, 0): Action.macro(99), (12, 0): Action.macro(7)})
        packaged = Macro("Копия", parse_steps("b"), 7)
        with patch.object(dev, "macro_ids", return_value=[2]), patch.object(dev, "write_macro") as write:
            with self.assertRaisesRegex(RazerError, "99"):
                dev.import_profile_macros(profile, [packaged])
            write.assert_not_called()

    def test_impossible_replacement_does_not_compact_or_delete(self):
        dev = self.device()
        with patch.object(dev, "macro_ids", return_value=[7]), patch.object(
            dev, "flash_usage", return_value=FlashUsage(124 * 1024, 256, 0)
        ), patch.object(dev, "macro_content", return_value=b"old"), patch.object(
            dev, "macro_meta", return_value=encode_meta("Старый")
        ), patch.object(dev, "compact_flash") as compact, patch.object(dev, "delete_macro") as delete:
            replacement = Macro("Замена", [MacroEvent("key", 4)] * 1024, 7)
            with self.assertRaises(FlashFull):
                dev.write_macro(replacement)
            compact.assert_not_called()
            delete.assert_not_called()

    def test_failed_write_restores_old_macro_or_keeps_a_recovery_copy(self):
        for unplugged in (False, True):
            with self.subTest(unplugged=unplugged), tempfile.TemporaryDirectory() as folder:
                original = (b"\x01\x04\x02\x04", encode_meta("Старый"))
                memory = {7: original}
                dev = self.device()

                def store(mid, content, meta):
                    memory[mid] = (content, meta)
                    if content != original[0]:
                        if unplugged:
                            raise DeviceDisconnected("Мышь отключена")
                        raise RazerError("Не записано")

                with patch("nagasynapse.device.backup_dir", return_value=Path(folder)), patch.object(
                    dev, "macro_ids", side_effect=lambda: sorted(memory)
                ), patch.object(dev, "flash_usage", return_value=FlashUsage(124 * 1024, 4096, 0)), patch.object(
                    dev, "macro_content", side_effect=lambda mid: memory[mid][0]
                ), patch.object(
                    dev, "macro_meta", side_effect=lambda mid: memory[mid][1]
                ), patch.object(dev, "_store_macro", side_effect=store), patch.object(
                    dev, "delete_macro", side_effect=memory.pop
                ):
                    expected_error = DeviceDisconnected if unplugged else RazerError
                    with self.assertRaisesRegex(expected_error, "сохранён" if unplugged else "восстановлена"):
                        dev.write_macro(Macro("Замена", parse_steps("b"), 7))
                if not unplugged:
                    self.assertEqual(memory[7], original)
                recovered = json.loads(next(Path(folder).glob("macro-7-*.json")).read_text())
                self.assertEqual(bytes.fromhex(recovered["content"]), original[0])


class LocalAndBluetoothTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import os

        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        cls.app = QApplication.instance() or QApplication([])

    def test_invalid_utf8_profiles_are_preserved(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "software-profiles.json"
            path.write_bytes(b"\xff\xfe\xff")
            store = SoftwareProfiles(path)
            store.add(ProfileData(0, "Открытый профиль"))
            with self.assertRaises(ValueError):
                store.load()
            self.assertEqual(len(store), 1)
            self.assertFalse(path.exists())
            self.assertEqual(next(Path(folder).glob("*.bad-*")).read_bytes(), b"\xff\xfe\xff")

    def test_failed_local_profile_save_does_not_change_runtime_state(self):
        ctl = Controller()
        try:
            profile = ctl.software.add(ProfileData(1, "Исходный", dpi_stages=[(800, 800)]), ["firefox"])
            pid = profile.id
            with patch.object(ctl.software, "save", side_effect=PermissionError("read-only")):
                ctl.set_binding(pid, 1, 0, Action.disabled())
                ctl.set_dpi_stages(pid, [(400, 400)], 1)
                ctl.rename_software(pid, "Новое имя")
                ctl.set_software_apps(pid, ["other"])
                ctl.set_auto_switch(False)
                ctl.delete_software(pid)
            self.assertIs(ctl.software.get(pid), profile)
            self.assertEqual((profile.data.name, profile.data.bindings, profile.data.dpi_stages, profile.apps),
                             ("Исходный", {}, [(800, 800)], ["firefox"]))
            self.assertTrue(ctl.software.auto_switch)
        finally:
            ctl.shutdown()

    def test_failed_draft_save_preserves_unsaved_editor(self):
        class ReadOnlySettings:
            def value(self, key, default=""):
                return default

            def setValue(self, key, value):
                pass

            def sync(self):
                pass

            def status(self):
                return QSettings.Status.AccessError

        ctl = Controller()
        try:
            with patch("nagasynapse.gui.macros_page.QSettings", return_value=ReadOnlySettings()):
                page = MacrosPage(ctl)
            page.new_macro()
            page._insert(parse_steps("a"))
            with patch.object(QMessageBox, "warning") as warn:
                page._save()
                warn.assert_called_once()
            self.assertFalse(page.drafts)
            self.assertIsNone(page.macro.id)
            self.assertTrue(page.has_unsaved_changes())
        finally:
            ctl.shutdown()

    def test_bluetooth_refresh_keeps_selected_profile_without_telemetry(self):
        from contextlib import asynccontextmanager

        class Jobs:
            def run(self, fn, done, failed, **_kwargs):
                try:
                    result = fn(None)
                except Exception as exc:
                    failed(exc)
                else:
                    done(result)

        class Mouse:
            identity = "mouse"

            async def inventory(self):
                return [1, 2, 4]

            async def value(self, key, length):
                if key[0] == 3:
                    return bytes([1])
                raise CommandRejected("Нет данных о заряде")

            async def binding(self, slot, target):
                if target == 4:
                    return Action.macro(7).encode()
                return MODEL.by_id[slot].default

            async def exchange(self, key):
                raise CommandRejected("Нет зон подсветки")

        mouse = Mouse()
        mouse.ch = mouse

        @asynccontextmanager
        async def session():
            yield mouse

        ui = BluetoothPage(Jobs(), session=session)
        self.assertEqual(ui.identity, mouse.identity)
        self.assertEqual(ui.summary, "Подключено · активный профиль 1")
        ui.target.setCurrentIndex(ui.target.findData(4))
        self.assertIn("ID 7", ui.current.text())
        ui.discover()
        self.assertEqual(ui.target.currentData(), 4)
        self.assertIn("ID 7", ui.current.text())
        ui.close()
