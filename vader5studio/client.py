"""The GUI's connection to the service, and the state of the settings being edited."""

from __future__ import annotations

import copy
import json
import subprocess

from PySide6.QtCore import QObject, QTimer, Signal
from PySide6.QtNetwork import QLocalSocket

from . import config as cfg

SERVICE = "vader5-studio.service"


def service(*args: str) -> tuple[bool, str]:
    try:
        done = subprocess.run(["systemctl", "--user", *args, SERVICE], capture_output=True, text=True, timeout=15)
    except (OSError, subprocess.TimeoutExpired) as e:
        return False, str(e)
    return done.returncode == 0, done.stderr.strip()


class Client(QObject):
    connected = Signal(bool)
    status = Signal(dict)
    input = Signal(dict)

    def __init__(self, path: str | None = None, parent=None):
        super().__init__(parent)
        self._path = path or cfg.runtime_socket()
        self._buffer = b""
        self._waiting: dict[int, object] = {}
        self._next = 1
        self.online = False
        self._socket = QLocalSocket(self)
        self._socket.connected.connect(lambda: self._online(True))
        self._socket.disconnected.connect(self._offline)
        self._socket.readyRead.connect(self._read)
        self._retry = QTimer(self, interval=1000)
        self._retry.timeout.connect(self.connect_now)
        self._retry.start()

    def connect_now(self) -> None:
        if self._socket.state() == QLocalSocket.LocalSocketState.UnconnectedState:
            self._socket.connectToServer(self._path)

    def _offline(self) -> None:
        self._online(False)

    def close(self) -> None:
        self._retry.stop()
        self._socket.disconnected.disconnect(self._offline)
        self._socket.flush()
        self._socket.disconnectFromServer()

    def _online(self, on: bool) -> None:
        self.online = on
        self._buffer = b""
        self._waiting.clear()
        self.connected.emit(on)

    def call(self, cmd: str, done=None, **args) -> None:
        """done(error | None, result)"""
        if not self.online:
            if done:
                done("The driver service is not running", None)
            return
        self._waiting[self._next] = done
        self._socket.write(json.dumps({"id": self._next, "cmd": cmd, **args}).encode() + b"\n")
        self._next += 1

    def _read(self) -> None:
        *lines, self._buffer = (self._buffer + bytes(self._socket.readAll())).split(b"\n")
        for line in lines:
            message = json.loads(line)
            if "event" in message:
                if message["event"] == "status":
                    self.status.emit(message["status"])
                else:
                    self.input.emit(message)
            elif (done := self._waiting.pop(message["id"], None)) is not None:
                done(message.get("error"), message.get("result"))


class Settings(QObject):
    """The settings being edited. scope: None for the general settings, otherwise a profile name."""

    changed = Signal()  # loaded from outside or scope changed: pages should refresh
    saved = Signal(str)  # error message; empty means saved

    def __init__(self, client: Client):
        super().__init__(client)
        self.client = client
        self.config = cfg.validate({})
        self.scope: str | None = None
        self._timer = QTimer(self, interval=250, singleShot=True)
        self._timer.timeout.connect(self.save)

    def load(self, config: dict) -> None:
        self.config = config
        if self.profile() is None:
            self.scope = None
        self.changed.emit()

    def profile(self) -> dict | None:
        return next((p for p in self.config["profiles"] if p["name"] == self.scope), None)

    def set_scope(self, name: str | None) -> None:
        self.scope = name
        self.changed.emit()

    def get(self, section: str) -> dict:
        return copy.deepcopy(cfg.effective(self.config, self.scope)[section])

    def set(self, section: str, value: dict) -> None:
        profile = self.profile()
        (profile["overrides"] if profile else self.config["base"])[section] = value
        self.touch()

    def is_custom(self, section: str) -> bool:
        profile = self.profile()
        return bool(profile and section in profile["overrides"])

    def clear(self, section: str) -> None:
        profile = self.profile()
        if profile:
            profile["overrides"].pop(section, None)
            self.touch()
            self.changed.emit()

    def touch(self) -> None:
        self._timer.start()

    def save(self) -> None:
        self._timer.stop()
        self.client.call("set_config", lambda error, _r: self.saved.emit(error or ""), config=self.config)
