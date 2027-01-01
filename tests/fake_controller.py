"""In-memory fake controller that imitates the legacy (7.1) and gpa6 (7.2) protocols.

It follows the known rules: a bad checksum is silently ignored, no input before the stream is on, gpa6
needs third-party permission. Dangerous commands are recorded so that the test fails.
"""

import json
import os
import socket
import struct
import sys
import threading
import time
import zlib

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from vader5studio import protocol as p  # noqa: E402
from vader5studio.transport import HidrawTransport  # noqa: E402

DATA = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data")


def recording(kind="wired"):
    with open(os.path.join(DATA, f"firmware-7.1.4.0-{kind}.json")) as f:
        return json.load(f)


def factory_led():
    with open(os.path.join(DATA, "firmware-7.1.4.0-led-profile0.bin"), "rb") as f:
        return f.read()


class FakeController(threading.Thread):
    def __init__(self, gpa6=False, rate=500, allowed=True, fw7154=False, needs_claim=False):
        super().__init__(daemon=True)
        self.gpa6, self.rate, self.allowed = gpa6, rate, allowed
        ours, self.sock = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
        self.transport_fd = ours.detach()
        self.state = p.Input()
        self.fw7154 = fw7154  # no checksum in reports (SDL's note on 7.1.5.4)
        self.needs_claim, self.claimed = needs_claim, False
        self.powered = True
        self.streaming = False
        self.commands, self.rumbles, self.bad = [], [], []
        self.led = factory_led()
        self.ram4 = p.build_led_gpa6({"effect": "rainbow", "brightness": 25, "speed": 5})
        self.stage = None
        self.led_stage = {}
        self.sleep = 15
        self.features = 0b01110101
        self.stop = False
        self.drop_next = set()  # the first reply to these commands gets lost

    def transport(self):
        return HidrawTransport(fd=self.transport_fd)

    def run(self):
        self.sock.settimeout(0.0005)
        due = time.monotonic()
        while not self.stop:
            try:
                data = self.sock.recv(64)
                if not data:
                    return
                self._command(data)
            except (TimeoutError, BlockingIOError):
                pass
            except OSError:
                return
            now = time.monotonic()
            if self.streaming and self.powered:
                while due <= now:
                    report = bytearray(p.build_input(self.state))
                    if self.fw7154:
                        report[31] = 0
                    self._send(bytes(report))
                    due += 1 / self.rate
            else:
                due = now
        self.sock.setblocking(False)  # handle commands sent just before the stop
        try:
            while data := self.sock.recv(64):
                self._command(data)
        except OSError:
            pass

    def unplug(self):
        self.stop = True
        self.join()
        self.sock.close()

    def _send(self, data):
        try:
            self.sock.send(data, socket.MSG_DONTWAIT)
        except OSError:
            pass

    def _reply(self, cmd, payload, head=b"\x01\x00"):
        body = bytearray(32)
        body[:3] = p.MAGIC + bytes([cmd])
        body[3:3 + len(head) + len(payload)] = head + payload
        body[31] = sum(body[2:31]) & 255
        self._send(bytes(body))

    def _command(self, data):
        assert data[0] == 0 and len(data) == 33, data.hex()
        data = data[1:]
        if not self.powered:
            return
        cmd, length = data[2], data[3]
        if cmd in p.FORBIDDEN:
            self.bad.append(data)
            return
        end = 31 if self.gpa6 else 2 + length
        if sum(data[2:end]) & 255 != data[end]:
            return
        payload = data[4:2 + length]
        self.commands.append((cmd, payload))
        if cmd in self.drop_next:
            self.drop_next.discard(cmd)
            return
        if cmd == p.INFO:
            raw = bytearray.fromhex(recording()["info_reply"])
            if self.gpa6:
                raw[3:5] = b"\x01\x00"
                raw[6], raw[11], raw[15], raw[16] = 0, 0x17, 0x72, 0x28
                raw[31] = sum(raw[2:31]) & 255
            elif self.fw7154:
                raw[15], raw[16] = 0x71, 0x54
            self._send(bytes(raw))
        elif cmd == p.ACQUIRE:
            self.claimed = bool(payload[0]) and self.allowed
            self._reply(cmd, bytes([0, self.claimed]))
        elif cmd == p.STATUS:
            self._reply(cmd, bytes([0, 0, 0, 0, self.allowed]))
        elif cmd == p.SET_REPORT:
            if payload[1] != 0xFF and (self.allowed or not payload[1] or not self.gpa6) \
                    and (self.claimed or not payload[1] or not self.needs_claim):
                self.streaming = bool(payload[1])
            if payload[4] != 0xFF:
                self.allowed = bool(payload[4])
            self._reply(cmd, b"")
        elif cmd == p.RUMBLE:
            self.rumbles.append(tuple(payload))
        elif cmd == p.PROFILES:
            self._reply(cmd, bytes([2]) + bytes(10))
        elif cmd == p.SET_GLOBAL and self.gpa6:
            if payload[0] == 37:
                self.allowed = bool(payload[1])
            elif payload[0] == 32:
                self.sleep = payload[1]
            self._reply(cmd, bytes([0, payload[0]]))
        elif cmd == p.RAM_READ and self.gpa6:
            self._ram_read(payload)
        elif cmd == p.RAM_WRITE and self.gpa6:
            self._ram_write(payload)
        elif not self.gpa6:
            self._legacy(cmd, payload)
        else:
            self._reply(cmd, b"")

    def _legacy(self, cmd, payload):
        if cmd == p.HW_STATUS:
            self._reply(cmd, bytes([0x75, self.features, 0, 0, self.sleep]))
        elif cmd == p.SLEEP:
            self.sleep = payload[0]
            self._reply(cmd, b"")
        elif cmd == p.FEATURE:
            bit = 1 << payload[0] - 1
            self.features = self.features | bit if payload[1] else self.features & ~bit
            self._reply(cmd, b"")
        elif cmd == p.LED_READ:
            total = len(self.led) // 20
            for i in range(total):
                self._reply(cmd, bytes([payload[0]]) + self.led[i * 20:i * 20 + 20], bytes([total, i]))
        elif cmd == p.LED_START:
            self.led_stage = {"slot": payload[0], "count": payload[2], "parts": {}}
            self._reply(cmd, b"")
        elif cmd == p.LED_PACK:
            self.led_stage["parts"][payload[0]] = payload[1:]
            self._reply(cmd, b"")
            if len(self.led_stage["parts"]) == self.led_stage["count"]:
                self.led = b"".join(self.led_stage["parts"][i] for i in range(self.led_stage["count"]))
        else:
            self._reply(cmd, b"")

    def _ram_read(self, q):
        slot = 1
        if q[0] == 1:
            self._reply(p.RAM_READ, bytes([1, 0, q[1], slot]) + struct.pack("<HI", len(self.ram4), zlib.crc32(self.ram4)), b"")
        else:
            part = self.ram4[q[2] * 16:q[2] * 16 + 16]
            self._reply(p.RAM_READ, bytes([0, 0, q[1], slot]) + struct.pack("<HBB", len(self.ram4), q[2], len(part)) + part, b"")

    def _ram_write(self, q):
        op, slot = q[0], 1

        def ack(length, crc, status=0):
            self._reply(p.RAM_WRITE, bytes([op, status, 4, slot]) + struct.pack("<HI", length, crc), b"")

        if op == 0:
            length, crc = struct.unpack("<HI", q[2:8])
            self.stage = [length, crc, bytearray(length)]
            ack(length, crc)
        elif op == 1 and self.stage:
            offset, count = struct.unpack("<HB", q[1:4])
            self.stage[2][offset:offset + count] = q[4:4 + count]
            ack(offset + count, 0)
        elif op == 2 and self.stage:
            length, crc = struct.unpack("<HI", q[1:7])
            good = zlib.crc32(bytes(self.stage[2])) == crc
            if good:
                self.ram4 = bytes(self.stage[2])
            self.stage = None
            ack(length, crc, 0 if good else 4)
        elif op == 3:
            self.stage = None
            self._reply(p.RAM_WRITE, bytes([3]) + bytes(9), b"")
