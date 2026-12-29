import http.client
import urllib.error

import pytest

from cod_region_filter import geo
from cod_region_filter.geo import GeoWorker, _normalise


def test_normalise_maps_ipwho_fields_to_catalog_keys():
    data = {
        "success": True,
        "country": "United States",
        "country_code": "US",
        "region": "Wyoming",
        "region_code": "WY",
        "city": "Cheyenne",
        "latitude": 41.14,
        "longitude": -104.82,
        "connection": {"asn": 8075, "org": "Microsoft Corporation", "isp": "Microsoft"},
    }
    result = _normalise(data)
    assert result["status"] == "success"
    assert result["regionName"] == "Wyoming"
    assert result["region"] == "WY"
    assert result["countryCode"] == "US"
    assert result["lat"] == 41.14
    assert result["lon"] == -104.82
    assert result["provider"] == "Microsoft Corporation"
    assert result["asn"] == 8075


def test_normalise_rejects_unsuccessful_lookup():
    assert _normalise({"success": False, "message": "Reserved range"}) is None


def test_each_result_is_applied_at_once_and_failures_are_retried():
    applied = []
    answers = {"1.0.0.0/24": {"city": "Sydney"}, "2.0.0.0/24": None, "3.0.0.0/24": {"city": ""}}
    worker = GeoWorker(lambda cidr, result: applied.append(cidr), fetch=answers.get)
    worker.submit(list(answers), now=0.0)
    assert list(worker._queue) == list(answers)
    for cidr in answers:
        worker._queue.popleft()
        worker.locate(cidr, now=0.0)
    assert applied == ["1.0.0.0/24", "3.0.0.0/24"]

    worker.submit(["2.0.0.0/24", "3.0.0.0/24"], now=geo.RETRY_S - 1)
    assert not worker._queue
    worker.submit(["2.0.0.0/24", "3.0.0.0/24"], now=geo.RETRY_S)
    assert list(worker._queue) == ["2.0.0.0/24"]
    worker.locate(worker._queue.popleft(), now=geo.RETRY_S)
    worker.submit(["2.0.0.0/24"], now=geo.RETRY_S * 2.5)
    assert not worker._queue


def test_newest_range_goes_first():
    worker = GeoWorker(lambda *_: None, fetch=lambda _: None)
    worker.submit(["1.0.0.0/24", "2.0.0.0/24"])
    worker.submit(["3.0.0.0/24", "1.0.0.0/24"])
    assert list(worker._queue) == ["3.0.0.0/24", "1.0.0.0/24", "2.0.0.0/24"]


@pytest.mark.parametrize(
    "error",
    [urllib.error.URLError("offline"), http.client.IncompleteRead(b""), AttributeError("get")],
)
def test_lookup_errors_do_not_escape(error):
    def fail(_):
        raise error

    assert GeoWorker(lambda *_: None, fetch=fail).locate("1.0.0.0/24") is False
