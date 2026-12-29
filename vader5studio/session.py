"""Kumandayla oturum: el sıkışma, giriş akışı, ışık ve ayar komutları.

Komut-yanıt işleri üreteç (generator) olarak yazılır ve ana döngüden adım adım yürütülür;
böylece ışık yüklenirken bile giriş raporları beklemez.
"""

from __future__ import annotations

import collections
import logging
import os
import struct
from typing import Callable, Generator

from . import protocol as p

log = logging.getLogger(__name__)

STREAM_WATCHDOG_S = 0.8
STREAM_LOST_S = 4.0
INFO_EVERY_S = 30.0
HEARTBEAT_S = 10.0


class JobFailed(RuntimeError):
    pass


class Ask:
    """Bir komut ve beklenen yanıt. packet None ise yalnızca yanıt beklenir."""

    def __init__(self, packet: bytes | None, accept: Callable[[bytes], bool] | None = None, timeout=0.6, retries=3):
        self.packet, self.timeout, self.retries = packet, timeout, retries
        self.accept = accept or (lambda reply, cmd=packet[2]: reply[2] == cmd)


Job = Generator[Ask, bytes, None]


class Session:
    def __init__(self, transport, backup_dir: str | None = None):
        self.transport = transport
        self.backup_dir = backup_dir  # gpa6'da kumandanın özgün ışık verisi burada saklanır
        self.info: p.Info | None = None
        self.hw: dict | None = None
        self.allowed: bool | None = None
        self.led_error: str | None = None
        self._jobs: collections.deque[tuple[str, Job]] = collections.deque()
        self._ask: Ask | None = None
        self._deadline = 0.0
        self._tries = 0
        self._last_input: float | None = None
        self._last_kick = 0.0
        self._next_info = 0.0
        self._next_beat = 0.0
        self._probe_at = 0.0
        self._probe_gpa6 = False
        self._led_original: tuple[int, bytes] | None = None
        # Eski firmware'de akış komutu tek başına yetmezse (7.1.4.1+ için SDL'nin yolu) kumanda devralınır.
        self._claim = False
        self._kicks = 0

    @property
    def ready(self) -> bool:
        return self.info is not None

    @property
    def streaming(self) -> bool:
        return self._last_input is not None

    @property
    def gpa6(self) -> bool:
        return bool(self.info and self.info.gpa6)

    # --- Ana döngü ---

    def receive(self, now: float) -> list[p.Input]:
        inputs = []
        verify = self.gpa6
        for data in self.transport.read_all():
            data = p.strip_report_id(data)
            if len(data) < 5 or data[0] != 0x5A or data[1] != 0xA5:
                continue
            if data[2] == p.INPUT:
                state = p.parse_input(data, verify)
                if state is not None:
                    inputs.append(state)
                continue
            self._handle_reply(data, now)
        if inputs and self.ready:
            self._last_input = now
            self._kicks = 0
            return inputs
        return []

    def _handle_reply(self, data: bytes, now: float) -> None:
        if data[2] == p.INFO:
            info = p.parse_info(data)
            if info:
                first = self.info is None
                self.info = info
                if first:
                    log.info("%s, firmware %s, %s", info.model, info.firmware, "kablosuz" if info.wireless else "kablolu")
                    self._start_stream(now)
        elif data[2] == p.STATUS:
            allowed = p.third_party_allowed(data)
            if allowed is not None:
                self.allowed = allowed
        elif data[2] == p.HW_STATUS and not self.gpa6:
            self.hw = p.parse_hw_status(data) or self.hw
        if self._ask is not None and self._ask.accept(data):
            self._step(data, now)

    def tick(self, now: float) -> None:
        """Zamanlayıcılar. Kumanda uzun süre susarsa oturumu başa sarar."""
        if self.info is None:
            if now >= self._probe_at:  # kapalı kumanda için sormayı sürdür; iki çerçeve biçimini de dene
                self.transport.write(p.frame(p.INFO, gpa6=self._probe_gpa6))
                self._probe_gpa6 = not self._probe_gpa6
                self._probe_at = now + 0.5
            return
        since = now - (self._last_input if self._last_input is not None else self._last_kick)
        if self._last_input is not None and since > STREAM_LOST_S:
            log.info("Kumanda sustu (kapandı ya da uyudu)")
            self._reset()
            return
        if since > STREAM_WATCHDOG_S and now - self._last_kick > STREAM_WATCHDOG_S:
            self._kick(now)
        if now >= self._next_beat:
            self._next_beat = now + HEARTBEAT_S
            if self.gpa6 or self._claim:  # kalp atışı gelmezse kumanda akışı kesiyor
                self.transport.write(p.acquire(True, self.gpa6))
                self.transport.write(p.frame(p.STATUS, gpa6=self.gpa6))
        if now >= self._next_info:
            self._next_info = now + INFO_EVERY_S
            self.transport.write(p.frame(p.INFO, gpa6=self.gpa6))
        if self._ask is not None and now >= self._deadline:
            self._tries += 1
            if self._tries >= self._ask.retries:
                self._fail_job("kumanda yanıt vermedi", now)
            else:
                self._send(now)
        elif self._ask is None and self._jobs:
            self._step(None, now)

    def next_wakeup(self, now: float) -> float:
        return now + (0.02 if self._ask is not None or self._jobs else 0.1)

    def _reset(self) -> None:
        self.info = self.hw = self.allowed = None
        self._last_input = None
        self._led_original = None
        for _, job in self._jobs:
            job.close()
        self._jobs.clear()
        self._ask = None
        self._probe_at = 0.0

    def _start_stream(self, now: float) -> None:
        self._next_info = now + INFO_EVERY_S
        self._next_beat = now + HEARTBEAT_S
        if not self.gpa6:
            for cmd in (p.PROFILES, p.NICKNAME, p.UID):
                self.transport.write(p.frame(cmd))
        self._kick(now)
        self.transport.write(p.frame(p.STATUS, gpa6=self.gpa6))
        if not self.gpa6:
            self.transport.write(p.frame(p.HW_STATUS))

    def _kick(self, now: float) -> None:
        self._last_kick = now
        self._kicks += 1
        if self._kicks > 2 and not self.gpa6 and not self._claim:
            log.info("Akış başlamadı, kumanda devralınıyor")
            self._claim = True
        if self.gpa6 or self._claim:
            self.transport.write(p.acquire(True, self.gpa6))
        self.transport.write(p.stream(True, self.gpa6))

    def close(self) -> None:
        """Kumandayı normal hâline döndürür."""
        try:
            if self.info is not None:
                self.rumble(0, 0)
                self.transport.write(p.rumble(0, 0, gpa6=self.gpa6))
                self.transport.write(p.stream(False, self.gpa6))
                if self.gpa6 or self._claim:
                    self.transport.write(p.acquire(False, self.gpa6))
        except OSError:
            pass
        finally:
            self.transport.close()

    # --- Titreşim ---

    def rumble(self, left: int, right: int, trig_left: int = 0, trig_right: int = 0, triggers: bool = False) -> None:
        """Tetik motorları gerekmiyorsa XInput ucu kullanılır; bu uç giriş akışını duraklatmaz."""
        if triggers or not self.transport.xinput_rumble(left, right):
            self.transport.write(p.rumble(left, right, trig_left, trig_right, self.gpa6))

    # --- İşler ---

    def _enqueue(self, name: str, job: Job) -> None:
        # Aynı türden bekleyen (başlamamış) iş varsa yenisi onun yerini alır.
        running = self._jobs[0] if self._jobs and self._ask is not None else None
        kept = [item for item in self._jobs if item is running or item[0] != name]
        self._jobs = collections.deque(kept)
        self._jobs.append((name, job))

    def _step(self, reply: bytes | None, now: float) -> None:
        name, job = self._jobs[0]
        try:
            self._ask = next(job) if reply is None else job.send(reply)
            self._tries = 0
            self._send(now)
        except StopIteration:
            self._ask = None
            self._jobs.popleft()
            if name == "led":
                self.led_error = None
        except (JobFailed, p.ProtocolError) as e:
            self._fail_job(str(e), now)

    def _fail_job(self, reason: str, now: float) -> None:
        name, job = self._jobs.popleft()
        self._ask = None
        job.close()
        log.warning("%s işi başarısız: %s", name, reason)
        if name == "led":
            self.led_error = reason
            if self.gpa6:  # yarım kalan yükleme varsa kumanda onu bıraksın
                self.transport.write(p.frame(p.RAM_WRITE, b"\x03", True))

    def _send(self, now: float) -> None:
        if self._ask.packet is not None:
            self.transport.write(self._ask.packet)
        self._deadline = now + self._ask.timeout

    def set_led(self, led: dict) -> None:
        self._enqueue("led", self._led_gpa6(led) if self.gpa6 else self._led_legacy(led))

    def set_sleep(self, minutes: int) -> None:
        self._enqueue("sleep", self._simple(p.sleep_minutes(minutes, self.gpa6)))

    def set_feature(self, name: str, on: bool) -> None:
        if self.gpa6:
            raise p.ProtocolError("bu ayar 7.2 firmware'inde desteklenmiyor")
        self._enqueue("feature-" + name, self._simple(p.set_feature(name, on)))

    def allow_third_party(self) -> None:
        self._enqueue("allow", self._simple(p.allow_third_party(self.gpa6)))

    def _simple(self, packet: bytes) -> Job:
        reply = yield Ask(packet)
        if self.gpa6 and reply[3] == 0:
            raise JobFailed("kumanda ayarı reddetti")
        self.transport.write(p.frame(p.STATUS, gpa6=self.gpa6))
        if not self.gpa6:
            yield Ask(p.frame(p.HW_STATUS))

    def _led_legacy(self, led: dict) -> Job:
        """Canlı yükleme. Kaydet (0xA6) gönderilmez: kumanda kapanınca kendi ışıkları geri gelir."""
        reply = yield Ask(p.frame(p.PROFILES))
        slot = reply[5] & 3 if reply[5] < 8 else 0
        if self._led_original is None or self._led_original[0] != slot:
            if led["effect"] == "controller":
                return
            chunks: dict[int, bytes] = {}
            reply = yield Ask(p.frame(p.LED_READ, bytes([slot, 20])), timeout=1.5)
            total = reply[3]
            if not 1 <= total <= 64:
                raise JobFailed("ışık verisi okunamadı")
            chunks[reply[4]] = reply[6:26]
            for _ in range(total * 3):
                if len(chunks) >= total:
                    break
                reply = yield Ask(None, lambda r: r[2] == p.LED_READ, timeout=1.0, retries=1)
                chunks[reply[4]] = reply[6:26]
            if set(chunks) != set(range(total)):
                raise JobFailed("ışık verisi eksik geldi")
            blob = b"".join(chunks[i] for i in range(total))
            p.led_geometry(blob)
            self._led_original = (slot, blob)
        original = self._led_original[1]
        blob = original if led["effect"] == "controller" else p.build_led_legacy(led, original)
        parts = [blob[i:i + 20] for i in range(0, len(blob), 20)]
        yield Ask(p.frame(p.LED_START, bytes([slot, 0, len(parts), 20])), timeout=1.0)
        for i, part in enumerate(parts):
            yield Ask(p.frame(p.LED_PACK, bytes([i]) + part), timeout=1.0)

    def _led_gpa6(self, led: dict) -> Job:
        """RAM 4'e sağlamalı yükleme. Bu firmware değişikliği kendiliğinden kalıcı yapabildiği için
        ilk yazmadan önce kumandanın özgün ışık verisi diske yedeklenir."""

        def ram(cmd: int, payload: bytes, head: bytes, retries=1) -> Ask:
            return Ask(p.frame(cmd, payload, True), lambda r: r[2] == cmd and r[3:3 + len(head)] == head,
                       timeout=0.8, retries=retries)

        reply = yield ram(p.RAM_READ, bytes([1, 4]), b"\x01", 3)
        if reply[4] != 0 or reply[5] != 4:
            raise JobFailed("ışık belleği okunamadı")
        slot = reply[6]
        size, crc = struct.unpack_from("<HI", reply, 7)
        original = self._load_backup(slot)
        if led["effect"] == "controller":
            if original is None:
                return
            data = original
        else:
            data = p.build_led_gpa6(led)
        if (size, crc) == (len(data), p.crc32(data)):
            return  # zaten böyle; belleği boşuna yorma

        if original is None:
            if not 1 <= size <= 1024:
                raise JobFailed("beklenmeyen ışık verisi")
            blob = b""
            for index in range((size + 15) // 16):
                reply = yield ram(p.RAM_READ, bytes([0, 4, index, 16]), bytes([0, 0, 4, slot]), 3)
                if reply[9] != index:
                    raise JobFailed("ışık verisi sırasız geldi")
                blob += reply[11:11 + min(16, size - len(blob))]
            if p.crc32(blob) != crc:
                raise JobFailed("ışık verisi bozuk okundu")
            self._save_backup(slot, blob)

        summary = struct.pack("<HI", len(data), p.crc32(data))

        def check(answer: bytes, stage: str) -> None:
            if answer[4] != 0 or answer[5] != 4 or answer[6] != slot:
                raise JobFailed(f"kumanda ışık yüklemesini reddetti ({stage})")

        reply = yield ram(p.RAM_WRITE, bytes([0, 4]) + summary, b"\x00")
        check(reply, "başlangıç")
        for offset in range(0, len(data), 16):
            part = data[offset:offset + 16]
            reply = yield ram(p.RAM_WRITE, struct.pack("<BHB", 1, offset, len(part)) + part, b"\x01", 3)
            check(reply, "veri")
        reply = yield ram(p.RAM_WRITE, b"\x02" + summary, b"\x02")
        check(reply, "bitiş")

    def _backup_path(self, slot: int) -> str | None:
        return os.path.join(self.backup_dir, f"isik-yedek-{slot + 1}.bin") if self.backup_dir else None

    def _load_backup(self, slot: int) -> bytes | None:
        try:
            with open(self._backup_path(slot) or "", "rb") as f:
                return f.read() or None
        except OSError:
            return None

    def _save_backup(self, slot: int, blob: bytes) -> None:
        path = self._backup_path(slot)
        if path is None:
            return
        try:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "wb") as f:
                f.write(blob)
        except OSError as e:  # yedeksiz yazma
            raise JobFailed(f"ışık yedeği kaydedilemedi: {e}") from e
