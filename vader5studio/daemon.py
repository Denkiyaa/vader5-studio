"""Background service: reads the controller, feeds the virtual pad and talks to the GUI over a socket."""

from __future__ import annotations

import json
import logging
import os
import selectors
import signal
import socket
import time

from . import VERSION, config as cfg, games, protocol, transport
from .edge import EdgePad
from .engine import Engine, Output
from .output import KeyboardMouse, Pad
from .session import Session

log = logging.getLogger(__name__)

STALL_S = 0.25  # held buttons are released after this long without reports
PAD_GRACE_S = 15.0  # keep the virtual pad in the game through short dropouts
SCAN_S = 1.0
HIDE_RETRY_S, HIDE_TRIES = 2.0, 15
TRY_USB_S, TRY_HIDRAW_S = (10.0, 60.0), 10.0
INPUT_PUSH_S = 1 / 30
VENDOR_RUMBLE_S, XINPUT_RUMBLE_S = 0.04, 0.01
MAX_BACKLOG = 1 << 20


class Client:
    def __init__(self, sock: socket.socket):
        self.sock = sock
        self.incoming = b""
        self.outgoing = b""
        self.watching = False


class Daemon:
    def __init__(self, socket_path: str | None = None, config_path: str | None = None, opener=None, finder=None,
                 make_edge=EdgePad):
        self.socket_path = socket_path or cfg.runtime_socket()
        self.config_path = config_path or cfg.config_path()
        self._open = opener or transport.open_transport
        self._find = finder or transport.find
        self._make_edge = make_edge
        self.problem: str | None = None  # problem code shown in the GUI
        self.config_error: str | None = None
        try:
            self.config = cfg.load(self.config_path)
        except cfg.ConfigError as e:
            log.error("%s; starting with defaults", e)
            self.config_error = str(e)
            self.config = cfg.validate({})
        self.profile: str | None = None
        self._game_profile: str | None = None
        self.engine = Engine(cfg.effective(self.config, None))
        self.sel = selectors.DefaultSelector()
        self.clients: dict[int, Client] = {}
        self.session: Session | None = None
        self.pad: Pad | EdgePad | None = None
        self.kbm: KeyboardMouse | None = None
        self._idle = True
        self._last_input = 0.0
        self._last_state: protocol.Input | None = None
        self._reports = 0
        self._rate = 0
        self._rate_at = 0.0
        self._next_scan = 0.0
        self._next_push = 0.0
        self._opened_at = 0.0
        self._hide_tries, self._hide_at = 0, 0.0
        self._kind = "usb"
        self._works: str | None = None
        self._usb_tries = 0
        self._rumble_sent = (0, 0)
        self._rumble_at = 0.0
        self._test: tuple[int, int, float] | None = None
        self._led_sent = None
        self._status_sent = None
        self.pad_kind: str | None = None
        self.running = True
        self.watcher = games.Watcher()

    # --- Main loop ---

    def run(self) -> None:
        self._listen()
        self.watcher.update(self.config["profiles"])
        self.watcher.start()
        try:
            while self.running:
                self.step()
        finally:
            self.close()

    def step(self) -> None:
        now = time.monotonic()
        wake = min(self._next_scan if self.session is None else now + 0.5,
                   self.session.next_wakeup(now) if self.session else now + 1.0)
        if self._rumble_sent != (0, 0) or self._test:
            wake = min(wake, now + 0.02)
        for key, events in self.sel.select(max(0.0, wake - now)):
            key.data(events)
        self.tick(time.monotonic())

    def tick(self, now: float) -> None:
        if self.session is None and now >= self._next_scan:
            self._next_scan = now + SCAN_S
            self._connect(now)
        if self.session is not None:
            try:
                self.session.tick(now)
                self._rumble(now)
                if self.pad and self.session.info:
                    self.pad.set_battery(self.session.info.battery, self.session.info.charging)
                self._led()
                self._hide_basic_pad(now)
            except OSError as e:
                self._disconnect(e, now)
        if self.session is not None and not self.session.ready:
            self._maybe_switch_transport(now)
        if not self._idle and now - self._last_input > STALL_S:
            self._release(keep_gyro=True)
        if self.pad and now - self._last_input > PAD_GRACE_S:
            self._close_pad()
        if self.watcher.active != self._game_profile:
            self._game_profile = self.watcher.active
            self._select_profile(self._game_profile)
        if now - self._rate_at >= 1.0:
            self._rate, self._reports, self._rate_at = self._reports, 0, now
        status = self.status()
        if status != self._status_sent:
            self._status_sent = status
            self._broadcast({"event": "status", "status": status})

    def close(self) -> None:
        self._release()
        if self.session:
            self.session.close()
            self.session = None
        for device in (self.pad, self.kbm):
            if device:
                device.close()
        self.pad = self.kbm = None
        for client in list(self.clients.values()):
            self._drop(client)
        try:
            self._server.close()
            os.unlink(self.socket_path)
        except (OSError, AttributeError):
            pass
        self.sel.close()

    # --- Controller ---

    def _connect(self, now: float) -> None:
        found = self._find()
        if found is None:
            self.problem = "no_device"
            self._works, self._usb_tries, self._kind = None, 0, "usb"
            return
        wanted = self.config["general"]["transport"]
        kinds = [wanted] if wanted != "auto" else [self._works] if self._works else (
            ["usb", "hidraw"] if self._kind == "usb" else ["hidraw", "usb"])
        if found.interface is None:  # may have been left unbound after a crash
            try:
                transport.release_to_kernel(found)
            except transport.AccessDenied:
                self.problem = "permission"
            except OSError as e:
                log.debug("could not hand back to the kernel: %s", e)
            else:
                self.problem = "starting"
            return
        for kind in kinds:
            try:
                link = self._open(kind, found)
            except transport.AccessDenied as e:
                log.warning("%s: %s", kind, e)
                self.problem = "permission"
                continue
            except (OSError, ImportError) as e:
                log.warning("could not open the %s connection: %s", kind, e)
                self.problem = "open_failed"
                continue
            log.info("Connection opened: %s", kind)
            self._kind, self._opened_at, self.problem = kind, now, "silent"
            self.session = Session(link, os.path.dirname(self.config_path))
            self._led_sent = None
            self._hide_tries, self._hide_at = 0, now + HIDE_RETRY_S
            self.sel.register(link, selectors.EVENT_READ, self._on_link)
            return

    def _hide_basic_pad(self, now: float) -> None:
        """If the kernel's Xbox pad stayed visible, games see two controllers; keep trying for a while."""
        link = self.session.transport
        if link.basic_pad_hidden or now < self._hide_at or self._hide_tries >= HIDE_TRIES:
            return
        self._hide_tries, self._hide_at = self._hide_tries + 1, now + HIDE_RETRY_S
        if link.hide_basic_pad():
            log.info("Basic Xbox pad hidden")

    def _maybe_switch_transport(self, now: float) -> None:
        """If USB never got a reply, try hidraw too; remember the one that works."""
        if self._works or self.config["general"]["transport"] != "auto":
            return
        limit = TRY_HIDRAW_S if self._kind == "hidraw" else TRY_USB_S[min(self._usb_tries, 1)]
        if now - self._opened_at < limit:
            return
        if self._kind == "usb":
            self._usb_tries += 1
        self._kind = "hidraw" if self._kind == "usb" else "usb"
        self._drop_session()
        self._next_scan = now + 0.5

    def _drop_session(self) -> None:
        self._release()
        self.sel.unregister(self.session.transport)
        self.session.close()
        self.session = None
        self._rumble_sent = (0, 0)
        self._last_state = None

    def _disconnect(self, reason, now: float) -> None:
        log.info("Connection closed: %s", reason)
        self._drop_session()
        self.problem = "no_device"
        self._next_scan = now + 0.5

    def _on_link(self, _events) -> None:
        now = time.monotonic()
        try:
            states = self.session.receive(now)
        except OSError as e:
            return self._disconnect(e, now)
        if not states:
            return
        try:
            if self.kbm is None:
                self.kbm = KeyboardMouse()
            if self.pad is None:
                self._open_pad()
        except Exception as e:  # evdev reports permission problems with its own type
            if self.problem != "uinput":
                log.error("Could not create the virtual pad: %s", e)
            self.problem = "uinput"
            self._remember(states, now)
            return
        self.problem = None
        self._works = self._kind
        gap = now - self._last_input
        count = len(states)
        for i, state in enumerate(states):
            # Spread batched reports evenly over the last interval, so gyro and mouse motion stay smooth.
            at = now - min(gap, 0.05) * (count - 1 - i) / count
            out = self.engine.process(state, at)
            self.pad.send(out, at)
            self.kbm.send(out)
            if out.next_profile:
                self._cycle_profile()
        self._idle = False
        self._remember(states, now)

    def _remember(self, states, now: float) -> None:
        self._reports += len(states)
        self._last_input = now
        changed = self._last_state is None or self._last_state.bits != states[-1].bits
        self._last_state = states[-1]
        if changed or now >= self._next_push:  # button changes go out immediately, for macro recording
            self._next_push = now + INPUT_PUSH_S
            if any(c.watching for c in self.clients.values()):
                s = states[-1]
                self._broadcast({"event": "input", "buttons": sorted(s.buttons), "sticks": [s.lx, s.ly, s.rx, s.ry],
                                 "triggers": [s.lt, s.rt], "gyro": list(s.gyro), "t": round(now * 1000)}, True)

    def _open_pad(self) -> None:
        self.pad = None
        if self.config["general"]["pad"] == "edge":
            try:
                self.pad = self._make_edge()
                self.pad_kind = "edge"
            except OSError as e:
                log.warning("Could not create the DualSense Edge, using the Xbox pad: %s", e)
        if self.pad is None:
            self.pad = Pad()
            self.pad_kind = "xbox"
        pad = self.pad
        self.sel.register(pad, selectors.EVENT_READ, lambda _e: self.pad is pad and pad.handle_events(time.monotonic()))

    def _close_pad(self) -> None:
        if self.pad:
            self.sel.unregister(self.pad)
            self.pad.close()
            self.pad = self.pad_kind = None

    def _release(self, keep_gyro: bool = False) -> None:
        self._idle = True
        self.engine.reset(keep_gyro)
        empty = Output()
        for device in (self.pad, self.kbm):
            if device:
                device.send(empty)

    def _rumble(self, now: float) -> None:
        if not self.session.ready:
            return
        settings = self.engine.settings["rumble"]
        if self._test and now >= self._test[2]:
            self._test = None
        if self._test:
            strong, weak = self._test[:2]
        else:
            strong, weak = self.pad.rumble(now) if self.pad else (0, 0)
        left, right = round(strong * settings["left"]), round(weak * settings["right"])
        use_triggers = settings["triggers"] > 0
        trig = (round(strong * settings["triggers"]), round(weak * settings["triggers"])) if use_triggers else (0, 0)
        wanted = (left, right, *trig) if any((left, right, *trig)) else (0, 0)
        interval = VENDOR_RUMBLE_S if use_triggers else XINPUT_RUMBLE_S
        if wanted != self._rumble_sent and now - self._rumble_at >= interval:
            stopping_triggers = len(self._rumble_sent) == 4 and any(self._rumble_sent[2:])
            self.session.rumble(left, right, *trig, triggers=use_triggers or stopping_triggers)
            self._rumble_sent, self._rumble_at = wanted, now

    def _led(self) -> None:
        if not self.session.streaming:
            self._led_sent = None
            return
        led = self.engine.settings["led"]
        if led != self._led_sent:
            self._led_sent = led
            self.session.set_led(led)

    # --- Profiles ---

    def _select_profile(self, name: str | None) -> None:
        self.profile = name
        self.engine.configure(cfg.effective(self.config, name))
        log.info("Profile: %s", name or "General")

    def _cycle_profile(self) -> None:
        names = [None, *(p["name"] for p in self.config["profiles"])]
        at = names.index(self.profile) if self.profile in names else 0
        self._select_profile(names[(at + 1) % len(names)])

    # --- GUI ---

    def status(self) -> dict:
        s = self.session
        info = s.info if s else None
        return {
            "version": VERSION, "connected": bool(s and s.streaming), "problem": self.problem,
            "config_error": self.config_error,
            "pad": self.pad_kind, "transport": s.transport.name if s else None,
            "basic_pad_hidden": s.transport.basic_pad_hidden if s else None, "rate": round(self._rate, -1),
            "model": info.model if info else None, "firmware": info.firmware if info else None,
            "receiver_firmware": info.receiver_firmware if info else None, "gpa6": bool(info and info.gpa6),
            "wireless": bool(info and info.wireless), "battery": info.battery if info else None,
            "charging": bool(info and info.charging), "allowed": s.allowed if s else None,
            "hw": s.hw if s else None, "led_error": s.led_error if s else None,
            "profile": self.profile, "gyro_active": self.engine.gyro_active,
        }

    def _listen(self) -> None:
        probe = socket.socket(socket.AF_UNIX)
        try:
            probe.connect(self.socket_path)
        except OSError:
            pass
        else:
            raise SystemExit("The Vader 5 Studio service is already running.")
        finally:
            probe.close()
        try:
            os.unlink(self.socket_path)
        except FileNotFoundError:
            pass
        self._server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM | socket.SOCK_NONBLOCK)
        mask = os.umask(0o177)  # only this user can connect
        try:
            self._server.bind(self.socket_path)
        finally:
            os.umask(mask)
        self._server.listen(8)
        self.sel.register(self._server, selectors.EVENT_READ, self._accept)

    def _accept(self, _events) -> None:
        try:
            sock, _ = self._server.accept()
        except OSError:
            return
        sock.setblocking(False)
        client = Client(sock)
        self.clients[sock.fileno()] = client
        self.sel.register(sock, selectors.EVENT_READ, lambda ev, c=client: self._on_client(c, ev))

    def _drop(self, client: Client) -> None:
        if self.clients.pop(client.sock.fileno(), None):
            self.sel.unregister(client.sock)
            client.sock.close()

    def _on_client(self, client: Client, events: int) -> None:
        if events & selectors.EVENT_WRITE:
            self._flush(client)
        if not events & selectors.EVENT_READ or client.sock.fileno() < 0:
            return
        try:
            data = client.sock.recv(65536)
        except BlockingIOError:
            return
        except OSError:
            data = b""
        if not data or len(client.incoming) > MAX_BACKLOG:
            return self._drop(client)
        *lines, client.incoming = (client.incoming + data).split(b"\n")
        for line in lines:
            request = {}
            try:
                request = json.loads(line)
                reply = {"ok": True, "result": self._command(client, request)}
            except (cfg.ConfigError, protocol.ProtocolError) as e:
                reply = {"ok": False, "error": str(e)}
            except (KeyError, TypeError, ValueError, AttributeError) as e:
                reply = {"ok": False, "error": f"Invalid request: {e}"}
            except OSError as e:
                reply = {"ok": False, "error": str(e)}
            reply["id"] = request.get("id") if isinstance(request, dict) else None
            self._post(client, reply)

    def _post(self, client: Client, message: dict) -> None:
        client.outgoing += json.dumps(message, ensure_ascii=False).encode() + b"\n"
        if len(client.outgoing) > MAX_BACKLOG:
            return self._drop(client)
        self._flush(client)

    def _flush(self, client: Client) -> None:
        if client.sock.fileno() < 0:
            return
        try:
            client.outgoing = client.outgoing[client.sock.send(client.outgoing):]
        except BlockingIOError:
            pass
        except OSError:
            return self._drop(client)
        events = selectors.EVENT_READ | (selectors.EVENT_WRITE if client.outgoing else 0)
        key = self.sel.get_key(client.sock)
        if key.events != events:
            self.sel.modify(client.sock, events, key.data)

    def _broadcast(self, message: dict, watchers_only: bool = False) -> None:
        for client in list(self.clients.values()):
            if client.watching or not watchers_only:
                self._post(client, message)

    def _command(self, client: Client, request: dict):
        cmd = request["cmd"]
        if cmd == "hello":
            return {"status": self.status(), "config": self.config}
        if cmd == "watch":
            client.watching = bool(request["on"])
        elif cmd == "set_config":
            new = cfg.validate(request["config"])
            cfg.save(new, self.config_path)
            repad = new["general"]["pad"] != self.config["general"]["pad"]
            reopen = new["general"]["transport"] != self.config["general"]["transport"]
            self.config, self.config_error = new, None
            if self.profile and self.profile not in [p["name"] for p in new["profiles"]]:
                self.profile = None
            self.engine.configure(cfg.effective(new, self.profile))
            self.watcher.update(new["profiles"])
            if repad:
                self._close_pad()  # reopened with the new type on the next report
            if reopen and self.session:
                self._works = None
                self._kind = "usb"
                self._drop_session()
            return new
        elif cmd == "select_profile":
            name = request.get("name")
            if name is not None and name not in [p["name"] for p in self.config["profiles"]]:
                raise cfg.ConfigError("No such profile")
            self._select_profile(name)
        elif cmd == "test_rumble":
            self._test = (int(request["strong"]), int(request["weak"]), time.monotonic() + 0.6)
        elif cmd in ("set_sleep", "set_feature", "allow_third_party"):
            if not self.session or not self.session.streaming and cmd != "allow_third_party":
                raise cfg.ConfigError("The controller is not connected")
            if cmd == "set_sleep":
                self.session.set_sleep(int(request["minutes"]))
            elif cmd == "set_feature":
                self.session.set_feature(request["name"], bool(request["on"]))
            else:
                self.session.allow_third_party()
        else:
            raise cfg.ConfigError(f"Unknown command: {cmd}")
        return None


def main(verbose: bool = False) -> int:
    logging.basicConfig(level=logging.DEBUG if verbose else logging.INFO, format="%(levelname)s %(message)s")
    daemon = Daemon()

    def stop(*_):
        daemon.running = False

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    read_fd, write_fd = os.pipe2(os.O_NONBLOCK | os.O_CLOEXEC)  # let signals wake the waiting select
    signal.set_wakeup_fd(write_fd)
    daemon.sel.register(read_fd, selectors.EVENT_READ, lambda _e: os.read(read_fd, 64))
    daemon.run()
    return 0
