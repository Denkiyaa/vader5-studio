"""Virtual devices through uinput: Xbox Elite 2 pad and keyboard+mouse."""

from __future__ import annotations

import logging

from evdev import AbsInfo, UInput, UInputError
from evdev import ecodes as e

from .config import MOUSE_BUTTONS

log = logging.getLogger(__name__)

PAD_NAME = "Microsoft X-Box One Elite 2 pad"  # Steam recognizes the back buttons by this ID
PAD_PHYS = "vader5-studio/pad"
INPUT_NAME = "Vader 5 Studio Keyboard and Mouse"

PAD_KEYS = {
    "A": e.BTN_A, "B": e.BTN_B, "X": e.BTN_X, "Y": e.BTN_Y, "LB": e.BTN_TL, "RB": e.BTN_TR,
    "L3": e.BTN_THUMBL, "R3": e.BTN_THUMBR, "SELECT": e.BTN_SELECT, "START": e.BTN_START, "HOME": e.BTN_MODE,
    "UP": e.BTN_DPAD_UP, "DOWN": e.BTN_DPAD_DOWN, "LEFT": e.BTN_DPAD_LEFT, "RIGHT": e.BTN_DPAD_RIGHT,
    # BTN_GRIPR, GRIPL, GRIPR2, GRIPL2: P1-P4 in SDL and Steam, in that order
    "M1": 0x225, "M2": 0x224, "M3": 0x227, "M4": 0x226,
    # buttons with no Xbox counterpart
    "C": e.BTN_TRIGGER_HAPPY1, "Z": e.BTN_TRIGGER_HAPPY2, "LM": e.BTN_TRIGGER_HAPPY3, "RM": e.BTN_TRIGGER_HAPPY4,
    "FN": e.BTN_TRIGGER_HAPPY5, "TURBO": e.BTN_TRIGGER_HAPPY6,
}
MODIFIERS = frozenset({e.KEY_LEFTCTRL, e.KEY_RIGHTCTRL, e.KEY_LEFTSHIFT, e.KEY_RIGHTSHIFT, e.KEY_LEFTALT,
                       e.KEY_RIGHTALT, e.KEY_LEFTMETA, e.KEY_RIGHTMETA})
_STICK = AbsInfo(0, -32768, 32767, 16, 128, 0)
_TRIGGER = AbsInfo(0, 0, 255, 0, 0, 0)


class Pad:
    def __init__(self):
        self._ui = UInput({
            e.EV_KEY: sorted(PAD_KEYS.values()),
            e.EV_ABS: [(e.ABS_X, _STICK), (e.ABS_Y, _STICK), (e.ABS_RX, _STICK), (e.ABS_RY, _STICK),
                       (e.ABS_Z, _TRIGGER), (e.ABS_RZ, _TRIGGER)],
            e.EV_FF: [e.FF_RUMBLE],
        }, name=PAD_NAME, vendor=0x045E, product=0x0B00, version=1, bustype=e.BUS_USB, phys=PAD_PHYS, max_effects=16)
        self._pressed: set[str] = set()
        self._axes = {code: 0 for code in (e.ABS_X, e.ABS_Y, e.ABS_RX, e.ABS_RY, e.ABS_Z, e.ABS_RZ)}
        self._effects: dict[int, tuple[int, int, int]] = {}
        self._playing: dict[int, float | None] = {}  # effect -> end time

    def fileno(self) -> int:
        return self._ui.fd

    @property
    def path(self) -> str:
        return self._ui.device.path

    def set_battery(self, percent, charging) -> None:
        pass

    def send(self, out, now=None) -> None:
        changed = False
        for name in self._pressed ^ (now := {n for n in out.pad if n in PAD_KEYS}):
            self._ui.write(e.EV_KEY, PAD_KEYS[name], int(name in now))
            changed = True
        self._pressed = now
        # Y is positive downward in evdev; ~ negates without overflowing at -32768
        for code, value in ((e.ABS_X, out.lx), (e.ABS_Y, ~out.ly if out.ly else 0), (e.ABS_RX, out.rx),
                            (e.ABS_RY, ~out.ry if out.ry else 0), (e.ABS_Z, out.lt), (e.ABS_RZ, out.rt)):
            if self._axes[code] != value:
                self._axes[code] = value
                self._ui.write(e.EV_ABS, code, value)
                changed = True
        if changed:
            self._ui.syn()

    def rumble(self, now: float) -> tuple[int, int]:
        """The (strong, weak) motor level games want right now, 0-255."""
        for effect in [k for k, end in self._playing.items() if end is not None and now >= end]:
            del self._playing[effect]
        levels = [self._effects[k] for k in self._playing if k in self._effects]
        return max((lv[0] for lv in levels), default=0), max((lv[1] for lv in levels), default=0)

    def handle_events(self, now: float) -> None:
        try:
            events = list(self._ui.read())
        except BlockingIOError:
            return
        for event in events:
            try:
                self._handle(event, now)
            except (OSError, UInputError) as error:  # the game may have given up or closed
                log.debug("could not handle a rumble request: %s", error)

    def _handle(self, event, now: float) -> None:
        if event.type == e.EV_UINPUT and event.code == e.UI_FF_UPLOAD:
            upload = self._ui.begin_upload(event.value)
            effect = upload.effect
            strength = effect.u.ff_rumble_effect
            self._effects[effect.id] = (strength.strong_magnitude >> 8, strength.weak_magnitude >> 8,
                                        effect.ff_replay.length)
            upload.retval = 0
            self._ui.end_upload(upload)
        elif event.type == e.EV_UINPUT and event.code == e.UI_FF_ERASE:
            erase = self._ui.begin_erase(event.value)
            self._effects.pop(erase.effect_id, None)
            self._playing.pop(erase.effect_id, None)
            erase.retval = 0
            self._ui.end_erase(erase)
        elif event.type == e.EV_FF and event.code in self._effects:
            if event.value > 0:
                length = self._effects[event.code][2]
                self._playing[event.code] = now + length * event.value / 1000 if length else None
            else:
                self._playing.pop(event.code, None)

    def close(self) -> None:
        self._ui.close()


class KeyboardMouse:
    def __init__(self):
        keys = set(range(1, 249)) | {c for c in range(0x160, 0x200) if c in e.KEY} | set(MOUSE_BUTTONS.values())
        self._ui = UInput({e.EV_KEY: sorted(keys), e.EV_REL: [e.REL_X, e.REL_Y, e.REL_WHEEL, e.REL_WHEEL_HI_RES]},
                          name=INPUT_NAME, vendor=0x1209, product=0x5650, version=1, phys="vader5-studio/input")
        self._pressed: set[int] = set()

    @property
    def path(self) -> str:
        return self._ui.device.path

    def send(self, out) -> None:
        changed = False
        # Press modifiers (Ctrl, Shift...) first so that combinations like Ctrl+C are recognized.
        fresh = sorted(out.keys - self._pressed, key=lambda c: (c not in MODIFIERS, c))
        for code in sorted(self._pressed - out.keys) + fresh:
            self._ui.write(e.EV_KEY, code, int(code in out.keys))
            changed = True
        self._pressed = set(out.keys)
        for code, value in ((e.REL_X, out.dx), (e.REL_Y, out.dy), (e.REL_WHEEL, out.wheel),
                            (e.REL_WHEEL_HI_RES, out.wheel * 120)):
            if value:
                self._ui.write(e.EV_REL, code, value)
                changed = True
        if changed:
            self._ui.syn()

    def close(self) -> None:
        self._ui.close()
