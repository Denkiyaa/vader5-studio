"""Report format of the virtual DualSense Edge, with a socket instead of the kernel. For the real kernel test: tests/run.sh"""

import errno
import socket
import struct
import unittest

from vader5studio import config as cfg, edge, protocol as p
from vader5studio.engine import Engine


class EdgeTests(unittest.TestCase):
    def setUp(self):
        self.kernel, ours = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
        ours.setblocking(False)
        self.pad = edge.EdgePad(ours.detach())
        self.addCleanup(self.kernel.close)
        self.addCleanup(self.pad.close)
        self.assertEqual(struct.unpack_from("<I", self.kernel.recv(8192))[0], 11)

    def event(self, kind, body):
        self.kernel.send((struct.pack("<I", kind) + body).ljust(4380, b"\0"))
        self.pad.handle_events(0)

    def output(self, data):
        self.event(6, data.ljust(4096, b"\0") + struct.pack("<HB", len(data), 1))

    def out(self, state, **gyro):
        return Engine(cfg.effective(cfg.validate({"base": {"gyro": gyro}}), None)).process(state, 0)

    def test_report(self):
        state = p.Input(lx=32767, ly=32767, lt=255, bits=p.bits_for("A", "UP", "RIGHT", "M1", "C"),
                        gyro=(1638, 0, 0), accel=(0, 0, 4096))
        r = self.pad.report(self.out(state), 1.0)
        self.assertEqual((r[0], r[1], r[2], r[3], r[4], r[5]), (1, 255, 0, 128, 128, 255))
        self.assertEqual((r[8], r[9], r[10]), (0x21, 0x04, 0x82))
        self.assertAlmostEqual(struct.unpack_from("<h", r, 16)[0], 2000, delta=5)
        self.assertEqual(struct.unpack_from("<3h", r, 22), (0, 10000, 0))
        self.assertFalse(r[33] & 0x80)
        self.assertTrue(r[37] & 0x80)

    def test_motion_is_not_doubled(self):
        out = self.out(p.Input(gyro=(3000, 0, 0), accel=(0, 0, 4096)), output="mouse")
        self.assertEqual(out.gyro, (0, 0, 0))

    def test_rumble(self):
        def report(weak, strong, flag):
            data = bytearray(48)
            data[0], data[1], data[3], data[4] = 2, flag, weak, strong
            return bytes(data)
        self.output(report(10, 200, 0x03))
        self.assertEqual(self.pad.rumble(0), (200, 10))
        self.output(report(9, 9, 0x04))  # trigger setting only: leave the motors alone
        self.assertEqual(self.pad.rumble(0), (200, 10))
        self.output(report(0, 0, 0))
        self.assertEqual(self.pad.rumble(0), (0, 0))
        self.output(report(5, 5, 0x03))
        self.event(5, b"")
        self.assertEqual(self.pad.rumble(0), (0, 0))

    def test_features(self):
        self.event(9, struct.pack("<IBB", 7, 0x05, 0))
        kind, number, error, size = struct.unpack_from("<IIHH", self.kernel.recv(8192))
        self.assertEqual((kind, number, error, size), (10, 7, 0, 41))
        self.event(9, struct.pack("<IBB", 8, 0x70, 0))
        self.assertEqual(struct.unpack_from("<IIHH", self.kernel.recv(8192)), (10, 8, errno.EIO, 0))


if __name__ == "__main__":
    unittest.main()
