"""Traffic state: flow tracking, match detection, soft mode, verdicts.

Two things feed the engine: packets the game exchanged, and packets Windows
dropped because of the filters. Only the second counts as blocked.
"""

from __future__ import annotations

import threading
import time
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime, timezone

from .catalog import Catalog, cidr_for, fast_reply, provider_label
from .policy import PolicyEngine

MATCH_MIN_SECONDS = 5.0
MATCH_MIN_PACKETS = 40
MATCH_IDLE_END_S = 15.0
# A match exchanges dozens of packets a second for as long as it runs. The
# game also pings datacenters once or twice a second for minutes on end, which
# adds up to plenty of packets without being a match.
MATCH_MIN_RATE = 6
MATCH_BUSY_SECONDS = 4
RATE_WINDOW_S = 6

# Ping is read from lone probes: a packet sent after a quiet moment and the
# first reply to it. Inside a running match every packet has another one right
# behind it, so the gap would show the send rate instead of the distance.
RTT_MAX_S = 0.5
PROBE_QUIET_S = 0.25
# A match can start with a server packet right behind the game's first one. The
# reply only counts when no stream follows it.
PROBE_SETTLE_S = 0.5
PROBE_MAX_FOLLOWING = 3

# Safe scope. Nothing is dropped until a flow looks like a live session, so
# matchmaking probes and lobby chatter still get through.
SESSION_MIN_PACKETS = 12
SESSION_MIN_SECONDS = 0.8

# Remote ports used for control traffic rather than a match: the game's own
# port (Demonware lobby, party, matchmaking), Steam networking, and STUN for
# voice. These are never treated as a match, so a busy lobby relay cannot be
# mistaken for a server and dropped mid-queue. The upper bound is above Steam's
# documented 27050 because its datagram relays answer on 27051-27139, and
# dropping those leaves the game on "Waiting for relay".
PLATFORM_PORTS = frozenset({3074, 3478, 4379, 4380})
PLATFORM_PORT_RANGE = (27000, 27199)

# A denied match that ends sooner than this was cancelled while joining, not
# played. Worth telling the user about instead of silently returning to menu.
CANCEL_NOTICE_S = 60

# This many dropped packets to one server within the window mean the game was
# trying to join it, not just measuring its ping.
JOIN_DROPS = 12
JOIN_WINDOW_S = 5.0
JOIN_REPEAT_S = 60.0

# Repeated drops to one endpoint are shown as a single recent entry.
RECENT_REPEAT_S = 60.0

LIVE_BLOCK_LIMIT = 512

# Three blocked match attempts in ten minutes means the allowlist has no server
# the game is willing to place this player on. The dashboard offers a way out
# instead of letting the queue repeat forever.
BLOCK_RUN_LIMIT = 3
BLOCK_RUN_WINDOW_S = 600.0

# Quiet this long and the next packet counts as a new search rather than a
# continuation of an old one.
IDLE_RESET_S = 60.0


def is_platform_port(port: int) -> bool:
    return (
        port in PLATFORM_PORTS
        or PLATFORM_PORT_RANGE[0] <= port <= PLATFORM_PORT_RANGE[1]
    )


def _iso(ts: float) -> str:
    return datetime.fromtimestamp(ts, tz=timezone.utc).isoformat(timespec="seconds")


@dataclass
class Flow:
    ip: str
    port: int
    first_seen: float
    last_seen: float
    packets: int = 0
    bytes: int = 0
    outbound: int = 0
    inbound: int = 0
    last_out: float | None = None
    last_in: float | None = None
    probe_at: float | None = None
    # (time, gap, packet count) of a reply that still has to settle.
    reply: tuple[float, float, int] | None = None
    drops: int = 0
    seconds: deque[list] = field(
        default_factory=lambda: deque(maxlen=RATE_WINDOW_S + 2)
    )
    last_busy: float = 0.0
    verdict: dict = field(default_factory=dict)
    cidr: str = ""
    # Servers in one datacenter share a ping, so probes are pooled under this.
    place: str = ""

    def count(self, now: float, size: int) -> None:
        self.last_seen = now
        self.packets += 1
        self.bytes += size
        second = int(now)
        if not self.seconds or self.seconds[-1][0] != second:
            self.seconds.append([second, 0, 0])
        bucket = self.seconds[-1]
        bucket[1] += 1
        bucket[2] += size
        if bucket[1] >= MATCH_MIN_RATE:
            self.last_busy = now

    def busy_seconds(self, now: float) -> int:
        return sum(
            1
            for second, packets, _ in self.seconds
            if packets >= MATCH_MIN_RATE and now - second <= RATE_WINDOW_S + 1
        )

    def score(self, now: float) -> float:
        """Traffic of the last few seconds, to tell a new match from an old one."""
        return float(
            sum(
                size
                for second, _, size in self.seconds
                if now - second <= RATE_WINDOW_S + 1
            )
        )

    def label(self) -> str:
        return f"{self.ip}:{self.port}"


class Engine:
    def __init__(
        self, catalog: Catalog, policy: PolicyEngine, log=None, on_live_block=None
    ) -> None:
        self.catalog = catalog
        self.policy = policy
        self.log = log or (lambda *_: None)
        self._lock = threading.RLock()
        self._flows: dict[tuple[str, int], Flow] = {}
        self._filtering = True
        self._current: Flow | None = None
        self._current_started = 0.0
        # (time, outcome) of the match that was running when filtering went off.
        self._paused_outcome: tuple[float, tuple[bool, str]] | None = None
        self._current_rec = None
        self._searching_since: float | None = None
        self._soft_active = False
        self._soft_pinned_ip: str | None = None
        self._soft_reason = ""
        self._denied_total = 0
        self._allowed_total = 0
        self._recent_verdicts: deque[dict] = deque(maxlen=50)
        self._denial_log: dict[str, float] = {}
        self._index_cache = None
        self._index_version = -1
        self._match_count = 0
        self._cancelled_total = 0
        self._last_cancelled: dict | None = None
        self._blocked_run: list[float] = []
        self._blocked_info: dict | None = None
        self._scan_start = 0.0
        self._scan_count = 0
        self._last_activity = 0.0
        # True when dropped packets are reported one by one. Otherwise the
        # verdict is the only evidence there is.
        self.drops_visible = False
        self._on_live_block = on_live_block or (lambda: None)
        # Sessions with servers nobody has located yet, blocked one by one.
        self._live_blocks: dict[str, float] = {}
        self._current_version = -1
        self._drop_windows: dict[str, tuple[float, int]] = {}
        self._joins: dict[str, float] = {}
        self._rtt: dict[str, deque[float]] = {}

    # -- controls --------------------------------------------------------

    def set_filtering(self, on: bool, now: float | None = None) -> None:
        now = now if now is not None else time.monotonic()
        with self._lock:
            if self._filtering and not on and self._current is not None:
                self._paused_outcome = (now, self._outcome(self._current))
            self._filtering = bool(on)
            if on:
                self._paused_outcome = None
                self._searching_since = now
            else:
                self._soft_active = False
                self._searching_since = None
                self._blocked_run.clear()
                self._blocked_info = None
                self._live_blocks.clear()

    @property
    def filtering(self) -> bool:
        return self._filtering

    @property
    def soft_active(self) -> bool:
        return self._soft_active and self.policy.policy.soft_mode.enabled

    @property
    def soft_pinned_ip(self) -> str | None:
        return self._soft_pinned_ip

    def _soft_relaxed(self, now: float | None = None) -> bool:
        p = self.policy.policy
        if not p.soft_mode.enabled:
            return False
        if self._soft_active:
            return True
        if self._searching_since is None:
            return False
        now = now if now is not None else time.monotonic()
        if now - self._searching_since < p.soft_mode.relax_after_s:
            return False
        self._soft_active = True
        self._soft_reason = (
            f"No match for {p.soft_mode.relax_after_s}s; unclassified endpoints allowed"
        )
        self.log(f"search guard: {self._soft_reason}")
        return True

    def _touch_activity(self, now: float) -> None:
        """Restart the search guard after the game has been quiet for a while.

        The timer starts when filtering starts, so an app left open while the
        player sits in the menu used to count as a fruitless search and relax
        before the first queue.
        """
        if (
            self._filtering
            and self._current is None
            and self._last_activity
            and now - self._last_activity > IDLE_RESET_S
        ):
            if self._soft_active or self._searching_since is not None:
                self.log("search guard: idle, timer restarted")
            self._searching_since = now
            self._soft_active = False
            self._soft_pinned_ip = None
            self._soft_reason = ""
        self._last_activity = now

    # -- packet path -----------------------------------------------------

    def _record(self, ip: str):
        """Look up a range from the cached index.

        Catalog.index() takes the catalog lock and rebuilds on a data change.
        Doing that per packet puts the capture thread behind SQLite whenever
        the catalog moves, which shows up in game as packet bursts.
        """
        version = self.catalog.version
        if self._index_cache is None or self._index_version != version:
            self._index_cache = self.catalog.index()
            self._index_version = version
        return self._index_cache.find(ip)

    def observe(
        self,
        ip: str,
        port: int,
        direction: str,
        size: int,
        now: float | None = None,
    ) -> dict:
        """Judge one packet the game sent or received."""
        now = now if now is not None else time.monotonic()
        with self._lock:
            self._touch_activity(now)
            key = (ip, port)
            flow = self._flows.get(key)
            if flow is None:
                flow = self._flows[key] = Flow(
                    ip=ip, port=port, first_seen=now, last_seen=now, cidr=cidr_for(ip)
                )
            quiet = all(
                last is None or now - last >= PROBE_QUIET_S
                for last in (flow.last_out, flow.last_in)
            )
            self._settle_reply(flow, now)
            flow.count(now, size)

            if direction == "outbound":
                flow.outbound += 1
                flow.last_out = now
                flow.probe_at = now if quiet else None
            else:
                flow.inbound += 1
                flow.last_in = now
                if flow.probe_at is not None:
                    gap = now - flow.probe_at
                    flow.probe_at = None
                    if 0 < gap <= RTT_MAX_S:
                        flow.reply = (now, gap, flow.packets)

            self.catalog.observe(ip, size, cidr=flow.cidr)

            if not self._filtering:
                flow.verdict = {"allow": True, "reason": "Filtering off", "kind": "off"}
                return flow.verdict

            rec = self._record(ip)
            cluster = (
                self.policy._clusters.get(rec.cluster) if rec is not None else None
            )
            verdict = self.policy.decide(ip, rec, cluster)
            if (
                self._soft_pinned_ip == ip
                and not verdict["allow"]
                and verdict.get("kind") == "unknown"
            ):
                verdict = {
                    "allow": True,
                    "reason": "Soft mode held for current match",
                    "kind": "soft",
                }

            # Soft mode is a search guard, not a policy override: it may admit
            # endpoints we know nothing about, never one we have located and
            # deliberately excluded.
            if (
                not verdict["allow"]
                and verdict.get("kind") == "unknown"
                and self._soft_relaxed(now)
            ):
                verdict = {"allow": True, "reason": "Soft mode", "kind": "soft"}

            verdict = self._scope(flow, verdict, now, rec)

            flow.verdict = verdict
            started_block = False
            if verdict["allow"]:
                self._allowed_total += 1
            else:
                if verdict.get("kind") == "unknown":
                    started_block = self._block_live(ip, now)
                if not self.drops_visible:
                    self._note_denied(flow, verdict, now)
        if started_block:
            self._on_live_block()
        return verdict

    @staticmethod
    def _set_place(flow: Flow, rec) -> None:
        flow.place = rec.cluster if rec is not None and rec.city else flow.cidr

    def _known_ping(self, place: str) -> float | None:
        """Ping of a datacenter from earlier sessions."""
        cluster = self.policy._clusters.get(place)
        return cluster.get("avg_rtt_ms") if cluster else None

    def _settle_reply(self, flow: Flow, now: float) -> None:
        if flow.reply is None:
            return
        at, gap, packets = flow.reply
        if flow.packets - packets > PROBE_MAX_FOLLOWING:
            flow.reply = None
        elif now - at >= PROBE_SETTLE_S:
            flow.reply = None
            self._set_place(flow, self._record(flow.ip))
            self._remember_rtt(flow.place, gap)
            self.catalog.note_ping(flow.cidr, self._ping(flow.place))

    def _remember_rtt(self, place: str, gap: float) -> None:
        samples = self._rtt.pop(place, None)
        if samples is None:
            known = self._known_ping(place)
            samples = deque([known / 1000] if known else (), maxlen=64)
        samples.append(gap)
        self._rtt[place] = samples
        if len(self._rtt) > 1024:
            del self._rtt[next(iter(self._rtt))]

    def _ping(self, place: str) -> float | None:
        """Ping to a datacenter in ms, from the probes the game sent there."""
        samples = self._rtt.get(place)
        return fast_reply(samples) * 1000 if samples else self._known_ping(place)

    def _rtt_ms(self, flow: Flow) -> int | None:
        ping = self._ping(flow.place or flow.cidr)
        return round(ping) or None if ping else None

    def _note_denied(self, flow: Flow, verdict: dict, now: float) -> None:
        self._denied_total += 1
        self._log_denial(flow.ip, flow.port, verdict, now, flow)
        for entry in list(self._recent_verdicts)[:20]:
            if (
                entry["denied"]
                and entry["ip"] == flow.ip
                and entry["port"] == flow.port
                and now - entry.get("seen", now) < RECENT_REPEAT_S
            ):
                return
        self._recent_verdicts.appendleft(
            {
                "ip": flow.ip,
                "port": flow.port,
                "reason": verdict["reason"],
                "at": _iso(time.time()),
                "denied": True,
                "seen": now,
            }
        )

    # -- blocking --------------------------------------------------------

    def _block_live(self, ip: str, now: float) -> bool:
        fresh = ip not in self._live_blocks
        if fresh and len(self._live_blocks) >= LIVE_BLOCK_LIMIT:
            del self._live_blocks[next(iter(self._live_blocks))]
        self._live_blocks[ip] = now
        return fresh

    def live_blocks(self) -> list[str]:
        """Unlocated servers to block now.

        An address leaves the list for good once it is located: from then on
        the regular rules cover it.
        """
        with self._lock:
            if not self._filtering:
                return []
            for ip in list(self._live_blocks):
                verdict = self.policy.decide(ip, self._record(ip))
                if verdict["allow"] or verdict.get("kind") != "unknown":
                    del self._live_blocks[ip]
            # A match admitted by the search guard stays reachable to the end.
            if self.soft_active:
                return []
            return [ip for ip in self._live_blocks if ip != self._soft_pinned_ip]

    def note_drop(self, ip: str, port: int, now: float | None = None) -> None:
        """Count a packet Windows dropped because of our filters."""
        now = now if now is not None else time.monotonic()
        with self._lock:
            if not self._filtering:
                return
            self._touch_activity(now)
            rec = self._record(ip)
            verdict = self.policy.decide(ip, rec)
            if verdict["allow"]:
                return  # the policy changed while the packet was on its way
            flow = self._flows.get((ip, port))
            if flow is None:
                flow = self._flows[ip, port] = Flow(
                    ip=ip, port=port, first_seen=now, last_seen=now, cidr=cidr_for(ip)
                )
            flow.verdict = verdict
            flow.drops += 1
            if flow is not self._current:
                flow.last_seen = now
            self._note_denied(flow, verdict, now)
            relaxed = (
                verdict.get("kind") == "unknown"
                and not self._soft_active
                and self._soft_relaxed(now)
            )
            joined = self._join_attempt(ip, now)
            if joined:
                self._note_blocked_join(flow, rec, verdict)
        if relaxed:
            self._on_live_block()

    def _join_attempt(self, ip: str, now: float) -> bool:
        started, count = self._drop_windows.get(ip, (now, 0))
        if now - started > JOIN_WINDOW_S:
            started, count = now, 0
        count += 1
        self._drop_windows[ip] = (started, count)
        if len(self._drop_windows) > 1024:
            self._drop_windows.clear()
        if count < JOIN_DROPS or now - self._joins.get(ip, -JOIN_REPEAT_S) < JOIN_REPEAT_S:
            return False
        if len(self._joins) > 1024:
            self._joins.clear()
        self._joins[ip] = now
        return True

    def _note_blocked_join(self, flow: Flow, rec, verdict: dict) -> None:
        place = {
            "city": rec.city if rec else "",
            "region": rec.region if rec else "",
            "country": rec.country if rec else "",
        }
        duration = 0
        if flow is self._current:
            duration = int(max(0.0, flow.last_seen - self._current_started))
        self._cancelled(flow.ip, flow.cidr, place, duration, verdict["reason"])
        self._extend_blocked_run(flow.cidr, place, rec.region_key if rec else "")
        self.log(
            f"join blocked {flow.ip}:{flow.port} ({self._place(rec)}, "
            f"{verdict['reason']})"
        )

    def _cancelled(
        self, ip: str, cidr: str, place: dict, duration: int, reason: str
    ) -> None:
        self._cancelled_total += 1
        self._last_cancelled = {
            "ip": ip,
            "cidr": cidr,
            "city": place["city"],
            "region": place["region"],
            "country": place["country"],
            "duration_s": duration,
            "reason": reason,
            "at": time.time(),
        }

    def _extend_blocked_run(self, cidr: str, place: dict, region: str) -> None:
        wall = time.time()
        self._blocked_run = [
            t for t in self._blocked_run if wall - t <= BLOCK_RUN_WINDOW_S
        ]
        self._blocked_run.append(wall)
        self._blocked_info = {
            "cidr": cidr,
            "city": place["city"],
            "region": place["region"],
            "region_key": region,
            "at": wall,
        }

    def _scope(self, flow: Flow, verdict: dict, now: float, rec) -> dict:
        """Keep automatic filtering away from endpoints that are not a session.

        Matchmaking, lobby and party traffic is short-lived and often lands on
        cloud ranges the server lists have never seen. Dropping those broke
        matchmaking for some players, so an endpoint we cannot place gets a
        short grace window. Once we do know where it is, the policy applies on
        the first packet; letting a located, denied server run for a second was
        long enough for the game to commit and load the map.
        Explicit rules (deny lists, per-match blocks) always apply.
        """
        if verdict["allow"]:
            return verdict
        if verdict.get("kind") == "deny":
            return verdict
        if is_platform_port(flow.port):
            # Lobby, party and voice traffic shares these ports with match
            # servers. Dropping an idle heartbeat here breaks matchmaking, and
            # in practice the 3074 servers outside the allowlist were control
            # traffic, not matches. A match server on 3074 can still be blocked
            # from its row in Recent matches, which writes an explicit deny.
            # Provider rules land above as kind "provider", not "deny", so a
            # host block cannot strand relay traffic here.
            return {"allow": True, "reason": "Platform traffic", "kind": "platform"}
        if verdict.get("kind") != "unknown" or (rec is not None and rec.known_server):
            return verdict
        busy = (
            flow.packets >= SESSION_MIN_PACKETS
            and now - flow.first_seen >= SESSION_MIN_SECONDS
        )
        if busy:
            return verdict
        return {"allow": True, "reason": "Not a game session yet", "kind": "grace"}

    def platform_ports(self, ip: str) -> list[int]:
        """Platform ports this endpoint has used, for block confirmations."""
        with self._lock:
            return sorted(
                {
                    port
                    for (flow_ip, port) in self._flows
                    if flow_ip == ip and is_platform_port(port)
                }
            )

    def _log_denial(
        self, ip: str, port: int, verdict: dict, now: float, flow: Flow
    ) -> None:
        last = self._denial_log.get(ip)
        if last is not None and now - last < 60.0:
            return
        if len(self._denial_log) > 512:
            self._denial_log.clear()
        self._denial_log[ip] = now
        elapsed = max(now - flow.first_seen, 0.001)
        rate = flow.packets / elapsed
        self.log(
            f"blocked {ip}:{port} ({verdict['reason']}, {verdict.get('kind', '?')}, "
            f"{flow.packets} pkts, {rate:.0f}/s)"
        )
        if now - self._scan_start > 2.0:
            self._scan_start = now
            self._scan_count = 0
        self._scan_count += 1
        if self._scan_count == 10:
            # A queue scan rejects dozens of datacenters in a second; say so
            # once instead of leaving a reader to count the lines.
            self.log("blocked 10 endpoints in under 2s (matchmaking scan)")

    # -- match detection -------------------------------------------------

    def tick(self, now: float | None = None) -> None:
        now = now if now is not None else time.monotonic()
        finished: list[dict] = []
        started: list[Flow] = []
        with self._lock:
            for flow in self._flows.values():
                self._settle_reply(flow, now)
            self._prune(now)
            if not self.soft_active:
                self._soft_active = False
            current = self._current
            if current is not None and now - current.last_busy > MATCH_IDLE_END_S:
                done = self._finish_match(now)
                if done is not None:
                    finished.append(done)
            candidate = self._pick_candidate(now)
            current = self._current
            if candidate is not None and candidate is not current:
                # A server that went quiet has lost the player even before the
                # idle time is up; two busy ones need a clear winner.
                if current is not None and (
                    not current.busy_seconds(now)
                    or candidate.score(now) > current.score(now) * 1.5
                ):
                    done = self._finish_match(now)
                    if done is not None:
                        finished.append(done)
                if self._current is None:
                    self._current = candidate
                    self._current_started = max(
                        candidate.first_seen, now - MATCH_MIN_SECONDS
                    )
                    self._current_rec = None
                    started.append(candidate)
                    # A blocked server still sees the game's attempts. The
                    # search goes on, so its timer has to keep running.
                    if candidate.verdict.get("allow", True):
                        if self._soft_active:
                            self._soft_pinned_ip = candidate.ip
                        self._soft_active = False
                        self._soft_reason = ""
                        self._searching_since = None

            if (
                self._current is None
                and self._filtering
                and self._searching_since is None
            ):
                self._searching_since = now

        # Recording a match writes and commits. Doing it outside the engine
        # lock keeps incoming packets from waiting on SQLite.
        for item in finished:
            self._record_finished(item)

        # Resolving the current server also reads the catalog. The dashboard
        # asks for it every two seconds, so looking it up there would put a
        # database read behind the packet thread's lock.
        with self._lock:
            flow = self._current
        if flow is None:
            return
        version = self.catalog.version
        if started or version != self._current_version:
            rec = self.catalog.index().find(flow.ip)
            with self._lock:
                if self._current is flow:
                    self._current_rec = rec
                    self._current_version = version
                    self._set_place(flow, rec)
            if started:
                self.log(f"match start {flow.ip}:{flow.port} ({self._place(rec)})")

    def _pick_candidate(self, now: float) -> Flow | None:
        best = None
        for flow in self._flows.values():
            if now - flow.last_seen > 3.0:
                continue
            rec = self._record(flow.ip)
            if rec is not None and rec.is_service:
                continue
            # A game server can sit on a platform port, and skipping the port
            # outright is why some matches never showed a current server.
            if is_platform_port(flow.port) and not (
                rec is not None and rec.known_server
            ):
                continue
            if flow.first_seen and now - flow.first_seen < MATCH_MIN_SECONDS:
                continue
            if flow.packets < MATCH_MIN_PACKETS:
                continue
            if flow.busy_seconds(now) < MATCH_BUSY_SECONDS:
                continue
            if best is None or flow.score(now) > best.score(now):
                best = flow
        return best

    @staticmethod
    def _place(rec) -> str:
        if rec is None or not rec.city:
            return "unclassified"
        return ", ".join(part for part in (rec.city, rec.region) if part)

    def _finish_match(self, now: float) -> dict | None:
        flow = self._current
        self._current = None
        self._current_rec = None
        if flow is None:
            return None
        started = self._current_started
        ended = max(started, flow.last_busy or now)
        allowed, reason = self._outcome(flow)
        if self._paused_outcome is not None:
            paused_at, outcome = self._paused_outcome
            self._paused_outcome = None
            if ended <= paused_at:
                allowed, reason = outcome
        match = {
            "remote_ip": flow.ip,
            "cidr": cidr_for(flow.ip),
            "city": "",
            "region": "",
            "country": "",
            "started_at": _iso(time.time() - (now - started)),
            "ended_at": _iso(time.time() - (now - ended)),
            "duration_s": int(ended - started),
            "bytes": flow.bytes,
            "rtt_ms": self._rtt_ms(flow),
            "allowed": allowed,
            "reason": reason,
        }
        self._recent_verdicts.appendleft(
            {
                "ip": flow.ip,
                "port": flow.port,
                "reason": f"Match ended after {match['duration_s']}s",
                "at": match["ended_at"],
                "denied": False,
            }
        )
        self._match_count += 1
        self._soft_pinned_ip = None
        self._searching_since = now if self._filtering else None
        return {"match": match, "port": flow.port, "ip": flow.ip}

    def _outcome(self, flow: Flow) -> tuple[bool, str]:
        """Whether the server was reachable, and why."""
        allowed = bool(flow.verdict.get("allow", True))
        reason = flow.verdict.get("reason", "")
        if not allowed and self.drops_visible and not flow.drops:
            return True, f"Outside your rules, not blocked: {reason}"
        return allowed, reason

    def _record_finished(self, item: dict) -> None:
        match = item["match"]
        rec = self.catalog.index().find(match["remote_ip"])
        if rec is not None:
            match["city"] = rec.city
            match["region"] = rec.region
            match["country"] = rec.country
        self.catalog.record_match(match)
        self.log(
            f"match end {match['remote_ip']}:{item['port']} ({self._place(rec)}) "
            f"after {match['duration_s']}s allowed={str(match['allowed']).lower()} "
            f"({match['reason']})"
        )
        if not match["allowed"]:
            with self._lock:
                if match["remote_ip"] in self._joins:
                    return  # already counted when its packets were dropped
                if match["duration_s"] < CANCEL_NOTICE_S:
                    self._cancelled(
                        match["remote_ip"],
                        match["cidr"],
                        match,
                        match["duration_s"],
                        match["reason"],
                    )
                self._extend_blocked_run(
                    match["cidr"], match, rec.region_key if rec is not None else ""
                )
        else:
            with self._lock:
                self._blocked_run.clear()
                self._blocked_info = None

    def _prune(self, now: float) -> None:
        stale = [k for k, f in self._flows.items() if now - f.last_seen > 60.0]
        for k in stale:
            if self._flows[k] is self._current:
                continue
            del self._flows[k]

    # -- reporting -------------------------------------------------------

    def current_match(self) -> dict | None:
        with self._lock:
            flow = self._current
            if flow is None:
                return None
            rec = self._current_rec
            allowed, reason = self._outcome(flow)
            return {
                "remote_ip": flow.ip,
                "port": flow.port,
                "cidr": cidr_for(flow.ip),
                "city": rec.city if rec else "",
                "region": rec.region if rec else "",
                "region_key": rec.region_key if rec else "",
                "country": rec.country if rec else "",
                "provider": provider_label(rec.provider, rec.asn) if rec else "",
                "asn": rec.asn if rec else 0,
                "duration_s": int(time.monotonic() - self._current_started),
                "bytes": flow.bytes,
                "rtt_ms": self._rtt_ms(flow),
                "allowed": allowed,
                "reason": reason,
                "rule_kind": flow.verdict.get("kind", ""),
            }

    def state(self) -> dict:
        searching = (
            int(time.monotonic() - self._searching_since)
            if self._searching_since
            else None
        )
        return {
            "filtering": self._filtering,
            "soft_active": self._soft_active,
            "soft_reason": self._soft_reason,
            "searching_s": searching,
            "allowed_packets": self._allowed_total,
            "denied_packets": self._denied_total,
            "match_count": self._match_count,
            "cancelled_total": self._cancelled_total,
            "last_cancelled": dict(self._last_cancelled)
            if self._last_cancelled
            else None,
            "blocked_run": len(self._blocked_run),
            "blocked_limit": BLOCK_RUN_LIMIT,
            "blocked_since": int(min(self._blocked_run)) if self._blocked_run else 0,
            "blocked_info": dict(self._blocked_info) if self._blocked_info else None,
            "current": self.current_match(),
            "recent": [
                {key: value for key, value in entry.items() if key != "seen"}
                for entry in list(self._recent_verdicts)[:20]
            ],
        }
