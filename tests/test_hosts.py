import json

import pytest

from cod_region_filter import hosts
from cod_region_filter.catalog import Catalog

VULTR = {
    "subnets": [
        {"ip_prefix": "45.76.0.0/20", "alpha2code": "US", "region": "US-NJ", "city": "Piscataway"},
        {"ip_prefix": "45.77.0.0/20", "alpha2code": "FR", "region": "FR-93", "city": "AUBERVILLIERS"},
        {"ip_prefix": "45.78.0.0/20", "alpha2code": "NO", "region": "NO-03", "city": "Oslo"},
        {"ip_prefix": "2001:19f0::/38", "alpha2code": "US", "region": "US-NJ", "city": "Piscataway"},
    ]
}
GOOGLE = {
    "prefixes": [
        {"ipv4Prefix": "35.186.160.0/19", "scope": "us-east4"},
        {"ipv4Prefix": "34.0.0.0/20", "scope": "global"},
        {"ipv6Prefix": "2600:1900::/35", "scope": "us-east4"},
    ]
}


@pytest.fixture
def records():
    return hosts.parse_vultr(VULTR) + hosts.parse_google(GOOGLE)


def test_feeds_become_located_ranges(records):
    by_cidr = {rec.cidr: rec for rec in records}
    assert by_cidr["45.76.0.0/20"].region_key == "US-NJ"
    assert by_cidr["45.77.0.0/20"].region_key == "FR-IDF"
    assert by_cidr["35.186.160.0/19"].region_key == "US-VA"
    assert by_cidr["35.186.160.0/19"].city == "Ashburn"
    assert not by_cidr["45.78.0.0/20"].located
    assert not by_cidr["34.0.0.0/20"].located
    assert by_cidr["34.0.0.0/20"].provider == "Google Cloud"
    assert len(by_cidr) == 5


def test_failed_source_keeps_the_previous_copy(tmp_path, monkeypatch):
    answers = {"geofeed": VULTR, "gstatic": GOOGLE}

    def download(url):
        for key, value in answers.items():
            if key in url:
                if value is None:
                    raise OSError("offline")
                return value

    monkeypatch.setattr(hosts, "_download", download)
    ranges = hosts.HostRanges(tmp_path)
    assert ranges.stale()
    assert all(entry["ok"] for entry in ranges.refresh())
    assert not ranges.stale()

    answers["geofeed"] = None
    report = ranges.refresh()
    assert [entry["ok"] for entry in report] == [False, True]
    again = hosts.HostRanges(tmp_path)
    assert len(again.records()) == 5
    assert again.stale(now=again.fetched_at + hosts.MAX_AGE_S + 1)


def test_damaged_cache_is_ignored(tmp_path):
    (tmp_path / hosts.CACHE_NAME).write_text(json.dumps([1, 2]), encoding="utf-8")
    ranges = hosts.HostRanges(tmp_path)
    assert ranges.records() == []
    assert ranges.stale()


def test_catalog_uses_host_ranges(tmp_path, records):
    catalog = Catalog(tmp_path / "catalog.db")
    catalog.import_geo(
        [
            {
                "cidr": "35.186.161.0/24",
                "city": "Baltimore",
                "region": "Maryland",
                "region_code": "MD",
                "country": "United States",
                "country_code": "US",
                "lat": 38.9,
                "lon": -77.0,
            }
        ],
        "community_geo",
        0.55,
    )
    moved = catalog.set_hosts(records)
    assert dict(moved) == {("US-MD", "US-VA"): 1}
    assert catalog.region_keys() == {"US-VA"}

    # Known before any traffic, and still known once the range is stored.
    assert catalog.index().find("45.76.3.3").region_key == "US-NJ"
    catalog.observe("45.76.3.3", 100)
    catalog.flush()
    assert catalog.index().find("45.76.3.3").cidr == "45.76.3.0/24"
    assert catalog.index().find("45.76.3.3").city == "Piscataway"
    assert catalog.unlocated_observed() == []

    # A lookup cannot move a server the host itself has placed.
    catalog.resolve_location(
        "45.76.3.0/24",
        {"status": "success", "city": "Chicago", "region": "IL", "countryCode": "US",
         "country": "United States", "lat": 41.9, "lon": -87.6},
    )
    assert catalog.index().find("45.76.3.3").region_key == "US-NJ"
    catalog.close()


def test_servers_labelled_washington_dc_count_as_virginia(tmp_path):
    catalog = Catalog(tmp_path / "catalog.db")
    catalog.observe("20.121.39.35", 100)
    catalog.flush()
    catalog.resolve_location(
        "20.121.39.0/24",
        {"status": "success", "city": "Washington", "region": "DC", "countryCode": "US",
         "regionName": "District of Columbia", "country": "United States",
         "lat": 38.9, "lon": -77.04},
    )
    found = catalog.index().find("20.121.39.35")
    assert (found.city, found.region_key) == ("Ashburn", "US-VA")
    catalog.close()
