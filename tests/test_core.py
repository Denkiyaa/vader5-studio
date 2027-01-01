import copy
import math
import unittest

from fake_controller import recording
from evdev import ecodes as e
from vader5studio import config as cfg, games, protocol as p
from vader5studio.engine import Engine


def engine(macros=None, **sections):
    return Engine(cfg.effective(cfg.validate({"base": sections, "macros": macros or {}}), None))


def run(eng, state, seconds, start=0.0, step=0.002):
    outs = []
    for i in range(round(seconds / step)):
        outs.append(eng.process(state, start + i * step))
    return outs


class Protocol(unittest.TestCase):
    def test_real_recordings(self):
        for kind in ("wired", "wireless"):
            data = recording(kind)
            info = p.parse_info(bytes.fromhex(data["info_reply"]))
            self.assertEqual((info.model, info.firmware, info.wireless, info.gpa6),
                             ("Vader 5 Pro", "7.1.4.0", kind == "wireless", False))
            self.assertEqual(set(data["buttons"]), set(p.BUTTONS))
            for name, report in data["buttons"].items():
                self.assertEqual(p.parse_input(bytes.fromhex(report)).buttons, {name})
            for key, item in data["extremes"].items():
                state = p.parse_input(bytes.fromhex(item["report"]))
                if key in ("lt_max", "rt_max"):
                    self.assertEqual(getattr(state, key[:2]), 255)
                else:
                    side, axis, end = key.split("_")
                    self.assertEqual(getattr(state, side[0] + axis), 32767 if end == "max" else -32768)

    def test_known_frames(self):
        self.assertEqual(p.frame(p.INFO)[:5].hex(), "5aa5010203")
        self.assertEqual(p.stream(True, False)[:10].hex(), "5aa51107ff01ffffff15")
        self.assertEqual(p.stream(True, True).hex(), "5aa5111dff01ffffff" + "00" * 22 + "2b")
        self.assertEqual(p.stream(False, True)[31], 0x2A)
        for cmd in p.FORBIDDEN:
            with self.assertRaises(p.ProtocolError):
                p.frame(cmd)

    def test_gpa6_lights_match_vendor_encoder(self):
        # identical to samples OpenFlydigi took from the vendor's encoder
        self.assertEqual(p.build_led_gpa6({"effect": "off"}).hex(), "1400ab3f4c474854020002000000330100000000")
        self.assertEqual(p.build_led_gpa6({"effect": "static", "colors": ["#0d57fe"], "brightness": 67}).hex(),
                         "1800b1524c4748540200060000003701010d57fe4300a601")

    def test_corrupt_gpa6_reports_are_dropped(self):
        good = p.build_input(p.Input(bits=p.bits_for("A")))
        self.assertIsNotNone(p.parse_input(good, True))
        self.assertIsNone(p.parse_input(good[:11] + b"\0" + good[12:], True))


class EngineTests(unittest.TestCase):
    def test_passthrough(self):
        eng = engine()
        out = eng.process(p.Input(lx=32767, ry=-32768, lt=128, rt=255, bits=p.bits_for("A", "M1", "LT", "RT")), 0)
        self.assertEqual((out.lx, out.ry, out.lt, out.rt), (32767, -32767, 128, 255))
        self.assertLessEqual({"A", "M1"}, out.pad)

    def test_remap_shift_and_no_stuck_key(self):
        eng = engine(buttons={"M1": {"action": "shift"}, "M2": {"action": "key:KEY_LEFTCTRL+KEY_C"}},
                     shift_buttons={"A": {"action": "key:KEY_F1"}})
        self.assertEqual(eng.process(p.Input(bits=p.bits_for("M2")), 0).keys, {e.KEY_LEFTCTRL, e.KEY_C})
        self.assertEqual(eng.process(p.Input(bits=p.bits_for("M1", "A")), 1).keys, {e.KEY_F1})
        self.assertEqual(eng.process(p.Input(bits=p.bits_for("A")), 1.1).keys, {e.KEY_F1})
        self.assertEqual(eng.process(p.Input(), 1.2).keys, set())
        self.assertEqual(eng.process(p.Input(bits=p.bits_for("A")), 1.3).pad, {"A"})

    def test_remapped_trigger_does_not_leak(self):
        eng = engine(buttons={"LT": {"action": "pad:LB"}, "M1": {"action": "pad:RT"}})
        out = eng.process(p.Input(lt=20), 0)
        self.assertEqual((out.lt, out.pad), (0, set()))
        out = eng.process(p.Input(lt=200, bits=p.bits_for("LT", "M1")), 1)
        self.assertEqual((out.lt, out.rt), (0, 255))
        self.assertIn("LB", out.pad)

    def test_turbo(self):
        eng = engine(buttons={"A": {"action": "default", "turbo": 10}, "B": {"action": "default", "turbo": 5, "turbo_toggle": True}})
        states = ["A" in o.pad for o in run(eng, p.Input(bits=p.bits_for("A")), 1)]
        self.assertAlmostEqual(sum(b and not a for a, b in zip([False] + states, states)), 10, delta=1)
        eng.process(p.Input(bits=p.bits_for("B")), 2)
        self.assertTrue(any("B" in o.pad for o in run(eng, p.Input(), 1, 2.1)))
        eng.process(p.Input(bits=p.bits_for("B")), 4)
        self.assertFalse(any("B" in o.pad for o in run(eng, p.Input(), 1, 4.1)))

    def test_macros(self):
        steps = [{"action": "pad:A", "kind": "tap", "delay": 50}, {"action": "key:KEY_E", "kind": "press", "delay": 40},
                 {"action": "key:KEY_E", "kind": "release", "delay": 0}]
        macros = {m: {"mode": m, "gap": 20, "steps": steps} for m in ("once", "hold", "toggle")}
        eng = engine(macros, buttons={"M1": {"action": "macro:once"}, "M2": {"action": "macro:hold"}, "M3": {"action": "macro:toggle"}})

        def presses(outs):
            seen = [e.KEY_E in o.keys for o in outs]
            return sum(b and not a for a, b in zip([False] + seen, seen)), seen[-1]

        self.assertEqual(presses(run(eng, p.Input(bits=p.bits_for("M1")), 1)), (1, False))
        self.assertGreater(presses(run(eng, p.Input(bits=p.bits_for("M2")), 1, 2))[0], 4)
        self.assertEqual(presses(run(eng, p.Input(), 0.5, 3)), (0, False))
        eng.process(p.Input(bits=p.bits_for("M3")), 4)
        self.assertGreater(presses(run(eng, p.Input(), 1, 4.01))[0], 4)
        eng.process(p.Input(bits=p.bits_for("M3")), 6)
        self.assertEqual(presses(run(eng, p.Input(), 1, 6.01)), (0, False))

    def test_macro_tap_survives_slow_reports(self):
        eng = engine({"m": {"mode": "once", "steps": [{"action": "pad:X", "kind": "tap", "delay": 0}]}},
                     buttons={"M1": {"action": "macro:m"}})
        eng.process(p.Input(bits=p.bits_for("M1")), 0)
        self.assertFalse("X" in eng.process(p.Input(), 0.5).pad)

    def test_profile_button_does_not_repeat(self):
        eng = engine(buttons={"FN": {"action": "profile_next"}})
        held = p.Input(bits=p.bits_for("FN"))
        self.assertTrue(eng.process(held, 0).next_profile)
        eng.configure(eng.settings)
        self.assertFalse(eng.process(held, 0.1).next_profile)

    def test_sticks_and_triggers(self):
        eng = engine(sticks={"left": {"deadzone": 0.1, "curve": 2.0}, "right": {"mode": "mouse", "speed": 1000, "deadzone": 0}},
                     triggers={"left": {"start": 0.2, "end": 0.8}, "right": {"hair": True}})
        self.assertEqual(eng.process(p.Input(lx=3000), 0).lx, 0)
        self.assertLess(eng.process(p.Input(lx=16384), 0).lx, 9000)
        self.assertEqual(eng.process(p.Input(lt=50, rt=10), 0).lt, 0)
        out = eng.process(p.Input(lt=210, rt=10), 0)
        self.assertEqual((out.lt, out.rt), (255, 255))
        outs = run(eng, p.Input(rx=32767), 1, 1)
        self.assertAlmostEqual(sum(o.dx for o in outs), 1000, delta=60)
        self.assertEqual(outs[-1].rx, 0)

    def test_gyro_with_real_motion(self):
        data = recording()
        resting = [p.parse_input(bytes.fromhex(r)) for r in data["resting"]]
        moving = [p.parse_input(bytes.fromhex(r)) for r in data["moving"]]
        eng = engine(gyro={"output": "mouse"})
        now = 0.0
        for state in resting * 6:
            eng.process(state, now := now + 0.002)
        for axis in range(3):
            mean = sum(s.gyro[axis] for s in resting) / len(resting) * p.GYRO_DPS
            self.assertAlmostEqual(eng.gyro.bias[axis], mean, delta=0.08)
        still = [eng.process(s, now := now + 0.002) for s in resting * 5]
        self.assertLessEqual(abs(sum(o.dx for o in still)) + abs(sum(o.dy for o in still)), 2)
        bias = list(eng.gyro.bias)
        moved = [eng.process(s, now := now + 0.002) for s in moving]
        self.assertGreater(sum(abs(o.dx) + abs(o.dy) for o in moved), 100)
        self.assertEqual(eng.gyro.bias, bias)

    def test_gyro_activation_and_direction(self):
        eng = engine(gyro={"output": "mouse", "activation": "hold", "space": "controller"}, buttons={"LM": {"action": "gyro"}})
        turn = p.Input(gyro=(0, 0, -1638))  # to the right at ~100 degrees/s
        self.assertEqual(sum(o.dx for o in run(eng, turn, 0.5)), 0)
        turn.bits = p.bits_for("LM")
        self.assertAlmostEqual(sum(o.dx for o in run(eng, turn, 1, 1)), 1500, delta=100)
        eng = engine(gyro={"output": "right", "space": "controller", "sensitivity": 15})
        self.assertGreater(run(eng, turn, 0.1)[-1].rx, 10000)


class Config(unittest.TestCase):
    def test_bad_values_rejected(self):
        for bad in ({"buttons": {"A": {"action": "key:KEY_NOPE"}}}, {"buttons": {"A": {"action": "macro:nope"}}},
                    {"led": {"colors": ["reddish"]}}, {"triggers": {"left": {"start": 0.9, "end": 0.5}}},
                    {"sticks": {"left": {"curve": "x"}}}, {"gyro": {"sensitivity": math.nan}}):
            with self.assertRaises(cfg.ConfigError, msg=bad):
                cfg.validate({"base": bad})

    def test_profile_overrides_only_its_sections(self):
        config = cfg.validate({"base": {"rumble": {"left": 0.5}}, "profiles": [
            {"name": "Game", "app_id": 10, "overrides": {"gyro": {"output": "mouse"}}}]})
        settings = cfg.effective(config, "Game")
        self.assertEqual((settings["gyro"]["output"], settings["rumble"]["left"]), ("mouse", 0.5))
        self.assertEqual(cfg.effective(config, None)["gyro"]["output"], "off")
        self.assertEqual(cfg.validate(copy.deepcopy(config)), config)

    def test_game_match(self):
        profiles = [{"name": "a", "app_id": 10, "process": ""}, {"name": "b", "app_id": None, "process": "Game.exe"}]
        running = [(5, 10, frozenset({"x"})), (9, None, frozenset({"game.exe"}))]
        self.assertEqual(games.match(profiles, running), "b")
        self.assertEqual(games.match(profiles, running[:1]), "a")
        self.assertIsNone(games.match(profiles, []))


if __name__ == "__main__":
    unittest.main()
