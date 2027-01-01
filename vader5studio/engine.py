"""Turns input into output. Never touches a device, so it can be tested on its own."""

from __future__ import annotations

import math

from evdev import ecodes as e

from . import config as cfg
from .protocol import ACCEL_G, GYRO_DPS, Input

TRIGGER_PRESS, TRIGGER_RELEASE = 40, 25  # values at which an assigned trigger counts as pressed / released
STICK_KEYS = {"wasd": (e.KEY_W, e.KEY_S, e.KEY_A, e.KEY_D), "arrows": (e.KEY_UP, e.KEY_DOWN, e.KEY_LEFT, e.KEY_RIGHT)}
STICK_KEY_THRESHOLD = 0.4
TAP_S = 0.03
MAX_DT = 0.05
WHEEL_REPEAT_S = 0.12


class Output:
    __slots__ = ("pad", "keys", "lx", "ly", "rx", "ry", "lt", "rt", "dx", "dy", "wheel", "next_profile",
                 "gyro", "accel")

    def __init__(self):
        self.pad: set[str] = set()
        self.keys: set[int] = set()  # keyboard and mouse buttons
        self.lx = self.ly = self.rx = self.ry = 0  # up is positive
        self.lt = self.rt = 0
        self.dx = self.dy = self.wheel = 0
        self.next_profile = False
        # Motion passed to the game: degrees/s (pitch, roll, yaw) and g
        self.gyro = (0.0, 0.0, 0.0)
        self.accel = (0.0, 0.0, 1.0)


class Gyro:
    """Drift correction and turning rates."""

    WINDOW_S = 1.0

    def __init__(self):
        self.bias = [0.0, 0.0, 0.0]
        self.calibrated = False
        self.up = None
        self._reset_window()

    def _reset_window(self):
        self._time = 0.0
        self._count = 0
        self._sum = [0.0] * 6
        self._low = [math.inf] * 6
        self._high = [-math.inf] * 6

    def rates(self, state: Input, dt: float) -> tuple[float, float, float]:
        raw = [v * GYRO_DPS for v in state.gyro]
        accel = [v * ACCEL_G for v in state.accel]
        self._calibrate(raw + accel, dt)
        length = math.sqrt(sum(a * a for a in accel))
        if 0.7 < length < 1.3:
            unit = [a / length for a in accel]
            pull = 1.0 if self.up is None else min(1.0, dt / 0.25)
            up = unit if self.up is None else [u + (a - u) * pull for u, a in zip(self.up, unit)]
            norm = math.sqrt(sum(u * u for u in up)) or 1.0
            self.up = [u / norm for u in up]
        return raw[0] - self.bias[0], raw[1] - self.bias[1], raw[2] - self.bias[2]

    def _calibrate(self, values, dt):
        """If the controller is as still as on a table for one second, the current reading is taken as zero."""
        low, high, total = self._low, self._high, self._sum
        for i, value in enumerate(values):
            total[i] += value
            if value < low[i]:
                low[i] = value
            if value > high[i]:
                high[i] = value
        self._count += 1
        self._time += dt
        if max(high[i] - low[i] for i in range(3)) > 2.0 or max(high[i] - low[i] for i in range(3, 6)) > 0.05:
            self._reset_window()
        elif self._time >= self.WINDOW_S:
            mean = [total[i] / self._count for i in range(3)]
            # After the first calibration only small drifts are tracked, so slow aiming isn't mistaken for drift.
            if max(abs(v - b) for v, b in zip(mean, self.bias)) < (1.0 if self.calibrated else 5.0):
                self.bias, self.calibrated = mean, True
            self._reset_window()


class _Macro:
    def __init__(self, macro: dict, now: float):
        self.mode, self.gap = macro["mode"], macro["gap"] / 1000
        events = []
        at = 0.0
        for step in macro["steps"]:
            action = cfg.parse_action(step["action"])
            if step["kind"] != "release":
                events.append((at, True, action))
            if step["kind"] == "tap":
                at += TAP_S
            if step["kind"] != "press":
                events.append((at, False, action))
            at += step["delay"] / 1000
        self.events, self.length = events, at
        self.start, self.index = now, 0
        self.held: list = []

    def advance(self, now: float, out: Output) -> bool:
        """Applies the steps that are due. Returns False when finished."""
        pulses = []
        while self.index < len(self.events) and now >= self.start + self.events[self.index][0]:
            _, down, action = self.events[self.index]
            self.index += 1
            if down and action[0] == "wheel":
                out.wheel += action[1]
            elif down and action not in self.held:
                self.held.append(action)
                pulses.append(action)
            elif not down and action in self.held:
                if action in pulses:  # a button pressed and released at once must show up in at least one report
                    self.index -= 1
                    break
                self.held.remove(action)
        if self.index >= len(self.events) and now >= self.start + self.length:
            if self.mode == "once" or not self.events:
                return False
            if now >= self.start + self.length + self.gap:
                self.held.clear()
                self.start, self.index = now, 0
        for action in self.held:
            _apply(action, out)
        return True


def _apply(action, out: Output) -> None:
    kind, value = action
    if kind == "pad":
        out.pad.add(value)
        if value == "LT":
            out.lt = 255
        elif value == "RT":
            out.rt = 255
    elif kind == "key":
        out.keys.update(value)
    elif kind == "mouse":
        out.keys.add(value)


class _Held:
    """A held physical button. Its action is fixed when pressed, so it can't get stuck when Shift is released."""

    __slots__ = ("action", "interval", "since", "macro", "last_wheel")

    def __init__(self, action, turbo, now):
        self.action, self.since = action, now
        self.interval = 1 / turbo if turbo else 0.0
        self.macro = None
        self.last_wheel = -math.inf


class Engine:
    def __init__(self, settings: dict):
        self.gyro = Gyro()
        self._last: float | None = None
        self._held: dict[str, _Held] = {}
        self._toggled: dict[str, _Held] = {}  # assignments kept on by turbo_toggle
        self._macros: dict[str, _Macro] = {}
        self._trigger_down = {"LT": False, "RT": False}
        self._carry = [0.0, 0.0, 0.0]  # mouse x, mouse y, wheel
        self._gyro_on = False
        self.gyro_active = False
        self.configure(settings)

    def configure(self, settings: dict) -> None:
        self.settings = settings
        macros = settings["macros"]
        self._bindings = [self._compile(settings[s], macros) for s in ("buttons", "shift_buttons")]
        self._remapped_triggers = {n for table in self._bindings for n in ("LT", "RT") if n in table}
        self._toggled.clear()
        self._macros.clear()
        # Buttons held right now do nothing until released; otherwise the "next profile" button would retrigger itself.
        self._held = {name: _Held(("none", None), 0, 0.0) for name in self._held}
        if settings["gyro"]["activation"] != "toggle":
            self._gyro_on = False

    @staticmethod
    def _compile(table: dict, macros) -> dict:
        out = {}
        for button, binding in table.items():
            action = cfg.parse_action(binding["action"], macros)
            if action[0] == "default":
                if not binding["turbo"]:
                    continue
                action = ("pad", button)
            out[button] = (action, binding["turbo"], binding["turbo_toggle"])
        return out

    def reset(self, keep_gyro: bool = False) -> None:
        """keep_gyro: keep a toggled gyro on through short stalls."""
        self._held.clear()
        self._toggled.clear()
        self._macros.clear()
        self._gyro_on = self._gyro_on and keep_gyro
        self._last = None
        self._carry = [0.0, 0.0, 0.0]

    def process(self, state: Input, now: float) -> Output:
        dt = min(MAX_DT, max(0.0, now - self._last)) if self._last is not None else 0.0
        self._last = now
        out = Output()
        self._buttons(state, now, out)
        self._analog_triggers(state, out)
        sticks = self.settings["sticks"]
        left, right = (state.lx, state.ly), (state.rx, state.ry)
        if sticks["swap"]:
            left, right = right, left
        self._stick(sticks["left"], left, "l", dt, out)
        self._stick(sticks["right"], right, "r", dt, out)
        self._gyro(state, dt, out)
        for i, name in enumerate(("dx", "dy", "wheel")):
            whole = int(self._carry[i])
            if whole:
                self._carry[i] -= whole
                setattr(out, name, getattr(out, name) + whole)
        return out

    # --- Buttons ---

    def _physical(self, state: Input) -> frozenset[str]:
        buttons = state.buttons
        if not self._remapped_triggers:
            return buttons
        adjusted = set(buttons)
        for name, value in (("LT", state.lt), ("RT", state.rt)):
            down = value >= (TRIGGER_RELEASE if self._trigger_down[name] else TRIGGER_PRESS)
            self._trigger_down[name] = down
            (adjusted.add if down else adjusted.discard)(name)
        return frozenset(adjusted)

    def _buttons(self, state: Input, now: float, out: Output) -> None:
        pressed = self._physical(state)
        for name in [n for n in self._held if n not in pressed]:
            held = self._held.pop(name)
            if held.macro and (macro := self._macros.get(held.macro)) and macro.mode == "hold":
                del self._macros[held.macro]
        fresh = [n for n in pressed if n not in self._held]
        # Handle Shift before other buttons pressed at the same moment.
        fresh.sort(key=lambda n: self._bindings[0].get(n, (("", None),))[0][0] != "shift")
        for name in fresh:
            shifted = any(h.action[0] == "shift" for h in self._held.values())
            entry = (self._bindings[1].get(name) if shifted else None) or self._bindings[0].get(name)
            action, turbo, toggle = entry or (("pad", name), 0, False)
            held = _Held(action, turbo, now)
            self._held[name] = held
            self._on_press(name, held, turbo and toggle, now, out)
        for held in (*self._held.values(), *self._toggled.values()):
            if held.interval and (now - held.since) % held.interval >= held.interval / 2:
                continue
            kind, value = held.action
            if kind == "wheel":
                if now - held.last_wheel >= WHEEL_REPEAT_S:
                    held.last_wheel = now
                    out.wheel += value
            elif not (kind == "pad" and value in ("LT", "RT") and self._is_native_trigger(held)):
                _apply(held.action, out)  # the analog value of an unassigned trigger is handled in _analog_triggers
        for name in list(self._macros):
            if not self._macros[name].advance(now, out):
                del self._macros[name]

    def _is_native_trigger(self, held: _Held) -> bool:
        return not held.interval and self._held.get(held.action[1]) is held

    def _on_press(self, name: str, held: _Held, toggle: bool, now: float, out: Output) -> None:
        kind, value = held.action
        if toggle:
            if self._toggled.pop(name, None) is None:
                self._toggled[name] = _Held(held.action, 1 / held.interval, now)
            held.action = ("none", None)
        elif kind == "macro":
            macro = self.settings["macros"][value]
            running = self._macros.get(value)
            if macro["mode"] == "toggle" and running:
                del self._macros[value]
            elif running is None or macro["mode"] == "hold":
                self._macros[value] = _Macro(macro, now)
                held.macro = value
        elif kind == "gyro":
            self._gyro_on = not self._gyro_on
        elif kind == "profile_next":
            out.next_profile = True

    # --- Analog inputs ---

    def _analog_triggers(self, state: Input, out: Output) -> None:
        for name, side, raw, attribute in (("LT", "left", state.lt, "lt"), ("RT", "right", state.rt, "rt")):
            held = self._held.get(name)
            if held is not None and not self._is_native_trigger(held):
                continue
            if held is None and name in self._remapped_triggers and self._bindings[0].get(name):
                continue  # don't leak an assigned trigger's movement below the threshold into the game
            trigger = self.settings["triggers"][side]
            pull = raw / 255
            if trigger["hair"]:
                value = 255 if pull > max(trigger["start"], 0.02) else 0
            else:
                value = round(255 * max(0.0, min(1.0, (pull - trigger["start"]) / (trigger["end"] - trigger["start"]))))
            setattr(out, attribute, max(getattr(out, attribute), value))

    def _stick(self, stick: dict, raw: tuple[int, int], side: str, dt: float, out: Output) -> None:
        x, y = raw[0] / 32767, raw[1] / 32767
        length = math.hypot(x, y)
        dead, outer = stick["deadzone"], stick["outer"]
        if length <= dead or length == 0:
            return
        level = min(1.0, (length - dead) / max(0.01, 1 - outer - dead)) ** stick["curve"]
        # Physical reach can exceed 1 in the corners; keep the direction and clip each axis separately.
        scale = level * max(1.0, length) / length
        x = max(-1.0, min(1.0, x * scale)) * (-1 if stick["invert_x"] else 1)
        y = max(-1.0, min(1.0, y * scale)) * (-1 if stick["invert_y"] else 1)
        mode = stick["mode"]
        if mode == "stick":
            setattr(out, side + "x", round(x * 32767))
            setattr(out, side + "y", round(y * 32767))
        elif mode == "mouse":
            self._carry[0] += x * stick["speed"] * dt
            self._carry[1] -= y * stick["speed"] * dt
        elif mode == "scroll":
            self._carry[2] += y * stick["speed"] / 60 * dt
        else:
            up, down, left, right = STICK_KEYS[mode]
            for active, key in ((y > STICK_KEY_THRESHOLD, up), (y < -STICK_KEY_THRESHOLD, down),
                                (x < -STICK_KEY_THRESHOLD, left), (x > STICK_KEY_THRESHOLD, right)):
                if active:
                    out.keys.add(key)

    # --- Gyro ---

    def _gyro(self, state: Input, dt: float, out: Output) -> None:
        gyro = self.settings["gyro"]
        pitch, roll, yaw = self.gyro.rates(state, dt)
        out.accel = tuple(v * ACCEL_G for v in state.accel)
        if gyro["output"] == "off":  # Steam uses the motion; doing both would move the aim twice
            out.gyro = (pitch, roll, yaw)
            self.gyro_active = False
            return
        actions = [h.action[0] for h in self._held.values()]
        active = {"always": True, "hold": "gyro" in actions, "toggle": self._gyro_on}[gyro["activation"]]
        self.gyro_active = active = active and "gyro_pause" not in actions
        if not active:
            return
        if gyro["space"] == "player" and self.gyro.up:
            _, up_roll, up_yaw = self.gyro.up
            around = roll * up_roll + yaw * up_yaw
            yaw = math.copysign(min(abs(around) * 1.41, math.hypot(roll, yaw)), around)
        threshold = gyro["tighten"]
        speed = math.hypot(pitch, yaw)
        if 0 < speed < threshold:
            pitch, yaw = pitch * speed / threshold, yaw * speed / threshold
        turn_x = -yaw * (-1 if gyro["invert_x"] else 1)
        turn_y = -pitch * gyro["vertical"] * (-1 if gyro["invert_y"] else 1)
        if gyro["output"] == "mouse":
            self._carry[0] += turn_x * gyro["sensitivity"] * dt
            self._carry[1] += turn_y * gyro["sensitivity"] * dt
            return
        x, y = turn_x * gyro["sensitivity"] / 3000, -turn_y * gyro["sensitivity"] / 3000
        push = math.hypot(x, y)
        if push < 0.002:
            return
        wanted = min(1.0, gyro["stick_min"] + push * (1 - gyro["stick_min"]))
        side = gyro["output"][0]
        for axis, value in (("x", x), ("y", y)):
            total = getattr(out, side + axis) + round(value / push * wanted * 32767)
            setattr(out, side + axis, max(-32767, min(32767, total)))
