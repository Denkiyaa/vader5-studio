"""run.sh içinde root olarak çalışır: sahte kumanda -> servis -> uhid -> hid-playstation / SDL3."""

import ctypes as c
import glob
import subprocess
import time

import evdev

from test_daemon import Rig, wait
from vader5studio import protocol as p

sdl = c.CDLL("libSDL3.so.0")
for name, result in (("SDL_GetError", c.c_char_p), ("SDL_GetGamepadName", c.c_char_p), ("SDL_OpenGamepad", c.c_void_p),
                     ("SDL_GetGamepads", c.POINTER(c.c_uint32)), ("SDL_GetGamepadAxis", c.c_int16),
                     ("SDL_GetGamepadButton", c.c_bool), ("SDL_GamepadHasSensor", c.c_bool),
                     ("SDL_SetGamepadSensorEnabled", c.c_bool), ("SDL_RumbleGamepad", c.c_bool), ("SDL_Init", c.c_bool)):
    getattr(sdl, name).restype = result

rig = Rig(edge=True, fw7154=True)
wait(lambda: rig.daemon.pad)
print("sanal kol:", rig.daemon.pad_kind)
assert rig.daemon.pad_kind == "edge"
nodes = lambda: [d for d in map(evdev.InputDevice, evdev.list_devices()) if d.info.product == 0x0DF2]
wait(lambda: len(nodes()) >= 3)
subprocess.run(["udevadm", "settle"])
for d in nodes():
    print("  ", d.path, d.name)
touch = next(d for d in nodes() if "Touchpad" in d.name)
info = lambda path: subprocess.run(["udevadm", "info", path], capture_output=True, text=True).stdout
assert "LIBINPUT_IGNORE_DEVICE=1" in info(touch.path), info(touch.path)
for path in ("/dev/uhid", "/dev/uinput", glob.glob("/dev/hidraw*")[0]):
    assert ":uaccess:" in info(path), info(path)

sdl.SDL_SetHint(b"SDL_JOYSTICK_ALLOW_BACKGROUND_EVENTS", b"1")
assert sdl.SDL_Init(0x2000), sdl.SDL_GetError()  # GAMEPAD
count = c.c_int()


def found():
    sdl.SDL_UpdateGamepads()
    ids = sdl.SDL_GetGamepads(c.byref(count))
    return ids[0] if count.value else None


wait(found)
time.sleep(1)
found()
assert count.value == 1, f"kol {count.value} kez görünüyor"
pad = c.c_void_p(sdl.SDL_OpenGamepad(found()))
print("SDL:", sdl.SDL_GetGamepadName(pad).decode())
GYRO, ACCEL = 2, 1
assert sdl.SDL_GamepadHasSensor(pad, GYRO) and sdl.SDL_GamepadHasSensor(pad, ACCEL), "gyro yok"
sdl.SDL_SetGamepadSensorEnabled(pad, GYRO, c.c_bool(True))
sdl.SDL_SetGamepadSensorEnabled(pad, ACCEL, c.c_bool(True))
values = (c.c_float * 3)()


def sensor(kind):
    sdl.SDL_UpdateGamepads()
    sdl.SDL_GetGamepadSensorData(pad, kind, values, 3)
    return [round(v, 2) for v in values]


buttons = {"A": 0, "B": 1, "X": 2, "Y": 3, "SELECT": 4, "HOME": 5, "START": 6, "L3": 7, "R3": 8, "LB": 9, "RB": 10,
           "UP": 11, "DOWN": 12, "LEFT": 13, "RIGHT": 14, "FN": 15, "M1": 16, "M2": 17, "M3": 18, "M4": 19, "C": 20, "Z": 20}
for name, code in buttons.items():
    rig.fake.state = p.Input(bits=p.bits_for(name))

    def only():
        sdl.SDL_UpdateGamepads()
        return [i for i in range(26) if sdl.SDL_GetGamepadButton(pad, i)] == [code]
    try:
        wait(only, 2)
    except AssertionError:
        raise AssertionError(f"{name}: {[i for i in range(26) if sdl.SDL_GetGamepadButton(pad, i)]} != {code}")
print("tuşlar tamam:", len(buttons))
# 100 derece/sn, üç eksen ayrı ayrı; SDL rad/sn: x yunuslama, y sapma, z yatma
raw = round(100 / p.GYRO_DPS)
for gyro, expected in (((raw, 0, 0), [1.75, 0, 0]), ((0, 0, raw), [0, 1.75, 0]), ((0, raw, 0), [0, 0, -1.75])):
    rig.fake.state = p.Input(gyro=gyro, accel=(0, 0, 4096))
    time.sleep(0.1)
    wait(lambda: all(abs(a - b) < 0.05 for a, b in zip(sensor(GYRO), expected)))
print("gyro tamam:", sensor(GYRO), "ivme:", sensor(ACCEL))
assert abs(sensor(ACCEL)[1] - 9.8) < 0.3
rig.fake.state = p.Input(lx=32767, ly=32767, rt=255)
wait(lambda: (sdl.SDL_UpdateGamepads(), sdl.SDL_GetGamepadAxis(pad, 0) > 32000 and sdl.SDL_GetGamepadAxis(pad, 1) < -32000
              and sdl.SDL_GetGamepadAxis(pad, 5) > 32000)[1])
assert sdl.SDL_RumbleGamepad(pad, 0xFFFF, 0x8000, 300), sdl.SDL_GetError()


def rumbled(check):
    sdl.SDL_UpdateGamepads()
    return any(check(r) for r in rig.fake.rumbles)


wait(lambda: rumbled(lambda r: r[0] > 200 and 100 < r[1] < 150))
wait(lambda: rumbled(lambda r: False) or rig.fake.rumbles[-1][:2] == (0, 0))
print("titreşim tamam:", rig.fake.rumbles[-3:])
rig.configure()
config = rig.daemon.config
reply = rig.ask("set_config", config={**config, "general": {**config["general"], "pad": "xbox"}})
wait(lambda: rig.daemon.pad_kind == "xbox")
wait(lambda: not nodes())
print("Xbox'a geçiş tamam")
rig.close()
