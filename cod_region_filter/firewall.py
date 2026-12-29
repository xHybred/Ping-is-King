"""Blocking of game servers through the Windows Filtering Platform.

A :class:`Plan` says which addresses the game may not reach. A worker thread
turns it into filters for the game executables and swaps only the parts that
changed, so a new block is live within milliseconds and also cuts sessions
that are already connected. The filters disappear when the app exits.
"""

from __future__ import annotations

import ipaddress
import re
import subprocess
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass
from typing import Iterable

from . import paths, wfp

# Addresses per filter. Windows evaluates one large filter faster than many
# small ones, but a changed address rewrites the whole filter it sits in.
CHUNK = 500
RETRY_S = 5.0

# Order in which Windows checks the groups; the first hit decides.
WEIGHTS = {"service": 15, "deny": 14, "platform": 13, "block": 11, "live": 11}

LEGACY_PREFIX = "COD Ping King Block"
LEGACY_STATE = "firewall-state.json"
_LEGACY_RULES_KEY = (
    r"SYSTEM\CurrentControlSet\Services\SharedAccess\Parameters"
    r"\FirewallPolicy\FirewallRules"
)

Nets = tuple[tuple[int, int], ...]


def available() -> bool:
    return wfp.available()


def nets(cidrs: Iterable[str]) -> Nets:
    """Merge ranges into the fewest (network, mask) pairs. IPv4 only."""
    parsed = []
    for cidr in cidrs:
        try:
            net = ipaddress.ip_network(cidr, strict=False)
        except ValueError:
            continue
        if net.version == 4:
            parsed.append(net)
    return tuple(
        (int(net.network_address), int(net.netmask))
        for net in ipaddress.collapse_addresses(parsed)
    )


def subtract(cidrs: Iterable[str], keep: Iterable[str]) -> list[str]:
    """Return ``cidrs`` without any address that is inside ``keep``."""

    def spans(items: Iterable[str]) -> list[tuple[int, int]]:
        found = []
        for cidr in items:
            net = ipaddress.ip_network(cidr, strict=False)
            if net.version == 4:
                found.append((int(net.network_address), int(net.broadcast_address)))
        return sorted(found)

    holes = spans(keep)
    out: list[str] = []
    first = 0
    for low, high in spans(cidrs):
        while first < len(holes) and holes[first][1] < low:
            first += 1
        index = first
        while low <= high and index < len(holes) and holes[index][0] <= high:
            hole_low, hole_high = holes[index]
            if hole_low > low:
                out += _summary(low, hole_low - 1)
            low = max(low, hole_high + 1)
            index += 1
        if low <= high:
            out += _summary(low, high)
    return out


def _summary(low: int, high: int) -> list[str]:
    return [
        str(net)
        for net in ipaddress.summarize_address_range(
            ipaddress.IPv4Address(low), ipaddress.IPv4Address(high)
        )
    ]


@dataclass(frozen=True)
class Plan:
    """What the game may and may not reach.

    ``service`` always stays reachable. ``deny`` holds the ranges the player
    blocked by name, on every port. ``block`` and ``live`` leave the lobby
    ports open; ``live`` changes often and is kept apart so an update does not
    rewrite the large list.
    """

    service: Nets = ()
    deny: Nets = ()
    block: Nets = ()
    live: Nets = ()
    platform_ports: tuple[tuple[int, int], ...] = ()

    @property
    def blocked(self) -> int:
        return len(self.deny) + len(self.block) + len(self.live)

    def groups(self) -> dict[str, tuple[wfp.Rule, ...]]:
        if not self.blocked:
            return {}
        out: dict[str, tuple[wfp.Rule, ...]] = {}
        for name in ("service", "deny", "block", "live"):
            values = getattr(self, name)
            action = wfp.PERMIT if name == "service" else wfp.BLOCK
            out[name] = tuple(
                wfp.Rule(action, WEIGHTS[name], nets=values[start : start + CHUNK])
                for start in range(0, len(values), CHUNK)
            )
        if self.platform_ports:
            out["platform"] = (
                wfp.Rule(wfp.PERMIT, WEIGHTS["platform"], ports=self.platform_ports),
            )
        return {name: rules for name, rules in out.items() if rules}


class Firewall(threading.Thread):
    """Keeps the active filters equal to the latest requested plan."""

    def __init__(self, log=None, on_drop=None, session_factory=wfp.Session) -> None:
        super().__init__(name="firewall", daemon=True)
        self.log = log or (lambda *_: None)
        self._on_drop = on_drop
        self._session_factory = session_factory
        self._session = None
        self._lock = threading.Lock()
        self._wake = threading.Event()
        self._stop_event = threading.Event()
        self._wanted: tuple[tuple[str, ...], Plan] = ((), Plan())
        self._dirty = False
        self._skipped: frozenset[str] = frozenset()
        self._apps: tuple[bytes, ...] = ()
        self._active: dict[str, tuple[tuple[wfp.Rule, ...], list[int]]] = {}
        # Replaced as a whole, never edited: the drop callback reads it from
        # another thread for every packet Windows drops.
        self._own_ids: frozenset[int] = frozenset()
        self._recent_ids: OrderedDict[int, None] = OrderedDict()
        self._blocked = 0
        self._error = ""
        self._last_ms = 0
        self._reports_drops = False

    @property
    def status(self) -> dict:
        with self._lock:
            return {
                "available": available(),
                "active": self._blocked > 0,
                "rules": len(self._own_ids),
                "ranges": self._blocked,
                "applying": self._dirty,
                "error": self._error,
                "last_ms": self._last_ms,
                "reports_drops": self._reports_drops,
            }

    def request(self, exes: Iterable[str], plan: Plan) -> None:
        wanted = (tuple(sorted({exe for exe in exes if exe})), plan)
        with self._lock:
            if wanted == self._wanted:
                return
            self._wanted = wanted
            self._dirty = True
        self._wake.set()

    def close(self) -> None:
        self._stop_event.set()
        self._wake.set()
        if self.is_alive() and threading.current_thread() is not self:
            self.join(timeout=5)

    def run(self) -> None:
        # Old rule sets take minutes to delete, and new filters must not wait.
        threading.Thread(
            target=self._remove_legacy, name="legacy-rules", daemon=True
        ).start()
        while not self._stop_event.is_set():
            self._wake.wait(RETRY_S if self._dirty or self._skipped else None)
            self._wake.clear()
            if self._stop_event.is_set():
                break
            if self._skipped:
                with self._lock:
                    self._dirty = True
            self.apply_pending()
        self._drop_session()

    def _remove_legacy(self) -> None:
        try:
            remove_legacy_rules(self.log)
        except Exception as exc:
            self.log(f"old firewall rules not removed: {type(exc).__name__}: {exc}")

    def _app_ids(self, exes: tuple[str, ...]) -> tuple[bytes, ...]:
        """Program ids of every readable path.

        A path can be missing while a game updates or a drive is unplugged. The
        others stay blocked, and the missing one is tried again later.
        """
        found: list[bytes] = []
        skipped: set[str] = set()
        failure: OSError | None = None
        for exe in exes:
            try:
                app = self._session.app_id(exe)
            except OSError as exc:
                failure = exc
                app = None
                if exe not in self._skipped:
                    self.log(f"game file skipped: {exc}")
            if app:
                found.append(app)
            else:
                skipped.add(exe)
        self._skipped = frozenset(skipped)
        if failure is not None and not found:
            raise failure
        return tuple(found)

    def apply_pending(self) -> bool:
        with self._lock:
            if not self._dirty:
                return True
            exes, plan = self._wanted
        started = time.perf_counter()
        before = self._blocked
        try:
            changed = self._apply(exes, plan)
        except Exception as exc:
            # A restarted Windows service invalidates every filter at once, so
            # start over with a new session instead of patching the old one.
            self._drop_session()
            message = f"{type(exc).__name__}: {exc}"
            with self._lock:
                repeated = message == self._error
                self._error = message
            if not repeated:
                self.log(f"blocking failed: {message}")
            return False
        elapsed = int((time.perf_counter() - started) * 1000)
        with self._lock:
            self._error = ""
            self._last_ms = elapsed
            self._dirty = self._wanted != (exes, plan)
            if self._dirty:
                self._wake.set()
        # Newly seen servers change the list all the time during a search.
        if changed and (not before or not self._blocked or elapsed > 250):
            self.log(
                f"blocking {self._blocked} ranges with {len(self._own_ids)} filters, "
                f"applied in {elapsed}ms"
                if self._blocked
                else "blocking off"
            )
        return True

    def _apply(self, exes: tuple[str, ...], plan: Plan) -> set[str]:
        if self._session is None:
            if not (exes and plan.blocked):
                self._blocked = 0
                return set()
            self._session = self._session_factory()
            self._subscribe()
        apps = self._app_ids(exes)
        wanted = plan.groups() if apps else {}
        same_apps = apps == self._apps
        changed = {
            name
            for name in {*wanted, *self._active}
            if not same_apps
            or wanted.get(name, ()) != self._active.get(name, ((), []))[0]
        }
        if changed:
            order = sorted(name for name in changed if name in wanted)
            rules = [rule for name in order for rule in wanted[name]]
            stale = [
                filter_id
                for name in changed
                for filter_id in self._active.get(name, ((), []))[1]
            ]
            added = iter(self._session.replace(stale, apps, rules))
            for name in changed:
                self._active.pop(name, None)
            for name in order:
                ids = [i for _ in wanted[name] for i in next(added)]
                self._active[name] = (wanted[name], ids)
            self._remember_ids()
        self._apps = apps
        self._blocked = plan.blocked if apps else 0
        return changed

    def _remember_ids(self) -> None:
        self._own_ids = frozenset(
            i
            for name, (_, ids) in self._active.items()
            if name in ("deny", "block", "live")
            for i in ids
        )
        # Drops are reported a moment late, by which time the filter that made
        # them may already have been swapped out.
        for filter_id in self._own_ids:
            self._recent_ids[filter_id] = None
            self._recent_ids.move_to_end(filter_id)
        while len(self._recent_ids) > 4096:
            self._recent_ids.popitem(last=False)

    def _subscribe(self) -> None:
        if self._on_drop is None:
            return
        try:
            self._session.subscribe(self._dropped)
            self._reports_drops = True
        except OSError as exc:
            self._reports_drops = False
            self.log(f"dropped packets are not reported: {exc}")

    def _dropped(self, filter_id: int, address: int, port: int) -> None:
        if filter_id in self._own_ids or filter_id in self._recent_ids:
            self._on_drop(str(ipaddress.IPv4Address(address)), port)

    def _drop_session(self) -> None:
        session, self._session = self._session, None
        self._active = {}
        self._apps = ()
        self._own_ids = frozenset()
        self._blocked = 0
        self._reports_drops = False
        if session is not None:
            try:
                session.close()
            except Exception as exc:
                self.log(f"closing the filters failed: {exc}")


def legacy_rule_names() -> list[str]:
    """Windows Firewall rules written by versions up to 2.1.4."""
    try:
        import winreg

        key = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, _LEGACY_RULES_KEY)
    except (ImportError, OSError):
        return []
    names = set()
    with key:
        for index in range(winreg.QueryInfoKey(key)[1]):
            try:
                value = str(winreg.EnumValue(key, index)[1])
            except OSError:
                break
            match = re.search(r"\|Name=(%s [^|]*)\|" % re.escape(LEGACY_PREFIX), value)
            if match:
                names.add(match.group(1))
    return sorted(names)


def remove_legacy_rules(log) -> None:
    names = legacy_rule_names()
    for name in names:
        try:
            subprocess.run(
                ["netsh", "advfirewall", "firewall", "delete", "rule", f"name={name}"],
                capture_output=True,
                timeout=30,
                creationflags=0x08000000,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            log(f"old firewall rule {name} not removed: {exc}")
    if names:
        left = len(legacy_rule_names())
        log(f"removed {len(names) - left} of {len(names)} old firewall rules")
    if names or (paths.local_data_dir() / LEGACY_STATE).exists():
        (paths.local_data_dir() / LEGACY_STATE).unlink(missing_ok=True)
