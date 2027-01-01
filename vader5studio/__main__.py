"""Command line entry point."""

from __future__ import annotations

import argparse
import json
import socket
import sys

from . import APP_NAME, VERSION


def _status() -> int:
    from .config import runtime_socket
    sock = socket.socket(socket.AF_UNIX)
    try:
        sock.connect(runtime_socket())
        sock.sendall(b'{"id": 1, "cmd": "hello"}\n')
        for line in sock.makefile("rb"):
            message = json.loads(line)
            if message.get("id") == 1:
                print(json.dumps(message["result"]["status"], ensure_ascii=False, indent=2))
                return 0
    except OSError:
        pass
    print("The service is not running. To start it: systemctl --user enable --now vader5-studio", file=sys.stderr)
    return 1


def main() -> int:
    parser = argparse.ArgumentParser(prog="vader5-studio", description=f"{APP_NAME}: Flydigi Vader 5 Pro driver")
    parser.add_argument("command", nargs="?", default="gui", choices=("gui", "tray", "daemon", "status", "reset"),
                        help="gui: settings app (default), tray: start in the tray, daemon: driver service, "
                             "status: print the status, reset: hand the controller back to the kernel driver")
    parser.add_argument("-v", "--verbose", action="store_true", help="verbose log for the service")
    parser.add_argument("--version", action="version", version=VERSION)
    args = parser.parse_args()
    if args.command == "daemon":
        from .daemon import main as run
        return run(args.verbose)
    if args.command == "status":
        return _status()
    if args.command == "reset":
        from .transport import release_to_kernel
        try:
            release_to_kernel()
        except OSError as e:
            print(e, file=sys.stderr)
            return 1
        return 0
    from .gui import main as run_gui
    return run_gui(tray=args.command == "tray")


if __name__ == "__main__":
    sys.exit(main())
