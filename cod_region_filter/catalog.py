"""Local catalog of endpoint ranges, observed traffic and match history."""

from __future__ import annotations

import csv
import ipaddress
import json
import sqlite3
import threading
from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path
from typing import Iterable

from . import paths, regions
from .cidr import mask, parse_v4

# Raised when stored values need a one-time correction, see Catalog._migrate.
DATA_VERSION = 2

# Columns the Servers screen can sort by.
SORT_COLUMNS = {
    "cidr": "address(cidr)",
    "city": "city = '', city",
    "provider": "provider = '', host",
    "rtt_ms": "rtt_ms IS NULL, rtt_ms",
    "bytes": "bytes",
}

SCHEMA = """
CREATE TABLE IF NOT EXISTS ranges (
    cidr          TEXT PRIMARY KEY,
    city          TEXT NOT NULL DEFAULT '',
    region        TEXT NOT NULL DEFAULT '',
    region_code   TEXT NOT NULL DEFAULT '',
    country       TEXT NOT NULL DEFAULT '',
    country_code  TEXT NOT NULL DEFAULT '',
    lat           REAL,
    lon           REAL,
    asn           INTEGER NOT NULL DEFAULT 0,
    provider      TEXT NOT NULL DEFAULT '',
    source        TEXT NOT NULL DEFAULT 'observed',
    confidence    REAL NOT NULL DEFAULT 0.5,
    is_service    INTEGER NOT NULL DEFAULT 0,
    match_server  INTEGER NOT NULL DEFAULT 0,
    packets       INTEGER NOT NULL DEFAULT 0,
    bytes         INTEGER NOT NULL DEFAULT 0,
    rtt_ms        REAL,
    first_seen    TEXT NOT NULL,
    last_seen     TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ranges_lookup ON ranges (country_code, region_code, city);
CREATE TABLE IF NOT EXISTS matches (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    remote_ip   TEXT NOT NULL,
    cidr        TEXT NOT NULL,
    city        TEXT NOT NULL DEFAULT '',
    region      TEXT NOT NULL DEFAULT '',
    country     TEXT NOT NULL DEFAULT '',
    started_at  TEXT NOT NULL,
    ended_at    TEXT NOT NULL,
    duration_s  INTEGER NOT NULL,
    bytes       INTEGER NOT NULL,
    rtt_ms      REAL,
    allowed     INTEGER NOT NULL,
    reason      TEXT NOT NULL DEFAULT ''
);
"""


def utcnow() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@lru_cache(maxsize=4096)
def cidr_for(ip: str) -> str:
    addr = ipaddress.ip_address(ip)
    prefix = 24 if addr.version == 4 else 48
    return str(ipaddress.ip_network(f"{addr}/{prefix}", strict=False))


def cluster_key(row: dict) -> str:
    return f"{row.get('country_code') or 'XX'}|{row.get('region_code') or ''}|{row.get('city') or ''}"


def region_key(row: dict) -> str:
    return f"{row.get('country_code') or 'XX'}-{row.get('region_code') or ''}".rstrip(
        "-"
    )


def asn_value(value) -> int:
    """Accept 8075, "8075" or "AS8075"; anything else becomes 0."""
    text = str(value or "").strip().upper()
    if text.startswith("AS"):
        text = text[2:]
    try:
        return int(text or 0)
    except ValueError:
        return 0


@lru_cache(maxsize=4096)
def provider_label(provider: str, asn: int = 0) -> str:
    """Collapse hosting brand names onto the family a player would recognise.

    The public lists mix corporate names with regional product strings
    ("AWS EC2 (af-south-1)", "Vultr Holdings, LLC"), so grouping by the raw
    string splits one provider across dozens of rows.
    """
    name = (provider or "").strip()
    low = name.lower()
    if not asn:
        asn = asn_value(name)
    if "vultr" in low or "constant company" in low or asn == 20473:
        return "Vultr"
    if low.startswith("aws") or "amazon" in low or asn == 16509:
        return "Amazon Web Services"
    if "google" in low or asn in (15169, 396982):
        return "Google Cloud"
    if "microsoft" in low or asn == 8075:
        return "Microsoft Azure"
    if "akamai" in low:
        return "Akamai"
    if "cloudflare" in low:
        return "Cloudflare"
    return name


@dataclass(frozen=True)
class RangeRecord:
    cidr: str
    city: str
    region: str
    region_code: str
    country: str
    country_code: str
    lat: float | None
    lon: float | None
    is_service: bool
    cluster: str
    region_key: str
    source: str = "seed"
    asn: int = 0
    provider: str = ""
    match_server: int = 0

    @property
    def known_server(self) -> bool:
        """True when we have reason to treat this range as a game server.

        Public lists count, and so does a range this install has already seen a
        match on. Ranges that were merely observed during a matchmaking scan are
        not enough on their own.
        """
        return self.source in ("seed", "community_geo") or bool(self.match_server)

    @property
    def located(self) -> bool:
        return bool(self.city) and self.lat is not None and self.lon is not None


def fast_reply(samples: Iterable[float]) -> float:
    """The reply time that shows the distance to a server.

    A busy server or line only ever makes a reply later, never earlier. The very
    fastest one is skipped once there are enough, because an unrelated packet
    can arrive right after a probe.
    """
    ordered = sorted(samples)
    return ordered[len(ordered) // 8]


class RangeIndex:
    """Longest-prefix lookup over catalogued ranges.

    ``fallback`` answers for addresses this index does not know, or knows
    without a location.
    """

    def __init__(
        self,
        records: Iterable[RangeRecord] = (),
        fallback: "RangeIndex | None" = None,
    ) -> None:
        self._nets: dict[tuple[int, int, int], RangeRecord] = {}
        self._v4_prefixes: tuple[int, ...] = ()
        self._v6_prefixes: tuple[int, ...] = ()
        self._fallback = fallback
        for rec in records:
            self.put(rec)

    def __len__(self) -> int:
        return len(self._nets)

    def records(self) -> list[RangeRecord]:
        return list(self._nets.values())

    @staticmethod
    def _key(cidr: str) -> tuple[int, int, int] | None:
        net = parse_v4(cidr)
        if net is not None:
            return 4, *net
        try:
            other = ipaddress.ip_network(cidr, strict=False)
        except ValueError:
            return None
        return other.version, int(other.network_address), other.prefixlen

    def put(self, rec: RangeRecord) -> None:
        key = self._key(rec.cidr)
        if key is None:
            return
        self._nets[key] = rec
        # Rebound, not edited: another thread may be walking the old tuple.
        name = "_v4_prefixes" if key[0] == 4 else "_v6_prefixes"
        known = getattr(self, name)
        if key[2] not in known:
            setattr(self, name, tuple(sorted({*known, key[2]}, reverse=True)))

    def drop(self, cidr: str) -> None:
        key = self._key(cidr)
        if key is not None:
            self._nets.pop(key, None)

    def find(self, ip: str) -> RangeRecord | None:
        found = None
        net = parse_v4(ip)
        if net is not None and net[1] == 32:
            for prefix in self._v4_prefixes:
                found = self._nets.get((4, net[0] & mask(prefix), prefix))
                if found is not None:
                    break
        else:
            try:
                value = int(ipaddress.IPv6Address(ip))
            except ValueError:
                return None
            for prefix in self._v6_prefixes:
                shift = 128 - prefix
                found = self._nets.get((6, value >> shift << shift, prefix))
                if found is not None:
                    break
        if self._fallback is None or (
            found is not None and (found.city or found.is_service)
        ):
            return found
        other = self._fallback.find(ip)
        return other if other is not None and (found is None or other.city) else found


class Catalog:
    def __init__(self, path: Path | None = None) -> None:
        self.path = path or paths.db_path()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._pending_lock = threading.Lock()
        self._conn = sqlite3.connect(self.path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.create_function("host", 2, provider_label, deterministic=True)
        self._conn.create_function(
            "address", 1, lambda cidr: (parse_v4(cidr) or (0,))[0], deterministic=True
        )
        # WAL keeps readers off the writer's back and NORMAL avoids an fsync per
        # commit. The packet thread should never wait on a disk flush.
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute("PRAGMA synchronous=NORMAL")
        self._conn.execute("PRAGMA busy_timeout=2000")
        self._conn.executescript(SCHEMA)
        self._migrate()
        self._conn.commit()
        self._pending: dict[str, dict] = {}
        self._index = RangeIndex()
        self._hosts = RangeIndex()
        self._dirty_cidrs: set[str] = set()
        self._version = 0
        self._traffic = 0
        self._touch()

    def _migrate(self) -> None:
        """Add columns introduced after a catalog was first created.

        Existing installs keep their observed ranges and match history; the
        provider, ASN and match-server columns are new, and bundled seed data
        fills the location fields in later.
        """
        have = {row["name"] for row in self._conn.execute("PRAGMA table_info(ranges)")}
        if "asn" not in have:
            self._conn.execute(
                "ALTER TABLE ranges ADD COLUMN asn INTEGER NOT NULL DEFAULT 0"
            )
        if "provider" not in have:
            self._conn.execute(
                "ALTER TABLE ranges ADD COLUMN provider TEXT NOT NULL DEFAULT ''"
            )
        if "match_server" not in have:
            self._conn.execute(
                "ALTER TABLE ranges ADD COLUMN match_server INTEGER NOT NULL DEFAULT 0"
            )
        if self._conn.execute("PRAGMA user_version").fetchone()[0] < DATA_VERSION:
            rows = self._conn.execute(
                "SELECT cidr, city, region, region_code, country_code FROM ranges"
            ).fetchall()
            self._conn.executemany(
                "UPDATE ranges SET region_code = ?, region = ? WHERE cidr = ?",
                [
                    (
                        *regions.canonical(
                            r["country_code"], r["region_code"], r["region"], r["city"]
                        ),
                        r["cidr"],
                    )
                    for r in rows
                ],
            )
            self._correct_dc()
            # Up to 2.1.4 this held the gap between packets, not the ping.
            self._conn.execute("UPDATE ranges SET rtt_ms = NULL")
            self._conn.execute(f"PRAGMA user_version = {DATA_VERSION}")

    def _correct_dc(self) -> None:
        self._conn.execute(
            "UPDATE ranges SET city = ?, region = ?, region_code = ?, lat = ?, lon = ? "
            "WHERE country_code = 'US' AND region_code = 'DC'",
            regions.DC_PLACE,
        )

    def _touch(self) -> None:
        """Mark the whole index stale and bump the version readers cache against."""
        self._index_dirty = True
        self._version += 1

    def _touch_range(self, cidr: str) -> None:
        """Re-read one range. A full index rebuild costs 50-90ms, which the
        packet thread cannot afford while a match is running."""
        self._dirty_cidrs.add(cidr)
        self._version += 1

    @property
    def version(self) -> int:
        return self._version

    @property
    def traffic(self) -> int:
        """Changes whenever stored traffic counters or pings do."""
        return self._traffic

    def close(self) -> None:
        with self._lock:
            self.flush()
            self._conn.close()

    # -- seeding ---------------------------------------------------------

    def is_empty(self) -> bool:
        row = self._conn.execute("SELECT COUNT(*) AS n FROM ranges").fetchone()
        return not row or row["n"] == 0

    def seed(self) -> int:
        """Import bundled seed ranges, geolocated where available."""
        seed_file = paths.resource("data/seed_ranges.json")
        if not seed_file.exists():
            return 0
        seed = json.loads(seed_file.read_text(encoding="utf-8"))
        geo: dict[str, dict] = {}
        geo_file = paths.resource("data/seed_geo.json")
        if geo_file.exists():
            for row in json.loads(geo_file.read_text(encoding="utf-8")).get(
                "locations", []
            ):
                geo[row["cidr"]] = row

        now = utcnow()
        rows = []
        for item in seed.get("ranges", []):
            cidr = item["cidr"]
            loc = geo.get(cidr, {})
            code, region = regions.canonical(
                loc.get("country_code", ""),
                loc.get("region_code", ""),
                loc.get("region", ""),
                loc.get("city", ""),
            )
            rows.append(
                (
                    cidr,
                    loc.get("city", ""),
                    region,
                    code,
                    loc.get("country", ""),
                    loc.get("country_code", ""),
                    loc.get("lat"),
                    loc.get("lon"),
                    0,
                    loc.get("org") or loc.get("isp") or "",
                    "seed",
                    0.4 if loc else 0.15,
                    0,
                    0,
                    0,
                    None,
                    now,
                    now,
                )
            )
        with self._lock:
            self._conn.executemany(
                "INSERT OR IGNORE INTO ranges (cidr, city, region, region_code, country, "
                "country_code, lat, lon, asn, provider, source, confidence, is_service, "
                "packets, bytes, rtt_ms, first_seen, last_seen) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                rows,
            )
            self._conn.commit()
            self._touch()

        community = paths.resource("data/seed_community.json")
        if community.exists():
            payload = json.loads(community.read_text(encoding="utf-8"))
            count = self.import_geo(payload.get("records", []), "community_geo", 0.55)
            return len(rows) + count
        return len(rows)

    def missing_provider(self) -> int:
        row = self._conn.execute(
            "SELECT COUNT(*) AS n FROM ranges WHERE is_service = 0 AND provider = ''"
        ).fetchone()
        return row["n"] if row else 0

    def backfill_providers(self) -> int:
        """Merge ASN and provider into ranges that were catalogued without them."""
        community = paths.resource("data/seed_community.json")
        if not community.exists():
            return 0
        payload = json.loads(community.read_text(encoding="utf-8"))
        return self.import_geo(payload.get("records", []), "community_geo", 0.55)

    # -- observation -----------------------------------------------------

    def observe(
        self, ip: str, size: int, rtt_ms: float | None = None, cidr: str | None = None
    ) -> str:
        """Buffer traffic for a remote IP and return its /24 cidr."""
        cidr = cidr or cidr_for(ip)
        with self._pending_lock:
            slot = self._pending.get(cidr)
            if slot is None:
                slot = self._pending[cidr] = {"packets": 0, "bytes": 0, "rtt": []}
            slot["packets"] += 1
            slot["bytes"] += size
            if rtt_ms is not None and 0 < rtt_ms < 2000:
                slot["rtt"].append(rtt_ms)
                if len(slot["rtt"]) > 20:
                    slot["rtt"].pop(0)
        return cidr

    def note_ping(self, cidr: str, rtt_ms: float) -> None:
        """Buffer a measured ping for a range that has been observed."""
        with self._pending_lock:
            slot = self._pending.setdefault(cidr, {"packets": 0, "bytes": 0, "rtt": []})
            slot["rtt"] = [*slot["rtt"][-19:], rtt_ms]

    def flush(self) -> None:
        # Swap first, then write. observe() can keep counting into the fresh
        # buffer while SQLite commits; it never waits for the disk.
        with self._pending_lock:
            if not self._pending:
                return
            pending, self._pending = self._pending, {}
        with self._lock:
            now = utcnow()
            inserted: list[str] = []
            for cidr, slot in pending.items():
                row = self._conn.execute(
                    "SELECT rtt_ms FROM ranges WHERE cidr = ?", (cidr,)
                ).fetchone()
                if row is None:
                    self._conn.execute(
                        "INSERT INTO ranges (cidr, source, confidence, packets, bytes, rtt_ms, "
                        "first_seen, last_seen) VALUES (?, 'observed', 0.5, ?, ?, ?, ?, ?)",
                        (
                            cidr,
                            slot["packets"],
                            slot["bytes"],
                            sum(slot["rtt"]) / len(slot["rtt"])
                            if slot["rtt"]
                            else None,
                            now,
                            now,
                        ),
                    )
                    inserted.append(cidr)
                else:
                    new_rtt = row["rtt_ms"]
                    if slot["rtt"]:
                        sample = sum(slot["rtt"]) / len(slot["rtt"])
                        new_rtt = (
                            sample
                            if new_rtt is None or sample < new_rtt
                            else (new_rtt * 0.7 + sample * 0.3)
                        )
                    self._conn.execute(
                        "UPDATE ranges SET packets = packets + ?, bytes = bytes + ?, "
                        "rtt_ms = ?, last_seen = ? WHERE cidr = ?",
                        (slot["packets"], slot["bytes"], new_rtt, now, cidr),
                    )
            self._fill_from_hosts(inserted)
            self._conn.commit()
            self._traffic += 1
            # Traffic counters are not part of a decision, so an update must
            # not invalidate the index. A new range still has to be visible.
            for cidr in inserted:
                self._touch_range(cidr)

    # -- published host ranges ---------------------------------------------

    def set_hosts(self, records: Iterable[RangeRecord]) -> Counter:
        """Use the hosts' own range lists and correct stored rows with them.

        Returns how many ranges moved, keyed by (old region, new region).
        """
        with self._lock:
            self._hosts = RangeIndex(records)
            moved = self._fill_from_hosts()
            self._conn.commit()
            self._touch()
            return moved

    def host_records(self) -> list[RangeRecord]:
        return self._hosts.records()

    def _fill_from_hosts(self, cidrs: Iterable[str] | None = None) -> Counter:
        moved: Counter = Counter()
        if not len(self._hosts):
            return moved
        columns = (
            "SELECT cidr, city, region_code, country_code, lat, provider FROM ranges"
        )
        if cidrs is None:
            rows = self._conn.execute(columns).fetchall()
        else:
            rows = [
                row
                for cidr in cidrs
                for row in self._conn.execute(f"{columns} WHERE cidr = ?", (cidr,))
            ]
        for row in rows:
            host = self._hosts.find(row["cidr"].split("/")[0])
            if host is None:
                continue
            if not row["provider"]:
                self._conn.execute(
                    "UPDATE ranges SET provider = ?, asn = ? WHERE cidr = ?",
                    (host.provider, host.asn, row["cidr"]),
                )
            if not host.located:
                continue
            blank = not row["city"] or row["lat"] is None
            # City names differ between sources, so only a wrong country or
            # state counts as an error.
            wrong = row["country_code"] != host.country_code or (
                host.country_code == "US" and row["region_code"] != host.region_code
            )
            if not (blank or wrong):
                continue
            if not blank:
                moved[region_key(dict(row)), host.region_key] += 1
            self._conn.execute(
                "UPDATE ranges SET city = ?, region = ?, region_code = ?, country = ?, "
                "country_code = ?, lat = ?, lon = ?, confidence = MAX(confidence, 0.8) "
                "WHERE cidr = ?",
                (
                    host.city,
                    host.region,
                    host.region_code,
                    host.country,
                    host.country_code,
                    host.lat,
                    host.lon,
                    row["cidr"],
                ),
            )
        return moved

    def region_keys(self) -> set[str]:
        rows = self._conn.execute(
            "SELECT DISTINCT country_code, region_code FROM ranges WHERE is_service = 0"
        ).fetchall()
        return {region_key(dict(r)) for r in rows}

    def resolve_location(self, cidr: str, geo: dict) -> None:
        if not geo or geo.get("status") != "success":
            return
        code, region = regions.canonical(
            geo.get("countryCode") or "",
            geo.get("region") or "",
            geo.get("regionName") or "",
            geo.get("city") or "",
        )
        with self._lock:
            asn = asn_value(geo.get("asn"))
            provider = (geo.get("provider") or "").strip()
            self._conn.execute(
                "UPDATE ranges SET city = ?, region = ?, region_code = ?, country = ?, "
                "country_code = ?, lat = ?, lon = ?, "
                "asn = CASE WHEN ? > 0 THEN ? ELSE asn END, "
                "provider = CASE WHEN ? != '' THEN ? ELSE provider END, "
                "confidence = MAX(confidence, 0.7) WHERE cidr = ?",
                (
                    geo.get("city") or "",
                    region,
                    code,
                    geo.get("country") or "",
                    geo.get("countryCode") or "",
                    geo.get("lat"),
                    geo.get("lon"),
                    asn,
                    asn,
                    provider,
                    provider,
                    cidr,
                ),
            )
            self._correct_dc()
            self._fill_from_hosts([cidr])
            self._conn.commit()
            self._touch_range(cidr)

    def import_geo(
        self, records: Iterable[dict], source: str, confidence: float
    ) -> int:
        """Merge third-party locations without overwriting better existing data."""
        now = utcnow()

        def region(rec: dict) -> tuple[str, str]:
            code, name = regions.canonical(
                rec.get("country_code") or "",
                rec.get("region_code") or "",
                rec.get("region") or "",
                rec.get("city") or "",
            )
            return name, code

        rows = [
            (
                rec["cidr"],
                rec.get("city") or "",
                *region(rec),
                rec.get("country") or "",
                rec.get("country_code") or "",
                rec.get("lat"),
                rec.get("lon"),
                asn_value(rec.get("asn")),
                rec.get("provider") or "",
                source,
                confidence,
                0,
                0,
                0,
                None,
                now,
                now,
            )
            for rec in records
            if rec.get("cidr")
        ]
        if not rows:
            return 0
        with self._lock:
            self._conn.executemany(
                "INSERT INTO ranges (cidr, city, region, region_code, country, country_code, "
                "lat, lon, asn, provider, source, confidence, is_service, packets, bytes, rtt_ms, "
                "first_seen, last_seen) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?) "
                "ON CONFLICT(cidr) DO UPDATE SET "
                "city = CASE WHEN ranges.city = '' THEN excluded.city ELSE ranges.city END, "
                "region = CASE WHEN ranges.region = '' THEN excluded.region ELSE ranges.region END, "
                "region_code = CASE WHEN ranges.region_code = '' THEN excluded.region_code "
                "ELSE ranges.region_code END, "
                "country = CASE WHEN ranges.country = '' THEN excluded.country ELSE ranges.country END, "
                "country_code = CASE WHEN ranges.country_code = '' THEN excluded.country_code "
                "ELSE ranges.country_code END, "
                "lat = CASE WHEN ranges.lat IS NULL THEN excluded.lat ELSE ranges.lat END, "
                "lon = CASE WHEN ranges.lon IS NULL THEN excluded.lon ELSE ranges.lon END, "
                "asn = CASE WHEN ranges.asn = 0 THEN excluded.asn ELSE ranges.asn END, "
                "provider = CASE WHEN ranges.provider = '' THEN excluded.provider "
                "ELSE ranges.provider END, "
                "confidence = MAX(ranges.confidence, excluded.confidence), "
                "last_seen = excluded.last_seen",
                rows,
            )
            self._correct_dc()
            self._fill_from_hosts()
            self._conn.commit()
            self._touch()
        return len(rows)

    def mark_service(self, ips: Iterable[str]) -> int:
        now = utcnow()
        count = 0
        with self._lock:
            for ip in ips:
                try:
                    cidr = cidr_for(ip)
                except ValueError:
                    continue
                self._conn.execute(
                    "INSERT INTO ranges (cidr, source, confidence, is_service, first_seen, last_seen) "
                    "VALUES (?, 'override', 1.0, 1, ?, ?) "
                    "ON CONFLICT(cidr) DO UPDATE SET is_service = 1",
                    (cidr, now, now),
                )
                count += 1
            self._conn.commit()
            self._touch()
        return count

    # -- reads -----------------------------------------------------------

    @staticmethod
    def _range_record(r: sqlite3.Row) -> RangeRecord:
        return RangeRecord(
            cidr=r["cidr"],
            city=r["city"],
            region=r["region"],
            region_code=r["region_code"],
            country=r["country"],
            country_code=r["country_code"],
            lat=r["lat"],
            lon=r["lon"],
            is_service=bool(r["is_service"]),
            cluster=f"{r['country_code'] or 'XX'}|{r['region_code']}|{r['city']}",
            region_key=f"{r['country_code'] or 'XX'}-{r['region_code']}".rstrip("-"),
            source=r["source"],
            asn=r["asn"] or 0,
            provider=r["provider"] or "",
            match_server=r["match_server"] or 0,
        )

    def index(self) -> RangeIndex:
        with self._lock:
            if self._index_dirty:
                rows = self._conn.execute(
                    "SELECT cidr, city, region, region_code, country, country_code, lat, lon, "
                    "is_service, source, asn, provider, match_server "
                    "FROM ranges"
                ).fetchall()
                self._index = RangeIndex(
                    (self._range_record(r) for r in rows), fallback=self._hosts
                )
                self._index_dirty = False
                self._dirty_cidrs.clear()
            elif self._dirty_cidrs:
                for cidr in self._dirty_cidrs:
                    row = self._conn.execute(
                        "SELECT cidr, city, region, region_code, country, country_code, lat, lon, "
                        "is_service, source, asn, provider, match_server "
                        "FROM ranges WHERE cidr = ?",
                        (cidr,),
                    ).fetchone()
                    if row is None:
                        self._index.drop(cidr)
                    else:
                        self._index.put(self._range_record(row))
                self._dirty_cidrs.clear()
            return self._index

    def clusters(self) -> list[dict]:
        """Located ranges grouped by city."""
        where = "WHERE is_service = 0 AND lat IS NOT NULL AND lon IS NOT NULL"
        pings: dict[tuple, list[float]] = {}
        for r in self._conn.execute(
            f"SELECT country_code, region_code, city, rtt_ms FROM ranges {where} "
            "AND rtt_ms > 0"
        ):
            pings.setdefault(tuple(r)[:3], []).append(r["rtt_ms"])
        out = []
        for r in self._conn.execute(
            "SELECT country_code, region_code, city, MAX(region) AS region, "
            "MAX(country) AS country, AVG(lat) AS lat, AVG(lon) AS lon, "
            "COUNT(*) AS server_count, SUM(packets) AS packets, SUM(bytes) AS bytes, "
            "MAX(confidence) AS confidence, MAX(last_seen) AS last_seen "
            f"FROM ranges {where} GROUP BY country_code, region_code, city "
            "ORDER BY SUM(bytes) DESC, country_code, region_code, city"
        ):
            row = dict(r)
            samples = pings.get((r["country_code"], r["region_code"], r["city"]))
            row.update(
                key=cluster_key(row),
                region_key=region_key(row),
                avg_rtt_ms=round(fast_reply(samples)) if samples else None,
                observed=row["packets"] > 0,
                confidence=round(row["confidence"], 2),
            )
            out.append(row)
        return out

    def unlocated_observed(self, limit: int = 120) -> list[str]:
        rows = self._conn.execute(
            "SELECT cidr FROM ranges WHERE packets > 0 AND is_service = 0 "
            "AND (city = '' OR lat IS NULL) ORDER BY last_seen DESC LIMIT ?",
            (limit,),
        ).fetchall()
        return [r["cidr"] for r in rows]

    def servers(
        self,
        query: str = "",
        played: bool = False,
        sort: str = "bytes",
        descending: bool = True,
    ) -> list[dict]:
        """Every known server range that matches, in display order."""
        sql = (
            "SELECT cidr, city, region, country, country_code, asn, provider, "
            "packets, bytes, rtt_ms, last_seen, host(provider, asn) AS host "
            "FROM ranges WHERE is_service = 0"
        )
        params: list[str] = []
        for word in query.split():
            like = f"%{word}%"
            sql += (
                " AND (cidr LIKE ? OR city LIKE ? OR region LIKE ? OR country LIKE ? "
                "OR provider LIKE ? OR host LIKE ?)"
            )
            params += [like] * 6
        if played:
            sql += " AND packets > 0"
        # Empty values stay last in both directions.
        *blank, column = SORT_COLUMNS.get(sort, "bytes").split(", ")
        order = [*blank, f"{column} {'DESC' if descending else 'ASC'}", "last_seen DESC", "cidr"]
        sql += " ORDER BY " + ", ".join(order)
        return [dict(r) for r in self._conn.execute(sql, params)]

    def providers(self) -> dict:
        """Server counts and observed quality grouped by the hosting provider."""
        rows = self._conn.execute(
            "SELECT TRIM(provider) AS provider, asn, region_code, country_code, "
            "COUNT(*) AS servers, SUM(packets) AS packets, SUM(bytes) AS bytes, "
            "SUM(CASE WHEN rtt_ms > 0 THEN rtt_ms * MAX(1, packets) ELSE 0 END) AS rtt_sum, "
            "SUM(CASE WHEN rtt_ms > 0 THEN MAX(1, packets) ELSE 0 END) AS rtt_weight "
            "FROM ranges WHERE is_service = 0 "
            "GROUP BY TRIM(provider), asn, region_code, country_code"
        )
        groups: dict[str, dict] = {}
        unknown = 0
        for row in rows:
            if not row["provider"]:
                unknown += row["servers"]
                continue
            asn = row["asn"] or 0
            name = provider_label(row["provider"], asn)
            g = groups.setdefault(
                name.lower(),
                {
                    "provider": name,
                    "asns": Counter(),
                    "servers": 0,
                    "regions": set(),
                    "packets": 0,
                    "bytes": 0,
                    "rtt_sum": 0.0,
                    "rtt_weight": 0,
                },
            )
            if asn:
                g["asns"][asn] += row["servers"]
            if row["region_code"] and row["country_code"]:
                g["regions"].add((row["country_code"], row["region_code"]))
            for column in ("servers", "packets", "bytes", "rtt_sum", "rtt_weight"):
                g[column] += row[column]
        out = [
            {
                "provider": g["provider"],
                "asn": g["asns"].most_common(1)[0][0] if g["asns"] else 0,
                "servers": g["servers"],
                "regions": len(g["regions"]),
                "packets": g["packets"],
                "bytes": g["bytes"],
                "avg_rtt_ms": round(g["rtt_sum"] / g["rtt_weight"])
                if g["rtt_weight"]
                else None,
            }
            for g in groups.values()
        ]
        out.sort(key=lambda p: (-p["servers"], p["provider"]))
        return {"providers": out, "unknown": unknown}

    def record_match(self, match: dict) -> None:
        self.flush()
        with self._lock:
            self._conn.execute(
                "INSERT INTO matches (remote_ip, cidr, city, region, country, started_at, "
                "ended_at, duration_s, bytes, rtt_ms, allowed, reason) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    match["remote_ip"],
                    match["cidr"],
                    match["city"],
                    match["region"],
                    match["country"],
                    match["started_at"],
                    match["ended_at"],
                    match["duration_s"],
                    match["bytes"],
                    match.get("rtt_ms"),
                    1 if match["allowed"] else 0,
                    match.get("reason", ""),
                ),
            )
            self._conn.execute(
                "UPDATE ranges SET match_server = 1 WHERE cidr = ?", (match["cidr"],)
            )
            self._conn.commit()
            self._touch_range(match["cidr"])

    def discovered_ranges(self) -> list[dict]:
        """Ranges this install has actually seen traffic from, bundled or not."""
        self.flush()
        rows = self._conn.execute(
            "SELECT cidr, city, region, region_code, country, country_code, asn, provider, "
            "lat, lon, source, packets, bytes, rtt_ms, first_seen, last_seen FROM ranges "
            "WHERE is_service = 0 AND packets > 0 "
            "ORDER BY last_seen DESC"
        ).fetchall()
        return [dict(r) for r in rows]

    def matches(self, limit: int = 20) -> list[dict]:
        rows = self._conn.execute(
            "SELECT * FROM matches ORDER BY id DESC LIMIT ?", (limit,)
        ).fetchall()
        return [dict(r) for r in rows]

    def stats(self) -> dict:
        row = self._conn.execute(
            "SELECT COUNT(*) AS ranges, SUM(CASE WHEN packets > 0 THEN 1 ELSE 0 END) AS seen, "
            "SUM(bytes) AS bytes FROM ranges WHERE is_service = 0"
        ).fetchone()
        return {
            "ranges": row["ranges"] or 0,
            "observed_ranges": row["seen"] or 0,
            "bytes": row["bytes"] or 0,
        }

    def export_csv(self, target: Path) -> Path:
        self.flush()
        target.parent.mkdir(parents=True, exist_ok=True)
        rows = self._conn.execute(
            "SELECT cidr, city, region, country, country_code, provider, asn, lat, lon, "
            "packets, bytes, rtt_ms, source, confidence, last_seen FROM ranges "
            "ORDER BY bytes DESC"
        ).fetchall()
        with target.open("w", newline="", encoding="utf-8") as fh:
            writer = csv.writer(fh)
            writer.writerow(
                [c for c in rows[0].keys()]
                if rows
                else [
                    "cidr",
                    "city",
                    "region",
                    "country",
                    "country_code",
                    "provider",
                    "asn",
                    "lat",
                    "lon",
                    "packets",
                    "bytes",
                    "rtt_ms",
                    "source",
                    "confidence",
                    "last_seen",
                ]
            )
            for r in rows:
                writer.writerow(list(r))
        return target

    def reset(self) -> None:
        with self._pending_lock:
            self._pending.clear()
        with self._lock:
            self._conn.executescript("DELETE FROM ranges; DELETE FROM matches;")
            self._conn.commit()
            self._touch()
