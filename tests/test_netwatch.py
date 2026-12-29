import socket
import time

import pytest

from cod_region_filter.netwatch import NetWatch, parse_udp, session_names


class FakeEngine:
    def __init__(self) -> None:
        self.calls = []
        self.times = []

    def observe(self, ip, port, direction, size, now=None):
        self.calls.append((ip, port, direction, size))
        self.times.append(now)


def payload(pid, size, daddr, saddr, dport, sport):
    return (
        pid.to_bytes(4, "little")
        + size.to_bytes(4, "little")
        + socket.inet_aton(daddr)
        + socket.inet_aton(saddr)
        + dport.to_bytes(2, "big")
        + sport.to_bytes(2, "big")
        + bytes(8)
    )


def filetime(wall):
    return int((wall + 11_644_473_600) * 1e7)


@pytest.fixture
def engine():
    return FakeEngine()


@pytest.fixture
def watch(engine):
    worker = NetWatch(engine)
    worker._pids = frozenset({123})
    return worker


SEND = payload(123, 100, "45.63.9.9", "192.168.1.5", 30012, 3074)
RECV = payload(123, 80, "192.168.1.5", "45.63.9.9", 3074, 30012)


def test_send_uses_the_destination_and_receive_the_source(watch, engine):
    watch._handle_event(42, SEND, filetime(time.time()))
    watch._handle_event(43, RECV, filetime(time.time()))
    assert engine.calls == [
        ("45.63.9.9", 30012, "outbound", 100),
        ("45.63.9.9", 30012, "inbound", 80),
    ]


def test_other_processes_events_and_short_records_are_ignored(watch, engine):
    now = filetime(time.time())
    watch._handle_event(42, payload(999, 9, "45.63.9.9", "10.0.0.2", 1, 2), now)
    watch._handle_event(10, SEND, now)
    watch._handle_event(42, SEND[:12], now)
    watch._on_event(None)
    assert engine.calls == []
    assert parse_udp(42, b"") is None


@pytest.mark.parametrize("ip", ["192.168.1.255", "224.0.0.251", "127.0.0.1", "10.1.1.1"])
def test_local_addresses_are_not_servers(watch, engine, ip):
    watch._handle_event(42, payload(123, 9, ip, "10.0.0.2", 30000, 2), filetime(time.time()))
    assert engine.calls == []


def test_event_spacing_survives_late_delivery(watch, engine):
    wall = time.time() - 0.9
    watch._handle_event(42, SEND, filetime(wall))
    watch._handle_event(43, RECV, filetime(wall + 0.0234))
    assert engine.times[1] - engine.times[0] == pytest.approx(0.0234, abs=1e-5)
    assert engine.times[0] == pytest.approx(time.monotonic() - 0.9, abs=0.3)


def test_stale_session_names_are_read_from_padded_columns():
    listing = (
        "Data Collector Set                      Type      Status\n"
        "CodPingKingEtw0a1b2c3d                  Trace     Running\n"
        "EventLog-Application                    Trace     Running\n"
        "CodPingKingEtwffff0000                  Trace     Running\n"
    )
    assert session_names(listing) == ["CodPingKingEtw0a1b2c3d", "CodPingKingEtwffff0000"]


def test_stopping_ends_session_and_reader_even_if_one_fails(watch):
    stopped = []

    class Part:
        def __init__(self, name, fails=False):
            self.name, self.fails = name, fails

        def stop(self):
            stopped.append(self.name)
            if self.fails:
                raise OSError("busy")

    class Trace:
        provider = Part("provider", fails=True)
        consumer = Part("consumer")

    watch._trace = Trace()
    watch._session = "CodPingKingEtwtest"
    watch._stop_trace()
    assert stopped == ["provider", "consumer"]
    assert watch._trace is None


@pytest.mark.parametrize("step", [5.0, -5.0, 3600.0])
def test_a_system_clock_change_does_not_move_event_times(watch, engine, monkeypatch, step):
    wall = time.time()
    watch._handle_event(42, SEND, filetime(wall))
    monkeypatch.setattr(time, "time", lambda: wall + step)
    watch._handle_event(43, RECV, filetime(wall + 0.03))
    assert engine.times[1] - engine.times[0] == pytest.approx(0.03, abs=1e-5)


def test_event_clock_that_disagrees_from_the_start_is_corrected(watch, engine):
    watch._handle_event(42, SEND, filetime(time.time() - 60))
    assert engine.times[0] == pytest.approx(time.monotonic(), abs=0.1)


def test_failed_start_is_tried_again(watch, monkeypatch):
    attempts = []

    def start():
        attempts.append(1)
        if len(attempts) < 3:
            raise OSError("busy")

    monkeypatch.setattr(watch, "_start_trace", start)
    watch._check_trace(100.0)
    assert watch.status["status"] == "capture error"
    watch._check_trace(101.0)
    assert len(attempts) == 1
    watch._check_trace(104.0)
    watch._check_trace(120.0)
    assert len(attempts) == 3
