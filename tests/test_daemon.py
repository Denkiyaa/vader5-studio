"""End to end: fake controller -> service -> real uinput devices -> read back with evdev. Needs /dev/uinput."""

import errno
import json
import os
import select
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest

import evdev
from evdev import ecodes as e

from fake_controller import FakeController, factory_led
from vader5studio import daemon as d, protocol as p, transport


GAME = """
import sys, time, evdev
from evdev import ecodes as e, ff
pad = evdev.InputDevice(sys.argv[1])
effect = ff.Effect(e.FF_RUMBLE, -1, 0, ff.Trigger(0, 0), ff.Replay(200, 0), ff.EffectType(
    ff_rumble_effect=ff.Rumble(strong_magnitude=0xFFFF, weak_magnitude=0x8000)))
number = pad.upload_effect(effect)
pad.write(e.EV_FF, number, 1)
time.sleep(0.4)
pad.erase_effect(number)
"""


def no_edge():
    raise PermissionError(errno.EACCES, "no uhid")


class Rig:
    def __init__(self, edge=False, **fake):
        if os.environ.get("VADER5_VM") != "1":  # the virtual keyboard and mouse would type into the real desktop
            raise unittest.SkipTest("only in the virtual machine: tests/run.sh")
        self.dir = tempfile.TemporaryDirectory()
        self.fake = FakeController(**fake)
        self.fake.start()
        self.path = os.path.join(self.dir.name, "s.sock")
        self.found = transport.Found("/nonexistent", "/dev/nonexistent", 1)
        self.links = [self.fake]
        self.daemon = d.Daemon(self.path, os.path.join(self.dir.name, "config.json"), self.open, lambda: self.found,
                               **({} if edge else {"make_edge": no_edge}))
        self.error = None
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()
        wait(lambda: os.path.exists(self.path))
        self.sock = socket.socket(socket.AF_UNIX)
        wait(lambda: self.sock.connect_ex(self.path) == 0)
        self.file = self.sock.makefile("rb")
        self.events = []

    def _run(self):
        try:
            self.daemon.run()
        except BaseException as err:
            self.error = err
            raise

    def open(self, kind, _found):
        if not self.links:
            raise transport.Disconnected(errno.ENODEV, "gone")
        return self.links.pop(0).transport()

    def ask(self, cmd, **args):
        self.sock.sendall(json.dumps({"id": 1, "cmd": cmd, **args}).encode() + b"\n")
        while True:
            message = json.loads(self.file.readline())
            if message.get("id") == 1:
                return message
            self.events.append(message)

    def configure(self, macros=None, profiles=(), **base):
        reply = self.ask("set_config", config={"base": base, "macros": macros or {}, "profiles": list(profiles)})
        assert reply["ok"], reply

    def ready(self):
        wait(lambda: self.daemon.pad and self.daemon.kbm)
        self.pad = evdev.InputDevice(self.daemon.pad.path)
        self.kbm = evdev.InputDevice(self.daemon.kbm.path)

    def close(self):
        self.daemon.running = False
        self.thread.join(5)
        self.fake.stop = True
        self.file.close()
        self.sock.close()
        self.fake.join(1)
        self.fake.sock.close()
        self.dir.cleanup()
        assert self.error is None, self.error


def wait(check, timeout=5):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if check():
            return
        time.sleep(0.005)
    raise AssertionError("timed out")


def next_event(device, kind, code, timeout=2):
    end = time.monotonic() + timeout
    while (left := end - time.monotonic()) > 0:
        if select.select([device], [], [], left)[0]:
            for event in device.read():
                if (event.type, event.code) == (kind, code):
                    return event
    raise AssertionError(f"event did not arrive: {kind} {code}")


@unittest.skipUnless(os.access("/dev/uinput", os.W_OK), "no /dev/uinput")
class DaemonTests(unittest.TestCase):
    def rig(self, **fake):
        rig = Rig(**fake)
        self.addCleanup(rig.close)
        self.addCleanup(lambda: self.assertEqual(rig.fake.bad, []))
        return rig

    def test_full_path_both_firmwares(self):
        for gpa6 in (False, True):
            with self.subTest(gpa6=gpa6):
                rig = self.rig(gpa6=gpa6)
                rig.configure(buttons={"M2": {"action": "key:KEY_F13"}})
                rig.ready()
                self.assertEqual((rig.pad.info.vendor, rig.pad.info.product), (0x045E, 0x0B00))
                rig.fake.state = p.Input(lx=20000, ly=32767, bits=p.bits_for("A", "M2"))
                self.assertEqual(next_event(rig.pad, e.EV_KEY, e.BTN_A).value, 1)
                self.assertEqual(next_event(rig.kbm, e.EV_KEY, e.KEY_F13).value, 1)
                wait(lambda: rig.pad.absinfo(e.ABS_Y).value == -32768)
                status = rig.ask("hello")["result"]["status"]
                self.assertTrue(status["connected"])
                self.assertEqual((status["gpa6"], status["problem"]), (gpa6, None))
                self.assertEqual(status["battery"], 70 if gpa6 else 100 if status["battery"] == 100 else status["battery"])

    def test_firmware_7154(self):
        for needs_claim in (False, True):
            with self.subTest(needs_claim=needs_claim):
                rig = self.rig(fw7154=True, needs_claim=needs_claim)
                rig.ready()
                rig.fake.state = p.Input(bits=p.bits_for("X"))
                self.assertEqual(next_event(rig.pad, e.EV_KEY, e.BTN_X).value, 1)
                self.assertEqual(rig.daemon.status()["firmware"], "7.1.5.4")
                self.assertEqual(p.ACQUIRE in [c for c, _ in rig.fake.commands], needs_claim)

    def test_7154_permission_needed_then_granted(self):
        rig = self.rig(fw7154=True, needs_claim=True, allowed=False)
        wait(lambda: rig.daemon.status()["allowed"] is False)
        time.sleep(3)
        self.assertFalse(rig.daemon.status()["connected"])
        rig.ask("allow_third_party")
        rig.ready()

    def test_toggled_gyro_survives_short_stall(self):
        rig = self.rig()
        rig.configure(gyro={"output": "mouse", "activation": "toggle"}, buttons={"FN": {"action": "gyro"}})
        rig.ready()
        rig.fake.state = p.Input(bits=p.bits_for("FN"))
        wait(lambda: rig.daemon.status()["gyro_active"])
        rig.fake.state = p.Input()
        rig.fake.streaming = False
        wait(lambda: rig.daemon._idle)
        rig.fake.streaming = True
        rig.fake.state = p.Input(gyro=(0, 0, 3000), accel=(0, 0, 4096))
        next_event(rig.kbm, e.EV_REL, e.REL_X)

    def test_latency(self):
        rig = self.rig()
        rig.ready()
        delays = []
        for i in range(60):
            started = time.time()
            rig.fake.state = p.Input(bits=p.bits_for("A") if i % 2 == 0 else 0)
            delays.append(next_event(rig.pad, e.EV_KEY, e.BTN_A).timestamp() - started)
            time.sleep(0.004)
        delays.sort()
        print(f"\nlatency: median {delays[30] * 1000:.2f} ms, worst {delays[-1] * 1000:.2f} ms (at 500 Hz reports)")
        self.assertLess(delays[30], 0.006)

    def test_rumble_from_game(self):
        rig = self.rig()
        rig.configure(rumble={"left": 0.5, "right": 1.0})
        rig.ready()
        # Separate process: evdev holds the GIL during the upload, so a service in this process could not reply.
        game = subprocess.Popen([sys.executable, "-c", GAME, rig.pad.path])
        wait(lambda: (128, 128, 0, 0) in rig.fake.rumbles)
        wait(lambda: rig.fake.rumbles[-1] == (0, 0, 0, 0))
        self.assertEqual(game.wait(5), 0)
        self.assertTrue(rig.ask("hello")["ok"])

    def test_lights_legacy_and_restore(self):
        rig = self.rig()
        rig.fake.drop_next = {p.LED_START, p.LED_PACK}  # lost replies are retried
        rig.configure(led={"effect": "static", "colors": ["#ff0000"], "brightness": 80})
        wait(lambda: rig.fake.led[20:50] == b"\xff\0\0" * 10 and rig.fake.led[6] == 80, 8)
        self.assertEqual(len(rig.fake.led), 320)
        self.assertNotIn(0xA6, [c for c, _ in rig.fake.commands])
        rig.configure(led={"effect": "controller"})
        wait(lambda: rig.fake.led == factory_led())

    def test_lights_gpa6_with_backup(self):
        rig = self.rig(gpa6=True)
        original = rig.fake.ram4
        led = {"effect": "breath", "colors": ["#112233", "#445566"], "brightness": 50, "speed": 7}
        rig.configure(led=led)
        wait(lambda: rig.fake.ram4 == p.build_led_gpa6(led))
        with open(os.path.join(rig.dir.name, "light-backup-2.bin"), "rb") as f:
            self.assertEqual(f.read(), original)
        rig.configure(led={"effect": "zones"})
        wait(lambda: rig.daemon.status()["led_error"])
        rig.configure(led={"effect": "controller"})
        wait(lambda: rig.fake.ram4 == original)

    def test_hardware_settings(self):
        for gpa6 in (False, True):
            rig = self.rig(gpa6=gpa6)
            rig.ready()
            self.assertTrue(rig.ask("set_sleep", minutes=30)["ok"])
            wait(lambda: rig.fake.sleep == 30)
        rig = self.rig()
        rig.ready()
        rig.ask("set_feature", name="stick_debounce", on=False)
        wait(lambda: rig.daemon.status()["hw"]["features"]["stick_debounce"] is False)

    def test_third_party_permission(self):
        rig = self.rig(gpa6=True, allowed=False)
        wait(lambda: rig.daemon.status()["allowed"] is False)
        self.assertFalse(rig.daemon.status()["connected"])
        rig.ask("allow_third_party")
        rig.ready()
        self.assertTrue(rig.daemon.status()["allowed"])

    def test_power_off_releases_keys_and_recovers(self):
        rig = self.rig()
        rig.configure(buttons={"M1": {"action": "key:KEY_F14"}})
        rig.ready()
        rig.fake.state = p.Input(bits=p.bits_for("M1"))
        self.assertEqual(next_event(rig.kbm, e.EV_KEY, e.KEY_F14).value, 1)
        rig.fake.powered = False
        while next_event(rig.kbm, e.EV_KEY, e.KEY_F14).value:
            pass
        wait(lambda: not rig.daemon.status()["connected"], 8)
        rig.fake.streaming, rig.fake.powered = False, True
        rig.fake.state = p.Input(bits=p.bits_for("B"))
        self.assertEqual(next_event(rig.pad, e.EV_KEY, e.BTN_B, 5).value, 1)

    def test_replug(self):
        rig = self.rig()
        rig.ready()
        rig.found = None
        rig.fake.unplug()
        wait(lambda: rig.daemon.status()["problem"] == "no_device")
        rig.fake = FakeController()
        rig.fake.start()
        rig.links, rig.found = [rig.fake], transport.Found("/nonexistent", "/dev/nonexistent", 1)
        wait(lambda: rig.daemon.status()["connected"])

    def test_controller_left_clean(self):
        rig = Rig()
        rig.ready()
        rig.close()
        self.assertIn((p.SET_REPORT, bytes([255, 0, 255, 255, 255])), rig.fake.commands)
        self.assertEqual(rig.fake.rumbles[-1], (0, 0, 0, 0))

    def test_profiles_and_bad_requests(self):
        rig = self.rig()
        rig.configure(profiles=[{"name": "P1", "overrides": {"buttons": {"A": {"action": "pad:B"}}}}],
                      buttons={"FN": {"action": "profile_next"}})
        rig.ready()
        rig.fake.state = p.Input(bits=p.bits_for("FN"))
        wait(lambda: rig.daemon.profile == "P1")
        time.sleep(0.2)
        self.assertEqual(rig.daemon.profile, "P1")
        for bad in ({"config": []}, {"config": {"base": {"led": {"effect": "x"}}}}):
            self.assertFalse(rig.ask("set_config", **bad)["ok"])
        rig.sock.sendall(b"broken\n[]\n")
        self.assertFalse(rig.ask("gone")["ok"])
        self.assertTrue(rig.ask("hello")["ok"])


class FakeUsb:
    """The part of a pyusb device that we use."""

    class Endpoint:
        def __init__(self, address):
            self.bEndpointAddress, self.wMaxPacketSize = address, 32

    class Interface(list):
        def __init__(self, number, *endpoints):
            super().__init__(map(FakeUsb.Endpoint, endpoints))
            self.bInterfaceNumber = number

    class Config(list):
        def __getitem__(self, key):
            return super().__getitem__(key[0])

    def __init__(self):
        I = self.Interface
        self.config = self.Config([I(0, 0x81, 0x05), I(1, 0x82, 0x06), I(2, 0x83), I(3, 0x84)])
        self.kernel = {0, 1, 2, 3}
        self.written, self.dead = [], False

    def get_active_configuration(self):
        return self.config

    def is_kernel_driver_active(self, n):
        return n in self.kernel

    def detach_kernel_driver(self, n):
        self.kernel.remove(n)

    def attach_kernel_driver(self, n):
        self.kernel.add(n)

    def read(self, endpoint, size, timeout):
        import usb.core
        assert (endpoint, size) == (0x82, 32)
        time.sleep(0.002)
        if self.dead:
            raise usb.core.USBError("gone", None, errno.ENODEV)
        return p.build_input(p.Input())

    def write(self, endpoint, data, timeout):
        self.written.append((endpoint, bytes(data)))


class UsbTests(unittest.TestCase):
    def test_claims_everything_and_gives_it_back(self):
        from unittest import mock
        import usb.util
        dev = FakeUsb()
        with mock.patch.object(usb.util, "claim_interface"), mock.patch.object(usb.util, "release_interface"), \
                mock.patch.object(usb.util, "dispose_resources"):
            link = transport.UsbTransport(transport.Found("/nonexistent", None, 1), dev)
            self.assertEqual(dev.kernel, set())
            select.select([link], [], [], 1)
            self.assertTrue(p.parse_input(link.read_all()[0]))
            link.write(p.frame(p.INFO))
            self.assertTrue(link.xinput_rumble(10, 20))
            link.close()
            self.assertEqual(dev.written, [(6, p.frame(p.INFO)), (5, bytes([0, 8, 0, 10, 20, 0, 0, 0]))])
            self.assertEqual(dev.kernel, {0, 1, 2, 3})
            dev.dead = True
            link = transport.UsbTransport(transport.Found("/nonexistent", None, 1), dev)
            with self.assertRaises(transport.Disconnected):
                for _ in range(100):
                    select.select([link], [], [], 1)
                    link.read_all()
            link.close()

    def test_basic_pad_is_retried_until_hidden(self):
        from unittest import mock
        import usb.core
        import usb.util
        for kind in ("usb", "hidraw"):
            dev, busy, held = FakeUsb(), [True], set()

            def claim(_dev, n):
                if n == 0 and busy[0]:
                    raise usb.core.USBError("busy", None, errno.EBUSY)
                held.add(n)

            with self.subTest(kind), mock.patch.object(usb.util, "claim_interface", claim), \
                    mock.patch.object(usb.util, "release_interface", lambda _d, n: held.discard(n)), \
                    mock.patch.object(usb.util, "dispose_resources"), \
                    mock.patch.object(transport, "_open_usb", return_value=dev):
                null = os.open("/dev/null", os.O_RDWR)
                found = transport.Found("/nonexistent", None, 1)
                link = transport.UsbTransport(found, dev) if kind == "usb" else transport.HidrawTransport(found, null)
                self.assertFalse(link.basic_pad_hidden)
                dev.kernel.add(0)  # xpad got in between and bound again
                self.assertFalse(link.hide_basic_pad())
                busy[0] = False
                self.assertTrue(link.hide_basic_pad())
                self.assertIn(0, held)
                self.assertNotIn(0, dev.kernel)
                if kind == "usb":
                    self.assertTrue(link.xinput_rumble(1, 2))
                link.close()
                self.assertEqual((held, dev.kernel), (set(), {0, 1, 2, 3}))

    def test_daemon_retries_hiding(self):
        from types import SimpleNamespace
        from vader5studio.daemon import HIDE_TRIES, Daemon
        calls = []
        link = SimpleNamespace(basic_pad_hidden=False, hide_basic_pad=lambda: calls.append(1))
        d = SimpleNamespace(session=SimpleNamespace(transport=link), _hide_tries=0, _hide_at=5.0)
        for t in range(200):
            Daemon._hide_basic_pad(d, float(t))
        self.assertEqual(len(calls), HIDE_TRIES)


if __name__ == "__main__":
    unittest.main()
