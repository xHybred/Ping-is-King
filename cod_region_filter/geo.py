"""Approximate geolocation for observed endpoints.

Runs in a background thread so a slow or rate-limited lookup never blocks
packet handling. Failures are silent: an unresolved endpoint stays
unclassified and is handled by the policy's unknown rule.

ipwho.is is used over HTTPS because its free tier allows it. The previous
provider only offered plaintext on the free plan, which exposed lookups and
let a network path spoof locations. Free tier is 1,000 requests/day per
client address; only unclassified game ranges are ever looked up.
"""

from __future__ import annotations

import ipaddress
import json
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import deque

BASE = "https://ipwho.is"
FIELDS = (
    "success,country,country_code,region,region_code,city,latitude,longitude,connection"
)
# A failed lookup is tried again this much later, doubling each time.
RETRY_S = 30.0
RETRY_MAX_S = 1800.0
# The service answered but has no city; asking again soon only uses up the quota.
RETRY_NO_CITY_S = 6 * 3600.0
MIN_INTERVAL_S = 0.25
RATE_LIMIT_S = 300.0


def _normalise(data: dict) -> dict | None:
    """Map ipwho.is fields onto the keys the catalog already understands."""
    if not data.get("success"):
        return None
    connection = data.get("connection") or {}
    return {
        "status": "success",
        "country": data.get("country") or "",
        "countryCode": data.get("country_code") or "",
        "regionName": data.get("region") or "",
        "region": data.get("region_code") or "",
        "city": data.get("city") or "",
        "lat": data.get("latitude"),
        "lon": data.get("longitude"),
        "provider": (connection.get("org") or connection.get("isp") or "").strip(),
        "asn": connection.get("asn") or 0,
    }


def _fetch(ip: str, timeout: float) -> dict | None:
    url = f"{BASE}/{urllib.parse.quote(ip)}?fields={FIELDS}"
    with urllib.request.urlopen(url, timeout=timeout) as resp:
        return _normalise(json.loads(resp.read().decode()))


def lookup(cidr: str, timeout: float = 8.0) -> dict | None:
    net = ipaddress.ip_network(cidr, strict=False)
    return _fetch(str(net.network_address + 1), timeout)


def lookup_self(timeout: float = 8.0) -> dict | None:
    """Approximate the user's location from their public address."""
    try:
        with urllib.request.urlopen(f"{BASE}/?fields={FIELDS}", timeout=timeout) as resp:
            data = json.loads(resp.read().decode())
    except (urllib.error.URLError, OSError, ValueError):
        return None
    if not data.get("success"):
        return None
    return {
        "city": data.get("city") or "",
        "region": data.get("region") or "",
        "country": data.get("country") or "",
        "lat": data.get("latitude"),
        "lon": data.get("longitude"),
    }


class GeoWorker(threading.Thread):
    def __init__(self, on_result, log=None, fetch=lookup) -> None:
        super().__init__(name="geo", daemon=True)
        self._on_result = on_result
        self._log = log or (lambda *_: None)
        self._fetch = fetch
        self._stop_event = threading.Event()
        self._ready = threading.Condition()
        self._queue: deque[str] = deque()
        self._busy: set[str] = set()
        self._failures: dict[str, tuple[int, float]] = {}

    def submit(self, cidrs: list[str], now: float | None = None) -> None:
        """Queue ranges, most urgent first. Repeats are ignored."""
        now = time.monotonic() if now is None else now
        with self._ready:
            fresh = [
                cidr
                for cidr in cidrs
                if cidr not in self._busy
                and now >= self._failures.get(cidr, (0, 0.0))[1]
            ]
            self._busy.update(fresh)
            # The newest range is the one the player is connecting to.
            self._queue.extendleft(reversed(fresh))
            if fresh:
                self._ready.notify()

    def stop(self) -> None:
        self._stop_event.set()
        with self._ready:
            self._ready.notify_all()

    def run(self) -> None:
        while not self._stop_event.is_set():
            with self._ready:
                while not self._queue and not self._stop_event.is_set():
                    self._ready.wait()
                if self._stop_event.is_set():
                    return
                cidr = self._queue.popleft()
            self.locate(cidr)
            self._stop_event.wait(MIN_INTERVAL_S)

    def locate(self, cidr: str, now: float | None = None) -> bool:
        """Look one range up and hand the result over at once."""
        pause = 0.0
        result = None
        try:
            result = self._fetch(cidr)
        except urllib.error.HTTPError as exc:
            if exc.code == 429:
                self._log("geolocation rate limit reached; pausing lookups")
                pause = RATE_LIMIT_S
            else:
                self._log(f"geolocation failed: {exc}")
        except Exception as exc:  # a truncated or malformed reply, or no network
            self._log(f"geolocation failed: {exc}")
        if result:
            try:
                self._on_result(cidr, result)
            except Exception as exc:  # never kill the worker on a consumer bug
                self._log(f"geolocation apply failed: {exc}")
        now = time.monotonic() if now is None else now
        with self._ready:
            self._busy.discard(cidr)
            if result and result.get("city"):
                self._failures.pop(cidr, None)
            elif result:
                self._failures[cidr] = (1, now + RETRY_NO_CITY_S)
            else:
                count = self._failures.get(cidr, (0, 0.0))[0] + 1
                delay = min(RETRY_S * 2 ** (count - 1), RETRY_MAX_S)
                self._failures[cidr] = (count, now + delay)
        if pause:
            self._stop_event.wait(pause)
        return bool(result)
