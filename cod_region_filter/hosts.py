"""Datacenter locations published by the hosts Call of Duty rents from.

Vultr and Google Cloud list every address range they own together with its
datacenter. That places a server the first time it appears, without a lookup,
and lets whole datacenters be blocked before the game tries them. Microsoft
has no fixed address for its list, so Azure ranges still rely on the public
lists and on lookups.
"""

from __future__ import annotations

import ipaddress
import json
import logging
import time
from pathlib import Path

import requests

from .catalog import RangeRecord, cluster_key, region_key
from .regions import canonical

log = logging.getLogger(__name__)

TIMEOUT_S = 20
MAX_BYTES = 16 * 1024 * 1024
MAX_AGE_S = 7 * 86400.0
CACHE_NAME = "hosts.json"

VULTR = "Vultr"
GOOGLE = "Google Cloud"

SOURCES = (
    {
        "name": VULTR,
        "url": "https://geofeed.constant.com/?json",
        "home": "https://geofeed.constant.com/",
    },
    {
        "name": GOOGLE,
        "url": "https://www.gstatic.com/ipranges/cloud.json",
        "home": "https://cloud.google.com/compute/docs/faq#find_ip_range",
    },
)

ASNS = {VULTR: 20473, GOOGLE: 396982}

COUNTRIES = {
    "AU": "Australia", "BE": "Belgium", "BR": "Brazil", "CA": "Canada",
    "CH": "Switzerland", "CL": "Chile", "DE": "Germany", "ES": "Spain",
    "FI": "Finland", "FR": "France", "GB": "United Kingdom", "HK": "Hong Kong",
    "ID": "Indonesia", "IL": "Israel", "IN": "India", "IT": "Italy", "JP": "Japan",
    "KR": "South Korea", "MX": "Mexico", "NL": "Netherlands", "PL": "Poland",
    "QA": "Qatar", "SA": "Saudi Arabia", "SE": "Sweden", "SG": "Singapore",
    "TH": "Thailand", "TW": "Taiwan", "US": "United States", "ZA": "South Africa",
}

# (country, city in the feed) -> (region code, city, latitude, longitude)
_VULTR_PLACES = {
    ("AU", "Alexandria"): ("NSW", "Sydney", -33.92, 151.19),
    ("AU", "Port Melbourne"): ("VIC", "Melbourne", -37.84, 144.94),
    ("BR", "Osasco"): ("SP", "Osasco", -23.53, -46.79),
    ("CA", "Toronto"): ("ON", "Toronto", 43.65, -79.38),
    ("CL", "Santiago"): ("RM", "Santiago", -33.45, -70.67),
    ("DE", "Frankfurt"): ("HE", "Frankfurt am Main", 50.11, 8.68),
    ("ES", "Madrid"): ("MD", "Madrid", 40.42, -3.70),
    ("FR", "Aubervilliers"): ("IDF", "Aubervilliers", 48.91, 2.38),
    ("GB", "London"): ("ENG", "Canary Wharf", 51.51, -0.02),
    ("GB", "Swinton"): ("ENG", "Manchester", 53.51, -2.34),
    ("IL", "Rosh HaAyin"): ("TA", "Tel Aviv", 32.10, 34.96),
    ("IN", "Bangalore"): ("KA", "Bengaluru", 12.97, 77.59),
    ("IN", "Mumbai"): ("MH", "Mumbai", 19.08, 72.88),
    ("IN", "Noida"): ("DL", "Delhi", 28.57, 77.32),
    ("IT", "Milan"): ("25", "Milan", 45.46, 9.19),
    ("JP", "Osaka"): ("27", "Osaka", 34.69, 135.50),
    ("JP", "Shinagawa-Ku"): ("13", "Tokyo", 35.61, 139.74),
    ("KR", "Seoul"): ("11", "Seoul", 37.57, 126.98),
    ("MX", "Santiago De Queretaro"): ("QUE", "Querétaro", 20.59, -100.39),
    ("NL", "Amsterdam"): ("NH", "Amsterdam", 52.37, 4.90),
    ("PL", "Warsaw"): ("14", "Warsaw", 52.23, 21.01),
    ("SE", "Spanga"): ("AB", "Stockholm", 59.38, 17.90),
    ("SG", "Singapore"): ("", "Singapore", 1.32, 103.70),
    ("US", "Atlanta"): ("GA", "Atlanta", 33.75, -84.39),
    ("US", "Dallas"): ("TX", "Dallas", 32.78, -96.80),
    ("US", "Eagan"): ("MN", "Eagan", 44.80, -93.17),
    ("US", "Elk Grove Village"): ("IL", "Elk Grove Village", 42.00, -87.97),
    ("US", "Honolulu"): ("HI", "Honolulu", 21.31, -157.86),
    ("US", "Kansas City"): ("MO", "Kansas City", 39.10, -94.58),
    ("US", "Kent"): ("WA", "Kent", 47.38, -122.23),
    ("US", "Los Angeles"): ("CA", "Los Angeles", 34.05, -118.24),
    ("US", "Maryland Heights"): ("MO", "Maryland Heights", 38.71, -90.43),
    ("US", "Miami"): ("FL", "Miami", 25.76, -80.19),
    ("US", "Piscataway"): ("NJ", "Piscataway", 40.55, -74.46),
    ("US", "Santa Clara"): ("CA", "Santa Clara", 37.35, -121.95),
    ("US", "Springfield"): ("OH", "Springfield", 39.92, -83.81),
    ("ZA", "Isando Gauteng"): ("GP", "Isando", -26.14, 28.20),
}

# The city names match the public lists, so ranges from both sources share one
# place on the map even where the building is in a nearby town.
_GOOGLE_PLACES = {
    "africa-south1": ("ZA", "GP", "Johannesburg", -26.20, 28.05),
    "asia-east1": ("TW", "CHA", "Changhua", 24.08, 120.54),
    "asia-east2": ("HK", "", "Hong Kong", 22.32, 114.17),
    "asia-northeast1": ("JP", "13", "Tokyo", 35.68, 139.69),
    "asia-northeast2": ("JP", "27", "Osaka", 34.69, 135.50),
    "asia-northeast3": ("KR", "11", "Seoul", 37.57, 126.98),
    "asia-south1": ("IN", "MH", "Mumbai", 19.08, 72.88),
    "asia-south2": ("IN", "DL", "Delhi", 28.61, 77.21),
    "asia-southeast1": ("SG", "", "Singapore", 1.32, 103.70),
    "asia-southeast2": ("ID", "JK", "Jakarta", -6.21, 106.85),
    "asia-southeast3": ("TH", "10", "Bangkok", 13.76, 100.50),
    "australia-southeast1": ("AU", "NSW", "Sydney", -33.87, 151.21),
    "australia-southeast2": ("AU", "VIC", "Melbourne", -37.81, 144.96),
    "europe-central2": ("PL", "14", "Warsaw", 52.23, 21.01),
    "europe-north1": ("FI", "02", "Lappeenranta", 61.06, 28.19),
    "europe-north2": ("SE", "AB", "Stockholm", 59.33, 18.07),
    "europe-southwest1": ("ES", "MD", "Madrid", 40.42, -3.70),
    "europe-west1": ("BE", "BRU", "Brussels", 50.85, 4.35),
    "europe-west10": ("DE", "BE", "Berlin", 52.52, 13.40),
    "europe-west12": ("IT", "21", "Turin", 45.07, 7.69),
    "europe-west2": ("GB", "ENG", "London", 51.51, -0.13),
    "europe-west3": ("DE", "HE", "Frankfurt am Main", 50.11, 8.68),
    "europe-west4": ("NL", "GR", "Eemshaven", 53.44, 6.83),
    "europe-west6": ("CH", "ZH", "Zurich", 47.38, 8.54),
    "europe-west8": ("IT", "25", "Milan", 45.46, 9.19),
    "europe-west9": ("FR", "IDF", "Paris", 48.86, 2.35),
    "me-central1": ("QA", "DA", "Doha", 25.29, 51.53),
    "me-central2": ("SA", "04", "Dammam", 26.42, 50.09),
    "me-west1": ("IL", "TA", "Tel Aviv", 32.09, 34.78),
    "northamerica-northeast1": ("CA", "QC", "Montréal", 45.50, -73.57),
    "northamerica-northeast2": ("CA", "ON", "Toronto", 43.65, -79.38),
    "northamerica-south1": ("MX", "QUE", "Querétaro", 20.59, -100.39),
    "southamerica-east1": ("BR", "SP", "São Paulo", -23.55, -46.63),
    "southamerica-west1": ("CL", "RM", "Santiago", -33.45, -70.67),
    "us-central1": ("US", "IA", "Council Bluffs", 41.26, -95.86),
    "us-east1": ("US", "SC", "North Charleston", 32.85, -79.97),
    "us-east4": ("US", "VA", "Ashburn", 39.04, -77.49),
    "us-east5": ("US", "OH", "Columbus", 39.96, -83.00),
    "us-south1": ("US", "TX", "Dallas", 32.78, -96.80),
    "us-west1": ("US", "OR", "The Dalles", 45.59, -121.18),
    "us-west2": ("US", "CA", "Los Angeles", 34.05, -118.24),
    "us-west3": ("US", "UT", "Salt Lake City", 40.76, -111.89),
    "us-west4": ("US", "NV", "Las Vegas", 36.17, -115.14),
}

_REGION_NAMES = {("TW", "CHA"): "Changhua", ("TH", "10"): "Bangkok"}


def _record(cidr: str, provider: str, place: tuple | None) -> RangeRecord | None:
    """Build a range; without a place only its host is known."""
    try:
        net = ipaddress.ip_network(cidr)
    except ValueError:
        return None
    if net.version != 4:
        return None
    country, code, city, lat, lon = place or ("", "", "", None, None)
    region = _REGION_NAMES.get((country, code)) or canonical(country, code)[1]
    row = {"country_code": country, "region_code": code, "city": city}
    return RangeRecord(
        cidr=str(net),
        city=city,
        region=region,
        region_code=code,
        country=COUNTRIES.get(country, country),
        country_code=country,
        lat=lat,
        lon=lon,
        is_service=False,
        cluster=cluster_key(row),
        region_key=region_key(row) if country else "XX",
        source="host",
        asn=ASNS[provider],
        provider=provider,
    )


def parse_vultr(payload: dict) -> list[RangeRecord]:
    out = []
    for row in payload.get("subnets", []):
        country = str(row.get("alpha2code") or "").upper()
        city = str(row.get("city") or "").strip()
        known = _VULTR_PLACES.get((country, city)) or _VULTR_PLACES.get(
            (country, city.title())
        )
        out.append(
            _record(
                str(row.get("ip_prefix") or ""), VULTR, (country, *known) if known else None
            )
        )
    return [rec for rec in out if rec]


def parse_google(payload: dict) -> list[RangeRecord]:
    return [
        rec
        for rec in (
            _record(row["ipv4Prefix"], GOOGLE, _GOOGLE_PLACES.get(row.get("scope")))
            for row in payload.get("prefixes", [])
            if row.get("ipv4Prefix")
        )
        if rec
    ]


_PARSERS = {VULTR: parse_vultr, GOOGLE: parse_google}


def _download(url: str) -> dict:
    with requests.get(url, timeout=TIMEOUT_S, stream=True) as response:
        response.raise_for_status()
        body = b""
        for chunk in response.iter_content(64 * 1024):
            body += chunk
            if len(body) > MAX_BYTES:
                raise ValueError("source is larger than expected")
    data = json.loads(body)
    if not isinstance(data, dict):
        raise ValueError("unexpected format")
    return data


class HostRanges:
    """The published ranges, cached on disk so a launch never waits for them."""

    def __init__(self, folder: Path) -> None:
        self.path = folder / CACHE_NAME
        self._payloads: dict[str, dict] = {}
        self.fetched_at = 0.0
        self._load()

    def _load(self) -> None:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            self.fetched_at = float(data["fetched_at"])
            self._payloads = {
                name: payload
                for name, payload in data["payloads"].items()
                if name in _PARSERS and isinstance(payload, dict)
            }
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            self.fetched_at = 0.0
            self._payloads = {}

    def stale(self, now: float | None = None) -> bool:
        now = time.time() if now is None else now
        return (
            len(self._payloads) < len(SOURCES)
            or not 0 <= now - self.fetched_at < MAX_AGE_S
        )

    def records(self) -> list[RangeRecord]:
        out: list[RangeRecord] = []
        for name, payload in self._payloads.items():
            try:
                out += _PARSERS[name](payload)
            except (TypeError, ValueError, KeyError, AttributeError) as exc:
                log.warning("%s ranges are unreadable: %s", name, exc)
        return out

    def refresh(self) -> list[dict]:
        """Download both lists. A source that fails keeps its previous copy."""
        report = []
        fetched = False
        for source in SOURCES:
            name = source["name"]
            entry = {"name": name, "home": source["home"], "ok": False, "detail": ""}
            try:
                payload = _download(source["url"])
                count = len(_PARSERS[name](payload))
                if not count:
                    raise ValueError("no ranges found")
                self._payloads[name] = payload
                entry.update(ok=True, detail=f"{count:,} ranges")
                fetched = True
            except Exception as exc:  # one dead source must not stop the other
                entry["detail"] = str(exc)[:180]
                log.warning("%s ranges not updated: %s", name, exc)
            report.append(entry)
        if fetched:
            self.fetched_at = time.time()
            temp = self.path.with_suffix(".tmp")
            temp.write_text(
                json.dumps({"fetched_at": self.fetched_at, "payloads": self._payloads}),
                encoding="utf-8",
            )
            temp.replace(self.path)
        return report
