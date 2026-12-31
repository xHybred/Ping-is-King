import pytest


@pytest.fixture
def state(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    monkeypatch.setenv("APPDATA", str(tmp_path / "roaming"))
    from cod_region_filter import state as state_mod

    monkeypatch.setattr(state_mod.services, "resolve_services", lambda: ["20.1.2.3"])
    app = state_mod.AppState()
    app._pin_services()
    try:
        yield app
    finally:
        app.shutdown()


def _match(ip: str, cidr: str) -> dict:
    return {
        "remote_ip": ip,
        "cidr": cidr,
        "city": "Cheyenne",
        "region": "Wyoming",
        "country": "United States",
        "started_at": "2026-10-30T05:00:00+00:00",
        "ended_at": "2026-10-30T05:10:00+00:00",
        "duration_s": 600,
        "bytes": 1000,
        "rtt_ms": 53.0,
        "allowed": True,
        "reason": "Allowed by region",
    }


def test_service_endpoint_cannot_be_blocked(state):
    result = state.block_server("20.1.2.3")
    assert result["ok"] is False
    assert "can't be blocked" in result["error"]


def test_match_server_can_be_blocked_and_unblocked(state):
    blocked = state.block_server("45.63.1.10")
    assert blocked["ok"] is True
    assert blocked["cidr"] == "45.63.1.0/24"
    assert state.policy_engine.policy.deny.cidrs == ["45.63.1.0/24"]

    cleared = state.block_server("45.63.1.10", False)
    assert cleared["ok"] is True
    assert state.policy_engine.policy.deny.cidrs == []


@pytest.fixture
def requests(state, monkeypatch):
    from cod_region_filter import state as state_mod

    calls = []
    state.elevated = True
    monkeypatch.setattr(state_mod.firewall_mod, "available", lambda: True)
    monkeypatch.setattr(
        state.firewall, "request", lambda exes, plan: calls.append((list(exes), plan))
    )
    return calls


def _hits(nets, ip):
    import ipaddress

    address = int(ipaddress.ip_address(ip))
    return any(address & mask == net for net, mask in nets)


def test_blocking_waits_for_a_known_game_path(state, requests, monkeypatch):
    monkeypatch.setattr(state.capture, "exe_paths", lambda: ())
    state._sync_firewall()
    assert requests == []

    state.config["game_exes"] = ["C:\\game\\cod.exe"]
    state._sync_firewall()
    assert requests[-1][0] == ["C:\\game\\cod.exe"]

    monkeypatch.setattr(state.capture, "exe_paths", lambda: ("D:\\new\\cod.exe",))
    state._sync_firewall()
    assert requests[-1][0] == ["D:\\new\\cod.exe", "C:\\game\\cod.exe"]
    assert state.config["game_exes"] == requests[-1][0]


def test_manual_deny_applies_to_every_port_and_never_to_services(state):
    assert state.block_server("45.63.1.10")["ok"] is True
    plan = state._block_plan()
    assert _hits(plan.deny, "45.63.1.10")
    assert not _hits(plan.block, "45.63.1.10")
    assert _hits(plan.service, "20.1.2.3")


def _hosted(state):
    from cod_region_filter import hosts

    state.catalog.set_hosts(
        hosts.parse_vultr(
            {
                "subnets": [
                    {"ip_prefix": "198.18.0.0/20", "alpha2code": "US", "city": "Piscataway"},
                    {"ip_prefix": "198.18.16.0/20", "alpha2code": "DE", "city": "Frankfurt"},
                ]
            }
        )
    )
    state.refresh_catalog()


def test_whole_datacenters_outside_the_rules_are_blocked_ahead_of_time(state):
    _hosted(state)
    state.update_policy(lambda p: setattr(p, "mode", "allowlist"))
    state.set_regions(["US-NJ"], True)
    plan = state._block_plan()
    assert _hits(plan.block, "198.18.17.1")
    assert not _hits(plan.block, "198.18.1.1")

    state.set_regions(["US-NJ"], False)
    state.set_regions(["DE-Hesse"], True)
    plan = state._block_plan()
    assert _hits(plan.block, "198.18.1.1")
    assert not _hits(plan.block, "198.18.17.1")


def test_radius_reaches_datacenters_without_catalogued_servers(state):
    _hosted(state)
    state.update_policy(lambda p: setattr(p, "mode", "allowlist"))
    state.set_home(40.7, -74.0)
    state.set_radius(100)
    plan = state._block_plan()
    assert not _hits(plan.block, "198.18.1.1")
    assert _hits(plan.block, "198.18.17.1")


def test_denied_region_is_blocked_on_lobby_ports_too(state):
    _hosted(state)
    state.set_region_blocked("DE-HE", True)
    plan = state._block_plan()
    assert _hits(plan.deny, "198.18.17.1")
    assert not _hits(plan.deny, "198.18.1.1")


def test_unlocated_session_is_blocked_until_it_is_located(state, requests):
    state.config["game_exes"] = ["C:\\game\\cod.exe"]
    state.update_policy(lambda p: setattr(p, "mode", "allowlist"))
    state.set_regions(["US-VA"], True)
    state.set_unknown("deny")
    state.set_soft_mode(False, 45)
    state.engine.set_filtering(True)
    state._guard_wake.clear()
    for i in range(20):
        state.engine.observe("198.18.9.9", 30000, "outbound", 200, now=1000.0 + i * 0.1)
    assert state._guard_wake.is_set()
    state._sync_firewall()
    assert _hits(requests[-1][1].live, "198.18.9.9")

    state.catalog.flush()
    state._on_geo(
        "198.18.9.0/24",
        {"status": "success", "city": "Ashburn", "region": "VA", "regionName": "Virginia",
         "countryCode": "US", "country": "United States", "lat": 39.0, "lon": -77.5},
    )
    state._sync_firewall()
    plan = requests[-1][1]
    assert not _hits(plan.live, "198.18.9.9")
    assert not _hits(plan.block, "198.18.9.9")


def test_rules_follow_a_region_that_was_mislabelled(state):
    from cod_region_filter import hosts

    state.catalog.reset()
    state.catalog.import_geo(
        [{"cidr": "35.186.161.0/24", "city": "Baltimore", "region_code": "MD",
          "country_code": "US", "lat": 38.9, "lon": -77.0}],
        "community_geo",
        0.55,
    )
    state.set_regions(["US-MD", "US-OH"], True)
    feed = {"prefixes": [{"ipv4Prefix": "35.186.160.0/19", "scope": "us-east4"}]}
    state.hosts.records = lambda: hosts.parse_google(feed)
    state._apply_hosts()
    assert state.policy_engine.policy.allow.regions == ["US-OH", "US-VA"]


def _add_provider_ranges(state):
    state.catalog.import_geo(
        [
            {
                "cidr": "198.18.0.0/24",
                "city": "Ashburn",
                "region": "Virginia",
                "region_code": "VA",
                "country": "United States",
                "country_code": "US",
                "lat": 39.0438,
                "lon": -77.4874,
                "asn": "AS8075",
                "provider": "Microsoft Corporation",
            },
            {
                "cidr": "198.18.1.0/24",
                "city": "Ashburn",
                "region": "Virginia",
                "region_code": "VA",
                "country": "United States",
                "country_code": "US",
                "lat": 39.0438,
                "lon": -77.4874,
                "asn": "AS20473",
                "provider": "The Constant Company",
            },
        ],
        "test",
        0.9,
    )
    state.update_policy(lambda p: setattr(p, "mode", "allowlist"))
    state.set_regions(["US-VA"], True)
    state.refresh_catalog()


def test_provider_block_reaches_the_firewall(state):
    _add_provider_ranges(state)
    state.set_provider_rule("Microsoft Azure", "deny")

    plan = state._block_plan()

    assert _hits(plan.block, "198.18.0.1")
    assert not _hits(plan.block, "198.18.1.1")


def test_provider_allow_only_blocks_other_providers(state):
    _add_provider_ranges(state)
    state.set_provider_rule("Vultr", "allow")

    plan = state._block_plan()

    assert _hits(plan.block, "198.18.0.1")
    assert not _hits(plan.block, "198.18.1.1")


def test_recommended_policy_denies_unclassified_endpoints(state):
    state.set_home(40.6171, -80.587)
    result = state.apply_recommended(40)
    assert result["ok"] is True
    assert state.policy_engine.policy.mode == "allowlist"
    assert state.policy_engine.policy.unknown == "deny"
    assert state.policy_engine.policy.allow.regions


def test_export_policy_writes_yaml_and_respects_streamer(state, tmp_path, monkeypatch):
    from pathlib import Path

    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    (tmp_path / "Documents").mkdir()

    exported = state.export_policy()
    assert exported["ok"] is True
    text = Path(exported["path"]).read_text(encoding="utf-8")
    assert "allow:" in text

    state.set_setting("streamer_mode", True)
    blocked = state.export_policy()
    assert blocked["ok"] is False
    assert "streamer" in blocked["error"].lower()


def test_export_discovered_only_includes_observed(state, tmp_path, monkeypatch):
    import json
    from pathlib import Path

    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    (tmp_path / "Documents").mkdir()
    state.catalog.observe("45.63.9.9", 1200, 30.0)
    state.catalog.flush()

    exported = state.export_discovered()
    assert exported["ok"] is True
    payload = json.loads(Path(exported["path"]).read_text(encoding="utf-8"))
    assert payload["format"] == "cod-ping-king-discovered"
    assert payload["count"] == len(payload["ranges"]) == 1
    assert payload["ranges"][0]["cidr"] == "45.63.9.0/24"

    state.set_setting("streamer_mode", True)
    blocked = state.export_discovered()
    assert blocked["ok"] is False
    assert "streamer" in blocked["error"].lower()


def test_service_matches_are_not_listed(state):
    state.catalog.record_match(_match("20.1.2.3", "20.1.2.0/24"))
    assert state.matches_payload() == []


def test_streamer_mode_hides_identifying_details(state):
    from cod_region_filter.api import Api

    state.set_home(40.6171, -80.587)
    state.catalog.record_match(_match("45.63.1.10", "45.63.1.0/24"))
    state.set_setting("streamer_mode", True)
    base = 1000.0
    for i in range(80):
        state.engine.observe("45.63.1.10", 30000, "outbound", 200, now=base + i * 0.1)
    state.engine.tick(base + 8.0)

    boot = Api(state).bootstrap()
    assert boot["streamer"] is True
    assert boot["state"]["current"]["remote_ip"] == "Hidden"
    assert boot["state"]["current"]["cidr"] == "Hidden range"
    assert boot["policy_text"] == ""
    assert boot["policy_home"]["hidden"] is True
    assert boot["policy_home"]["lat"] is None
    assert boot["paths"]["policy"].startswith("%APPDATA%")
    assert boot["matches"][0]["remote_ip"] == "Hidden"
    assert boot["matches"][0]["cidr"] == "Hidden range"
    listed = Api(state).get_servers()["rows"]
    assert listed
    assert all(server["cidr"] == "Hidden range" for server in listed)

    state.set_setting("streamer_mode", False)
    visible = Api(state).bootstrap()
    assert visible["policy_text"] != ""
    assert visible["policy_home"]["lat"] == pytest.approx(40.6171)
    assert visible["matches"][0]["cidr"] == "45.63.1.0/24"


def test_pausing_filtering_lifts_every_block(state, requests):
    state.config["game_exes"] = ["C:\\game\\cod.exe"]
    state.engine.set_filtering(True)
    state._guard_wake.clear()

    state.set_setting("filtering", False)
    assert state._guard_wake.is_set()
    state._sync_firewall()

    assert requests[-1][0] == []
    assert requests[-1][1].blocked == 0
    assert state.engine.filtering is False


def test_installer_failure_code_is_reported(state, monkeypatch):
    from cod_region_filter import state as state_mod

    monkeypatch.setattr(state_mod.updates, "read_result", lambda: {"exit_code": 5})

    state._read_update_result()

    assert "code 5" in state._update_payload()["error"]


def test_theme_names_accept_legacy_values(state):
    assert state.set_theme("dark-coffee")["ok"] is True
    assert state.config["theme"] == "ember"
    assert state.set_theme("onyx")["ok"] is True
    assert state.config["theme"] == "onyx"
    assert state.set_theme("dark")["ok"] is False


def test_provider_rule_moves_between_lists_and_normalises(state):
    assert state.set_provider_rule("AS20473", "allow")["ok"] is True
    assert state.policy_engine.policy.allow.providers == ["Vultr"]
    assert state.set_provider_rule("Vultr", "deny")["ok"] is True
    assert state.policy_engine.policy.allow.providers == []
    assert state.policy_engine.policy.deny.providers == ["Vultr"]
    assert state.set_provider_rule("Vultr", "none")["ok"] is True
    assert state.policy_engine.policy.deny.providers == []
    assert state.set_provider_rule("Vultr", "bogus")["ok"] is False


def test_blocked_range_without_a_city_is_looked_up(state, monkeypatch):
    state.catalog.import_geo(
        [{"cidr": "198.18.40.0/24", "city": "", "region_code": "WA", "country_code": "US"}],
        "community_geo",
        0.55,
    )
    asked = []
    monkeypatch.setattr(state.geo, "submit", asked.extend)
    state._on_drop("198.18.40.7", 30000)
    state._queue_geo()
    assert "198.18.40.0/24" in asked


def test_failed_blocking_is_not_reported_as_blocked(state, requests):
    state.config["game_exes"] = ["C:\\game\\cod.exe"]
    _hosted(state)
    state.set_region_blocked("DE-HE", True)
    state.engine.set_filtering(True)
    state._sync_firewall()
    for i in range(50):
        state.engine.observe("198.18.17.1", 30000, "outbound", 200, now=1000.0 + i * 0.02)
    assert state.engine.state()["denied_packets"] == 0


def test_server_list_searches_the_whole_catalog(state):
    everything = state.servers_payload(limit=5)
    assert len(everything["rows"]) == 5
    assert everything["total"] == state.catalog.stats()["ranges"]

    found = state.servers_payload("dallas", limit=5)
    assert 0 < found["total"] < everything["total"]
    assert all(row["city"] == "Dallas" for row in found["rows"])


def test_server_list_filters_by_verdict_and_sorts(state):
    state.update_policy(lambda p: setattr(p, "mode", "allowlist"))
    state.set_regions(["US-TX"], True)
    allowed = state.servers_payload(show="allowed")
    blocked = state.servers_payload(show="blocked")
    assert allowed["rows"] and all(row["allowed"] for row in allowed["rows"])
    assert blocked["rows"] and not any(row["allowed"] for row in blocked["rows"])
    assert allowed["total"] + blocked["total"] == state.servers_payload()["total"]

    cities = [r["city"] for r in state.servers_payload(sort="city", descending=False)["rows"]]
    assert cities == sorted(cities)


def test_filtering_changes_are_announced(state):
    seen = []
    state.on_filtering = seen.append
    state.set_setting("filtering", False)
    state.set_setting("filtering", True)
    assert seen == [False, True]


def _region(state, key):
    return next(r for r in state.regions_payload() if r["key"] == key)


def test_region_list_agrees_with_the_blocked_servers(state):
    assert state.policy_engine.policy.mode == "blocklist"
    state.set_regions_blocked(["US-TX"], True)
    assert _region(state, "US-TX")["permitted"] is False
    state.set_regions_blocked(["US-TX"], False)
    assert _region(state, "US-TX")["permitted"] is True


def test_allowing_a_region_lifts_its_block(state):
    state.update_policy(lambda p: setattr(p, "mode", "allowlist"))
    state.set_region_blocked("US-TX", True)
    assert _region(state, "US-TX")["allowed"] is False
    state.set_regions(["US-TX"], True)
    row = _region(state, "US-TX")
    assert row["allowed"] and row["permitted"] and not row["blocked"]
    assert state.servers_payload("dallas", show="blocked")["total"] == 0


def test_server_list_searches_and_sorts_by_the_company_shown(state):
    everything = state.servers_payload(sort="provider", descending=False, limit=100_000)["rows"]
    amazon = [r for r in everything if r["provider"] == "Amazon Web Services"]
    assert amazon and state.servers_payload("amazon")["total"] >= len(amazon)
    order = list(dict.fromkeys(r["provider"] for r in everything))
    assert len(order) == len({r["provider"] for r in everything})

    first = state.servers_payload(sort="cidr", descending=False)["rows"]
    numbers = [tuple(int(n) for n in r["cidr"].split("/")[0].split(".")) for r in first]
    assert numbers == sorted(numbers)


def test_resetting_the_catalog_keeps_the_bundled_ranges(state):
    before = state.catalog.stats()["ranges"]
    state.reset_catalog()
    assert state.catalog.stats()["ranges"] == before
    assert state.regions_payload()


def test_status_names_the_game_either_way(state):
    state._game_cache = {"pid": 1, "name": "cod.exe"}
    state._game_checked_at = float("inf")
    assert state.status()["game"] == "cod.exe"
    state._game_cache = None
    assert state.status()["game"] == ""


@pytest.mark.parametrize(
    ("config", "expected"),
    [
        (None, False),
        ({}, True),
        ({"last_version": "2.1.0"}, True),
        ({"last_version": "2.2.0"}, False),
        ({"last_version": "9.0.0"}, False),
    ],
)
def test_update_is_reported_once_and_never_on_a_fresh_install(
    tmp_path, monkeypatch, config, expected
):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    monkeypatch.setenv("APPDATA", str(tmp_path / "roaming"))
    from cod_region_filter import paths, state as state_mod

    monkeypatch.setattr(state_mod, "APP_VERSION", "2.2.0")
    if config is not None:
        state_mod._write_json(paths.config_path(), config)

    app = state_mod.AppState()
    try:
        assert app.just_updated is expected
        app.seen_update()
    finally:
        app.shutdown()

    again = state_mod.AppState()
    try:
        assert again.just_updated is False
        assert again.config["last_version"] == "2.2.0"
    finally:
        again.shutdown()


def test_update_is_not_reported_when_the_config_cannot_be_saved(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    monkeypatch.setenv("APPDATA", str(tmp_path / "roaming"))
    from cod_region_filter import paths, state as state_mod

    state_mod._write_json(paths.config_path(), {"last_version": "0.0.1"})

    def refuse(path, data):
        raise PermissionError(path)

    monkeypatch.setattr(state_mod, "_write_json", refuse)
    app = state_mod.AppState()
    try:
        assert app.just_updated is False
    finally:
        app.shutdown()
