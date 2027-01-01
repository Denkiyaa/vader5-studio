"""Finds the running game and the installed Steam games."""

from __future__ import annotations

import glob
import os
import re
import threading

STEAM_ROOTS = ("~/.local/share/Steam", "~/.steam/steam", "~/.var/app/com.valvesoftware.Steam/.local/share/Steam")
_TOOLS = re.compile(r"^(Proton|Steam Linux Runtime|Steamworks Common|SteamVR)", re.IGNORECASE)


def _text(path: str) -> str:
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return f.read()
    except OSError:
        return ""


def steam_games(roots=STEAM_ROOTS) -> list[tuple[int, str]]:
    libraries = set()
    for root in roots:
        root = os.path.expanduser(root)
        libraries.add(os.path.realpath(root))
        for path in re.findall(r'"path"\s+"([^"]+)"', _text(f"{root}/steamapps/libraryfolders.vdf")):
            libraries.add(os.path.realpath(path))
    games = {}
    for library in libraries:
        for manifest in glob.glob(f"{glob.escape(library)}/steamapps/appmanifest_*.acf"):
            text = _text(manifest)
            app_id, name = re.search(r'"appid"\s+"(\d+)"', text), re.search(r'"name"\s+"([^"]+)"', text)
            if app_id and name and not _TOOLS.match(name[1]):
                games[int(app_id[1])] = name[1]
    return sorted(games.items(), key=lambda g: g[1].casefold())


class Scanner:
    """Scans the user's own processes; details are read once per process."""

    def __init__(self, proc: str = "/proc"):
        self.proc = proc
        self._known: dict[tuple[str, int], tuple[int | None, frozenset[str]]] = {}

    def scan(self) -> list[tuple[int, int | None, frozenset[str]]]:
        """[(start time, Steam ID, program names)]"""
        known = {}
        for entry in os.scandir(self.proc):
            if not entry.name.isdigit():
                continue
            try:
                if entry.stat().st_uid != os.getuid():
                    continue
                with open(f"{entry.path}/stat", "rb") as f:
                    started = int(f.read().rsplit(b")", 1)[1].split()[19])
                key = (entry.name, started)
                known[key] = self._known.get(key) or self._details(entry.path)
            except (OSError, ValueError, IndexError):
                continue
        self._known = known
        return [(started, *details) for (_, started), details in known.items()]

    @staticmethod
    def _details(path: str) -> tuple[int | None, frozenset[str]]:
        app_id = None
        with open(f"{path}/environ", "rb") as f:
            for item in f.read().split(b"\0"):
                if item.startswith(b"SteamAppId=") and item[11:].isdigit():
                    app_id = int(item[11:]) or None
        names = {_text(f"{path}/comm").strip().casefold()}
        with open(f"{path}/cmdline", "rb") as f:
            for arg in f.read().split(b"\0"):
                if arg and not arg.startswith(b"-"):
                    names.add(arg.decode(errors="replace").replace("\\", "/").rsplit("/", 1)[-1].casefold())
        return app_id, frozenset(names - {""})


def match(profiles: list[dict], processes) -> str | None:
    """Profile of the most recently started matching game."""
    best = (-1, None)
    for started, app_id, names in processes:
        for profile in profiles:
            hit = (profile["app_id"] is not None and profile["app_id"] == app_id) or (
                profile["process"] and profile["process"].casefold() in names)
            if hit and started > best[0]:
                best = (started, profile["name"])
    return best[1]


class Watcher(threading.Thread):
    """Runs in its own thread so that scanning /proc doesn't delay the input loop."""

    def __init__(self, interval: float = 3.0):
        super().__init__(daemon=True)
        self.interval = interval
        self.profiles: list[dict] = []
        self.active: str | None = None
        self._scanner = Scanner()
        self._wake = threading.Event()

    def update(self, profiles: list[dict]) -> None:
        self.profiles = profiles
        self._wake.set()

    def run(self) -> None:
        while True:
            profiles = self.profiles
            self.active = match(profiles, self._scanner.scan()) if profiles else None
            self._wake.wait(self.interval if profiles else None)
            self._wake.clear()
