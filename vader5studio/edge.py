"""Virtual DualSense Edge through uhid. Steam Input and SDL know this pad's gyro and back buttons.

Descriptor and feature reports come from hhd (LGPL-2.1-or-later); the report layout was checked against padctl and SDL.
"""

from __future__ import annotations

import base64
import errno
import logging
import os
import struct
import time

log = logging.getLogger(__name__)

NAME = "DualSense Edge Wireless Controller"
PHYS = "vader5-studio/edge"
MAC = bytes.fromhex("0135c4a7d502")  # locally administered, fixed address; read in reverse order
UNIQ = ":".join(f"{b:02x}" for b in reversed(MAC))
GYRO_PER_DPS, ACCEL_PER_G = 20.0, 10000.0  # matches the calibration values in report 0x05

_DESCRIPTOR = base64.b64decode(
    "BQEJBaEBhQEJMAkxCTIJNQkzCTQVACb/AHUIlQaBAgYA/wkglQGBAgUBCTkVACUHNQBGOwFlFHUElQGBQmUABQkZASkPFQAlAXUB"
    "lQ+BAgYA/wkhlQ2BAgYA/wkiFQAm/wB1CJU0gQKFAgkjlT+RAoUFCTOVKLEChQgJNJUvsQKFCQkklROxAoUKCSWVGrEChSAJJpU/"
    "sQKFIQknlQSxAoUiCUCVP7EChYAJKJU/sQKFgQkplT+xAoWCCSqVCbEChYMJK5U/sQKFhAkslT+xAoWFCS2VArEChaAJLpUBsQKF"
    "4AkvlT+xAoXwCTCVP7EChfEJMZU/sQKF8gkylTSxAoX0CTWVP7EChfUJNpUDsQKFYAlBlT+xAoVhCUKxAoViCUOxAoVjCUSxAoVk"
    "CUWxAoVlCUaxAoVoCUexAoVwCUixAoVxCUmxAoVyCUqxAoVzCUuxAoV0CUyxAoV1CU2xAoV2CU6xAoV3CU+xAoV4CVCxAoV5CVGx"
    "AoV6CVKxAoV7CVOxAsA="
)
_FEATURES = {
    0x05: base64.b64decode(
        "BQAAAAAAABAn8NgQJ/DYECfw2PQB9AEQJ/DYECfw2BAn8NgLAAAAAAA="
    ),
    0x09: base64.b64decode(
        "CXTn1jpTNQglAB4A7nTQvAAAAAA="
    ),
    0x20: base64.b64decode(
        "IEp1biAxOSAyMDIzMTQ6NDc6MzQDAEQACAIAATYAAAHByAAAAAAAAAAAAABUAQAAFAAAAAsAAQAGAAAAAAAAAA=="
    ),
}
_FEATURES[0x09] = _FEATURES[0x09][:1] + MAC + _FEATURES[0x09][7:]

_DESTROY, _STOP, _CLOSE, _OUTPUT, _GET, _GET_REPLY, _CREATE2, _INPUT2, _SET, _SET_REPLY = 1, 3, 5, 6, 9, 10, 11, 12, 13, 14
_EVENT_SIZE = 4380

_HAT = {(0, 1): 0, (1, 1): 1, (1, 0): 2, (1, -1): 3, (0, -1): 4, (-1, -1): 5, (-1, 0): 6, (-1, 1): 7}
_BUTTONS = {  # name: (byte, mask)
    "X": (8, 0x10), "A": (8, 0x20), "B": (8, 0x40), "Y": (8, 0x80),
    "LB": (9, 0x01), "RB": (9, 0x02), "SELECT": (9, 0x10), "START": (9, 0x20), "L3": (9, 0x40), "R3": (9, 0x80),
    "HOME": (10, 0x01), "FN": (10, 0x04),  # FN: microphone button
    "M4": (10, 0x10), "M3": (10, 0x20), "M2": (10, 0x40), "M1": (10, 0x80),  # left Fn, right Fn, left back, right back
}
_TOUCH = (("C", 33, 480), ("Z", 37, 1440))  # click on the left / right half of the touchpad
_IDLE_TOUCH = b"\x80\0\0\0"


def _short(value: float) -> int:
    return max(-32768, min(32767, round(value)))


class EdgePad:
    def __init__(self, fd: int | None = None):
        self._fd = os.open("/dev/uhid", os.O_RDWR | os.O_NONBLOCK | os.O_CLOEXEC) if fd is None else fd
        self._motors = (0, 0)
        self._seq = 0
        self._touch_id = 0
        self._touching: dict[str, int] = {}
        self._battery = 0x0A
        try:
            self._write(_CREATE2, struct.pack("<128s64s64sHHIIII", NAME.encode(), PHYS.encode(), UNIQ.encode(),
                                              len(_DESCRIPTOR), 3, 0x054C, 0x0DF2, 0x0100, 0) + _DESCRIPTOR)
        except OSError:
            os.close(self._fd)
            raise

    def fileno(self) -> int:
        return self._fd

    def _write(self, kind: int, body: bytes = b"") -> None:
        os.write(self._fd, struct.pack("<I", kind) + body)

    def set_battery(self, percent: int | None, charging: bool) -> None:
        self._battery = (10 if percent is None else min(10, percent // 10)) | (0x10 if charging else 0)

    def report(self, out, now: float) -> bytes:
        r = bytearray(64)
        r[0] = 1
        r[1], r[2] = (out.lx + 32768) >> 8, (32767 - out.ly) >> 8 if out.ly else 128
        r[3], r[4] = (out.rx + 32768) >> 8, (32767 - out.ry) >> 8 if out.ry else 128
        r[5], r[6] = out.lt, out.rt
        self._seq = (self._seq + 1) & 255
        r[7] = self._seq
        pad = out.pad
        r[8] = _HAT.get((("RIGHT" in pad) - ("LEFT" in pad), ("UP" in pad) - ("DOWN" in pad)), 8)
        for name in pad:
            if name in _BUTTONS:
                index, mask = _BUTTONS[name]
                r[index] |= mask
        if out.lt or "LT" in pad:
            r[9] |= 0x04
        if out.rt or "RT" in pad:
            r[9] |= 0x08
        # DualSense axes: x right, y up, z toward the player
        pitch, roll, yaw = out.gyro
        ax, ay, az = out.accel
        struct.pack_into("<6hI", r, 16, *(_short(v * GYRO_PER_DPS) for v in (pitch, yaw, -roll)),
                         *(_short(v * ACCEL_PER_G) for v in (ax, az, -ay)), int(now * 3e6) & 0xFFFFFFFF)
        for name, at, x in _TOUCH:
            if name in pad:
                if name not in self._touching:
                    self._touch_id = (self._touch_id + 1) & 127
                    self._touching[name] = self._touch_id
                r[at:at + 4] = bytes([self._touching[name], x & 255, x >> 8 | (540 & 15) << 4, 540 >> 4])
                r[10] |= 0x02
            else:
                self._touching.pop(name, None)
                r[at:at + 4] = _IDLE_TOUCH
        r[53] = self._battery
        return bytes(r)

    def send(self, out, now: float | None = None) -> None:
        report = self.report(out, time.monotonic() if now is None else now)
        self._write(_INPUT2, struct.pack("<H", len(report)) + report)

    def rumble(self, now: float) -> tuple[int, int]:
        return self._motors

    def handle_events(self, now: float) -> None:
        while True:
            try:
                event = os.read(self._fd, _EVENT_SIZE)
            except BlockingIOError:
                return
            kind = struct.unpack_from("<I", event)[0]
            if kind == _OUTPUT:
                size, = struct.unpack_from("<H", event, 4 + 4096)
                self._output(event[4:4 + size])
            elif kind == _GET:
                number, report = struct.unpack_from("<IB", event, 4)
                data = _FEATURES.get(report, b"")
                self._write(_GET_REPLY, struct.pack("<IHH", number, 0 if data else errno.EIO, len(data)) + data)
            elif kind == _SET:
                number, = struct.unpack_from("<I", event, 4)
                self._write(_SET_REPLY, struct.pack("<IH", number, 0))
            elif kind in (_STOP, _CLOSE):
                self._motors = (0, 0)  # don't leave rumble on from a game that closed

    def _output(self, data: bytes) -> None:
        if len(data) < 40 or data[0] != 2:
            return
        weak, strong = data[3], data[4]
        if not (weak or strong) or data[1] & 0x03 or data[39] & 0x04:
            self._motors = (strong, weak)

    def close(self) -> None:
        try:
            self._write(_DESTROY)
        except OSError:
            pass
        os.close(self._fd)
