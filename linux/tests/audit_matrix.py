"""Non-destructive scenario matrix. Run with QT_QPA_PLATFORM=offscreen PYTHONPATH=. python3 tests/audit_matrix.py."""

import asyncio
import itertools
import random

from PySide6.QtCore import QLineF, QPointF
from PySide6.QtWidgets import QApplication
from nagasynapse import layout
from nagasynapse.actions import Action, Kind, MouseFn
from nagasynapse.ble import MODEL, BindingReplyError, CommandRejected
from nagasynapse.connection import choose_connection
from nagasynapse.device import ProfileData, decode_profile_package
from nagasynapse.gui import theme
from nagasynapse.gui.assign import AssignPanel, CATEGORIES
from nagasynapse.gui.bluetooth import BluetoothPage
from nagasynapse.gui.lighting_page import EffectEditor
from nagasynapse.gui.mouse_canvas import CX, _callouts
from nagasynapse.gui.plate_view import GRIDS, PlateView
from nagasynapse.lighting import NAGA_EFFECTS, LightEffect
from nagasynapse.macros import Macro, MacroEvent, key, delay

randomizer = random.Random(253)
count = {}

def tick(group):
    count[group] = count.get(group, 0) + 1

for wired, receiver, bt in itertools.product(range(3), repeat=3):
    usb = [(0x008F, f"/usb{i}") for i in range(wired)] + [(0x0090, f"/rx{i}") for i in range(receiver)]
    bt_paths = [f"/bt{i}" for i in range(bt)]
    kind, length = next(((kind, n) for kind, n in (
        ("cable", wired), ("bluetooth", bt), ("receiver", receiver)
    ) if n), (None, 0))
    try:
        route = choose_connection(usb, bt_paths)
    except ValueError:
        assert length > 1
    else:
        assert length < 2 and (route.kind if route else None) == kind
    tick("Маршруты подключения")

for index in range(2500):
    u = randomizer.randrange(1, 255)
    mods = randomizer.randrange(256)
    actions = (Action.keyboard(u, mods), Action.keyboard(u, mods, turbo_ms=300),
               Action.mouse(randomizer.choice(list(MouseFn))), Action.consumer(randomizer.randrange(65536)),
               Action.macro(randomizer.randrange(1, 65536), randomizer.choice([
                   Kind.MACRO_TIMES, Kind.MACRO_HOLD, Kind.MACRO_TOGGLE, Kind.MACRO_SEQUENCE
               ]), randomizer.randrange(1, 256)))
    for act in actions:
        assert Action.decode(act.encode()) == act and Action.from_json(act.to_json()) == act
        tick("Кодирование назначений")
    macro = Macro(str(index), [key(u, True), delay(randomizer.randint(1, 150000)),
                              MacroEvent("wheel", randomizer.randint(-260, 260)), key(u, False)])
    checksum = macro.encode()
    assert Macro.decode(checksum, strict=True).encode() == checksum
    assert Macro.from_json(macro.to_json()).encode() == checksum
    tick("Круговой обмен макросами")
    profile = ProfileData(3, f"Набор «{index}»", {(1, 0): actions[0], (11, 1): actions[-1]},
                          [(400, 800), (20000, 30000)], dpi_active=2)
    assert decode_profile_package(profile.to_json(), 3)[0] == profile
    tick("Круговой обмен профилями")

app = QApplication([])
theme.apply(app)

for model in layout.MODELS.values():
    layout.use_model(model.key)
    links = []
    for c in _callouts():
        left = c.card.left() < CX
        start = QPointF(c.card.right() if left else c.card.left(), c.card.center().y())
        elbow = QPointF(start.x() + (14 if left else -14), start.y())
        links.append((QLineF(start, elbow), QLineF(elbow, c.anchor)))
    for one, two in itertools.combinations(links, 2):
        assert all(a.intersects(b)[0] != QLineF.IntersectionType.BoundedIntersection for a in one for b in two)
        tick("Проверка старой схемы кнопок")
    panel = AssignPanel()
    panel.resize(304, 400)
    panel.set_macros({7: "Макрос <Пример>"})
    panel.update_categories()
    panel.show()
    for button, layer, category in itertools.product(model.buttons, (0, 1), CATEGORIES):
        name, _ = category
        if name == "scroll" and 0x6D not in model.by_id:
            continue
        panel.edit(button.id, layer, Action.decode(button.default))
        panel.cats.setCurrentIndex(panel.cats.findData(name))
        assert panel.button == button.id and panel.layer == layer
        assert panel.cats.currentData() == name
        action = panel.pages[name].action()
        assert action is None or Action.decode(action.encode()) == action
        tick("Категории редактора кнопок")
    panel.close()

view = PlateView()
view.show()
for width, height, group in itertools.product((330, 420, 470, 614, 780, 1100), (196, 260, 400), GRIDS):
    view.resize(width, height)
    view.show_group(group)
    app.processEvents()
    tiles = list(view.tiles.values())
    assert all(view.rect().contains(tile.geometry()) for tile in tiles)
    assert not any(a.geometry().intersects(b.geometry()) for a, b in itertools.combinations(tiles, 2))
    assert not view.grab().isNull()
    tick("Геометрия панелей")
view.close()

effect_inputs = [LightEffect(kind, colors, speed) for kind, colors, speed in (
    ("none", (), 2), ("spectrum", (), 2),
    ("static", ((0, 128, 255),), 2), ("breath", (), 2),
    ("breath", ((1, 3, 5),), 2), ("breath", ((255, 0, 0), (0, 0, 255)), 2),
    *(("reactive", ((250, 40, 80),), n) for n in range(1, 5)),
)]
effect = EffectEditor()
effect.resize(440, 470)
effect.set_effects(NAGA_EFFECTS)
for zone, level, state in itertools.product(("logo", "scroll"), (0, 1, 50, 99, 100), effect_inputs):
    effect.set_zones([zone])
    effect.load(state, round(level * 255 / 100))
    assert effect.selected() == state and effect.slider.value() == level, (zone, level, state, effect.selected(), effect.slider.value())
    assert LightEffect.decode(state.encode()) == state
    tick("Варианты подсветки")
effect.close()

async def scan():
    for unavailable, result in itertools.product([b.id for b in MODEL.buttons], (BindingReplyError, CommandRejected)):
        class Mouse:
            async def binding(self, slot, target):
                if slot == unavailable:
                    raise result("simulated")
                return Action.macro(slot).encode() if slot in (11, 75) else MODEL.by_id[slot].default
        for first in (1, 11, 75):
            bindings, unread = await BluetoothPage.scan_profile_bindings(Mouse(), 2, first)
            assert unread == 1 and unavailable not in bindings
            for slot in (11, 75):
                if slot != unavailable:
                    assert bindings[slot].macro_id == slot
            tick("Частичные ответы Bluetooth")
asyncio.run(scan())

for name, ran in count.items():
    print(f"{name}: {ran}")
print(f"Всего: {sum(count.values())}")
