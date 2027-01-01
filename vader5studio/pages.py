"""Settings pages."""

from __future__ import annotations

import copy

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QColorDialog, QDialog, QDialogButtonBox, QHBoxLayout, QHeaderView,
                               QInputDialog, QLineEdit, QListWidget, QListWidgetItem, QMessageBox, QPushButton,
                               QScrollArea, QSpinBox, QTableWidget, QVBoxLayout, QWidget)

from . import config as cfg, games
from .client import Settings, service
from .protocol import EFFECTS
from .widgets import (DIM, ActionEditor, Check, Combo, ControllerView, CurveView, NoWheel, Slider, button_name, card,
                      describe, label, percent, row)


class Page(QScrollArea):
    title = ""
    section: str | None = None  # section that can be customized per profile

    def __init__(self, settings: Settings):
        super().__init__()
        self.settings, self.client = settings, settings.client
        self.setWidgetResizable(True)
        self.setFrameShape(self.Shape.NoFrame)
        content = QWidget(objectName="content")
        self.setWidget(content)
        self.box = QVBoxLayout(content)
        self.box.setContentsMargins(28, 22, 28, 28)
        self.box.setSpacing(16)
        head = QHBoxLayout()
        head.addWidget(label(self.title, "title"))
        head.addStretch(1)
        self.scope_note = label("", "dim")
        self.scope_reset = QPushButton("Back to general")
        self.scope_reset.clicked.connect(self._reset_scope)
        head.addWidget(self.scope_note)
        head.addWidget(self.scope_reset)
        self.box.addLayout(head)
        self.build()
        self.box.addStretch(1)
        settings.changed.connect(self.reload)
        self.reload()

    def _reset_scope(self) -> None:
        self.settings.clear(self.section)

    def _update_scope(self) -> None:
        scoped = bool(self.section and self.settings.profile())
        custom = scoped and self.settings.is_custom(self.section)
        self.scope_note.setText(f"Specific to profile “{self.settings.scope}”" if custom else
                                "Using the general setting; changing it applies to this profile only" if scoped else "")
        self.scope_reset.setVisible(custom)

    def reload(self) -> None:
        self._update_scope()
        self.refresh()

    def store(self, value: dict) -> None:
        self.settings.set(self.section, value)
        self._update_scope()

    def build(self) -> None: ...

    def refresh(self) -> None: ...

    def on_status(self, status: dict) -> None: ...

    def on_input(self, message: dict) -> None: ...


class Overview(Page):
    title = "Overview"

    def build(self):
        cards = QHBoxLayout()
        self.values = {}
        for key, name in (("model", "Controller"), ("battery", "Battery"), ("link", "Connection"), ("profile", "Active profile")):
            frame, box = card()
            box.setSpacing(4)
            box.addWidget(label(name, "dim"))
            self.values[key] = label("–", "cardTitle", True)
            box.addWidget(self.values[key])
            cards.addWidget(frame, 1)
        self.box.addLayout(cards)
        frame, box = card("Live view", "Press buttons and move the sticks to test the controller.")
        self.view = ControllerView()
        self.view.setMinimumHeight(360)
        box.addWidget(self.view)
        self.box.addWidget(frame)
        line = QHBoxLayout()
        line.addWidget(label("Switch profile manually"))
        self.profile = Combo()
        self.profile.chosen.connect(lambda name: self.client.call("select_profile", name=name))
        line.addWidget(self.profile)
        line.addWidget(label("Switches by itself when a game with a profile starts.", "dim", True), 1)
        self.box.addLayout(line)

    def refresh(self):
        current = self.profile.currentData()
        self.profile.fill([(None, "General")] + [(p["name"], p["name"]) for p in self.settings.config["profiles"]])
        self.profile.select(current)

    def on_status(self, s):
        on = s.get("connected")
        self.values["model"].setText((s.get("model") or "Not connected") + (f"\nFirmware {s['firmware']}" if s.get("firmware") else ""))
        battery = s.get("battery")
        self.values["battery"].setText("–" if battery is None else f"{battery}%" + (" · charging" if s.get("charging") else ""))
        self.values["link"].setText(f"{'Wireless receiver' if s['wireless'] else 'USB cable'}\n{s['rate']:.0f} reports/s" if on else "–")
        self.values["profile"].setText(s.get("profile") or "General")
        self.profile.select(s.get("profile"))
        if not on:
            self.view.clear()

    def on_input(self, message):
        self.view.set_input(message)


class Buttons(Page):
    title = "Buttons"
    section = "buttons"

    def build(self):
        self.current = "M1"
        layers = QHBoxLayout()
        self.normal, self.shift = QPushButton("Normal", checkable=True), QPushButton("Shift layer", checkable=True)
        for button, section in ((self.normal, "buttons"), (self.shift, "shift_buttons")):
            button.clicked.connect(lambda _c, s=section: self._layer(s))
            layers.addWidget(button)
        layers.addWidget(label("The Shift layer is a second set of assignments, active while a button assigned to “Shift layer” is held.", "dim", True), 1)
        self.box.addLayout(layers)
        body = QHBoxLayout()
        frame, box = card("", "Click a button in the drawing or press it on the controller to edit it.")
        self.view = ControllerView(clickable=True)
        self.view.clicked.connect(self._select)
        box.addWidget(self.view, 1)
        body.addWidget(frame, 3)
        frame, box = card()
        self.name = label("", "cardTitle")
        self.editor = ActionEditor()
        self.editor.changed.connect(lambda action: self._edit(action=action))
        self.note = label("", "dim", True)
        self.turbo = Slider("Turbo", 0, 30, 1, lambda v: f"{v:.0f} /s" if v else "Off")
        self.turbo.changed.connect(lambda v: self._edit(turbo=int(v)))
        self.toggle = Check("Press once to start, press again to stop", lambda on: self._edit(turbo_toggle=on))
        reset = QPushButton("Reset this button")
        reset.clicked.connect(lambda: self._edit(action="default", turbo=0, turbo_toggle=False, redraw=True))
        for widget in (self.name, self.editor, self.note, self.turbo, self.toggle, reset):
            box.addWidget(widget)
        box.addWidget(label("Assigned buttons", "cardTitle"))
        self.summary = label("", "dim", True)
        box.addWidget(self.summary)
        box.addStretch(1)
        body.addWidget(frame, 2)
        self.box.addLayout(body)

    def _layer(self, section):
        self.section = section
        self.reload()

    def _select(self, name):
        self.current = name
        self.refresh()

    def _edit(self, redraw=False, **changes):
        table = self.settings.get(self.section)
        binding = {"action": "default", "turbo": 0, "turbo_toggle": False} | table.get(self.current, {}) | changes
        if binding["action"] == "default" and not binding["turbo"]:
            table.pop(self.current, None)
        else:
            table[self.current] = binding
        self.store(table)
        self._summary(table)
        if redraw:
            self.refresh()

    def _summary(self, table):
        self.view.mapped = set(table)
        self.view.update()
        lines = [f"{button_name(b)} → {describe(v['action'])}" + (f" · turbo {v['turbo']}/s" if v["turbo"] else "")
                 for b, v in table.items()]
        self.summary.setText("\n".join(lines) or "No assignments yet.")
        action = table.get(self.current, {}).get("action", "default")
        self.toggle.setEnabled(bool(table.get(self.current, {}).get("turbo")))
        self.turbo.setEnabled(action.split(":")[0] in ("default", "pad", "key", "mouse"))
        self.note.setText("The controller only sends a short tap for the Turbo button, so “hold” actions do not work "
                          "on it." if self.current == "TURBO" else "")
        self.note.setVisible(self.current == "TURBO")

    def refresh(self):
        self.normal.setChecked(self.section == "buttons")
        self.shift.setChecked(self.section == "shift_buttons")
        table = self.settings.get(self.section)
        binding = table.get(self.current, {})
        self.view.selected = self.current
        self.name.setText(button_name(self.current))
        self.editor.set_macros(self.settings.config["macros"])
        self.editor.set(binding.get("action", "default"))
        self.turbo.set(binding.get("turbo", 0))
        self.toggle.setChecked(binding.get("turbo_toggle", False))
        self._summary(table)

    def on_input(self, message):
        fresh = [b for b in message["buttons"] if b not in self.view.pressed]
        self.view.set_input(message)
        if fresh and not self.editor.key.isChecked():
            self._select(fresh[0])


class Spin(NoWheel, QSpinBox):
    pass


class Macros(Page):
    title = "Macros"
    STEP = {"action": "pad:A", "kind": "tap", "delay": 50}

    def build(self):
        self.recording = None
        body = QHBoxLayout()
        frame, box = card("Macros")
        frame.setFixedWidth(230)
        self.list = QListWidget(objectName="list")
        self.list.currentRowChanged.connect(lambda _r: self._show())
        box.addWidget(self.list)
        for text, action in (("New macro", self._add), ("Rename", self._rename), ("Delete", self._delete)):
            button = QPushButton(text)
            button.clicked.connect(action)
            box.addWidget(button)
        body.addWidget(frame)
        self.panel, box = card()
        self.mode = Combo((("once", "Play once"), ("hold", "Repeat while held"), ("toggle", "Toggle, repeat while on")))
        self.mode.chosen.connect(lambda v: self._change(mode=v))
        self.gap = Spin(minimum=0, maximum=60000, singleStep=10, suffix=" ms")
        self.gap.valueChanged.connect(lambda v: self._change(gap=v))
        box.addLayout(row("Playback", self.mode))
        box.addLayout(row("Delay between repeats", self.gap))
        self.table = QTableWidget(0, 3)
        self.table.setHorizontalHeaderLabels(["Action", "Type", "Then wait"])
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.table.setColumnWidth(1, 130)
        self.table.setColumnWidth(2, 130)
        self.table.verticalHeader().setDefaultSectionSize(48)
        self.table.setMinimumHeight(330)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        box.addWidget(self.table)
        buttons = QHBoxLayout()
        self.record = QPushButton("Record from controller", checkable=True)
        self.record.toggled.connect(self._record)
        for text, action in (("Add step", self._add_step), ("Up", lambda: self._move(-1)),
                             ("Down", lambda: self._move(1)), ("Delete step", self._delete_step)):
            button = QPushButton(text)
            button.clicked.connect(action)
            buttons.addWidget(button)
        buttons.addStretch(1)
        buttons.addWidget(self.record)
        box.addLayout(buttons)
        self.hint = label("To assign the macro to a button, choose “Macro” on the Buttons page.", "dim", True)
        box.addWidget(self.hint)
        body.addWidget(self.panel, 1)
        self.box.addLayout(body)

    @property
    def name(self):
        item = self.list.currentItem()
        return item.text() if item else None

    @property
    def macro(self):
        return self.settings.config["macros"].get(self.name)

    def refresh(self):
        current = self.name
        names = list(self.settings.config["macros"])
        self.list.blockSignals(True)
        self.list.clear()
        self.list.addItems(names)
        self.list.setCurrentRow(names.index(current) if current in names else 0 if names else -1)
        self.list.blockSignals(False)
        self._show()

    def _show(self):
        macro = self.macro
        self.panel.setEnabled(macro is not None)
        self.table.setRowCount(0)
        if macro is None:
            return
        self.mode.select(macro["mode"])
        self.gap.blockSignals(True)
        self.gap.setValue(int(macro["gap"]))
        self.gap.blockSignals(False)
        for index, step in enumerate(macro["steps"]):
            self.table.insertRow(index)
            editor = ActionEditor(("pad", "key", "mouse", "wheel"))
            editor.set(step["action"])
            editor.changed.connect(lambda v, i=index: self._set_step(i, action=v))
            kind = Combo((("tap", "Tap"), ("press", "Press"), ("release", "Release")))
            kind.select(step["kind"])
            kind.chosen.connect(lambda v, i=index: self._set_step(i, kind=v))
            delay = Spin(minimum=0, maximum=60000, singleStep=10, suffix=" ms")
            delay.setValue(int(step["delay"]))
            delay.valueChanged.connect(lambda v, i=index: self._set_step(i, delay=v))
            for column, widget in enumerate((editor, kind, delay)):
                self.table.setCellWidget(index, column, widget)

    def _change(self, **values):
        if self.macro is not None:
            self.macro.update(values)
            self.settings.touch()

    def _set_step(self, index, **values):
        self.macro["steps"][index].update(values)
        self.settings.touch()

    def _ask_name(self, title, text=""):
        name, ok = QInputDialog.getText(self, title, "Macro name:", text=text)
        name = name.strip()
        if ok and name in self.settings.config["macros"] and name != text:
            QMessageBox.warning(self, title, "A macro with this name already exists.")
            return None
        return name if ok and name else None

    def _add(self):
        if name := self._ask_name("New macro"):
            self.settings.config["macros"][name] = {"mode": "once", "gap": 100, "steps": [dict(self.STEP)]}
            self.settings.touch()
            self.refresh()
            self.list.setCurrentRow(self.list.count() - 1)

    def _tables(self):
        config = self.settings.config
        for holder in (config["base"], *(p["overrides"] for p in config["profiles"])):
            for section in ("buttons", "shift_buttons"):
                if section in holder:
                    yield holder[section]

    def _rename(self):
        old = self.name
        if old and (name := self._ask_name("Rename", old)) and name != old:
            macros = self.settings.config["macros"]
            self.settings.config["macros"] = {name if k == old else k: v for k, v in macros.items()}
            for table in self._tables():
                for binding in table.values():
                    if binding["action"] == f"macro:{old}":
                        binding["action"] = f"macro:{name}"
            self.list.currentItem().setText(name)
            self.settings.touch()
            self.settings.changed.emit()

    def _delete(self):
        name = self.name
        if not name or QMessageBox.question(self, "Delete macro", f"Delete “{name}”? Buttons assigned to it go back to default.") \
                != QMessageBox.StandardButton.Yes:
            return
        del self.settings.config["macros"][name]
        for table in self._tables():
            for button in [b for b, v in table.items() if v["action"] == f"macro:{name}"]:
                del table[button]
        self.settings.touch()
        self.settings.changed.emit()

    def _add_step(self):
        row_index = self.table.currentRow()
        at = row_index + 1 if row_index >= 0 else len(self.macro["steps"])
        self.macro["steps"].insert(at, dict(self.STEP))
        self._steps_changed(at)

    def _delete_step(self):
        at = self.table.currentRow()
        if at >= 0:
            del self.macro["steps"][at]
            self._steps_changed(min(at, len(self.macro["steps"]) - 1))

    def _move(self, by):
        at, steps = self.table.currentRow(), self.macro["steps"]
        if at >= 0 and 0 <= at + by < len(steps):
            steps[at], steps[at + by] = steps[at + by], steps[at]
            self._steps_changed(at + by)

    def _steps_changed(self, select):
        self.settings.touch()
        self._show()
        self.table.selectRow(select)

    def _record(self, on):
        self.record.setText("Stop recording" if on else "Record from controller")
        if on:
            self.recording = {"events": [], "held": set()}
            self.hint.setText("Recording: press buttons on the controller, then click “Stop recording”. This replaces the current steps.")
            return
        recording, self.recording = self.recording, None
        self.hint.setText("To assign the macro to a button, choose “Macro” on the Buttons page.")
        if recording and recording["events"] and self.macro is not None:
            self.macro["steps"] = steps_from(recording["events"])
            self._steps_changed(0)

    def on_input(self, message):
        if self.recording is None:
            return
        now, held = set(message["buttons"]), self.recording["held"]
        for name in sorted(now - held):
            self.recording["events"].append((message["t"], name, "press"))
        for name in sorted(held - now):
            self.recording["events"].append((message["t"], name, "release"))
        self.recording["held"] = now

    def hideEvent(self, event):  # noqa: N802
        self.record.setChecked(False)
        super().hideEvent(event)


def steps_from(events) -> list[dict]:
    """Turns recorded (ms, button, press/release) events into macro steps."""
    pressed, clean = set(), []
    for at, name, kind in events:
        if kind == "release" and name not in pressed:
            continue
        (pressed.add if kind == "press" else pressed.discard)(name)
        clean.append((at, name, kind))
    clean += [(clean[-1][0] + 30, name, "release") for name in sorted(pressed)] if clean else []
    steps = [{"action": f"pad:{name}", "kind": kind, "delay": (clean[i + 1][0] - at) if i + 1 < len(clean) else 0}
             for i, (at, name, kind) in enumerate(clean)]
    return steps[:500]


class Sticks(Page):
    title = "Sticks"
    section = "sticks"
    MODES = (("stick", "Normal stick"), ("mouse", "Mouse pointer"), ("wasd", "W A S D"), ("arrows", "Arrow keys"), ("scroll", "Scroll"))

    def build(self):
        line = QHBoxLayout()
        self.parts = {}
        for side, name in (("left", "Left stick"), ("right", "Right stick")):
            frame, box = card(name)
            mode = Combo(self.MODES)
            mode.chosen.connect(lambda v, s=side: self._set(s, "mode", v))
            box.addLayout(row("Acts as", mode))
            sliders = {
                "deadzone": Slider("Deadzone", 0, 0.5, 0.01, percent, "Raise this if the stick drifts."),
                "outer": Slider("Outer deadzone", 0, 0.3, 0.01, percent, "Reaches full tilt earlier."),
                "curve": Slider("Response curve", 0.4, 3, 0.05, lambda v: f"{v:.2f}", "1 is linear; higher is finer near the center, lower is faster."),
                "speed": Slider("Speed", 100, 3000, 50, lambda v: f"{v:.0f}", "Used when acting as mouse or scroll."),
            }
            for key, slider in sliders.items():
                slider.changed.connect(lambda v, s=side, k=key: self._set(s, k, v))
                box.addWidget(slider)
            checks = {k: Check(t, lambda on, s=side, k=k: self._set(s, k, on))
                      for k, t in (("invert_x", "Invert horizontal"), ("invert_y", "Invert vertical"))}
            for check in checks.values():
                box.addWidget(check)
            curve = CurveView()
            box.addWidget(curve, 0, Qt.AlignmentFlag.AlignHCenter)
            self.parts[side] = (mode, sliders, checks, curve)
            line.addWidget(frame, 1)
        self.box.addLayout(line)
        self.swap = Check("Swap left and right sticks", lambda on: self.store(self.settings.get("sticks") | {"swap": on}))
        self.box.addWidget(self.swap)

    def _set(self, side, key, value):
        data = self.settings.get("sticks")
        data[side][key] = value
        self.store(data)
        self._draw(side, data[side])

    def _draw(self, side, s):
        curve = self.parts[side][3]
        curve.function = lambda x: max(0.0, min(1.0, (x - s["deadzone"]) / max(0.01, 1 - s["outer"] - s["deadzone"]))) ** s["curve"]
        curve.update()
        self.parts[side][1]["speed"].setVisible(s["mode"] in ("mouse", "scroll"))

    def refresh(self):
        data = self.settings.get("sticks")
        self.swap.setChecked(data["swap"])
        for side, (mode, sliders, checks, _curve) in self.parts.items():
            mode.select(data[side]["mode"])
            for key, widget in sliders.items():
                widget.set(data[side][key])
            for key, widget in checks.items():
                widget.setChecked(data[side][key])
            self._draw(side, data[side])

    def on_input(self, message):
        lx, ly, rx, ry = (v / 32767 for v in message["sticks"])
        pairs = [(lx, ly), (rx, ry)]
        if self.swap.isChecked():
            pairs.reverse()
        for (x, y), side in zip(pairs, ("left", "right")):
            self.parts[side][3].set_live((x * x + y * y) ** 0.5)


class Triggers(Page):
    title = "Triggers"
    section = "triggers"

    def build(self):
        line = QHBoxLayout()
        self.parts = {}
        for side, name in (("left", "Left trigger (LT)"), ("right", "Right trigger (RT)")):
            frame, box = card(name)
            start = Slider("Start", 0, 0.9, 0.01, percent, "Counts as not pressed up to this point.")
            end = Slider("End", 0.05, 1, 0.01, percent, "Counts as fully pressed at this point.")
            hair = Check("Instant fire (light touch = full press)", lambda on, s=side: self._set(s, "hair", on))
            start.changed.connect(lambda v, s=side: self._set(s, "start", v))
            end.changed.connect(lambda v, s=side: self._set(s, "end", v))
            curve = CurveView()
            for widget in (start, end, hair):
                box.addWidget(widget)
            box.addWidget(curve, 0, Qt.AlignmentFlag.AlignHCenter)
            self.parts[side] = (start, end, hair, curve)
            line.addWidget(frame, 1)
        self.box.addLayout(line)
        self.box.addWidget(label("The mechanical trigger lock on the back of the controller shortens the trigger travel; lower the "
                                 "end value to match when it is on.", "dim", True))

    def _set(self, side, key, value):
        data = self.settings.get("triggers")
        t = data[side]
        t[key] = value
        if key == "start":
            t["end"] = max(t["end"], round(value + 0.05, 2))
        elif key == "end":
            t["start"] = max(0.0, min(t["start"], round(value - 0.05, 2)))
        self.store(data)
        self._fill(side, t)

    def _fill(self, side, t):
        start, end, hair, curve = self.parts[side]
        start.set(t["start"])
        end.set(t["end"])
        hair.setChecked(t["hair"])
        curve.function = (lambda x: float(x > max(t["start"], 0.02))) if t["hair"] else (lambda x: (x - t["start"]) / (t["end"] - t["start"]))
        curve.update()

    def refresh(self):
        data = self.settings.get("triggers")
        for side in self.parts:
            self._fill(side, data[side])

    def on_input(self, message):
        for side, value in zip(("left", "right"), message["triggers"]):
            self.parts[side][3].set_live(value / 255)


class Gyro(Page):
    title = "Gyro"
    section = "gyro"

    def build(self):
        frame, box = card("Motion aiming", "To use Steam Input’s gyro settings, leave the output on “Let Steam / the game use it”. If you choose mouse or "
                          "a stick, this app applies the gyro and no motion is sent to Steam.")
        self.combos = {
            "output": ("Output", Combo((("off", "Let Steam / the game use it"), ("mouse", "Mouse"), ("right", "Right stick"), ("left", "Left stick")))),
            "activation": ("When active", Combo((("always", "Always"), ("hold", "While the gyro button is held"), ("toggle", "Toggle with the gyro button")))),
            "space": ("Turning axis", Combo((("player", "Relative to the room (recommended)"), ("controller", "Relative to the controller")))),
        }
        for key, (text, combo) in self.combos.items():
            combo.chosen.connect(lambda v, k=key: self._set(k, v))
            box.addLayout(row(text, combo))
        self.warning = label("", "dim", True)
        box.addWidget(self.warning)
        self.box.addWidget(frame)
        frame, box = card("Sensitivity")
        self.sliders = {
            "sensitivity": Slider("Sensitivity", 1, 60, 0.5, lambda v: f"{v:.1f}"),
            "vertical": Slider("Vertical ratio", 0, 2, 0.05, percent),
            "tighten": Slider("Shake smoothing", 0, 10, 0.5, lambda v: f"{v:.1f} °/s", "Dampens very slow movement. Lower it if aiming feels heavy."),
            "stick_min": Slider("Minimum stick tilt", 0, 0.4, 0.01, percent, "Stick output only: gets past the game’s own deadzone."),
        }
        for key, slider in self.sliders.items():
            slider.changed.connect(lambda v, k=key: self._set(k, v))
            box.addWidget(slider)
        self.checks = {k: Check(t, lambda on, k=k: self._set(k, on))
                       for k, t in (("invert_x", "Invert horizontal"), ("invert_y", "Invert vertical"))}
        for check in self.checks.values():
            box.addWidget(check)
        self.box.addWidget(frame)
        self.box.addWidget(label("If it drifts, put the controller on a table for a few seconds; the zero point adjusts by itself.", "dim", True))

    def _set(self, key, value):
        self.store(self.settings.get("gyro") | {key: value})
        self._note()

    def _note(self):
        data = self.settings.get("gyro")
        actions = {b["action"] for s in ("buttons", "shift_buttons") for b in self.settings.get(s).values()}
        missing = data["output"] != "off" and data["activation"] != "always" and "gyro" not in actions
        self.warning.setText("⚠ No gyro button yet: assign “Gyro toggle / hold” to a button on the Buttons page." if missing else "")
        self.warning.setVisible(missing)

    def refresh(self):
        data = self.settings.get("gyro")
        for key, (_t, combo) in self.combos.items():
            combo.select(data[key])
        for key, slider in self.sliders.items():
            slider.set(data[key])
        for key, check in self.checks.items():
            check.setChecked(data[key])
        self._note()

    def showEvent(self, event):  # noqa: N802
        self._note()
        super().showEvent(event)


class Rumble(Page):
    title = "Rumble"
    section = "rumble"

    def build(self):
        frame, box = card("Rumble strength")
        self.sliders = {
            "left": Slider("Left motor (strong)", 0, 1, 0.05, percent),
            "right": Slider("Right motor (light)", 0, 1, 0.05, percent),
            "triggers": Slider("Trigger motors", 0, 1, 0.05, percent,
                               "Also sends the game’s rumble to the triggers. Over wireless this can add a little input delay while rumbling."),
        }
        for key, slider in self.sliders.items():
            slider.changed.connect(lambda v, k=key: self.store(self.settings.get("rumble") | {k: v}))
            box.addWidget(slider)
        line = QHBoxLayout()
        for text, strong, weak in (("Test strong motor", 255, 0), ("Test light motor", 0, 255), ("Test both", 255, 255)):
            button = QPushButton(text)
            button.clicked.connect(lambda _c, a=strong, b=weak: self.client.call("test_rumble", strong=a, weak=b))
            line.addWidget(button)
        line.addStretch(1)
        box.addLayout(line)
        self.box.addWidget(frame)

    def refresh(self):
        data = self.settings.get("rumble")
        for key, slider in self.sliders.items():
            slider.set(data[key])


class Lights(Page):
    title = "Lights"
    section = "led"
    NAMES = {"controller": "Controller’s own lighting", "off": "Off", "static": "Solid color", "breath": "Breathing",
             "cycle": "Color fade", "rainbow": "Rainbow", "zones": "Color per zone", "wave": "Wave", "strobe": "Blinking"}

    def build(self):
        self.gpa6 = False
        frame, box = card("LED strip")
        self.effect = Combo()
        self.effect.chosen.connect(lambda v: self._set(effect=v))
        box.addLayout(row("Effect", self.effect))
        self.colors = QHBoxLayout()
        holder = QWidget()
        holder.setLayout(self.colors)
        self.color_row = QWidget()
        self.color_row.setLayout(row("Colors", holder))
        self.color_row.layout().setContentsMargins(0, 0, 0, 0)
        self.colors.setContentsMargins(0, 0, 0, 0)
        box.addWidget(self.color_row)
        self.brightness = Slider("Brightness", 0, 100, 5, lambda v: f"{v:.0f}%")
        self.brightness.changed.connect(lambda v: self._set(brightness=int(v)))
        self.speed = Slider("Speed", 1, 10, 1, lambda v: f"{v:.0f}")
        self.speed.changed.connect(lambda v: self._set(speed=int(v)))
        box.addWidget(self.brightness)
        box.addWidget(self.speed)
        self.note = label("", "dim", True)
        box.addWidget(self.note)
        self.box.addWidget(frame)

    def _set(self, **changes):
        self.store(self.settings.get("led") | changes)
        self._draw()

    def _draw(self):
        led = self.settings.get("led")
        low, high, animated, _ = EFFECTS[led["effect"]]
        self.color_row.setVisible(high > 0)
        self.speed.setVisible(animated)
        self.brightness.setVisible(led["effect"] not in ("controller", "off"))
        while self.colors.count():
            self.colors.takeAt(0).widget().deleteLater()
        colors = led["colors"][:max(high, 1)]
        while len(colors) < low:
            colors.append(colors[-1])
        for index, color in enumerate(colors):
            button = QPushButton()
            button.setFixedSize(38, 32)
            button.setAccessibleName(f"Color {index + 1}: {color}")
            button.setToolTip(f"{color} – click to change")
            button.setStyleSheet(f"background: {color}; border: 1px solid {DIM};")
            button.clicked.connect(lambda _c, i=index: self._pick(colors, i))
            self.colors.addWidget(button)
        for text, tip, show, change in (("+", "Add color", len(colors) < high, lambda: self._set(colors=colors + [colors[-1]])),
                                        ("−", "Remove last color", len(colors) > low, lambda: self._set(colors=colors[:-1]))):
            if show and high > 1:
                button = QPushButton(text, toolTip=tip)
                button.setFixedWidth(42)
                button.clicked.connect(change)
                self.colors.addWidget(button)
        spacer = QWidget()
        self.colors.addWidget(spacer, 1)

    def _pick(self, colors, index):
        chosen = QColorDialog.getColor(QColor(colors[index]), self, "Choose color")
        if chosen.isValid():
            self._set(colors=colors[:index] + [chosen.name()] + colors[index + 1:])

    def refresh(self):
        led = self.settings.get("led")
        self.effect.fill([(k, v) for k, v in self.NAMES.items()
                          if not self.gpa6 or k == "controller" or EFFECTS[k][3] is not None or k == led["effect"]])
        self.effect.select(led["effect"])
        self.brightness.set(led["brightness"])
        self.speed.set(led["speed"])
        self._draw()

    def on_status(self, s):
        if s["gpa6"] != self.gpa6:
            self.gpa6 = s["gpa6"]
            self.refresh()
        if s.get("led_error"):
            self.note.setText(f"⚠ Could not set the lights: {s['led_error']}")
        elif self.gpa6:
            self.note.setText("On firmware 7.2 the light setting may stay on the controller. Your original setting was backed up; to restore "
                              "it, choose “Controller’s own lighting”.")
        else:
            self.note.setText("The light setting is not saved on the controller; after a power cycle it returns to its own lighting and the driver applies yours again.")


class GameDialog(QDialog):
    def __init__(self, parent, taken, profile=None):
        super().__init__(parent)
        self.setWindowTitle("Game profile")
        self.setMinimumWidth(460)
        self.taken = taken
        self.game = Combo([(None, "Choose a Steam game (optional)")] + games.steam_games())
        self.game.setMaxVisibleItems(20)
        self.name, self.process = QLineEdit(), QLineEdit(placeholderText="e.g. game.exe")
        self.game.chosen.connect(lambda v: v and self.name.setText(self.game.currentText()))
        box = QVBoxLayout(self)
        box.addLayout(row("Steam game", self.game))
        box.addLayout(row("Profile name", self.name))
        box.addLayout(row("Program name", self.process))
        box.addWidget(label("For non-Steam games, enter the name of the running program. If both are empty, the profile is only selected manually.", "dim", True))
        self.error = label("", wrap=True)
        box.addWidget(self.error)
        buttons = QDialogButtonBox()
        buttons.addButton("Save", QDialogButtonBox.ButtonRole.AcceptRole).setObjectName("primary")
        buttons.addButton("Cancel", QDialogButtonBox.ButtonRole.RejectRole)
        buttons.accepted.connect(self._accept)
        buttons.rejected.connect(self.reject)
        box.addWidget(buttons)
        if profile:
            app_id = profile["app_id"]
            if app_id is not None and self.game.findData(app_id) < 0:
                self.game.addItem(f"Steam {app_id}", app_id)
            self.game.select(app_id)
            self.name.setText(profile["name"])
            self.process.setText(profile["process"])

    def _accept(self):
        name = self.name.text().strip()
        if not name or name in self.taken:
            self.error.setText("A profile with this name already exists." if name else "Give the profile a name.")
            return
        self.accept()

    def values(self):
        return {"name": self.name.text().strip(), "app_id": self.game.currentData(), "process": self.process.text().strip()}


class Profiles(Page):
    title = "Game Profiles"

    def build(self):
        frame, box = card("Profiles", "A profile turns on by itself when its game starts. Anything you don’t change in it comes from the general settings.")
        self.list = QListWidget(objectName="list")
        self.list.setMinimumHeight(260)
        self.list.itemDoubleClicked.connect(lambda _i: self._edit())
        box.addWidget(self.list)
        line = QHBoxLayout()
        for text, action in (("New profile", self._add), ("Edit settings", self._edit), ("Change game", self._change), ("Delete", self._delete)):
            button = QPushButton(text)
            button.clicked.connect(action)
            line.addWidget(button)
        line.addStretch(1)
        box.addLayout(line)
        self.box.addWidget(frame)
        self.open_editor = lambda: None  # connected by the main window

    @property
    def profiles(self):
        return self.settings.config["profiles"]

    def _current(self):
        at = self.list.currentRow()
        return self.profiles[at] if 0 <= at < len(self.profiles) else None

    def refresh(self):
        at = self.list.currentRow()
        self.list.clear()
        for p in self.profiles:
            target = f"Steam {p['app_id']}" if p["app_id"] is not None else p["process"] or "selected manually"
            self.list.addItem(QListWidgetItem(f"{p['name']}   ·   {target}   ·   custom sections: {len(p['overrides'])}"))
        self.list.setCurrentRow(min(max(at, 0), len(self.profiles) - 1))

    def _add(self):
        dialog = GameDialog(self, {p["name"] for p in self.profiles})
        if dialog.exec():
            self.profiles.append(dialog.values() | {"overrides": {}})
            self.settings.save()
            self.settings.set_scope(self.profiles[-1]["name"])
            self.open_editor()

    def _edit(self):
        if profile := self._current():
            self.settings.set_scope(profile["name"])
            self.open_editor()

    def _change(self):
        if profile := self._current():
            dialog = GameDialog(self, {p["name"] for p in self.profiles} - {profile["name"]}, copy.deepcopy(profile))
            if dialog.exec():
                old = profile["name"]
                profile.update(dialog.values())
                if self.settings.scope == old:
                    self.settings.scope = profile["name"]
                self.settings.save()
                self.settings.changed.emit()

    def _delete(self):
        profile = self._current()
        if profile and QMessageBox.question(self, "Delete profile", f"Delete the profile “{profile['name']}”?") == QMessageBox.StandardButton.Yes:
            self.profiles.remove(profile)
            if self.settings.scope == profile["name"]:
                self.settings.scope = None
            self.settings.save()
            self.settings.changed.emit()


class Device(Page):
    title = "Controller and Driver"
    FEATURES = (("fast_swap", "Switch on-board profiles with Fn + A/B/X/Y"), ("gyro_debounce", "Gyro jitter filter"),
                ("stick_debounce", "Stick jitter filter"), ("stick_autocal", "Automatic stick centering"),
                ("stick_rebound", "Stick snap-back filter"))

    def build(self):
        frame, box = card("Settings stored on the controller", "These are written to the controller and also apply on other computers.")
        self.sleep = Combo(((None, "Choose…"), (1, "1 minute"), (5, "5 minutes"), (15, "15 minutes"), (30, "30 minutes"), (60, "1 hour"), (180, "3 hours")))
        self.sleep.chosen.connect(lambda v: v is not None and self._send("set_sleep", minutes=v))
        box.addLayout(row("Sleep after", self.sleep))
        self.features = {}
        for name, text in self.FEATURES:
            check = Check(text, lambda on, n=name: self._send("set_feature", name=n, on=on))
            self.features[name] = check
            box.addWidget(check)
        self.feature_note = label("", "dim", True)
        box.addWidget(self.feature_note)
        self.box.addWidget(frame)
        frame, box = card("Driver")
        self.info = label("", "dim", True)
        box.addWidget(self.info)
        self.pad = Combo((("edge", "DualSense Edge (gyro works in Steam)"), ("xbox", "Xbox Elite 2 (no gyro in Steam)")))
        self.pad.chosen.connect(self._pad)
        box.addLayout(row("Games see", self.pad))
        self.pad_note = label("", "dim", True)
        box.addWidget(self.pad_note)
        self.transport = Combo((("auto", "Automatic (recommended)"), ("usb", "USB only"), ("hidraw", "hidraw only")))
        self.transport.chosen.connect(self._transport)
        box.addLayout(row("Connection method", self.transport))
        self.battery = Slider("Battery warning", 0, 50, 10, lambda v: f"{v:.0f}%" if v else "Off", "The tray icon must be running for the warning.")
        self.battery.changed.connect(self._battery)
        box.addWidget(self.battery)
        line = QHBoxLayout()
        for text, args in (("Restart", ("restart",)), ("Stop driver", ("disable", "--now"))):
            button = QPushButton(text)
            button.clicked.connect(lambda _c, a=args: self._service(a))
            line.addWidget(button)
        line.addStretch(1)
        box.addLayout(line)
        box.addWidget(label("While the driver is stopped, the controller works as a plain Xbox controller.", "dim", True))
        self.box.addWidget(frame)

    def _send(self, cmd, **args):
        self.client.call(cmd, lambda error, _r: error and QMessageBox.warning(self, "Controller", error), **args)

    def _service(self, args):
        ok, error = service(*args)
        if not ok:
            QMessageBox.warning(self, "Driver", error or "The operation failed.")

    def _transport(self, value):
        self.settings.config["general"]["transport"] = value
        self.settings.touch()

    def _pad(self, value):
        self.settings.config["general"]["pad"] = value
        self.settings.touch()

    def _battery(self, value):
        self.settings.config["general"]["low_battery"] = int(value)
        self.settings.touch()

    def refresh(self):
        general = self.settings.config["general"]
        self.transport.select(general["transport"])
        self.pad.select(general["pad"])
        self.battery.set(general["low_battery"])

    def on_status(self, s):
        hw, on = s.get("hw"), bool(s.get("connected"))
        self.sleep.setEnabled(on)
        if hw:
            if self.sleep.findData(hw["sleep"]) < 0:
                self.sleep.addItem(f"{hw['sleep']} minutes" if hw["sleep"] else "Never", hw["sleep"])
            self.sleep.select(hw["sleep"])
        for name, check in self.features.items():
            known = hw and name in hw["features"]
            check.setVisible(not s["gpa6"])
            check.setEnabled(bool(on and known))
            check.setChecked(bool(known and hw["features"][name]))
        self.feature_note.setText("This driver cannot change the other on-board settings on firmware 7.2." if s["gpa6"] else "")
        self.feature_note.setVisible(s["gpa6"])
        if self.settings.config["general"]["pad"] == "edge" and s.get("pad") == "xbox":
            self.pad_note.setText("⚠ Could not create the DualSense Edge (no permission for /dev/uhid); using the Xbox controller for now. "
                                  "Log out and back in.")
        else:
            self.pad_note.setText("On the DualSense Edge, M1-M4 are the back buttons, C and Z are the left and right half of the touchpad, and FN "
                                  "is the microphone button. LM, RM and Turbo have no counterpart; assign them on the Buttons page. Games may "
                                  "show PlayStation icons.")
        link = {"usb": "USB (direct)", "hidraw": "hidraw (fallback)"}.get(s.get("transport"), "gone")
        self.info.setText(f"Version {s['version']} · connection: {link} · receiver firmware: {s.get('receiver_firmware') or '–'}"
                          + ("\n⚠ Could not hide the controller’s own Xbox pad; games may show two controllers. "
                             "Unplug the receiver or cable and plug it back in." if s.get("basic_pad_hidden") is False else ""))
