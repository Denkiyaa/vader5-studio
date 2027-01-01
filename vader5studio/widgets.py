"""Shared GUI parts: theme, controller drawing, action picker."""

from __future__ import annotations

import os

from evdev import ecodes
from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (QCheckBox, QComboBox, QFrame, QHBoxLayout, QLabel, QPushButton, QSlider, QVBoxLayout,
                               QWidget)

from . import config as cfg

ACCENT, BG, CARD, LINE, TEXT, DIM = "#ff6b2c", "#15171c", "#1e2128", "#323743", "#e9ebf0", "#9aa1b0"
OK, WARN = "#4cc38a", "#f0b429"

HERE = os.path.dirname(os.path.abspath(__file__)).replace("\\", "/")

STYLE = f"""
* {{ color: {TEXT}; font-size: 14px; }}
QMainWindow, QDialog, #page, QScrollArea, #content {{ background: {BG}; }}
QToolTip {{ background: {CARD}; border: 1px solid {LINE}; padding: 4px; }}
#side {{ background: #101216; border: none; outline: none; padding: 8px; }}
#side::item {{ padding: 10px 12px; border-radius: 8px; margin: 1px 0; color: {DIM}; }}
#side::item:hover {{ background: #1a1d23; }}
#side::item:selected {{ background: #2b211c; color: {ACCENT}; }}
#card {{ background: {CARD}; border: 1px solid {LINE}; border-radius: 12px; }}
#title {{ font-size: 22px; font-weight: 600; }}
#cardTitle {{ font-size: 15px; font-weight: 600; }}
#dim {{ color: {DIM}; }}
#banner {{ background: #33260f; border: 1px solid #6b5115; border-radius: 10px; }}
QPushButton {{ background: #2a2e38; border: 1px solid {LINE}; border-radius: 8px; padding: 7px 14px; }}
QPushButton:hover {{ border-color: {ACCENT}; }}
QPushButton:focus, QComboBox:focus, QLineEdit:focus, QSpinBox:focus {{ border-color: {ACCENT}; }}
QPushButton:checked, #primary {{ background: {ACCENT}; color: #1b0d05; border-color: {ACCENT}; font-weight: 600; }}
QPushButton:disabled, QComboBox:disabled, QCheckBox:disabled {{ color: #5d6371; }}
QComboBox, QLineEdit, QSpinBox {{ background: #14161b; border: 1px solid {LINE}; border-radius: 8px; padding: 6px 10px;
  min-height: 20px; }}
QComboBox::drop-down {{ border: none; width: 26px; }}
QComboBox::down-arrow, QSpinBox::down-arrow {{ image: url("{HERE}/down.svg"); width: 11px; height: 11px; }}
QSpinBox::up-arrow {{ image: url("{HERE}/up.svg"); width: 11px; height: 11px; }}
QSpinBox::up-button, QSpinBox::down-button {{ background: transparent; border: none; width: 22px; }}
QComboBox QAbstractItemView {{ background: {CARD}; border: 1px solid {LINE}; selection-background-color: #3a2a21; }}
QTableWidget, #list {{ background: #14161b; border: 1px solid {LINE}; border-radius: 8px; gridline-color: {LINE}; }}
#list::item {{ padding: 8px; }} #list::item:selected, QTableWidget::item:selected {{ background: #3a2a21; color: {ACCENT}; }}
QHeaderView::section {{ background: {CARD}; color: {DIM}; border: none; padding: 6px; }}
QSlider::groove:horizontal {{ height: 4px; background: {LINE}; border-radius: 2px; }}
QSlider::sub-page:horizontal {{ background: {ACCENT}; border-radius: 2px; }}
QSlider::handle:horizontal {{ background: {TEXT}; width: 16px; height: 16px; margin: -6px 0; border-radius: 8px; }}
QSlider::handle:horizontal:focus {{ background: {ACCENT}; }}
QCheckBox::indicator {{ width: 18px; height: 18px; border: 1px solid #505767; border-radius: 5px; background: #14161b; }}
QCheckBox::indicator:checked {{ background: {ACCENT}; border-color: {ACCENT}; image: url("{HERE}/check.svg"); }}
QCheckBox:focus {{ color: {ACCENT}; }}
QScrollBar:vertical {{ background: transparent; width: 10px; }}
QScrollBar::handle:vertical {{ background: {LINE}; border-radius: 5px; min-height: 30px; }}
QScrollBar::add-line, QScrollBar::sub-line, QScrollBar::add-page, QScrollBar::sub-page {{ background: none; height: 0; }}
"""

NAMES = {"UP": "D-pad ↑", "DOWN": "D-pad ↓", "LEFT": "D-pad ←", "RIGHT": "D-pad →", "SELECT": "Select", "START": "Start",
         "HOME": "Home", "L3": "L3 (left stick)", "R3": "R3 (right stick)", "FN": "FN (circle)", "TURBO": "Turbo"}
MOUSE = {"left": "Left click", "right": "Right click", "middle": "Middle click", "back": "Back", "forward": "Forward"}


def button_name(name: str) -> str:
    return NAMES.get(name, name)


def describe(action: str) -> str:
    kind, _, value = action.partition(":")
    if kind == "key":
        return " + ".join(v.removeprefix("KEY_").removeprefix("LEFT").title() or "Left" for v in value.split("+"))
    return {
        "default": "Default", "none": "Disabled", "shift": "Shift layer", "gyro": "Gyro",
        "gyro_pause": "Pause gyro", "profile_next": "Next profile", "pad": button_name(value),
        "mouse": MOUSE.get(value, value), "macro": f"Macro: {value}",
        "wheel": "Wheel ↑" if value == "up" else "Wheel ↓",
    }[kind]


def label(text: str, name: str = "", wrap: bool = False) -> QLabel:
    widget = QLabel(text)
    widget.setObjectName(name)
    widget.setWordWrap(wrap)
    return widget


def card(title: str = "", hint: str = "") -> tuple[QFrame, QVBoxLayout]:
    frame = QFrame(objectName="card")
    box = QVBoxLayout(frame)
    box.setContentsMargins(18, 16, 18, 16)
    box.setSpacing(12)
    if title:
        box.addWidget(label(title, "cardTitle"))
    if hint:
        box.addWidget(label(hint, "dim", True))
    return frame, box


class NoWheel:
    """Keeps a setting from changing when the page is scrolled over it."""

    def wheelEvent(self, event):  # noqa: N802
        event.ignore()


class Combo(NoWheel, QComboBox):
    chosen = Signal(object)

    def __init__(self, options=()):
        super().__init__()
        self.fill(options)
        self.activated.connect(lambda _i: self.chosen.emit(self.currentData()))

    def fill(self, options) -> None:
        self.clear()
        for value, text in options:
            self.addItem(text, value)

    def select(self, value) -> None:
        self.setCurrentIndex(max(0, self.findData(value)))


class _Slider(NoWheel, QSlider):
    pass


class Slider(QWidget):
    changed = Signal(float)

    def __init__(self, text: str, low: float, high: float, step: float, show, hint: str = ""):
        super().__init__()
        self._step, self._show = step, show
        self.slider = _Slider(Qt.Orientation.Horizontal)
        self.slider.setRange(round(low / step), round(high / step))
        self.slider.setAccessibleName(text)
        self.value_label = label("")
        self.value_label.setMinimumWidth(76)
        self.value_label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        name = label(text)
        name.setFixedWidth(190)
        row = QHBoxLayout()
        row.addWidget(name)
        row.addWidget(self.slider, 1)
        row.addWidget(self.value_label)
        box = QVBoxLayout(self)
        box.setContentsMargins(0, 0, 0, 0)
        box.setSpacing(2)
        box.addLayout(row)
        if hint:
            box.addWidget(label(hint, "dim", True))
        self.slider.valueChanged.connect(self._moved)
        self._quiet = False

    def value(self) -> float:
        return round(self.slider.value() * self._step, 4)

    def set(self, value: float) -> None:
        self._quiet = True
        self.slider.setValue(round(value / self._step))
        self.value_label.setText(self._show(self.value()))
        self._quiet = False

    def _moved(self, _value) -> None:
        self.value_label.setText(self._show(self.value()))
        if not self._quiet:
            self.changed.emit(self.value())


def percent(value: float) -> str:
    return f"{round(value * 100)}%"


def row(text: str, widget: QWidget) -> QHBoxLayout:
    layout = QHBoxLayout()
    name = label(text)
    name.setFixedWidth(190)
    name.setBuddy(widget)
    layout.addWidget(name)
    layout.addWidget(widget, 1)
    return layout


class Check(QCheckBox):
    def __init__(self, text: str, on_change):
        super().__init__(text)
        self.clicked.connect(on_change)


class KeyCapture(QPushButton):
    """Click, then press a key or combination."""

    captured = Signal(str)

    def __init__(self):
        super().__init__()
        self.setCheckable(True)
        self._down: list[str] = []
        self.show_action("")
        self.toggled.connect(self._toggled)

    def show_action(self, action: str) -> None:
        self._text = describe(action) if action.startswith("key:") else "Choose key…"
        self.setText(self._text)

    def _toggled(self, on: bool) -> None:
        self._down.clear()
        self.setText("Press a key…" if on else self._text)
        (self.grabKeyboard if on else self.releaseKeyboard)()

    def keyPressEvent(self, event):  # noqa: N802
        if not self.isChecked():
            return super().keyPressEvent(event)
        if event.isAutoRepeat():
            return
        # Qt's native scan code is the evdev code + 8 on X11 and Wayland, whatever the keyboard layout.
        name = ecodes.KEY.get(event.nativeScanCode() - 8)
        name = name[0] if isinstance(name, (list, tuple)) else name
        if name and cfg.key_code(name) and name not in self._down:
            self._down.append(name)
            self.setText(describe("key:" + "+".join(self._down)))

    def keyReleaseEvent(self, event):  # noqa: N802
        if not self.isChecked():
            return super().keyReleaseEvent(event)
        if not event.isAutoRepeat() and self._down:
            action = "key:" + "+".join(self._down)
            self.setChecked(False)
            self.show_action(action)
            self.captured.emit(action)

    def focusOutEvent(self, event):  # noqa: N802
        self.setChecked(False)
        super().focusOutEvent(event)


KINDS = (("default", "Default"), ("pad", "Controller button"), ("key", "Keyboard key"), ("mouse", "Mouse button"),
         ("wheel", "Mouse wheel"), ("macro", "Macro"), ("shift", "Shift layer (hold)"),
         ("gyro", "Gyro toggle / hold"), ("gyro_pause", "Pause gyro (hold)"), ("profile_next", "Next profile"),
         ("none", "Disabled"))


class ActionEditor(QWidget):
    changed = Signal(str)

    def __init__(self, kinds=None):
        super().__init__()
        self.kind = Combo([k for k in KINDS if kinds is None or k[0] in kinds])
        self.value = Combo()
        self.key = KeyCapture()
        self._macros: list[str] = []
        box = QHBoxLayout(self)
        box.setContentsMargins(0, 0, 0, 0)
        for widget in (self.kind, self.value, self.key):
            box.addWidget(widget, 1)
        self.kind.setAccessibleName("Action type")
        self.value.setAccessibleName("Action")
        self.kind.chosen.connect(self._kind_chosen)
        self.value.chosen.connect(lambda v: self.changed.emit(f"{self.kind.currentData()}:{v}"))
        self.key.captured.connect(self.changed)

    def set_macros(self, names) -> None:
        self._macros = list(names)

    def _options(self, kind: str):
        return {"pad": [(b, button_name(b)) for b in cfg.PAD_TARGETS], "mouse": list(MOUSE.items()),
                "wheel": [("up", "Up"), ("down", "Down")],
                "macro": [(m, m) for m in self._macros] or [(None, "Create a macro first")]}.get(kind)

    def _show_kind(self, kind: str) -> None:
        options = self._options(kind)
        self.value.setVisible(options is not None)
        self.value.fill(options or ())
        self.key.setVisible(kind == "key")

    def set(self, action: str) -> None:
        kind, _, value = action.partition(":")
        self.kind.select(kind)
        self._show_kind(kind)
        self.key.show_action(action)
        if value and kind != "key":
            self.value.select(value)

    def _kind_chosen(self, kind: str) -> None:
        self._show_kind(kind)
        self.key.show_action("")
        if kind == "key":
            self.key.setFocus()
            self.key.setChecked(True)
        elif self.value.count():
            if self.value.currentData() is not None:
                self.changed.emit(f"{kind}:{self.value.currentData()}")
        else:
            self.changed.emit(kind)


class ControllerView(QWidget):
    """Diagram of the controller. Pressed buttons light up; buttons are clickable."""

    clicked = Signal(str)
    W, H = 640, 430
    ROUND = {"A": (478, 178), "B": (510, 146), "X": (446, 146), "Y": (478, 114), "Z": (540, 184), "C": (508, 212),
             "SELECT": (276, 112), "START": (364, 112), "HOME": (320, 82), "TURBO": (290, 397), "FN": (350, 397),  # at the bottom of the controller; Turbo is on the left seen from the front
             "L3": (170, 140), "R3": (404, 222)}
    BOX = {"UP": (222, 196, 28, 28), "DOWN": (222, 252, 28, 28), "LEFT": (194, 224, 28, 28), "RIGHT": (250, 224, 28, 28),
           "LT": (110, 4, 88, 24), "RT": (442, 4, 88, 24), "LB": (110, 34, 88, 22), "RB": (442, 34, 88, 22),
           "LM": (208, 34, 44, 22), "RM": (388, 34, 44, 22),
           "M2": (196, 372, 56, 24), "M4": (196, 402, 56, 24), "M1": (388, 372, 56, 24), "M3": (388, 402, 56, 24)}

    def __init__(self, clickable: bool = False):
        super().__init__()
        self.setMinimumSize(430, 290)
        self.clickable = clickable
        self.setMouseTracking(clickable)
        self.pressed: set[str] = set()
        self.sticks, self.triggers = [0, 0, 0, 0], [0, 0]
        self.selected: str | None = None
        self.mapped: set[str] = set()
        self._hover: str | None = None
        self.setAccessibleName("Controller diagram")

    def set_input(self, message: dict) -> None:
        self.pressed = set(message["buttons"])
        self.sticks, self.triggers = message["sticks"], message["triggers"]
        self.update()

    def clear(self) -> None:
        self.set_input({"buttons": [], "sticks": [0] * 4, "triggers": [0, 0]})

    def _view(self) -> tuple[float, float, float]:
        scale = min(self.width() / self.W, self.height() / self.H)
        return scale, (self.width() - self.W * scale) / 2, (self.height() - self.H * scale) / 2

    def _radius(self, name: str) -> float:
        return 34 if name in ("L3", "R3") else 13 if name in ("SELECT", "START", "HOME", "FN", "TURBO") else 16

    def _at(self, point) -> str | None:
        scale, left, top = self._view()
        x, y = (point.x() - left) / scale, (point.y() - top) / scale
        for name, (cx, cy) in self.ROUND.items():
            if (x - cx) ** 2 + (y - cy) ** 2 <= (self._radius(name) + 2) ** 2:
                return name
        return next((n for n, (bx, by, w, h) in self.BOX.items() if bx <= x <= bx + w and by <= y <= by + h), None)

    def mouseMoveEvent(self, event):  # noqa: N802
        hover = self._at(event.position())
        if hover != self._hover:
            self._hover = hover
            self.setCursor(Qt.CursorShape.PointingHandCursor if hover else Qt.CursorShape.ArrowCursor)
            self.setToolTip(button_name(hover) if hover else "")
            self.update()

    def mousePressEvent(self, event):  # noqa: N802
        name = self._at(event.position()) if self.clickable else None
        if name:
            self.clicked.emit(name)

    def _pens(self, painter: QPainter, name: str) -> None:
        on = name in self.pressed
        painter.setBrush(QColor(ACCENT if on else "#2a2e38"))
        edge = TEXT if name == self.selected else ACCENT if name in self.mapped or name == self._hover else "#4a5060"
        painter.setPen(QPen(QColor(edge), 2.4 if name == self.selected else 1.4))

    def paintEvent(self, _event):  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        scale, left, top = self._view()
        painter.translate(left, top)
        painter.scale(scale, scale)
        body = QPainterPath(QPointF(150, 62))
        body.cubicTo(230, 50, 410, 50, 490, 62)
        body.cubicTo(575, 72, 600, 200, 612, 300)
        body.cubicTo(618, 372, 550, 376, 516, 318)
        body.cubicTo(492, 276, 470, 272, 436, 272)
        body.lineTo(204, 272)
        body.cubicTo(170, 272, 148, 276, 124, 318)
        body.cubicTo(90, 376, 22, 372, 28, 300)
        body.cubicTo(40, 200, 65, 72, 150, 62)
        painter.setPen(QPen(QColor(LINE), 2))
        painter.setBrush(QColor("#191c22"))
        painter.drawPath(body)
        font = QFont(self.font())
        font.setPixelSize(12)
        painter.setFont(font)
        painter.setPen(QColor(DIM))
        painter.drawText(QRectF(0, 344, self.W, 20), Qt.AlignmentFlag.AlignCenter, "Back and bottom buttons")
        center = Qt.AlignmentFlag.AlignCenter
        for name, (x, y, w, h) in self.BOX.items():
            self._pens(painter, name)
            painter.drawRoundedRect(QRectF(x, y, w, h), 6, 6)
            if name in ("LT", "RT"):
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(QColor(ACCENT))
                painter.drawRoundedRect(QRectF(x, y, w * self.triggers[name == "RT"] / 255, h), 6, 6)
            painter.setPen(QColor("#1b0d05" if name in self.pressed else TEXT))
            text = {"UP": "↑", "DOWN": "↓", "LEFT": "←", "RIGHT": "→"}.get(name, name)
            painter.drawText(QRectF(x, y, w, h), center, text)
        for name, (x, y) in self.ROUND.items():
            radius = self._radius(name)
            if name in ("L3", "R3"):
                painter.setPen(QPen(QColor(LINE), 2))
                painter.setBrush(QColor("#101216"))
                painter.drawEllipse(QPointF(x, y), radius + 4, radius + 4)
                offset = 0 if name == "L3" else 2
                x += self.sticks[offset] / 32767 * 14
                y -= self.sticks[offset + 1] / 32767 * 14
                radius = 23
            self._pens(painter, name)
            painter.drawEllipse(QPointF(x, y), radius, radius)
            painter.setPen(QColor("#1b0d05" if name in self.pressed else TEXT))
            text = {"SELECT": "⧉", "START": "☰", "HOME": "⌂", "FN": "○", "TURBO": "T"}.get(name, name)
            painter.drawText(QRectF(x - 24, y - 12, 48, 24), center, text)
        painter.end()


class CurveView(QWidget):
    """Graph of the stick or trigger response with its current position."""

    def __init__(self):
        super().__init__()
        self.setFixedSize(170, 170)
        self.function = lambda x: x
        self.live = 0.0

    def set_live(self, value: float) -> None:
        self.live = min(1.0, value)
        self.update()

    def paintEvent(self, _event):  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        size, pad = self.width() - 16, 8
        painter.setPen(QPen(QColor(LINE), 1))
        painter.setBrush(QColor("#14161b"))
        painter.drawRoundedRect(QRectF(pad, pad, size, size), 6, 6)
        painter.setPen(QPen(QColor(LINE), 1, Qt.PenStyle.DashLine))
        painter.drawLine(QPointF(pad, pad + size), QPointF(pad + size, pad))

        def point(x: float) -> QPointF:
            return QPointF(pad + x * size, pad + (1 - max(0.0, min(1.0, self.function(x)))) * size)

        path = QPainterPath(point(0))
        for i in range(1, 101):
            path.lineTo(point(i / 100))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(QColor(ACCENT), 2))
        painter.drawPath(path)
        if self.live > 0.01:
            painter.setBrush(QColor(TEXT))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.drawEllipse(point(self.live), 5, 5)
        painter.end()
