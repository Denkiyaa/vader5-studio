"""Access to the controller: direct USB (preferred) or hidraw (fallback).

The USB path takes the interfaces away from the kernel drivers. That removes the basic Xbox pad and the
hidraw nodes, so Steam doesn't see the same controller twice. Everything is handed back on exit.
"""

from __future__ import annotations

import collections
import errno
import glob
import logging
import os
import queue
import threading
import time
from dataclasses import dataclass

from . import protocol

log = logging.getLogger(__name__)
XPAD_INTERFACE = 0


class Disconnected(OSError):
    pass


class AccessDenied(OSError):
    pass


@dataclass(frozen=True)
class Found:
    usb_dir: str  # /sys/bus/usb/devices/5-1.2
    hidraw: str | None  # /dev/hidrawN node of the config interface
    interface: int | None  # number of the config interface

    @property
    def address(self) -> tuple[int, int]:
        return _number(self.usb_dir, "busnum"), _number(self.usb_dir, "devnum")


def _read(path: str, mode: str = "r"):
    try:
        with open(path, mode) as f:
            return f.read()
    except OSError:
        return None


def _number(folder: str, name: str) -> int:
    return int(_read(os.path.join(folder, name)) or 0)


def find(sysfs: str = "/sys") -> Found | None:
    """The plugged-in controller or receiver, or None."""
    for usb_dir in sorted(glob.glob(f"{sysfs}/bus/usb/devices/*")):
        ids = ((_read(f"{usb_dir}/idVendor") or "").strip(), (_read(f"{usb_dir}/idProduct") or "").strip())
        if ids != (f"{protocol.VENDOR_ID:04x}", f"{protocol.PRODUCT_ID:04x}"):
            continue
        for node in glob.glob(f"{usb_dir}/*:*/*/hidraw/hidraw*"):
            descriptor = _read(os.path.join(node, "device", "report_descriptor"), "rb") or b""
            if descriptor.startswith(protocol.CONFIG_USAGE_PREFIX):
                interface = node[len(usb_dir) + 1:].split("/")[0]
                return Found(usb_dir, "/dev/" + os.path.basename(node), int(interface.rsplit(".", 1)[1]))
        return Found(usb_dir, None, None)
    return None


def _open_usb(found: Found):
    import usb.core

    bus, address = found.address
    device = usb.core.find(idVendor=protocol.VENDOR_ID, idProduct=protocol.PRODUCT_ID,
                           custom_match=lambda d: (d.bus, d.address) == (bus, address))
    if device is None:
        raise Disconnected(errno.ENODEV, "controller not found")
    return device


def _is_access_error(error: Exception) -> bool:
    return getattr(error, "errno", None) in (errno.EACCES, errno.EPERM)


def release_to_kernel(found: Found | None = None) -> None:
    """Hands unbound interfaces back to the kernel drivers (e.g. after a crash)."""
    import usb.core
    import usb.util

    found = found or find()
    if found is None:
        return
    device = _open_usb(found)
    try:
        for interface in device.get_active_configuration():
            number = interface.bInterfaceNumber
            try:
                if not device.is_kernel_driver_active(number):
                    device.attach_kernel_driver(number)
            except (usb.core.USBError, NotImplementedError) as e:
                if _is_access_error(e):
                    raise AccessDenied(errno.EACCES, "no permission for USB access") from None
                log.debug("could not hand back interface %d: %s", number, e)
    finally:
        usb.util.dispose_resources(device)


class UsbTransport:
    """Reads and writes in separate threads; the main loop only waits on an eventfd."""

    name = "usb"

    def __init__(self, found: Found, device=None):
        import usb.core
        import usb.util

        self._usb, self._util = usb.core, usb.util
        if found.interface is None:
            raise Disconnected(errno.ENODEV, "config interface not found")
        self._dev = device if device is not None else _open_usb(found)
        self._claimed: list[int] = []
        self._dead = False
        self._closing = False
        self._packets: collections.deque[bytes] = collections.deque(maxlen=4096)
        self._out: queue.Queue = queue.Queue()
        self._threads: list[threading.Thread] = []
        self._event = os.eventfd(0, os.EFD_NONBLOCK | os.EFD_CLOEXEC)
        try:
            config = self._dev.get_active_configuration()
            for interface in config:
                self._claim(interface.bInterfaceNumber, required=interface.bInterfaceNumber == found.interface)
            vendor = config[(found.interface, 0)]
            self._in = self._endpoint(vendor, usb.util.ENDPOINT_IN)
            self._cmd = self._endpoint(vendor, usb.util.ENDPOINT_OUT)
            if self._in is None or self._cmd is None:
                raise Disconnected(errno.ENODEV, "expected USB endpoints are missing")
            self._config, self._vendor_interface, self._xinput = config, found.interface, None
            self._find_xinput()
        except BaseException as e:
            self.close()
            if _is_access_error(e):
                raise AccessDenied(errno.EACCES, "no permission for USB access") from None
            raise
        for target in (self._reader, self._writer):
            thread = threading.Thread(target=target, daemon=True)
            thread.start()
            self._threads.append(thread)

    def _claim(self, number: int, required: bool) -> None:
        try:
            if self._dev.is_kernel_driver_active(number):
                self._dev.detach_kernel_driver(number)
            self._util.claim_interface(self._dev, number)
            self._claimed.append(number)
        except (self._usb.USBError, NotImplementedError) as e:
            if required:
                raise
            log.warning("could not claim USB interface %d: %s", number, e)

    def _find_xinput(self) -> None:
        if self.basic_pad_hidden and XPAD_INTERFACE != self._vendor_interface:
            self._xinput = self._endpoint(self._config[(XPAD_INTERFACE, 0)], self._util.ENDPOINT_OUT)

    @property
    def basic_pad_hidden(self) -> bool:
        return XPAD_INTERFACE in self._claimed

    def hide_basic_pad(self) -> bool:
        """Tries again if the kernel's Xbox pad could not be claimed at startup."""
        if not self.basic_pad_hidden and not self._dead and not self._closing:
            self._claim(XPAD_INTERFACE, required=False)
            self._find_xinput()
        return self.basic_pad_hidden

    def _endpoint(self, interface, direction):
        return self._util.find_descriptor(
            interface, custom_match=lambda ep: self._util.endpoint_direction(ep.bEndpointAddress) == direction)

    def fileno(self) -> int:
        return self._event

    def _wake(self) -> None:
        try:
            os.eventfd_write(self._event, 1)
        except OSError:
            pass

    def _fail(self, error: Exception) -> None:
        if not self._closing:
            log.info("USB connection lost: %s", error)
        self._dead = True
        self._wake()

    def _reader(self) -> None:
        errors = 0
        size = self._in.wMaxPacketSize  # with a larger size the kernel would wait for a second packet
        while not self._closing and not self._dead:
            try:
                data = bytes(self._dev.read(self._in.bEndpointAddress, size, 500))
                errors = 0
            except self._usb.USBTimeoutError:
                continue
            except self._usb.USBError as e:
                errors += 1
                if e.errno in (errno.ENODEV, errno.ESHUTDOWN) or errors >= 5:
                    return self._fail(e)
                time.sleep(0.02)
                continue
            if data:
                self._packets.append(data)
                self._wake()

    def _writer(self) -> None:
        while True:
            item = self._out.get()
            if item is None:
                return
            endpoint, data = item
            try:
                self._dev.write(endpoint, data, 500)
            except self._usb.USBTimeoutError:
                log.debug("USB write timed out")
            except self._usb.USBError as e:
                if e.errno in (errno.ENODEV, errno.ESHUTDOWN):
                    return self._fail(e)
                log.debug("USB write error: %s", e)

    def read_all(self) -> list[bytes]:
        try:
            os.eventfd_read(self._event)
        except BlockingIOError:
            pass
        packets = []
        while self._packets:
            packets.append(self._packets.popleft())
        if self._dead and not packets:
            raise Disconnected(errno.ENODEV, "controller connection lost")
        return packets

    def write(self, data: bytes) -> None:
        self._out.put((self._cmd.bEndpointAddress, data))

    def xinput_rumble(self, left: int, right: int) -> bool:
        if self._xinput is None:
            return False
        self._out.put((self._xinput.bEndpointAddress, protocol.xinput_rumble(left, right)))
        return True

    def close(self) -> None:
        """Sends the last queued commands (stop stream, stop rumble) and hands the interfaces back."""
        if self._closing:
            return
        self._closing = True
        self._out.put(None)
        for thread in self._threads:
            thread.join(timeout=2)
        for number in reversed(self._claimed):
            try:
                self._util.release_interface(self._dev, number)
                self._dev.attach_kernel_driver(number)
            except (self._usb.USBError, NotImplementedError) as e:
                log.debug("could not hand back interface %d: %s", number, e)
        self._claimed.clear()
        self._util.dispose_resources(self._dev)
        os.close(self._event)


class HidrawTransport:
    """Fallback path. Also accepts an open file descriptor (a socket in tests)."""

    name = "hidraw"

    def __init__(self, found: Found | None = None, fd: int | None = None):
        if fd is None:
            if found is None or not found.hidraw:
                raise Disconnected(errno.ENODEV, "no hidraw node")
            try:
                fd = os.open(found.hidraw, os.O_RDWR | os.O_NONBLOCK | os.O_CLOEXEC)
            except PermissionError:
                raise AccessDenied(errno.EACCES, f"no permission for {found.hidraw}") from None
        else:
            os.set_blocking(fd, False)
        self._fd, self._found = fd, found
        self._usb = None
        self.basic_pad_hidden = found is None
        self.hide_basic_pad()

    def hide_basic_pad(self) -> bool:
        """Keeps the interface claimed; if only detached, xpad would bind again when loaded later."""
        if self.basic_pad_hidden:
            return True
        try:
            import usb.util

            if self._usb is None:
                self._usb = _open_usb(self._found)
            if self._usb.is_kernel_driver_active(XPAD_INTERFACE):
                self._usb.detach_kernel_driver(XPAD_INTERFACE)
            usb.util.claim_interface(self._usb, XPAD_INTERFACE)
            self.basic_pad_hidden = True
        except Exception as e:  # works without this too, only a second pad stays visible
            log.warning("Could not hide the basic Xbox pad: %s", e)
        return self.basic_pad_hidden

    def fileno(self) -> int:
        return self._fd

    def read_all(self) -> list[bytes]:
        packets = []
        for _ in range(512):
            try:
                data = os.read(self._fd, 64)
            except BlockingIOError:
                break
            except OSError as e:
                raise Disconnected(e.errno, "controller connection lost") from e
            if not data:
                raise Disconnected(errno.ENODEV, "controller connection lost")
            packets.append(data)
        return packets

    def write(self, data: bytes) -> None:
        try:
            os.write(self._fd, b"\0" + data)  # hidraw wants a 0 prefix for unnumbered reports
        except BlockingIOError:
            pass
        except OSError as e:
            raise Disconnected(e.errno, "controller connection lost") from e

    def xinput_rumble(self, left: int, right: int) -> bool:
        return False

    def close(self) -> None:
        if self._fd < 0:
            return
        os.close(self._fd)
        self._fd = -1
        if self._usb is not None:
            import usb.util

            try:
                if self.basic_pad_hidden:
                    usb.util.release_interface(self._usb, XPAD_INTERFACE)
                if not self._usb.is_kernel_driver_active(XPAD_INTERFACE):
                    self._usb.attach_kernel_driver(XPAD_INTERFACE)
            except Exception as e:
                log.debug("could not hand back xpad: %s", e)
            usb.util.dispose_resources(self._usb)


def open_transport(kind: str, found: Found):
    return (UsbTransport if kind == "usb" else HidrawTransport)(found)
