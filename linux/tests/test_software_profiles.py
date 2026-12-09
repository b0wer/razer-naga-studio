"""Software profiles: app matching, the store, and loading into slot 0."""

import struct
import tempfile
import unittest
from pathlib import Path

from nagasynapse.actions import Action
from nagasynapse.device import NagaDevice, ProfileData
from nagasynapse.software_profiles import (SOFTWARE_BASE, SoftwareProfiles, WindowInfo,
                                           pattern_matches)
from nagasynapse.transport import HidrawInfo, RazerError, Response

BUTTONS = [0x01, 0x02, 0x40, 0x41]


class MouseSim:
    """A mouse with flash slots, the active profile and the direct profile
    (slot 0), behaving the way the Naga V2 Pro was seen to: slot 0 is
    reloaded when the active profile changes, writes to the active profile
    are copied into slot 0, and writes to slot 0 stay there."""

    def __init__(self):
        self.flash = {1: self._profile(0x04), 2: self._profile(0x05)}
        self.active = 1
        self.direct = self._copy(self.flash[1])
        self.sent = []

    @staticmethod
    def _profile(key):
        return {"bindings": {(b, l): Action.keyboard(key).encode()
                             for b in BUTTONS for l in (0, 1)},
                "dpi": (1, [(800, 800)])}

    @staticmethod
    def _copy(p):
        return {"bindings": dict(p["bindings"]), "dpi": (p["dpi"][0], list(p["dpi"][1]))}

    def reload(self):
        self.direct = self._copy(self.flash[self.active])

    def _targets(self, slot):
        if slot == 0:
            return [self.direct]
        return [self.flash[slot]] + ([self.direct] if slot == self.active else [])

    def _slot(self, slot):
        return self.direct if slot == 0 else self.flash[slot]

    def command(self, cls, cid, args=b"", data_size=None, *, timeout=2.0, check=True):
        args = bytes(args)
        self.sent.append((cls, cid, args))
        out, status = bytearray(80), 2
        key = (cls, cid)
        if key == (0x02, 0x84):
            out[0] = len(BUTTONS)
            out[1:1 + len(BUTTONS)] = bytes(BUTTONS)
        elif key == (0x05, 0x84):
            out[0] = self.active
        elif key == (0x05, 0x04):
            if args[0] in self.flash:
                if args[0] != self.active:
                    self.active = args[0]
                    self.reload()
            else:
                status = 3
        elif key == (0x05, 0x88):
            status = 3
        elif key == (0x02, 0x0C):
            for p in self._targets(args[0]):
                p["bindings"][(args[1], args[2])] = args[3:10]
        elif key == (0x02, 0x8C):
            out[:3] = args[:3]
            out[3:10] = self._slot(args[0])["bindings"][(args[1], args[2])]
        elif key == (0x04, 0x06):
            stages = [struct.unpack(">BHH", args[3 + i * 7:8 + i * 7])[1:]
                      for i in range(args[2])]
            for p in self._targets(args[0]):
                p["dpi"] = (args[1], stages)
        elif key == (0x04, 0x86):
            active, stages = self._slot(args[0])["dpi"]
            out[:3] = bytes([args[0], active, len(stages)])
            for i, (x, y) in enumerate(stages):
                out[3 + i * 7:8 + i * 7] = struct.pack(">BHH", i + 1, x, y)
        elif key == (0x00, 0x8E):
            out[:2] = bytes([args[0], 1])
        elif key == (0x0B, 0x8B):
            status = 3
        if check and status != 2:
            raise RazerError("fail", status)
        return Response(status, 0x1F, data_size or len(args), cls, cid, bytes(out), b"")

    def close(self):
        pass

    def writes(self, slot=0):
        return [a for c, i, a in self.sent if (c, i) == (0x02, 0x0C) and a[0] == slot]


def device():
    sim = MouseSim()
    return NagaDevice(sim, HidrawInfo("/dev/null", 0x1532, 0x00A7, 0, "Naga V2 Pro")), sim


def software(key, buttons=BUTTONS):
    return ProfileData(slot=SOFTWARE_BASE, name="Game",
                       bindings={(b, l): Action.keyboard(key) for b in buttons for l in (0, 1)},
                       dpi_stages=[(1600, 1600), (3200, 3200)], dpi_active=2)


class DirectProfileTest(unittest.TestCase):
    def test_apply_writes_only_slot_0(self):
        dev, sim = device()
        dev.apply_direct(software(0x06))
        self.assertEqual(sim.flash[1], MouseSim._profile(0x04))
        self.assertEqual(sim.direct["bindings"][(0x40, 1)], Action.keyboard(0x06).encode())
        self.assertEqual(sim.direct["dpi"], (2, [(1600, 1600), (3200, 3200)]))
        self.assertTrue(dev.direct_intact())

    def test_only_differences_are_sent(self):
        dev, sim = device()
        data = software(0x06)
        data.bindings[(0x01, 0)] = Action.keyboard(0x04)  # same as the onboard profile
        dev.apply_direct(data)
        self.assertEqual(len(sim.writes()), 7)
        sim.sent.clear()
        data.bindings[(0x02, 1)] = Action.keyboard(0x07)
        dev.apply_direct(data)
        self.assertEqual(sim.writes(), [bytes([0, 0x02, 1]) + Action.keyboard(0x07).encode()])

    def test_restore_puts_the_onboard_profile_back(self):
        dev, sim = device()
        dev.apply_direct(software(0x06))
        dev.restore_direct()
        self.assertEqual(sim.direct, MouseSim._profile(0x04))

    def test_a_reload_is_noticed(self):
        dev, sim = device()
        dev.apply_direct(software(0x06))
        sim.reload()  # e.g. the mouse woke up
        self.assertFalse(dev.direct_intact())
        dev.apply_direct(software(0x06))  # re-reads slot 0
        self.assertEqual(sim.direct["bindings"][(0x01, 0)], Action.keyboard(0x06).encode())
        self.assertTrue(dev.direct_intact())

    def test_a_profile_switch_on_the_mouse_is_noticed(self):
        dev, sim = device()
        dev.apply_direct(software(0x06))
        sim.active = 2
        sim.reload()
        self.assertFalse(dev.direct_intact())

    def test_writes_to_the_active_profile_are_tracked(self):
        dev, sim = device()
        data = software(0x06)
        dev.apply_direct(data)
        dev.set_binding(1, 0x40, 0, Action.keyboard(0x08))  # also lands in slot 0
        sim.sent.clear()
        dev.apply_direct(data)
        self.assertEqual(sim.writes(), [bytes([0, 0x40, 0]) + Action.keyboard(0x06).encode()])
        dev.restore_direct()
        self.assertEqual(sim.direct["bindings"][(0x40, 0)], Action.keyboard(0x08).encode())

    def test_buttons_the_mouse_lacks_are_skipped(self):
        dev, sim = device()
        dev.apply_direct(software(0x06, buttons=BUTTONS + [0x6D]))
        self.assertNotIn(0x6D, {a[1] for a in sim.writes()})


class MatchTest(unittest.TestCase):
    window = WindowInfo(caption="ELDEN RING™", resource_class="steam_app_1245620",
                        resource_name="eldenring.exe", executable="wine64-preloader",
                        command="eldenring.exe")

    def test_patterns(self):
        for pattern, expected in [
            ("steam_app_1245620", True), ("STEAM_APP_*", True), ("eldenring.exe", True),
            ("*.exe", True), ("eldenring", False), ("title:elden ring*", True),
            ("title:*youtube*", False), ("", False), ("title:", False),
        ]:
            self.assertEqual(pattern_matches(pattern, self.window), expected, pattern)

    def test_label_skips_generic_names(self):
        # Proton outside Steam (here Bottles) gives every program this class.
        wow = WindowInfo(caption="World of Warcraft", resource_class="steam_proton",
                         resource_name="steam_proton", executable="wine64-preloader",
                         command="Wow.exe")
        self.assertEqual(wow.label, "Wow.exe")
        self.assertEqual(self.window.label, "steam_app_1245620")
        self.assertEqual(WindowInfo(resource_class="steam_proton").label, "steam_proton")

    def test_first_match_wins(self):
        store = SoftwareProfiles(Path("/nonexistent"))
        a = store.add(ProfileData(slot=0, name="A"), ["firefox"])
        b = store.add(ProfileData(slot=0, name="B"), ["*.exe"])
        c = store.add(ProfileData(slot=0, name="C"), ["steam_app_*"])
        self.assertEqual((a.id, b.id, c.id), (SOFTWARE_BASE, SOFTWARE_BASE + 1, SOFTWARE_BASE + 2))
        self.assertIs(store.match(self.window), b)
        self.assertIsNone(store.match(WindowInfo(resource_class="konsole")))
        self.assertIsNone(store.match(None))


class StoreTest(unittest.TestCase):
    def test_round_trip(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "software-profiles.json"
            store = SoftwareProfiles(path)
            store.auto_switch = False
            store.add(software(0x06), ["steam_app_*"])
            store.save()
            again = SoftwareProfiles(path)
            again.load()
            self.assertFalse(again.auto_switch)
            [profile] = again.profiles
            self.assertEqual(profile.apps, ["steam_app_*"])
            self.assertEqual(profile.data.name, "Game")
            self.assertTrue(profile.data.binding(0x40, 1).same_as(Action.keyboard(0x06)))
            self.assertEqual(profile.data.dpi_stages, [(1600, 1600), (3200, 3200)])

    def test_a_broken_file_is_kept(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "software-profiles.json"
            path.write_text("{not json")
            store = SoftwareProfiles(path)
            with self.assertRaises(ValueError):
                store.load()
            self.assertFalse(path.exists())
            self.assertEqual(len(list(Path(tmp).glob("software-profiles.json.bad-*"))), 1)


if __name__ == "__main__":
    unittest.main()
