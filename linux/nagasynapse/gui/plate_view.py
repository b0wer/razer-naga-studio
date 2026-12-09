"""Interactive top and left-side drawings of the original Razer Naga Pro."""

from PySide6.QtCore import QLineF, QPointF, QRectF, QSize, Qt, Signal
from PySide6.QtGui import (
    QColor, QFont, QFontMetricsF, QLinearGradient, QPainter, QPainterPath, QPen,
    QRadialGradient,
)
from PySide6.QtWidgets import QPushButton, QSizePolicy, QWidget

from ..layout import button_display_name as button_name

GRIDS = {
    "2 кнопки": [[5, 4]],
    "6 кнопок": [[80, 81, 82], [85, 84, 83]],
    "12 кнопок": [[66, 69, 72, 75], [65, 68, 71, 74], [64, 67, 70, 73]],
    "Корпус": [[1, 2, 3], [9, 10, 14], [52, 53], [11, 12]],
}
BODY_GROUP = "Корпус"
DIAGRAM_WIDTH, DIAGRAM_HEIGHT = 640, 305
CALLOUT_WIDTH, CALLOUT_HEIGHT = 181, 32
ACCENT = "#b4eb98"
SHELL_EDGE = "#637074"
SEAM = "#10171a"

# The rows in each column follow the physical targets from front to rear.
# The separate wheel anchors give scroll, click and tilt their own endpoints.
BODY_CALLOUTS = (
    (18, ((1, 44, 265, 47), (9, 86, 313, 54), (52, 129, 301, 79),
          (11, 172, 313, 126), (14, 251, 313, 270))),
    (441, ((2, 44, 358, 47), (53, 86, 325, 73), (3, 129, 313, 78),
           (10, 172, 313, 99), (12, 215, 313, 151))),
)
WHEEL = QRectF(303, 46, 20, 65)


def gradient(x, y, x2, y2, stops):
    fill = QLinearGradient(x, y, x2, y2)
    for pos, color in stops:
        fill.setColorAt(pos, QColor(color))
    return fill


def contour(start, *curves, closed=True):
    path = QPainterPath(QPointF(*start))
    for curve in curves:
        path.cubicTo(*curve)
    if closed:
        path.closeSubpath()
    return path


def paint_path(painter, path, fill, edge, width=1.0):
    painter.setBrush(Qt.BrushStyle.NoBrush if fill is None else fill)
    painter.setPen(Qt.PenStyle.NoPen if edge is None else QPen(QColor(edge), width))
    painter.drawPath(path)


def body_callouts():
    for x, column in BODY_CALLOUTS:
        left = x < DIAGRAM_WIDTH / 2
        for slot, y, anchor_x, anchor_y in column:
            label = QRectF(x, y - CALLOUT_HEIGHT / 2, CALLOUT_WIDTH, CALLOUT_HEIGHT)
            start = QPointF(label.right() if left else label.left(), y)
            elbow = QPointF(start.x() + (12 if left else -12), y)
            yield slot, label, (start, elbow, QPointF(anchor_x, anchor_y))


def side_key_rect(group, row, column):
    if group == "2 кнопки":
        return (QRectF(245, 91, 87, 47), QRectF(334, 85, 87, 47))[column]
    if group == "6 кнопок":
        return QRectF(251 + 55 * column, (93, 82, 86)[column] + 35 * row, 51, 32)
    return QRectF(251 + 42 * column + 5 * row, (96, 89, 84, 83)[column] + 38 * row, 38, 35)


class SideKey(QPushButton):
    """A regular keyboard-accessible button with a face drawn into the plate."""

    def __init__(self, label, slot, parent):
        super().__init__(label, parent)
        self.slot = slot

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.scale(self.width() / 100, self.height() / 60)
        if self.slot == 5:
            face = contour((4, 49), (10, 29, 19, 17, 31, 14), (53, 7, 75, 4, 92, 3),
                           (96, 3, 97, 7, 97, 13), (97, 22, 97, 32, 96, 41),
                           (62, 42, 33, 48, 9, 55), (5, 56, 2, 54, 4, 49))
        elif self.slot == 4:
            face = contour((4, 8), (31, 2, 68, 3, 92, 14), (97, 16, 99, 20, 95, 25),
                           (90, 34, 86, 42, 80, 50), (55, 44, 32, 44, 7, 46),
                           (4, 46, 3, 43, 3, 38), (3, 27, 4, 17, 4, 8))
        else:
            face = contour((3, 17), (2, 12, 4, 7, 9, 6), (29, 3, 56, 2, 81, 3),
                           (87, 3, 91, 6, 92, 12), (94, 24, 96, 38, 97, 47),
                           (98, 53, 95, 57, 91, 57), (66, 56, 40, 58, 18, 59),
                           (12, 59, 9, 56, 8, 50), (6, 40, 4, 28, 3, 17))
        if self.isChecked():
            colors = ((0, "#ddfacb"), (.46, ACCENT), (1, "#7ca96b"))
        elif self.underMouse():
            colors = ((0, "#708880"), (.38, "#50635e"), (1, "#29363a"))
        else:
            colors = ((0, "#566164"), (.24, "#3b4549"), (1, "#22292c"))
        edge = "#8a9e97" if self.isChecked() else "#697578"
        if self.hasFocus():
            edge = "#ddf7ff"
        paint_path(painter, face, gradient(18, 5, 34, 57, colors), edge, 2.5)
        painter.resetTransform()
        font = self.font()
        size = max(8, round(min(self.height() * .44, self.width() * .21, 17)))
        font.setPixelSize(size)
        font.setWeight(QFont.Weight.DemiBold)
        while QFontMetricsF(font).horizontalAdvance(self.text()) > self.width() - 9 and size > 7:
            size -= 1
            font.setPixelSize(size)
        painter.setFont(font)
        painter.setPen(QColor("#16291a" if self.isChecked() else "#e2f1e7"))
        painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, self.text())
        painter.end()


class PlateView(QWidget):
    selected = Signal(int)

    def __init__(self):
        super().__init__()
        self.setMinimumSize(330, 196)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.group = ""
        self.tiles = {}
        self.bounds = {}

    def sizeHint(self):
        return QSize(620, 312)

    def show_group(self, group):
        self.group = group
        for tile in self.tiles.values():
            tile.hide()
            tile.deleteLater()
        self.tiles, self.bounds = {}, {}
        if group == BODY_GROUP:
            for slot, box, _ in body_callouts():
                tile = QPushButton(button_name(slot), self)
                tile.setObjectName("MouseKey")
                self.add_tile(slot, box, tile)
        else:
            for row, slots in enumerate(GRIDS[group]):
                for column, slot in enumerate(slots):
                    title = button_name(slot).split()
                    label = title[0] if slot in (4, 5) else title[-1]
                    self.add_tile(slot, side_key_rect(group, row, column), SideKey(label, slot, self))
        self.position_tiles()
        self.update()

    def add_tile(self, slot, box, tile):
        name = button_name(slot)
        tile.setAccessibleName(name)
        tile.setToolTip(name)
        tile.setCheckable(True)
        tile.setCursor(Qt.CursorShape.PointingHandCursor)
        tile.clicked.connect(lambda _checked=False: self.selected.emit(slot))
        self.tiles[slot], self.bounds[slot] = tile, box
        tile.show()

    def selected_slot(self, slot):
        for number, tile in self.tiles.items():
            tile.setChecked(number == slot)
        self.update()

    def metrics(self):
        scale = min(self.width() / DIAGRAM_WIDTH, self.height() / DIAGRAM_HEIGHT)
        return (scale, (self.width() - DIAGRAM_WIDTH * scale) / 2,
                (self.height() - DIAGRAM_HEIGHT * scale) / 2)

    def position_tiles(self):
        scale, dx, dy = self.metrics()
        for slot, rect in self.bounds.items():
            tile = self.tiles[slot]
            tile.setGeometry(round(dx + scale * rect.x()), round(dy + scale * rect.y()),
                             round(scale * rect.width()), round(scale * rect.height()))
            if self.group == BODY_GROUP:
                font = tile.font()
                font.setWeight(QFont.Weight.DemiBold)
                size = max(8, min(15, round(16 * scale)))
                font.setPixelSize(size)
                while QFontMetricsF(font).horizontalAdvance(tile.text()) > tile.width() - 9 and size > 7:
                    size -= 1
                    font.setPixelSize(size)
                if tile.property("label_size") != size:
                    tile.setStyleSheet(f"font-size: {size}px;")
                    tile.setProperty("label_size", size)

    def resizeEvent(self, event):
        self.position_tiles()
        super().resizeEvent(event)

    def paintEvent(self, _event):
        if not self.group:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        scale, dx, dy = self.metrics()
        painter.translate(dx, dy)
        painter.scale(scale, scale)
        if self.group == BODY_GROUP:
            self.draw_shadow(painter, 323, 260, 118, 42)
            self.draw_top(painter)
            self.draw_callouts(painter)
        else:
            self.draw_shadow(painter, 325, 243, 279, 22)
            self.draw_side(painter)
        painter.end()

    @staticmethod
    def draw_shadow(painter, x, y, width, height):
        shadow = QRadialGradient(0, 0, 1)
        shadow.setColorAt(0, QColor(0, 0, 0, 175))
        shadow.setColorAt(1, QColor(0, 0, 0, 0))
        painter.save()
        painter.translate(x, y)
        painter.scale(width, height)
        painter.setBrush(shadow)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.drawEllipse(QPointF(0, 0), 1, 1)
        painter.restore()

    def draw_side(self, p):
        # Front at left. The hump peaks behind the wheel, and the rear tapers
        # sharply down to the almost flat base.
        wheel = contour((143, 133), (147, 118, 158, 109, 174, 106),
                        (189, 102, 202, 103, 207, 111), (193, 122, 171, 130, 143, 133))
        paint_path(p, wheel, gradient(151, 110, 170, 127, ((0, "#566160"), (1, "#263032"))),
                   SEAM, 1.4)
        rim = contour((147, 128), (156, 111, 183, 101, 202, 106), closed=False)
        paint_path(p, rim, None, "#7d9e78", 1.6)
        p.setPen(QPen(QColor("#20292b"), 1.5))
        for x, y in ((153, 125), (160, 120), (167, 116), (175, 114), (183, 112), (191, 110)):
            p.drawLine(QPointF(x, y), QPointF(x + 4, y + 6))

        shell = contour((65, 168), (81, 146, 136, 139, 192, 109),
                        (243, 80, 289, 56, 344, 55), (429, 49, 508, 89, 568, 156),
                        (579, 168, 579, 175, 575, 187), (566, 212, 552, 233, 537, 239),
                        (410, 241, 238, 239, 112, 239), (96, 239, 90, 226, 79, 210),
                        (69, 195, 58, 181, 65, 168))
        paint_path(p, shell, gradient(290, 55, 300, 240, (
            (0, "#555d60"), (.19, "#3c4448"), (.63, "#272f33"), (1, "#141b1e")
        )), SHELL_EDGE, 1.5)

        rail = contour((69, 173), (110, 157, 161, 133, 198, 112),
                       (252, 81, 287, 60, 346, 58), (424, 54, 505, 93, 569, 163),
                       (505, 113, 438, 74, 354, 72), (295, 71, 252, 89, 204, 119),
                       (153, 149, 105, 166, 77, 183), (74, 183, 71, 177, 69, 173))
        paint_path(p, rail, gradient(252, 59, 250, 170, (
            (0, "#636d70"), (.35, "#4a5458"), (1, "#2c363a")
        )), None)
        seam = contour((78, 183), (122, 162, 162, 143, 206, 117),
                       (253, 89, 294, 72, 354, 72), (431, 72, 508, 112, 569, 163), closed=False)
        paint_path(p, seam, None, SEAM, 2.2)

        flank = contour((111, 171), (158, 153, 199, 124, 234, 105),
                        (269, 86, 309, 76, 353, 77), (398, 77, 438, 89, 464, 105),
                        (483, 127, 488, 174, 468, 218), (453, 233, 421, 233, 389, 233),
                        (298, 233, 208, 235, 113, 233), (105, 226, 105, 199, 111, 171))
        paint_path(p, flank, gradient(270, 77, 280, 233, (
            (0, "#3d474b"), (.42, "#333b40"), (1, "#1a2226")
        )), "#222b2e")
        nose = contour((80, 190), (93, 198, 102, 219, 111, 232), closed=False)
        paint_path(p, nose, None, "#172023", 1.1)

        if self.group == "12 кнопок":
            bezel = contour((245, 99), (273, 83, 343, 76, 404, 77),
                            (416, 79, 420, 99, 423, 119), (430, 153, 440, 184, 435, 205),
                            (422, 214, 344, 221, 271, 214), (259, 204, 254, 172, 245, 99))
        else:
            if self.group == "2 кнопки":
                bezel = contour((240, 124), (243, 108, 258, 96, 281, 91),
                                (321, 78, 381, 76, 410, 88), (427, 95, 424, 107, 410, 128),
                                (385, 129, 342, 120, 289, 133), (262, 140, 239, 146, 240, 124))
            else:
                bezel = contour((240, 120), (242, 101, 254, 90, 277, 85),
                                (319, 74, 375, 74, 407, 82), (429, 90, 435, 120, 420, 145),
                                (401, 157, 376, 146, 350, 147), (307, 146, 282, 161, 253, 160),
                                (243, 154, 237, 139, 240, 120))
            grip = contour((220, 212), (244, 179, 287, 159, 333, 154),
                           (382, 149, 421, 157, 443, 205), (445, 213, 438, 216, 429, 216),
                           (365, 220, 286, 220, 224, 219), (219, 218, 218, 215, 220, 212))
            paint_path(p, grip, gradient(310, 156, 323, 221, (
                (0, "#252e32"), (1, "#1a2226")
            )), "#11181b", 1.6)
            p.save()
            p.setClipPath(grip)
            p.setPen(QPen(QColor("#3a4549"), 1.2))
            for y in range(157, 220, 5):
                for x in range(219 + y % 2 * 3, 443, 6):
                    p.drawLine(x, y, x + 2, y - 2)
            p.restore()
        paint_path(p, bezel, QColor("#101719"), "#4a565a", 1.2)

        sole = contour((92, 226), (145, 236, 364, 234, 516, 234),
                       (538, 234, 550, 227, 558, 221), closed=False)
        paint_path(p, sole, None, "#526064")

    def draw_top(self, p):
        # The right-hand finger rest widens below the right key. The left
        # edge is hollowed for the thumb and carries the removable plate.
        shell = contour((299, 12), (303, 16, 321, 16, 326, 12),
                        (340, 23, 370, 25, 379, 34), (387, 43, 377, 67, 405, 91),
                        (414, 98, 412, 106, 412, 120), (410, 167, 402, 212, 386, 245),
                        (370, 278, 345, 293, 313, 293), (275, 293, 248, 272, 237, 238),
                        (228, 213, 224, 194, 229, 174), (230, 160, 235, 146, 238, 125),
                        (241, 99, 230, 80, 234, 54), (236, 35, 249, 30, 267, 24),
                        (280, 21, 290, 17, 299, 12))
        paint_path(p, shell, gradient(241, 86, 406, 172, (
            (0, "#2a3338"), (.48, "#38434a"), (1, "#1b2327")
        )), SHELL_EDGE, 1.6)

        palm = contour((247, 66), (271, 54, 351, 53, 378, 62),
                       (380, 103, 371, 142, 374, 179), (377, 218, 386, 242, 372, 264),
                       (359, 285, 332, 294, 307, 292), (270, 290, 249, 270, 245, 244),
                       (238, 218, 252, 188, 256, 163), (262, 129, 247, 108, 244, 91),
                       (242, 81, 243, 73, 247, 66))
        paint_path(p, palm, gradient(261, 79, 374, 270, (
            (0, "#4d585d"), (.42, "#374147"), (.76, "#2b3439"), (1, "#1d262b")
        )), "#4b585d", 1.1)

        left_click = contour((299, 12), (279, 22, 248, 24, 239, 38),
                             (230, 54, 236, 77, 241, 92), (246, 108, 252, 118, 255, 131),
                             (262, 119, 279, 112, 298, 119), (298, 89, 298, 37, 299, 12))
        right_click = contour((326, 12), (343, 21, 368, 24, 378, 32),
                              (387, 42, 381, 76, 381, 93), (380, 109, 378, 123, 377, 132),
                              (363, 121, 352, 116, 327, 119), (327, 89, 325, 35, 326, 12))
        for slot, key in ((1, left_click), (2, right_click)):
            colors = ((0, "#68746e"), (.5, "#4c5a54"), (1, "#35413c")) if self.tiles[slot].isChecked() else (
                (0, "#5a6468"), (.29, "#485357"), (1, "#333d42")
            )
            paint_path(p, key, gradient(248, 19, 264, 133, colors), SEAM, 1.4)

        # A continuous recessed spine carries the rubber wheel and two DPI keys.
        spine = contour((299, 32), (300, 18, 324, 18, 326, 32),
                        (327, 72, 327, 122, 327, 160), (327, 168, 323, 172, 316, 172),
                        (310, 172, 302, 173, 300, 166), (298, 154, 298, 64, 299, 32))
        paint_path(p, spine, gradient(299, 0, 327, 0, (
            (0, "#151e21"), (.48, "#303a3e"), (1, "#141c20")
        )), "#11191c", 1.5)
        p.setPen(QPen(QColor("#111619"), 1.2))
        p.setBrush(gradient(303, 0, 323, 0, ((0, "#6e9877"), (.17, "#303a3c"),
                                            (.5, "#4a5558"), (.83, "#303a3c"), (1, "#6e9877"))))
        p.drawRoundedRect(WHEEL, 4, 4)
        p.setPen(QPen(QColor("#141c1f"), 1.8))
        for y in range(51, 109, 5):
            p.drawLine(QPointF(307, y), QPointF(319, y))
        for slot, y in ((11, 126), (12, 151)):
            selected = self.tiles[slot].isChecked()
            p.setPen(QPen(QColor("#a1c98d" if selected else "#657276"), 1.1))
            p.setBrush(QColor("#4c6551" if selected else "#2b363a"))
            p.drawRoundedRect(QRectF(305, y - 9, 16, 18), 4, 4)

        flank = contour((239, 121), (239, 147, 222, 174, 230, 206),
                        (232, 223, 236, 234, 242, 245), closed=False)
        paint_path(p, flank, None, "#788584", 1.2)
        rest = contour((387, 81), (400, 91, 407, 98, 407, 111),
                       (407, 157, 400, 205, 384, 243), closed=False)
        paint_path(p, rest, None, "#536167")

        # Subtle palm emblem and the location of the actual underside key.
        p.save()
        p.translate(313, 222)
        snake = contour((-1, 3), (-9, 3, -9, -6, -3, -9), (2, -11, 5, -8, 8, -9),
                        (13, -11, 9, -18, 16, -18), (18, -18, 19, -16, 20, -17), closed=False)
        for _ in range(3):
            paint_path(p, snake, None, "#75966f", 1.6)
            p.rotate(120)
        p.restore()
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(QColor("#70817c"), 1.2, Qt.PenStyle.DashLine))
        p.drawRoundedRect(QRectF(305, 264, 16, 12), 4, 4)

    def draw_callouts(self, p):
        for slot, _, (start, elbow, anchor) in body_callouts():
            selected = self.tiles[slot].isChecked()
            color = QColor(ACCENT if selected else "#748987")
            p.setPen(QPen(color, 1.6 if selected else 1.15))
            p.drawLines([QLineF(start, elbow), QLineF(elbow, anchor)])
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(color)
            p.drawEllipse(anchor, 3.1 if selected else 2.3, 3.1 if selected else 2.3)
