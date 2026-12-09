"""Browser history shortcuts stored in the mouse as keyboard assignments."""
import sys

from ..actions import Action

BROWSER_LABELS = {"back": "Назад в браузере", "forward": "Вперёд в браузере"}


def history_action(direction, platform=None):
    if direction not in BROWSER_LABELS:
        raise ValueError(direction)
    if (platform or sys.platform) == "darwin":
        return Action.keyboard(0x30 if direction == "forward" else 0x2f, 0x08)
    return Action.keyboard(0x4f if direction == "forward" else 0x50, 0x04)


def history_label(action):
    for direction, label in BROWSER_LABELS.items():
        if history_action(direction) == action:
            return label
    return None
