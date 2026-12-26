"""S94: the computer's clock against a time server (a local one here)."""

from __future__ import annotations

import json
import socket
import struct
import threading
import time

import pytest

from argos.server import clock_check
from argos.server.clock_check import ClockCheck, ClockReading, describe
from tests.server.test_sequence import (  # noqa: F401 (seq is a fixture)
    checks,
    light,
    put_plan,
    run_folder,
    seq,
    start,
    wait_state,
)


def _stamp(t: float) -> bytes:
    t += clock_check._NTP_EPOCH
    return struct.pack("!II", int(t), int((t % 1) * 2**32))


@pytest.fixture
def time_server(monkeypatch):
    """A local SNTP server; ``answer`` sets its error, its stratum, its echo."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.bind(("127.0.0.1", 0))
    answer = {"ahead": 0.0, "stratum": 2, "echo": True, "asked": 0}

    def serve():
        while True:
            try:
                data, peer = sock.recvfrom(512)
            except OSError:
                return
            answer["asked"] += 1
            now = _stamp(time.time() + answer["ahead"])
            cookie = data[40:48] if answer["echo"] else bytes(8)
            head = bytes([0x24, answer["stratum"]]) + bytes(22)
            sock.sendto(head + cookie + now + now, peer)

    threading.Thread(target=serve, daemon=True).start()
    port = sock.getsockname()[1]
    real = clock_check.query
    monkeypatch.setattr(clock_check, "query", lambda server: real(server, port, 0.5))
    monkeypatch.setattr(clock_check, "SERVERS", ("127.0.0.1",))
    yield answer
    sock.close()


def test_a_clock_3_s_slow_is_said_and_one_answer_is_kept(time_server):
    time_server["ahead"] = 3.0
    check = ClockCheck()
    reading = check.refresh(3.0)
    assert reading is not None and reading.offset_s == pytest.approx(-3.0, abs=0.1)
    level, text = describe(reading)
    assert level == "note" and "3.0 s slow" in text
    assert check.refresh(3.0) == reading and time_server["asked"] == 1


@pytest.mark.parametrize("bad", [{"stratum": 0}, {"echo": False}])
def test_an_unusable_answer_is_not_a_reading(time_server, bad):
    time_server.update(bad)
    assert ClockCheck().refresh(3.0) is None


def test_offline_or_off_says_not_checked():
    assert ClockCheck().refresh(1.0) is None  # no server (conftest)
    assert ClockCheck(lambda: False).refresh(1.0) is None
    assert "not checked (no time server answered)" in describe(None)[1]
    assert "not checked (off in Settings)" in describe(None, enabled=False)[1]
    assert describe(ClockReading(0.004, "x", ""))[0] == "ok"
    assert "3.0 s fast" in describe(ClockReading(3.0, "x", ""))[1]


def test_the_run_checks_the_clock_and_records_it(time_server, seq):  # noqa: F811
    time_server["ahead"] = -3.0
    put_plan(seq, steps=[light(count=1)])
    check = checks(seq)["clock"]
    assert check["level"] == "note" and "3.0 s fast" in check["message"]
    start(seq)
    wait_state(seq, "idle")
    clock = json.loads((run_folder(seq) / "session.json").read_text())["clock"]
    assert clock["offset_s"] == pytest.approx(3.0, abs=0.1) and clock["source"] == "127.0.0.1"


def test_a_run_without_a_check_records_none(seq):  # noqa: F811
    put_plan(seq, steps=[light(count=1)])
    assert "not checked" in checks(seq)["clock"]["message"]
    start(seq)
    wait_state(seq, "idle")
    assert "clock" not in json.loads((run_folder(seq) / "session.json").read_text())
