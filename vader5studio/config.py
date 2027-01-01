"""Settings: defaults, validation, saving. A single JSON file.

File: ~/.config/vader5-studio/config.json
A game profile only holds the sections that differ from the general settings.
"""

from __future__ import annotations

import copy
import json
import os

from evdev import ecodes

from .protocol import BUTTONS, EFFECTS, parse_color

PAD_TARGETS = ("A", "B", "X", "Y", "LB", "RB", "LT", "RT", "L3", "R3", "UP", "DOWN", "LEFT", "RIGHT",
               "SELECT", "START", "HOME", "M1", "M2", "M3", "M4", "C", "Z", "LM", "RM", "FN", "TURBO")
MOUSE_BUTTONS = {"left": ecodes.BTN_LEFT, "right": ecodes.BTN_RIGHT, "middle": ecodes.BTN_MIDDLE,
                 "back": ecodes.BTN_SIDE, "forward": ecodes.BTN_EXTRA}
WHEEL = ("up", "down")
SPECIAL = ("default", "none", "shift", "gyro", "gyro_pause", "profile_next")
SECTIONS = ("buttons", "shift_buttons", "sticks", "triggers", "gyro", "rumble", "led")

_STICK = {
    "mode": "stick",  # stick | mouse | wasd | arrows | scroll
    "deadzone": 0.05, "outer": 0.02, "curve": 1.0,  # 1 linear; >1 finer; <1 faster
    "invert_x": False, "invert_y": False, "speed": 900.0,
}
_TRIGGER = {"start": 0.0, "end": 1.0, "hair": False}
_BINDING = {"action": "default", "turbo": 0, "turbo_toggle": False}

DEFAULTS = {
    "version": 1,
    "general": {"transport": "auto", "low_battery": 20, "pad": "edge"},
    "macros": {},
    "base": {
        "buttons": {}, "shift_buttons": {},
        "sticks": {"left": dict(_STICK), "right": dict(_STICK), "swap": False},
        "triggers": {"left": dict(_TRIGGER), "right": dict(_TRIGGER)},
        "gyro": {
            "output": "off",  # off | mouse | right | left
            "activation": "always",  # always | hold | toggle (with the button assigned to "gyro")
            "sensitivity": 15.0,  # mouse: pixels per degree; stick: full tilt at 200/value times the speed
            "vertical": 1.0, "invert_x": False, "invert_y": False,
            "space": "player",  # player | controller
            "tighten": 1.0,  # shake below this speed (degrees/s) is smoothed
            "stick_min": 0.0,  # minimum stick tilt, to get past the game's own deadzone
        },
        "rumble": {"left": 1.0, "right": 1.0, "triggers": 0.0},
        "led": {"effect": "controller", "colors": ["#ff5a1f"], "brightness": 60, "speed": 5},
    },
    "profiles": [],  # {"name", "app_id" | None, "process", "overrides": {section: ...}}
}


class ConfigError(ValueError):
    pass


def config_dir() -> str:
    return os.path.join(os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config"), "vader5-studio")


def config_path() -> str:
    return os.path.join(config_dir(), "config.json")


def runtime_socket() -> str:
    return os.path.join(os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}", "vader5-studio.sock")


def key_code(name: str) -> int | None:
    code = ecodes.ecodes.get(name)
    return code if name.startswith("KEY_") and isinstance(code, int) and 0 < code < 0x2FF else None


def parse_action(action: str, macros=()) -> tuple[str, object]:
    """'key:KEY_LEFTCTRL+KEY_C' -> ('key', (29, 46)). Raises ConfigError if invalid."""
    if action in SPECIAL:
        return action, None
    kind, _, value = action.partition(":")
    if kind == "pad" and value in PAD_TARGETS:
        return kind, value
    if kind == "key":
        codes = tuple(key_code(part) for part in value.split("+"))
        if all(codes):
            return kind, codes
    if kind == "mouse" and value in MOUSE_BUTTONS:
        return kind, MOUSE_BUTTONS[value]
    if kind == "wheel" and value in WHEEL:
        return kind, 1 if value == "up" else -1
    if kind == "macro" and value in macros:
        return kind, value
    raise ConfigError(f"Invalid action: {action}")


def _number(value, low, high, name):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not low <= value <= high:
        raise ConfigError(f"{name} must be between {low} and {high}")
    return value


def _choice(value, options, name):
    if value not in options:
        raise ConfigError(f"{name}: invalid value {value!r}")
    return value


def _merge(default: dict, given, name: str) -> dict:
    """Drops unknown fields, fills missing ones with defaults and checks types."""
    if not isinstance(given, dict):
        raise ConfigError(f"{name}: expected an object")
    out = copy.deepcopy(default)
    for key, value in given.items():
        if key not in out:
            continue
        old = out[key]
        if isinstance(old, bool) != isinstance(value, bool) and isinstance(old, bool):
            raise ConfigError(f"{name}.{key}: expected true/false")
        out[key] = _merge(old, value, f"{name}.{key}") if isinstance(old, dict) else value
    return out


def _check_section(name: str, value, macros) -> object:
    if name in ("buttons", "shift_buttons"):
        if not isinstance(value, dict):
            raise ConfigError("Invalid button assignments")
        out = {}
        for button, binding in value.items():
            _choice(button, BUTTONS, "button")
            binding = _merge(_BINDING, binding, button)
            parse_action(binding["action"], macros)
            _number(binding["turbo"], 0, 30, "Turbo rate")
            if binding != _BINDING:
                out[button] = binding
        return out
    value = _merge(DEFAULTS["base"][name], value, name)
    if name == "sticks":
        for side in ("left", "right"):
            stick = value[side]
            _choice(stick["mode"], ("stick", "mouse", "wasd", "arrows", "scroll"), "stick mode")
            _number(stick["deadzone"], 0, 0.9, "Deadzone")
            _number(stick["outer"], 0, 0.5, "Outer deadzone")
            _number(stick["curve"], 0.3, 4, "Curve")
            _number(stick["speed"], 50, 5000, "Speed")
    elif name == "triggers":
        for side in ("left", "right"):
            trigger = value[side]
            _number(trigger["start"], 0, 0.95, "Trigger start")
            _number(trigger["end"], 0.05, 1, "Trigger end")
            if trigger["end"] - trigger["start"] < 0.04:
                raise ConfigError("Trigger end must be greater than its start")
    elif name == "gyro":
        _choice(value["output"], ("off", "mouse", "right", "left"), "gyro output")
        _choice(value["activation"], ("always", "hold", "toggle"), "gyro activation")
        _choice(value["space"], ("player", "controller"), "gyro turning axis")
        _number(value["sensitivity"], 0.5, 100, "Sensitivity")
        _number(value["vertical"], 0, 3, "Vertical ratio")
        _number(value["tighten"], 0, 20, "Shake smoothing")
        _number(value["stick_min"], 0, 0.5, "Minimum tilt")
    elif name == "rumble":
        _number(value["left"], 0, 1, "Rumble")
        _number(value["right"], 0, 1, "Rumble")
        _number(value["triggers"], 0, 1, "Rumble")
    elif name == "led":
        _choice(value["effect"], EFFECTS, "light effect")
        _number(value["brightness"], 0, 100, "Brightness")
        _number(value["speed"], 1, 10, "Speed")
        if not isinstance(value["colors"], list) or not 1 <= len(value["colors"]) <= 10:
            raise ConfigError("Between 1 and 10 colors are required")
        for color in value["colors"]:
            try:
                parse_color(color)
            except (ValueError, AttributeError, TypeError):
                raise ConfigError(f"Invalid color: {color!r}") from None
    return value


def _check_macro(name: str, macro) -> dict:
    macro = _merge({"mode": "once", "gap": 100, "steps": []}, macro, name)
    _choice(macro["mode"], ("once", "hold", "toggle"), "macro mode")
    _number(macro["gap"], 0, 60000, "Repeat delay")
    if not isinstance(macro["steps"], list) or len(macro["steps"]) > 500:
        raise ConfigError(f"{name}: at most 500 steps are allowed")
    steps = []
    for step in macro["steps"]:
        step = _merge({"action": "pad:A", "kind": "tap", "delay": 50}, step, name)
        kind, _ = parse_action(step["action"])
        if kind not in ("pad", "key", "mouse", "wheel"):
            raise ConfigError(f"{name}: this action cannot be used in a macro")
        _choice(step["kind"], ("tap", "press", "release"), "step type")
        _number(step["delay"], 0, 60000, "Delay")
        steps.append(step)
    macro["steps"] = steps
    return macro


def validate(data) -> dict:
    if not isinstance(data, dict):
        raise ConfigError("Invalid config file")
    out = copy.deepcopy(DEFAULTS)
    out["general"] = _merge(DEFAULTS["general"], data.get("general", {}), "general")
    _choice(out["general"]["transport"], ("auto", "usb", "hidraw"), "connection")
    _choice(out["general"]["pad"], ("edge", "xbox"), "controller type")
    _number(out["general"]["low_battery"], 0, 100, "Battery warning")
    macros = data.get("macros", {})
    if not isinstance(macros, dict):
        raise ConfigError("Invalid macros")
    out["macros"] = {str(name): _check_macro(str(name), macro) for name, macro in macros.items()}
    base = data.get("base", {})
    if not isinstance(base, dict):
        raise ConfigError("Invalid general settings")
    for section in SECTIONS:
        out["base"][section] = _check_section(section, base.get(section, {}), out["macros"])
    names = set()
    for profile in data.get("profiles", []):
        if not isinstance(profile, dict) or not str(profile.get("name", "")).strip():
            raise ConfigError("A profile needs a name")
        name = str(profile["name"]).strip()
        if name in names:
            raise ConfigError(f"Two profiles have the same name: {name}")
        names.add(name)
        app_id = profile.get("app_id")
        if app_id is not None and (isinstance(app_id, bool) or not isinstance(app_id, int)):
            raise ConfigError("The Steam ID must be a number")
        overrides = profile.get("overrides", {})
        out["profiles"].append({
            "name": name, "app_id": app_id, "process": str(profile.get("process") or "").strip(),
            "overrides": {s: _check_section(s, overrides[s], out["macros"]) for s in SECTIONS if s in overrides},
        })
    return out


def effective(config: dict, profile_name: str | None) -> dict:
    """The settings with the selected profile's overrides applied."""
    settings = dict(config["base"])
    for profile in config["profiles"]:
        if profile["name"] == profile_name:
            settings.update(profile["overrides"])
    settings["macros"] = config["macros"]
    return settings


def load(path: str | None = None) -> dict:
    path = path or config_path()
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except FileNotFoundError:
        return copy.deepcopy(DEFAULTS)
    except ValueError as e:
        raise ConfigError(f"Could not read the config file: {e}") from e
    return validate(data)


def save(config: dict, path: str | None = None) -> None:
    path = path or config_path()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    temporary = path + ".tmp"
    with open(temporary, "w", encoding="utf-8") as f:
        json.dump(config, f, ensure_ascii=False, indent=2)
        f.flush()
        os.fsync(f.fileno())
    os.replace(temporary, path)
