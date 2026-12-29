"""Ayarlar: varsayılanlar, doğrulama, kaydetme. Tek JSON dosyası.

Dosya: ~/.config/vader5-studio/config.json
Bir oyun profili yalnızca genel ayarlardan farklı bölümleri tutar.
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
    "deadzone": 0.05, "outer": 0.02, "curve": 1.0,  # 1 düz; >1 hassas; <1 hızlı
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
            "activation": "always",  # always | hold | toggle ("gyro" eylemi atanan tuşla)
            "sensitivity": 15.0,  # fare: derece başına piksel; çubuk: tam itiş için 200/değer kat hız
            "vertical": 1.0, "invert_x": False, "invert_y": False,
            "space": "player",  # player | controller
            "tighten": 1.0,  # bu hızın (derece/sn) altındaki titreme yumuşatılır
            "stick_min": 0.0,  # oyunun kendi ölü bölgesini aşmak için en az çubuk itişi
        },
        "rumble": {"left": 1.0, "right": 1.0, "triggers": 0.0},
        "led": {"effect": "controller", "colors": ["#ff5a1f"], "brightness": 60, "speed": 5},
    },
    "profiles": [],  # {"name", "app_id" | None, "process", "overrides": {bölüm: ...}}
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
    """'key:KEY_LEFTCTRL+KEY_C' -> ('key', (29, 46)). Geçersizse ConfigError."""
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
    raise ConfigError(f"Geçersiz eylem: {action}")


def _number(value, low, high, name):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not low <= value <= high:
        raise ConfigError(f"{name} {low} ile {high} arasında olmalı")
    return value


def _choice(value, options, name):
    if value not in options:
        raise ConfigError(f"{name}: geçersiz değer {value!r}")
    return value


def _merge(default: dict, given, name: str) -> dict:
    """Bilinmeyen alanları atar, eksikleri varsayılanla doldurur, türleri denetler."""
    if not isinstance(given, dict):
        raise ConfigError(f"{name}: nesne bekleniyordu")
    out = copy.deepcopy(default)
    for key, value in given.items():
        if key not in out:
            continue
        old = out[key]
        if isinstance(old, bool) != isinstance(value, bool) and isinstance(old, bool):
            raise ConfigError(f"{name}.{key}: evet/hayır bekleniyordu")
        out[key] = _merge(old, value, f"{name}.{key}") if isinstance(old, dict) else value
    return out


def _check_section(name: str, value, macros) -> object:
    if name in ("buttons", "shift_buttons"):
        if not isinstance(value, dict):
            raise ConfigError("Tuş atamaları hatalı")
        out = {}
        for button, binding in value.items():
            _choice(button, BUTTONS, "tuş")
            binding = _merge(_BINDING, binding, button)
            parse_action(binding["action"], macros)
            _number(binding["turbo"], 0, 30, "Turbo hızı")
            if binding != _BINDING:
                out[button] = binding
        return out
    value = _merge(DEFAULTS["base"][name], value, name)
    if name == "sticks":
        for side in ("left", "right"):
            stick = value[side]
            _choice(stick["mode"], ("stick", "mouse", "wasd", "arrows", "scroll"), "çubuk kipi")
            _number(stick["deadzone"], 0, 0.9, "Ölü bölge")
            _number(stick["outer"], 0, 0.5, "Dış ölü bölge")
            _number(stick["curve"], 0.3, 4, "Eğri")
            _number(stick["speed"], 50, 5000, "Hız")
    elif name == "triggers":
        for side in ("left", "right"):
            trigger = value[side]
            _number(trigger["start"], 0, 0.95, "Tetik başlangıcı")
            _number(trigger["end"], 0.05, 1, "Tetik sonu")
            if trigger["end"] - trigger["start"] < 0.04:
                raise ConfigError("Tetiğin sonu başlangıcından büyük olmalı")
    elif name == "gyro":
        _choice(value["output"], ("off", "mouse", "right", "left"), "gyro çıkışı")
        _choice(value["activation"], ("always", "hold", "toggle"), "gyro etkinleştirme")
        _choice(value["space"], ("player", "controller"), "gyro dönüş ekseni")
        _number(value["sensitivity"], 0.5, 100, "Hassasiyet")
        _number(value["vertical"], 0, 3, "Dikey oran")
        _number(value["tighten"], 0, 20, "Titreme yumuşatma")
        _number(value["stick_min"], 0, 0.5, "En az itiş")
    elif name == "rumble":
        _number(value["left"], 0, 1, "Titreşim")
        _number(value["right"], 0, 1, "Titreşim")
        _number(value["triggers"], 0, 1, "Titreşim")
    elif name == "led":
        _choice(value["effect"], EFFECTS, "ışık efekti")
        _number(value["brightness"], 0, 100, "Parlaklık")
        _number(value["speed"], 1, 10, "Hız")
        if not isinstance(value["colors"], list) or not 1 <= len(value["colors"]) <= 10:
            raise ConfigError("1 ile 10 arasında renk gerekli")
        for color in value["colors"]:
            try:
                parse_color(color)
            except (ValueError, AttributeError, TypeError):
                raise ConfigError(f"Geçersiz renk: {color!r}") from None
    return value


def _check_macro(name: str, macro) -> dict:
    macro = _merge({"mode": "once", "gap": 100, "steps": []}, macro, name)
    _choice(macro["mode"], ("once", "hold", "toggle"), "makro kipi")
    _number(macro["gap"], 0, 60000, "Tekrar arası")
    if not isinstance(macro["steps"], list) or len(macro["steps"]) > 500:
        raise ConfigError(f"{name}: en çok 500 adım olabilir")
    steps = []
    for step in macro["steps"]:
        step = _merge({"action": "pad:A", "kind": "tap", "delay": 50}, step, name)
        kind, _ = parse_action(step["action"])
        if kind not in ("pad", "key", "mouse", "wheel"):
            raise ConfigError(f"{name}: makro içinde bu eylem kullanılamaz")
        _choice(step["kind"], ("tap", "press", "release"), "adım türü")
        _number(step["delay"], 0, 60000, "Bekleme")
        steps.append(step)
    macro["steps"] = steps
    return macro


def validate(data) -> dict:
    if not isinstance(data, dict):
        raise ConfigError("Ayar dosyası hatalı")
    out = copy.deepcopy(DEFAULTS)
    out["general"] = _merge(DEFAULTS["general"], data.get("general", {}), "general")
    _choice(out["general"]["transport"], ("auto", "usb", "hidraw"), "bağlantı")
    _choice(out["general"]["pad"], ("edge", "xbox"), "kumanda türü")
    _number(out["general"]["low_battery"], 0, 100, "Pil uyarısı")
    macros = data.get("macros", {})
    if not isinstance(macros, dict):
        raise ConfigError("Makrolar hatalı")
    out["macros"] = {str(name): _check_macro(str(name), macro) for name, macro in macros.items()}
    base = data.get("base", {})
    if not isinstance(base, dict):
        raise ConfigError("Genel ayarlar hatalı")
    for section in SECTIONS:
        out["base"][section] = _check_section(section, base.get(section, {}), out["macros"])
    names = set()
    for profile in data.get("profiles", []):
        if not isinstance(profile, dict) or not str(profile.get("name", "")).strip():
            raise ConfigError("Profilin adı olmalı")
        name = str(profile["name"]).strip()
        if name in names:
            raise ConfigError(f"Aynı adda iki profil var: {name}")
        names.add(name)
        app_id = profile.get("app_id")
        if app_id is not None and (isinstance(app_id, bool) or not isinstance(app_id, int)):
            raise ConfigError("Steam kimliği sayı olmalı")
        overrides = profile.get("overrides", {})
        out["profiles"].append({
            "name": name, "app_id": app_id, "process": str(profile.get("process") or "").strip(),
            "overrides": {s: _check_section(s, overrides[s], out["macros"]) for s in SECTIONS if s in overrides},
        })
    return out


def effective(config: dict, profile_name: str | None) -> dict:
    """Seçili profilin farkları uygulanmış ayarlar."""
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
        raise ConfigError(f"Ayar dosyası okunamadı: {e}") from e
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
