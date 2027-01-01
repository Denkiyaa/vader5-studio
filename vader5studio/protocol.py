"""Vader 5 Pro HID protocol: building and parsing packets. Pure functions, no device access.

There are two firmware families:
  legacy  7.1.x   checksum right after the payload
  gpa6    7.2.x+  checksum in byte 31, different config commands

The input report (0xEF) has the same layout in both.
Sources: SDL, tux-invader, OpenVader, OpenFlydigi, padctl (see README).
"""

from __future__ import annotations

import colorsys
import struct
import zlib
from dataclasses import dataclass

VENDOR_ID = 0x37D7
PRODUCT_ID = 0x2401
CONFIG_USAGE_PREFIX = b"\x06\xa0\xff"  # "Usage Page (0xFFA0)"

FRAME = 32
MAGIC = b"\x5a\xa5"

INFO, NICKNAME, HW_STATUS, UID = 0x01, 0x02, 0x03, 0x04
STATUS, SET_REPORT, RUMBLE, FEATURE, SLEEP, ACQUIRE = 0x10, 0x11, 0x12, 0x13, 0x17, 0x1C
SET_GLOBAL, PROFILES = 0xA0, 0xA1
RAM_READ, RAM_WRITE = 0xA3, 0xA4  # gpa6 only
LED_READ, LED_START, LED_PACK = 0xA7, 0xA8, 0xA9  # legacy only
INPUT = 0xEF

# Must never be sent: bootloader, factory reset, ID write.
FORBIDDEN = frozenset({0x1F, 0xAF, 0xFD, 0xFE})

GPA6_MIN_FIRMWARE = 0x7200
MODELS = {130: "Vader 5 Pro", 144: "Vader 5 Pro Dragon Ball", 145: "Vader 5 Pro Honkai Impact 3rd"}

# (byte, mask, name)
BUTTON_BITS = (
    (11, 0x01, "UP"), (11, 0x02, "RIGHT"), (11, 0x04, "DOWN"), (11, 0x08, "LEFT"),
    (11, 0x10, "A"), (11, 0x20, "B"), (11, 0x40, "SELECT"), (11, 0x80, "X"),
    (12, 0x01, "Y"), (12, 0x02, "START"), (12, 0x04, "LB"), (12, 0x08, "RB"),
    (12, 0x10, "LT"), (12, 0x20, "RT"), (12, 0x40, "L3"), (12, 0x80, "R3"),
    (13, 0x01, "C"), (13, 0x02, "Z"), (13, 0x04, "M1"), (13, 0x08, "M2"),
    (13, 0x10, "M3"), (13, 0x20, "M4"), (13, 0x40, "LM"), (13, 0x80, "RM"),
    (14, 0x01, "FN"), (14, 0x02, "TURBO"), (14, 0x08, "HOME"),
)
BUTTONS = tuple(name for _, _, name in BUTTON_BITS)
_BIT_NAMES = tuple((1 << ((off - 11) * 8 + mask.bit_length() - 1), name) for off, mask, name in BUTTON_BITS)
_button_cache: dict[int, frozenset[str]] = {}

GYRO_DPS = 2000.0 / 32768.0
ACCEL_G = 1.0 / 4096.0


class ProtocolError(RuntimeError):
    pass


def frame(cmd: int, payload: bytes = b"", gpa6: bool = False) -> bytes:
    if cmd in FORBIDDEN:
        raise ProtocolError(f"command 0x{cmd:02X} is dangerous and is never sent")
    if len(payload) > (27 if gpa6 else 26):
        raise ProtocolError("payload too long")
    body = bytearray(FRAME)
    body[0:2] = MAGIC
    body[2] = cmd
    body[3] = len(payload) + 2
    body[4:4 + len(payload)] = payload
    end = 31 if gpa6 else 4 + len(payload)
    body[end] = sum(body[2:end]) & 0xFF
    return bytes(body)


def strip_report_id(data: bytes) -> bytes:
    if len(data) > 2 and data[0] != 0x5A and data[1] == 0x5A and data[2] == 0xA5:
        return data[1:]
    return data


def checksum_ok(data: bytes) -> bool:
    return len(data) >= FRAME and sum(data[2:31]) & 0xFF == data[31]


# --- Input ---

_INPUT = struct.Struct("<4hI2B6h")  # from byte 3: 4 stick axes, button bits, triggers, gyro, acceleration


class Input:
    """One input report. Up is positive on the Y axes."""

    __slots__ = ("lx", "ly", "rx", "ry", "bits", "lt", "rt", "gyro", "accel")

    def __init__(self, lx=0, ly=0, rx=0, ry=0, bits=0, lt=0, rt=0, gyro=(0, 0, 0), accel=(0, 0, 4096)):
        self.lx, self.ly, self.rx, self.ry = lx, ly, rx, ry
        self.bits, self.lt, self.rt = bits, lt, rt
        self.gyro, self.accel = gyro, accel

    @property
    def buttons(self) -> frozenset[str]:
        found = _button_cache.get(self.bits)
        if found is None:
            if len(_button_cache) > 4096:
                _button_cache.clear()
            found = _button_cache[self.bits] = frozenset(n for bit, n in _BIT_NAMES if self.bits & bit)
        return found


def bits_for(*names: str) -> int:
    return sum(bit for bit, name in _BIT_NAMES if name in names)


def parse_input(data: bytes, verify: bool = False) -> Input | None:
    """verify: gpa6 delivers corrupt reports over wireless; drop those with a bad checksum."""
    if len(data) < 29 or data[2] != INPUT or data[0] != 0x5A or data[1] != 0xA5:
        return None
    if verify and len(data) >= FRAME and (not checksum_ok(data) or not any(data[17:29])):
        return None
    lx, ly, rx, ry, bits, lt, rt, gx, gy, gz, ax, ay, az = _INPUT.unpack_from(data, 3)
    return Input(lx, ly, rx, ry, bits, lt, rt, (gx, gy, gz), (ax, ay, az))


def build_input(state: Input) -> bytes:
    """The inverse of parse_input, for the fake controller and tests."""
    body = bytearray(FRAME)
    body[0:3] = MAGIC + bytes([INPUT])
    _INPUT.pack_into(body, 3, state.lx, state.ly, state.rx, state.ry, state.bits, state.lt, state.rt,
                     *state.gyro, *state.accel)
    body[31] = sum(body[2:31]) & 0xFF
    return bytes(body)


# --- Identity and status ---

@dataclass(frozen=True)
class Info:
    model: str
    firmware: str
    receiver_firmware: str
    gpa6: bool
    wireless: bool
    battery: int | None
    charging: bool


def _version(hi: int, lo: int) -> str:
    return f"{hi >> 4}.{hi & 15}.{lo >> 4}.{lo & 15}" if hi or lo else ""


def parse_info(data: bytes) -> Info | None:
    if len(data) < 19 or data[:2] != MAGIC or data[2] != INFO or data[5] not in MODELS:
        return None
    fw = data[15] << 8 | data[16]
    if not fw:
        return None
    gpa6 = fw >= GPA6_MIN_FIRMWARE
    state, level = data[11] >> 4, data[11] & 15
    step, most = (10, 10) if gpa6 else (20, 5)
    battery: int | None = min(level, most) * step
    if not gpa6 and state == 2:
        battery = 100
    elif not gpa6 and state > 2:
        battery = None
    charging = bool(state) if gpa6 else state == 1
    return Info(MODELS[data[5]], _version(data[15], data[16]), _version(data[17], data[18]), gpa6,
                data[6] == (1 if gpa6 else 2), battery, charging)


def third_party_allowed(data: bytes) -> bool | None:
    """Reply to 0x10: may third-party programs take over the controller?"""
    if len(data) < 10 or data[2] != STATUS:
        return None
    return data[9] == 1


def acquire(on: bool, gpa6: bool) -> bytes:
    return frame(ACQUIRE, bytes([on]) + b"vader5studio".ljust(20, b"\0"), gpa6)


def stream(on: bool, gpa6: bool) -> bytes:
    flags = bytes([0xFF, on, 0xFF, 0xFF, 0xFF])
    if gpa6:  # the form padctl verified on hardware: length 0x1D, the rest zero
        return frame(SET_REPORT, flags + bytes(22), True)
    return frame(SET_REPORT, flags)


def allow_third_party(gpa6: bool) -> bytes:
    if gpa6:
        return frame(SET_GLOBAL, bytes([37, 1]), True)
    return frame(SET_REPORT, bytes([0xFF, 0xFF, 0xFF, 0xFF, 1]))


def sleep_minutes(minutes: int, gpa6: bool) -> bytes:
    if not 0 <= minutes <= 255:
        raise ProtocolError("the sleep time must be 0-255 minutes")
    return frame(SET_GLOBAL, bytes([32, minutes]), True) if gpa6 else frame(SLEEP, bytes([minutes]))


def rumble(left: int, right: int, trig_left: int = 0, trig_right: int = 0, gpa6: bool = False) -> bytes:
    levels = bytes(max(0, min(255, int(v))) for v in (left, right, trig_left, trig_right))
    return frame(RUMBLE, levels, gpa6)


def xinput_rumble(left: int, right: int) -> bytes:
    """Standard XInput rumble packet for interface 0."""
    return bytes([0, 8, 0, max(0, min(255, int(left))), max(0, min(255, int(right))), 0, 0, 0])


# The controller's own switches (legacy only): number -> name
FEATURES = {1: "fast_swap", 3: "gyro_debounce", 5: "stick_debounce", 6: "stick_autocal", 7: "stick_rebound"}


def parse_hw_status(data: bytes) -> dict | None:
    if len(data) < 13 or data[2] != HW_STATUS:
        return None
    return {
        "sleep": data[9],
        "features": {name: bool(data[6] >> (n - 1) & 1) for n, name in FEATURES.items() if data[5] >> (n - 1) & 1},
    }


def set_feature(name: str, on: bool) -> bytes:
    number = {v: k for k, v in FEATURES.items()}[name]
    return frame(FEATURE, bytes([number, bool(on)]))


# --- Lights ---

EFFECTS = {  # name: (min colors, max colors, animated, gpa6 mode or None)
    "controller": (0, 0, False, None),
    "off": (0, 0, False, 0),
    "static": (1, 1, False, 1),
    "breath": (1, 5, True, 2),
    "cycle": (2, 8, True, 3),
    "rainbow": (0, 0, True, 4),
    "zones": (1, 10, False, None),
    "wave": (1, 1, True, None),
    "strobe": (1, 1, True, None),
}
LED_HEADER = 20
_LOOP_TIME = (50, 36, 26, 18, 13, 9, 6, 4, 2, 1)  # speed 1..10; a larger value is slower


def parse_color(text: str) -> tuple[int, int, int]:
    value = int(text.lstrip("#"), 16)
    return value >> 16 & 255, value >> 8 & 255, value & 255


def led_colors(led: dict) -> list[tuple[int, int, int]]:
    low, high, _, _ = EFFECTS[led["effect"]]
    colors = [parse_color(c) for c in led.get("colors") or ["#ff5a1f"]][:max(high, 1)]
    while len(colors) < low:
        colors.append(colors[-1])
    return colors


def led_geometry(blob: bytes) -> tuple[int, int]:
    if len(blob) <= LED_HEADER or blob[0] != 0 or blob[1] not in (2, 3) or not blob[7]:
        raise ProtocolError("unexpected light data")
    leds = blob[7]
    frames = (len(blob) - LED_HEADER) // (leds * 3)
    if not frames:
        raise ProtocolError("unexpected light data")
    return leds, frames


def build_led_legacy(led: dict, original: bytes) -> bytes:
    """Builds new frames, keeping the layout of the data read from the controller."""
    leds, frames = led_geometry(original)
    effect = led["effect"]
    colors = led_colors(led)
    black = (0, 0, 0)
    grid = [[black] * leds for _ in range(frames)]
    code, last = 5, 0
    if effect == "off":
        code = 6
    elif effect == "static":
        grid[0] = [colors[0]] * leds
    elif effect == "zones":
        grid[0] = [colors[i % len(colors)] for i in range(leds)]
    elif effect == "breath":
        code = 2
        used = colors[:max(1, frames // 2)]
        for i, color in enumerate(used):
            grid[2 * i] = [color] * leds
        last = min(frames, 2 * len(used)) - 1
    elif effect == "cycle":
        code = 3
        used = colors[:frames]
        for i, color in enumerate(used):
            grid[i] = [color] * leds
        last = len(used) - 1
    elif effect == "rainbow":
        code, last = 1, frames - 1
        for f in range(frames):
            for i in range(leds):
                rgb = colorsys.hsv_to_rgb((i / leds + f / frames) % 1, 1, 1)
                grid[f][i] = tuple(round(c * 255) for c in rgb)
    elif effect == "wave":
        code, last = 1, min(frames, leds) - 1
        for f in range(last + 1):
            for offset, level in ((0, 1.0), (-1, 0.35), (-2, 0.12)):
                grid[f][(f + offset) % leds] = tuple(round(c * level) for c in colors[0])
    elif effect == "strobe":
        code, last = 2, min(frames, 2) - 1
        grid[0] = [colors[0]] * leds
    else:
        raise ProtocolError(f"unknown effect: {effect}")
    out = bytearray(original)
    speed = max(1, min(10, int(led.get("speed", 5))))
    out[2:10] = bytes([0, 0, last, _LOOP_TIME[speed - 1], max(0, min(100, int(led.get("brightness", 60)))),
                       leds, code, 0])
    data = bytes(channel for row in grid for color in row for channel in color)
    out[LED_HEADER:LED_HEADER + len(data)] = data
    return bytes(out)


def crc16(data: bytes) -> int:
    crc = 0xFFFF
    for byte in data:
        crc ^= byte << 8
        for _ in range(8):
            crc = (crc << 1 ^ 0x1021 if crc & 0x8000 else crc << 1) & 0xFFFF
    return crc


def build_led_gpa6(led: dict) -> bytes:
    """LGHT v2 block (RAM 4). This firmware only supports built-in effects."""
    effect = led["effect"]
    mode = EFFECTS[effect][3]
    if mode is None:
        raise ProtocolError("this effect is not available on firmware 7.2")
    brightness = max(0, min(100, int(led.get("brightness", 60))))
    speed = max(1, min(10, int(led.get("speed", 5)))) * 10
    colors = led_colors(led)
    payload = bytearray([mode])
    if mode == 1:
        payload += bytes([*colors[0], brightness])
    elif mode in (2, 3):
        payload += bytes([brightness, speed, len(colors)])
        payload += bytes(c for color in colors for c in color)
    elif mode == 4:
        payload += bytes([brightness, speed])
    payload.append(0)  # lighting up with rumble is off
    header = b"LGHT" + struct.pack("<HI", 2, len(payload))
    body = header + struct.pack("<H", sum(header) & 0xFFFF) + payload + struct.pack("<H", sum(payload) & 0xFFFF)
    return struct.pack("<HH", len(body) + 4, crc16(body)) + body


def crc32(data: bytes) -> int:
    return zlib.crc32(data)
