"""The computer's clock against an internet time server (S94).

Every time in ARGOS's files is the computer's. One SNTP question (RFC 4330: a 48-byte
UDP packet, nothing about the observer in it) gives the offset. Setting the mount's
clock proves nothing: ARGOS sets it from the computer.
"""

from __future__ import annotations

import logging
import os
import socket
import struct
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Callable

logger = logging.getLogger(__name__)

#: Asked in this order, until one answers.
SERVERS: tuple[str, ...] = ("time.cloudflare.com", "pool.ntp.org")
TIMEOUT_S = 1.0
#: An answer is reused this long; a failure is tried again after ``RETRY_S``.
KEEP_S = 600.0
RETRY_S = 60.0
#: Beyond this the times in the files are wrong by more than a short exposure.
WARN_S = 1.0
_NTP_EPOCH = 2_208_988_800  # 1900 -> 1970


@dataclass(frozen=True)
class ClockReading:
    """``offset_s``: the computer's clock minus true time (positive: fast)."""

    offset_s: float
    source: str
    checked_utc: str


def _seconds(stamp: bytes) -> float:
    whole, fraction = struct.unpack("!II", stamp)
    return whole - _NTP_EPOCH + fraction / 2**32


def query(server: str, port: int = 123, timeout: float = TIMEOUT_S) -> float:
    """The computer's clock minus *server*'s (s). ``OSError`` / ``ValueError`` without one."""
    cookie = os.urandom(8)  # echoed by the server: another packet is not its answer
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.settimeout(timeout)
        sock.connect((server, port))
        sent = time.time()
        sock.send(b"\x23" + bytes(39) + cookie)
        data = sock.recv(512)
        received = time.time()
    if len(data) < 48 or data[24:32] != cookie or data[0] & 7 != 4 or data[0] >> 6 == 3:
        raise ValueError("not a usable time answer")
    if not 1 <= data[1] <= 15:
        raise ValueError("the time server is not synchronised")
    return ((sent - _seconds(data[32:40])) + (received - _seconds(data[40:48]))) / 2.0


class ClockCheck:
    """The last reading, refreshed on its own thread (a name lookup can block offline)."""

    def __init__(self, enabled: Callable[[], bool] = lambda: True) -> None:
        self._enabled = enabled
        self._lock = threading.Lock()
        self._reading: ClockReading | None = None
        self._tried: float | None = None  # monotonic
        self._thread: threading.Thread | None = None

    def refresh(self, wait_s: float = 0.0) -> ClockReading | None:
        """Ask again when due, wait at most *wait_s*; the fresh reading, or None."""
        if not self._enabled():
            return None
        with self._lock:
            age = None if self._tried is None else time.monotonic() - self._tried
            due = age is None or age > (KEEP_S if self._reading is not None else RETRY_S)
            if due and (self._thread is None or not self._thread.is_alive()):
                self._reading = None
                self._thread = threading.Thread(target=self._ask, name="argos-clock", daemon=True)
                self._thread.start()
            thread = self._thread
        if wait_s > 0 and thread is not None:
            thread.join(wait_s)
        with self._lock:
            return self._reading

    def _ask(self) -> None:
        reading = None
        for server in SERVERS:
            try:
                offset = query(server)
            except (OSError, ValueError) as exc:
                logger.debug("Clock check: %s: %s", server, exc)
                continue
            now = datetime.now(timezone.utc).isoformat(timespec="seconds")
            reading = ClockReading(offset, server, now)
            break
        with self._lock:
            self._reading = reading
            self._tried = time.monotonic()


def describe(reading: ClockReading | None, enabled: bool = True) -> tuple[str, str]:
    """The preflight's ``(level, message)``."""
    if reading is None:
        why = "no time server answered" if enabled else "off in Settings"
        return "note", (
            f"Computer clock not checked ({why}). The times in the files are the computer's: "
            "let it set its clock from the internet before the night."
        )
    off = reading.offset_s
    if abs(off) < WARN_S:
        return "ok", f"Computer clock right to {max(abs(off), 0.1):.1f} s ({reading.source})."
    way = "fast" if off > 0 else "slow"
    return "note", (
        f"The computer clock is {abs(off):.1f} s {way} ({reading.source}): every time in the "
        "files will be off by as much. Set the computer's clock, then start."
    )
