"""Traffic observation from ETW, with no kernel driver.

The Windows kernel network provider reports every UDP send and receive with the
owning process id. Ricochet closes the game when a packet capture driver such
as WinDivert is loaded; ETW is a Windows logging facility, so nothing is loaded
or injected.
"""

from __future__ import annotations

import ctypes
import ipaddress
import os
import re
import socket
import struct
import subprocess
import threading
import time
import uuid

from . import games

try:
    import etw
    from etw import evntprov
    from etw.common import RETURN_RAW_UNFORMATTED_DATA
except Exception:  # pywintrace missing, or not Windows
    etw = None

PROVIDER_NAME = "Microsoft-Windows-Kernel-Network"
PROVIDER_GUID = "{7DD42A49-5329-4832-8DFD-43D979153A88}"
SESSION_PREFIX = "CodPingKingEtw"

KEYWORD_IPV4 = 0x10
UDP_SEND = 42
UDP_RECV = 43

# pid, size, destination, source, destination port, source port. Addresses and
# ports are in network byte order.
_UDP_V4 = struct.Struct("<II4s4s2s2s")

# FILETIME counts 100 ns steps from 1601.
_EPOCH_OFFSET_S = 11_644_473_600

# LogFileMode flag that makes FlushTimer count milliseconds.
_MS_FLUSH_TIMER = 0x10
FLUSH_MS = 250

REFRESH_S = 2.0
RETRY_MAX_S = 60.0
# Events arrive up to a flush interval late. Anything outside this window means
# the clocks disagree; a correction within it would distort the measured ping.
CLOCK_SLACK_S = 0.25
MAX_LATE_S = 2.0


def available() -> bool:
    return os.name == "nt" and etw is not None


def _admin() -> bool:
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def _logman(*args: str) -> str:
    try:
        return subprocess.run(
            ["logman", *args],
            capture_output=True,
            text=True,
            errors="replace",
            timeout=8,
            creationflags=0x08000000,
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return ""


def session_names(listing: str) -> list[str]:
    """Our sessions in the output of ``logman query -ets``."""
    return re.findall(rf"^{SESSION_PREFIX}[0-9a-f]*", listing, re.MULTILINE)


def _stop_stale_sessions(log) -> None:
    """Remove sessions left by an earlier crash; Windows allows only 64."""
    for name in session_names(_logman("query", "-ets")):
        _logman("stop", name, "-ets")
        log(f"etw: stopped stale session {name}")


def parse_udp(event_id: int, data: bytes) -> tuple[int, str, int, str, int] | None:
    """Return (pid, remote address, remote port, direction, size)."""
    if event_id not in (UDP_SEND, UDP_RECV) or len(data) < _UDP_V4.size:
        return None
    pid, size, daddr, saddr, dport, sport = _UDP_V4.unpack_from(data)
    if event_id == UDP_SEND:
        address, port, direction = daddr, dport, "outbound"
    else:
        address, port, direction = saddr, sport, "inbound"
    return (
        pid,
        socket.inet_ntoa(address),
        int.from_bytes(port, "big"),
        direction,
        size,
    )


class NetWatch(threading.Thread):
    """Feeds engine.observe from ETW for every process that looks like CoD."""

    def __init__(self, engine, log=None, on_targets=None) -> None:
        super().__init__(name="netwatch", daemon=True)
        self.engine = engine
        self.log = log or (lambda *_: None)
        self._on_targets = on_targets or (lambda: None)
        self._stop_event = threading.Event()
        self._lock = threading.Lock()
        self._pids: frozenset[int] = frozenset()
        self._exes: tuple[str, ...] = ()
        self._games: list[dict] = []
        self._ports: tuple[int, ...] = ()
        self._status = "starting"
        self._error = ""
        self._trace = None
        self._session = ""
        self._packets = 0
        self._started_at = 0.0
        self._event_error_at = 0.0
        self._clock_offset: float | None = None
        self._retry_at = 0.0
        self._retry_delay = REFRESH_S
        self._public: dict[str, bool] = {}

    # -- status -----------------------------------------------------------

    @property
    def status(self) -> dict:
        with self._lock:
            pids = self._pids
            games_found = list(self._games)
            ports = self._ports
            status = self._status
            error = self._error
            packets = self._packets
        elapsed = max(0.001, time.monotonic() - self._started_at) if self._started_at else 0
        game = games_found[0] if games_found else None
        return {
            "available": available(),
            "running": self.is_alive() and status == "watching",
            "status": status,
            "error": error,
            "pid": game["pid"] if game else None,
            "pids": sorted(pids),
            "game": game["name"] if game else "",
            "ports": list(ports),
            "watched": list(ports),
            "packets": packets,
            "packets_per_second": round(packets / elapsed, 1) if elapsed else 0,
        }

    def exe_paths(self) -> tuple[str, ...]:
        with self._lock:
            return self._exes

    # -- lifecycle --------------------------------------------------------

    def stop(self) -> None:
        self._stop_event.set()

    def run(self) -> None:
        if not available():
            with self._lock:
                self._status = "capture unavailable"
                self._error = "pywintrace is not installed"
            return
        if not _admin():
            with self._lock:
                self._status = "administrator required"
                self._error = "ETW needs administrator rights"
            return

        self._started_at = time.monotonic()
        _stop_stale_sessions(self.log)
        try:
            while not self._stop_event.is_set():
                self._check_trace(time.monotonic())
                try:
                    self._refresh_targets()
                except Exception as exc:
                    self.log(f"game lookup failed: {type(exc).__name__}: {exc}")
                self._stop_event.wait(REFRESH_S)
        finally:
            self._stop_trace()

    def _start_trace(self) -> None:
        self._clock_offset = None
        # The short flush and the event filter need a recent Windows; the plain
        # session delivers the same events, only later and with more of them.
        for tuned in (True, False):
            self._session = f"{SESSION_PREFIX}{uuid.uuid4().hex[:8]}"
            self._trace = self._build_trace(tuned)
            try:
                self._trace.start()
                return
            except OSError as exc:
                self._stop_trace()
                if not tuned:
                    raise
                self.log(f"etw: tuned session refused ({exc}), using a plain one")

    def _event_filter(self):
        wanted = evntprov.EVENT_FILTER_EVENT_ID(True, [UDP_SEND, UDP_RECV])
        size = ctypes.sizeof(evntprov.EVENT_FILTER_EVENT_ID) + 2 * ctypes.sizeof(
            ctypes.c_ushort
        )
        self._filter = wanted  # the descriptor only holds its address
        descriptor = evntprov.EVENT_FILTER_DESCRIPTOR(
            ctypes.addressof(wanted.get().contents), size, evntprov.EVENT_FILTER_TYPE_EVENT_ID
        )
        return etw.etw.ProviderParameters(0, [descriptor]).get()

    def _build_trace(self, tuned: bool):
        provider = etw.ProviderInfo(
            PROVIDER_NAME,
            etw.GUID(PROVIDER_GUID),
            level=4,
            any_keywords=KEYWORD_IPV4,
            all_keywords=0,
            params=self._event_filter() if tuned else None,
        )
        properties = etw.etw.TraceProperties(
            ring_buf_size=64, min_buffers=16, max_buffers=64
        )
        settings = properties.get().contents
        # QPC timestamps; the default clock is too coarse to measure a ping.
        settings.Wnode.ClientContext = 1
        if tuned:
            settings.LogFileMode |= _MS_FLUSH_TIMER
            settings.FlushTimer = FLUSH_MS
        else:
            settings.FlushTimer = 1
        return etw.ETW(
            session_name=self._session,
            properties=properties,
            providers=[provider],
            event_callback=self._on_event,
            callback_data_flag=RETURN_RAW_UNFORMATTED_DATA,
        )

    def _check_trace(self, now: float) -> None:
        """Start the session, also after a failure or when a tool ended it."""
        consumer = getattr(self._trace, "consumer", None)
        if self._trace is not None:
            if consumer is None or not consumer.end_capture.is_set():
                return
            self.log("etw: session ended unexpectedly, restarting")
            self._stop_trace()
        if now < self._retry_at:
            return
        try:
            self._start_trace()
        except Exception as exc:
            message = f"{type(exc).__name__}: {exc}"
            with self._lock:
                repeated = message == self._error
                self._status = "capture error"
                self._error = message
            if not repeated:
                self.log(f"etw start failed: {message}")
            self._stop_trace()
            self._retry_delay = min(self._retry_delay * 2, RETRY_MAX_S)
            self._retry_at = now + self._retry_delay
        else:
            self._retry_delay = REFRESH_S
            self.log(f"etw: session {self._session} watching game UDP traffic")

    def _stop_trace(self) -> None:
        trace, self._trace = self._trace, None
        if trace is None:
            return
        # The library starts the session before the reader and gives up halfway
        # when either end fails, so each part is stopped on its own.
        for part in (trace.provider, trace.consumer):
            if part is None:
                continue
            try:
                part.stop()
            except Exception as exc:
                self.log(f"etw stop failed: {type(exc).__name__}: {exc}")
                _logman("stop", self._session, "-ets")

    def _refresh_targets(self) -> None:
        found = games.find_games()
        pids = frozenset(game["pid"] for game in found)
        exes = tuple(sorted({game["exe"] for game in found if game.get("exe")}))
        ports = tuple(
            sorted({port for values in games.udp_ports_map(pids).values() for port in values})
        )
        with self._lock:
            changed = pids != self._pids or exes != self._exes
            self._games = found
            self._pids = pids
            self._exes = exes
            self._ports = ports
            if self._status != "capture error" or self._trace is not None:
                self._status = "watching" if pids else "waiting for game"
                self._error = ""
        if changed:
            if pids:
                names = ", ".join(f"{g['name']} (pid {g['pid']})" for g in found)
                self.log(f"game detected: {names}")
            else:
                self.log("game closed")
            self._on_targets()

    # -- events -----------------------------------------------------------

    def _on_event(self, event) -> None:
        # In raw mode pywintrace passes (0, pointer to the event record).
        try:
            header = event[1].contents.EventHeader
            event_id = header.EventDescriptor.Id
            if event_id not in (UDP_SEND, UDP_RECV):
                return
            record = event[1].contents
            data = ctypes.string_at(record.UserData, record.UserDataLength)
            self._handle_event(event_id, data, header.TimeStamp)
        except Exception as exc:
            now = time.monotonic()
            if now - self._event_error_at > 60.0:
                self._event_error_at = now
                self.log(f"etw event failed: {type(exc).__name__}: {exc}")

    def _handle_event(self, event_id: int, data: bytes, filetime: int) -> None:
        parsed = parse_udp(event_id, data)
        if parsed is None:
            return
        pid, ip, port, direction, size = parsed
        if pid not in self._pids or not port or not self._is_public(ip):
            return
        with self._lock:
            self._packets += 1
        self.engine.observe(ip, port, direction, size, now=self._event_time(filetime))

    def _is_public(self, ip: str) -> bool:
        known = self._public.get(ip)
        if known is None:
            if len(self._public) > 4096:
                self._public.clear()
            address = ipaddress.ip_address(ip)
            known = self._public[ip] = address.is_global and not address.is_multicast
        return known

    def _event_time(self, filetime: int) -> float:
        """Translate an event timestamp to the time.monotonic() scale.

        Event times ignore later changes of the system clock, so the offset is
        only corrected when it no longer fits the moment the event arrived.
        """
        wall = filetime / 1e7 - _EPOCH_OFFSET_S
        now = time.monotonic()
        if self._clock_offset is None:
            self._clock_offset = time.time() - now
        late = now - (wall - self._clock_offset)
        if not -CLOCK_SLACK_S <= late <= MAX_LATE_S:
            self._clock_offset = wall - now
        return wall - self._clock_offset
