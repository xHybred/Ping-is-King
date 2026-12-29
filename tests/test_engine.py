from cod_region_filter.catalog import Catalog, cidr_for
from cod_region_filter.engine import MATCH_IDLE_END_S, MATCH_MIN_SECONDS, Engine
from cod_region_filter.policy import AllowSpec, DenySpec, Policy, PolicyEngine, SoftMode


def geo(city, region_code, lat, lon):
    return {
        "status": "success",
        "city": city,
        "regionName": city + " Metro",
        "region": region_code,
        "country": "United States",
        "countryCode": "US",
        "lat": lat,
        "lon": lon,
    }


def setup(tmp_path, policy=None):
    cat = Catalog(tmp_path / "catalog.db")
    for ip, g in [
        ("203.0.113.10", geo("Columbus", "OH", 39.96, -83.0)),
        ("198.51.100.10", geo("Los Angeles", "CA", 34.05, -118.24)),
    ]:
        cat.observe(ip, 100)
        cat.flush()
        cat.resolve_location(cidr_for(ip), g)
    policy = policy or Policy(allow=AllowSpec(regions=["US-OH"]))
    eng = Engine(cat, PolicyEngine(policy))
    eng.policy.set_clusters(cat.clusters())
    return cat, eng


def test_known_server_on_a_platform_port_can_be_the_match(tmp_path):
    cat, eng = setup(tmp_path)
    cat.record_match(
        {
            "remote_ip": "203.0.113.10",
            "cidr": "203.0.113.0/24",
            "city": "Columbus",
            "region": "Ohio",
            "country": "United States",
            "started_at": "2026-11-25T00:00:00+00:00",
            "ended_at": "2026-11-25T00:01:00+00:00",
            "duration_s": 60,
            "bytes": 1000,
            "rtt_ms": 20.0,
            "allowed": True,
            "reason": "Allowed by region",
        }
    )
    t = 1000.0
    for _ in range(50):
        eng.observe("203.0.113.10", 3074, "outbound", 200, now=t)
        t += 0.1
    eng.tick(t + 1.0)
    current = eng.current_match()
    assert current is not None
    assert current["remote_ip"] == "203.0.113.10"
    assert current["port"] == 3074
    cat.close()


def test_located_outside_allowlist_is_denied(tmp_path):
    cat, eng = setup(tmp_path, Policy(allow=AllowSpec(regions=["US-OH"])))
    verdict = eng.observe("198.51.100.10", 30000, "outbound", 200, now=1000.0)
    assert verdict["allow"] is False
    cat.close()


def test_unclassified_endpoint_waits_for_a_session(tmp_path):
    policy = Policy(allow=AllowSpec(regions=["US-OH"]), unknown="deny")
    cat, eng = setup(tmp_path, policy)
    t = 1000.0
    verdict = eng.observe("192.0.2.55", 30000, "outbound", 200, now=t)
    assert verdict["allow"] is True
    assert verdict["kind"] == "grace"
    for _ in range(5):
        t += 0.1
        eng.observe("192.0.2.55", 30000, "outbound", 200, now=t)
    verdict = eng.observe("192.0.2.55", 30000, "outbound", 200, now=t + 0.1)
    assert verdict["allow"] is True
    for _ in range(6):
        t += 0.1
        verdict = eng.observe("192.0.2.55", 30000, "outbound", 200, now=t)
    assert verdict["allow"] is False
    assert verdict["kind"] == "unknown"
    cat.close()


def test_located_endpoint_is_dropped_on_the_first_packet(tmp_path):
    cat, eng = setup(tmp_path)
    verdict = eng.observe("198.51.100.10", 30000, "outbound", 200, now=1000.0)
    assert verdict["allow"] is False
    assert verdict["kind"] == "allowlist"
    cat.close()


def test_idle_gap_restarts_the_search_guard(tmp_path):
    policy = Policy(
        allow=AllowSpec(regions=["US-OH"]),
        unknown="deny",
        soft_mode=SoftMode(enabled=True, relax_after_s=45),
    )
    cat, eng = setup(tmp_path, policy)
    eng._searching_since = 1000.0
    eng.observe("192.0.2.55", 30000, "outbound", 200, now=1000.0)
    verdict = eng.observe("192.0.2.55", 30000, "outbound", 200, now=1060.0)
    assert verdict["kind"] == "soft"
    assert eng.state()["soft_active"] is True
    verdict = eng.observe("192.0.2.55", 30000, "outbound", 200, now=1200.0)
    assert eng.state()["soft_active"] is False
    assert verdict["kind"] == "grace"
    cat.close()


def test_platform_port_traffic_is_never_dropped_while_idle(tmp_path):
    cat, eng = setup(tmp_path)
    verdict = eng.observe("198.51.100.10", 3074, "outbound", 60, now=1000.0)
    assert verdict == {"allow": True, "reason": "Platform traffic", "kind": "platform"}
    cat.close()


def test_busy_platform_flow_is_not_a_match_and_stays_allowed(tmp_path):
    policy = Policy(allow=AllowSpec(regions=["US-OH"]), unknown="deny")
    cat, eng = setup(tmp_path, policy)
    t = 1000.0
    for _ in range(40):
        verdict = eng.observe("198.51.100.10", 3074, "outbound", 200, now=t)
        t += 0.1
    assert verdict["kind"] == "platform"
    eng.tick(now=t)
    assert eng.current_match() is None
    cat.close()


def test_known_server_range_is_dropped_on_the_first_probe(tmp_path):
    cat = Catalog(tmp_path / "known.db")
    cat.import_geo(
        [
            {
                "cidr": "198.51.100.0/24",
                "city": "Los Angeles",
                "region": "California",
                "region_code": "CA",
                "country": "United States",
                "country_code": "US",
                "lat": 34.05,
                "lon": -118.24,
            }
        ],
        "community_geo",
        0.6,
    )
    eng = Engine(cat, PolicyEngine(Policy(allow=AllowSpec(regions=["US-OH"]))))
    eng.policy.set_clusters(cat.clusters())
    # Steering happens at the probe: a listed datacenter never answers, so the
    # game cannot select it and then get dropped out of a live match.
    verdict = eng.observe("198.51.100.10", 30000, "outbound", 60, now=1000.0)
    assert verdict["allow"] is False
    assert verdict["kind"] == "allowlist"
    cat.close()


def test_known_server_heartbeat_on_3074_is_control_traffic(tmp_path):
    cat = Catalog(tmp_path / "known3074.db")
    cat.import_geo(
        [
            {
                "cidr": "198.51.100.0/24",
                "city": "Los Angeles",
                "region": "California",
                "region_code": "CA",
                "country": "United States",
                "country_code": "US",
                "lat": 34.05,
                "lon": -118.24,
            }
        ],
        "community_geo",
        0.6,
    )
    eng = Engine(cat, PolicyEngine(Policy(allow=AllowSpec(regions=["US-OH"]))))
    eng.policy.set_clusters(cat.clusters())
    # The recurring 3074 blocks in support logs were one heartbeat a minute,
    # not a match. Dropping it just disturbs the lobby.
    verdict = eng.observe("198.51.100.10", 3074, "outbound", 60, now=1000.0)
    assert verdict == {"allow": True, "reason": "Platform traffic", "kind": "platform"}
    cat.close()


def test_explicit_deny_still_blocks_a_platform_port(tmp_path):
    policy = Policy(
        allow=AllowSpec(regions=["US-OH"]),
        deny=DenySpec(cidrs=["198.51.100.0/24"]),
    )
    cat, eng = setup(tmp_path, policy)
    # Recent matches writes this rule, so blocking a 3074 server still works.
    verdict = eng.observe("198.51.100.10", 3074, "outbound", 60, now=1000.0)
    assert verdict["allow"] is False
    assert verdict["kind"] == "deny"
    cat.close()


def test_provider_block_does_not_drop_relay_traffic(tmp_path):
    cat = Catalog(tmp_path / "relay.db")
    cat.import_geo(
        [
            {
                "cidr": "198.51.100.0/24",
                "city": "Los Angeles",
                "region": "California",
                "region_code": "CA",
                "country": "United States",
                "country_code": "US",
                "lat": 34.05,
                "lon": -118.24,
                "asn": "AS20473",
                "provider": "The Constant Company",
            }
        ],
        "community_geo",
        0.6,
    )
    policy = Policy(
        allow=AllowSpec(regions=["US-OH"]),
        deny=DenySpec(providers=["Vultr"]),
    )
    eng = Engine(cat, PolicyEngine(policy))
    eng.policy.set_clusters(cat.clusters())
    # Steam's datagram relays answer above 27050, and a host block must not
    # leave the game stuck on "Waiting for relay".
    relay = eng.observe("198.51.100.10", 27056, "outbound", 60, now=1000.0)
    assert relay == {"allow": True, "reason": "Platform traffic", "kind": "platform"}
    match = eng.observe("198.51.100.10", 30000, "outbound", 60, now=1000.0)
    assert match["allow"] is False
    assert match["kind"] == "provider"
    cat.close()


def test_explicit_deny_applies_immediately_in_safe_scope(tmp_path):
    policy = Policy(
        allow=AllowSpec(regions=["US-OH"]), deny=DenySpec(cidrs=["198.51.100.0/24"])
    )
    cat, eng = setup(tmp_path, policy)
    verdict = eng.observe("198.51.100.10", 30000, "outbound", 200, now=1000.0)
    assert verdict["allow"] is False
    assert verdict["kind"] == "deny"
    cat.close()


def test_denied_short_match_is_reported_as_cancelled(tmp_path):
    policy = Policy(
        allow=AllowSpec(regions=["US-OH"]), deny=DenySpec(cidrs=["198.51.100.0/24"])
    )
    cat, eng = setup(tmp_path, policy)
    t = 1000.0
    for _ in range(80):
        eng.observe("198.51.100.10", 30000, "outbound", 200, now=t)
        t += 0.1
    eng.tick(now=t)
    assert eng.current_match() is not None
    eng.tick(now=t + 16.0)
    state = eng.state()
    assert state["cancelled_total"] == 1
    assert state["last_cancelled"]["cidr"] == "198.51.100.0/24"
    assert state["last_cancelled"]["duration_s"] < 60
    cat.close()


def test_repeated_blocked_matches_raise_a_run_count(tmp_path):
    cat, eng = setup(tmp_path, Policy(allow=AllowSpec(regions=["US-OH"])))

    def finished(ip: str, allowed: bool) -> None:
        eng._record_finished(
            {
                "match": {
                    "remote_ip": ip,
                    "cidr": cidr_for(ip),
                    "city": "",
                    "region": "",
                    "country": "",
                    "started_at": "2026-11-12T17:00:00+00:00",
                    "ended_at": "2026-11-12T17:00:13+00:00",
                    "duration_s": 13,
                    "bytes": 1000,
                    "rtt_ms": 40,
                    "allowed": allowed,
                    "reason": "Allowed by region" if allowed else "Not in allowlist",
                },
                "port": 30000,
            }
        )

    for _ in range(3):
        finished("198.51.100.10", False)

    state = eng.state()
    assert state["blocked_run"] == 3
    assert state["blocked_info"]["city"] == "Los Angeles"
    assert state["blocked_info"]["region_key"] == "US-CA"

    finished("203.0.113.10", True)
    assert eng.state()["blocked_run"] == 0
    cat.close()


def test_allowlisted_region_is_allowed(tmp_path):
    cat, eng = setup(tmp_path)
    verdict = eng.observe("203.0.113.10", 3074, "outbound", 200, now=1000.0)
    assert verdict["allow"] is True
    assert verdict["kind"] == "region"
    cat.close()


def test_filtering_off_allows_everything(tmp_path):
    cat, eng = setup(tmp_path)
    eng.set_filtering(False)
    verdict = eng.observe("198.51.100.10", 3074, "outbound", 200, now=1000.0)
    assert verdict == {"allow": True, "reason": "Filtering off", "kind": "off"}
    cat.close()


def test_rtt_estimated_from_outbound_inbound_gap(tmp_path):
    cat, eng = setup(tmp_path)
    eng.observe("203.0.113.10", 3074, "outbound", 200, now=1000.0)
    eng.observe("203.0.113.10", 3074, "inbound", 300, now=1000.022)
    eng.tick(1001.0)
    assert eng._rtt_ms(eng._flows[("203.0.113.10", 3074)]) == 22
    cat.close()


def test_match_detection_records_best_flow(tmp_path):
    cat, eng = setup(tmp_path)
    t = 1000.0
    for _ in range(45):
        eng.observe("203.0.113.10", 30000, "outbound", 200, now=t)
        eng.observe("203.0.113.10", 30000, "inbound", 400, now=t + 0.02)
        t += 0.1
    eng.tick(t + 0.6)
    assert eng.current_match() is not None
    assert eng.current_match()["city"] == "Columbus"
    eng.tick(t + MATCH_IDLE_END_S + 1)
    assert eng.current_match() is None
    assert len(cat.matches()) == 1
    assert cat.matches()[0]["city"] == "Columbus"
    cat.close()


def test_match_record_is_written_outside_the_engine_lock(tmp_path):
    cat, eng = setup(tmp_path)
    t = 1000.0
    for _ in range(45):
        eng.observe("203.0.113.10", 30000, "outbound", 200, now=t)
        eng.observe("203.0.113.10", 30000, "inbound", 400, now=t + 0.02)
        t += 0.1
    eng.tick(t + 0.6)
    assert eng.current_match() is not None

    class Watcher:
        recorded = 0
        lock_free = None

        def index(self):
            return self

        def find(self, ip):
            return None

        def record_match(self, match):
            self.recorded += 1
            got = eng._lock.acquire(blocking=False)
            self.lock_free = got
            if got:
                eng._lock.release()

    watcher = Watcher()
    eng.catalog = watcher
    eng.tick(t + MATCH_IDLE_END_S + 1)
    assert watcher.recorded == 1
    assert watcher.lock_free is True
    cat.close()


def test_short_flow_is_not_a_match(tmp_path):
    cat, eng = setup(tmp_path)
    eng.observe("203.0.113.10", 3074, "outbound", 200, now=1000.0)
    eng.tick(1000.0 + MATCH_MIN_SECONDS)
    assert eng.current_match() is None
    cat.close()


def test_service_endpoint_never_becomes_match(tmp_path):
    cat, eng = setup(tmp_path)
    cat.mark_service(["203.0.113.10"])
    eng.policy.set_clusters(cat.clusters())
    t = 1000.0
    for _ in range(50):
        eng.observe("203.0.113.10", 3074, "outbound", 200, now=t)
        t += 0.1
    eng.tick(t)
    assert eng.current_match() is None
    cat.close()


def test_soft_mode_never_admits_located_denied_server(tmp_path):
    policy = Policy(
        allow=AllowSpec(regions=["US-OH"]),
        unknown="deny",
        soft_mode=SoftMode(enabled=True, relax_after_s=20),
    )
    cat, eng = setup(tmp_path, policy)
    eng._searching_since = 0.0
    verdict = eng.observe("198.51.100.10", 30000, "outbound", 200, now=25.0)
    assert verdict["allow"] is False
    assert verdict["kind"] == "allowlist"
    assert eng.soft_active is False
    cat.close()


def test_soft_mode_relaxes_after_timeout_for_unclassified(tmp_path):
    policy = Policy(
        allow=AllowSpec(regions=["US-OH"]),
        unknown="deny",
        soft_mode=SoftMode(enabled=True, relax_after_s=20),
    )
    cat, eng = setup(tmp_path, policy)
    eng._searching_since = 0.0
    verdict = eng.observe("192.0.2.55", 30000, "outbound", 200, now=25.0)
    assert verdict["allow"] is True
    assert verdict["kind"] == "soft"
    assert eng.soft_active is True
    cat.close()


def test_soft_mode_disabled_keeps_blocking(tmp_path):
    policy = Policy(
        allow=AllowSpec(regions=["US-OH"]),
        unknown="deny",
        soft_mode=SoftMode(enabled=False),
    )
    cat, eng = setup(tmp_path, policy)
    eng._searching_since = 0.0
    verdict = eng.observe("198.51.100.10", 30000, "outbound", 200, now=1000.0)
    assert verdict["allow"] is False
    cat.close()


def test_soft_pin_holds_unclassified_endpoint_for_match(tmp_path):
    policy = Policy(
        allow=AllowSpec(regions=["US-OH"]),
        unknown="deny",
        soft_mode=SoftMode(enabled=True, relax_after_s=20),
    )
    cat, eng = setup(tmp_path, policy)
    eng._searching_since = 0.0
    t = 25.0
    for _ in range(45):
        eng.observe("192.0.2.55", 30000, "outbound", 200, now=t)
        t += 0.1
    eng.tick(t + 0.6)
    assert eng.current_match() is not None
    assert eng.soft_active is False
    assert eng._soft_pinned_ip == "192.0.2.55"
    verdict = eng.observe("192.0.2.55", 30000, "outbound", 200, now=t + 0.1)
    assert verdict["kind"] == "soft"
    assert verdict["allow"] is True
    cat.close()


def test_state_reports_counters(tmp_path):
    cat, eng = setup(tmp_path, Policy(allow=AllowSpec(regions=["US-OH"])))
    eng.observe("203.0.113.10", 30000, "outbound", 200, now=1000.0)
    eng.observe("198.51.100.10", 30000, "outbound", 200, now=1000.0)
    state = eng.state()
    assert state["filtering"] is True
    assert state["allowed_packets"] == 1
    assert state["denied_packets"] == 1
    assert len(state["recent"]) == 1
    cat.close()


def test_current_match_does_not_read_the_catalog(tmp_path):
    cat, eng = setup(tmp_path)
    t = 1000.0
    for _ in range(45):
        eng.observe("203.0.113.10", 30000, "outbound", 200, now=t)
        eng.observe("203.0.113.10", 30000, "inbound", 400, now=t + 0.02)
        t += 0.1
    eng.tick(t + 0.6)
    assert eng.current_match()["city"] == "Columbus"

    class NoRead:
        def index(self):
            raise AssertionError("current_match read the catalog")

    eng.catalog = NoRead()
    current = eng.current_match()
    assert current["city"] == "Columbus"
    assert current["region_key"] == "US-OH"
    cat.close()


def test_match_duration_starts_when_the_match_is_detected(tmp_path):
    cat, eng = setup(tmp_path)
    t = 1000.0
    for _ in range(45):
        eng.observe("203.0.113.10", 30000, "outbound", 200, now=t)
        eng.observe("203.0.113.10", 30000, "inbound", 400, now=t + 0.02)
        t += 0.1
    detected = t + 0.6
    eng.tick(detected)
    eng.tick(detected + MATCH_IDLE_END_S + 0.5)
    match = cat.matches()[0]
    assert match["duration_s"] <= MATCH_IDLE_END_S + 1
    cat.close()


def play(eng, ip, start, seconds, rate=60, size=200, port=30000):
    """Traffic like a running match: a steady stream in both directions."""
    t = start
    for second in range(int(seconds)):
        t = start + second
        for i in range(rate // 2):
            eng.observe(ip, port, "outbound", size, now=t + i * 2 / rate)
            eng.observe(ip, port, "inbound", size, now=t + (i * 2 + 1) / rate)
        eng.tick(t + 0.99)
    return start + seconds


def test_minutes_of_pings_are_not_a_match(tmp_path):
    cat, eng = setup(tmp_path)
    for i in range(300):
        eng.observe("203.0.113.10", 30000, "outbound", 200, now=1000.0 + i)
        eng.observe("203.0.113.10", 30000, "inbound", 200, now=1000.03 + i)
        eng.tick(1000.5 + i)
    assert eng.current_match() is None
    assert cat.matches() == []
    cat.close()


def test_new_server_replaces_the_old_match_quickly(tmp_path):
    cat, eng = setup(tmp_path, Policy(mode="blocklist"))
    t = play(eng, "203.0.113.10", 1000.0, 120)
    assert eng.current_match()["remote_ip"] == "203.0.113.10"
    play(eng, "198.51.100.10", t, 12)
    assert eng.current_match()["remote_ip"] == "198.51.100.10"
    assert [m["remote_ip"] for m in cat.matches()] == ["203.0.113.10"]
    assert 115 <= cat.matches()[0]["duration_s"] <= 121
    cat.close()


def test_keepalives_do_not_hold_a_finished_match_open(tmp_path):
    cat, eng = setup(tmp_path)
    t = play(eng, "203.0.113.10", 1000.0, 30)
    for i in range(20):
        eng.observe("203.0.113.10", 30000, "outbound", 50, now=t + i)
        eng.tick(t + i + 0.5)
    assert eng.current_match() is None
    assert len(cat.matches()) == 1
    cat.close()


def test_ping_comes_from_probes_and_not_from_match_traffic(tmp_path):
    cat, eng = setup(tmp_path)
    for i in range(5):
        eng.observe("203.0.113.10", 30000, "outbound", 60, now=1000.0 + i)
        eng.observe("203.0.113.10", 30000, "inbound", 60, now=1000.048 + i)
    play(eng, "203.0.113.10", 1010.0, 10)
    assert eng.current_match()["rtt_ms"] == 48
    cat.close()


def test_a_match_start_is_not_taken_for_a_ping(tmp_path):
    cat, eng = setup(tmp_path)
    play(eng, "203.0.113.10", 1010.0, 10)
    assert eng.current_match()["rtt_ms"] is None
    cat.flush()
    assert all(s["rtt_ms"] is None for s in cat.servers())
    cat.close()


def test_match_is_only_called_blocked_when_packets_were_dropped(tmp_path):
    cat, eng = setup(tmp_path)
    eng.drops_visible = True
    t = play(eng, "198.51.100.10", 1000.0, 10)
    assert eng.current_match()["allowed"] is True
    assert "not blocked" in eng.current_match()["reason"]
    assert eng.state()["denied_packets"] == 0

    eng.note_drop("198.51.100.10", 30000, now=t)
    assert eng.current_match()["allowed"] is False
    assert eng.state()["denied_packets"] == 1
    cat.close()


def test_repeated_drops_count_as_one_blocked_join(tmp_path):
    cat, eng = setup(tmp_path)
    eng.drops_visible = True
    for i in range(200):
        eng.note_drop("198.51.100.10", 30000, now=1000.0 + i * 0.05)
    state = eng.state()
    assert state["denied_packets"] == 200
    assert state["cancelled_total"] == 1
    assert state["blocked_run"] == 1
    assert state["last_cancelled"]["city"] == "Los Angeles"
    assert len(state["recent"]) == 1
    cat.close()


def test_a_few_blocked_pings_are_not_a_blocked_join(tmp_path):
    cat, eng = setup(tmp_path)
    eng.drops_visible = True
    for i in range(60):
        eng.note_drop("198.51.100.10", 30000, now=1000.0 + i)
    assert eng.state()["cancelled_total"] == 0
    cat.close()


def test_drop_of_a_server_that_is_allowed_by_now_is_ignored(tmp_path):
    cat, eng = setup(tmp_path)
    eng.note_drop("203.0.113.10", 30000, now=1000.0)
    assert eng.state()["denied_packets"] == 0
    cat.close()


def test_unlocated_sessions_are_listed_for_blocking_until_located(tmp_path):
    woken = []
    cat, base = setup(tmp_path)
    policy = Policy(allow=AllowSpec(regions=["US-OH"]), unknown="deny", soft_mode=SoftMode(enabled=False))
    eng = Engine(cat, PolicyEngine(policy), on_live_block=lambda: woken.append(1))
    play(eng, "192.0.2.55", 1000.0, 3)
    assert eng.live_blocks() == ["192.0.2.55"]
    assert woken == [1]

    cat.observe("192.0.2.55", 100)
    cat.flush()
    cat.resolve_location(cidr_for("192.0.2.55"), geo("Columbus", "OH", 39.96, -83.0))
    assert eng.live_blocks() == []
    cat.close()


def test_blocking_the_current_server_is_shown_and_recorded(tmp_path):
    cat, eng = setup(tmp_path)
    eng.drops_visible = True
    t = play(eng, "203.0.113.10", 1000.0, 10)
    assert eng.current_match()["allowed"] is True
    eng.policy.set_policy(Policy(allow=AllowSpec(regions=["US-OH"]), deny=DenySpec(cidrs=["203.0.113.0/24"])))
    for i in range(40):
        eng.note_drop("203.0.113.10", 30000, now=t + i * 0.02)
    assert eng.current_match()["allowed"] is False
    eng.tick(t + MATCH_IDLE_END_S + 2)
    assert cat.matches()[0]["allowed"] == 0
    assert eng.state()["blocked_run"] == 1
    cat.close()


def test_current_match_gets_its_place_when_the_lookup_arrives_late(tmp_path):
    cat, eng = setup(tmp_path, Policy(mode="blocklist"))
    t = play(eng, "192.0.2.55", 1000.0, 10)
    assert eng.current_match()["city"] == ""
    cat.observe("192.0.2.55", 100)
    cat.flush()
    cat.resolve_location(cidr_for("192.0.2.55"), geo("Columbus", "OH", 39.96, -83.0))
    play(eng, "192.0.2.55", t, 2)
    assert eng.current_match()["city"] == "Columbus"
    cat.close()


def test_turning_the_search_guard_off_restores_live_blocks(tmp_path):
    policy = Policy(allow=AllowSpec(regions=["US-OH"]), unknown="deny", soft_mode=SoftMode(enabled=True))
    cat, eng = setup(tmp_path, policy)
    eng._live_blocks["192.0.2.55"] = 1000.0
    eng._soft_active = True
    assert eng.live_blocks() == []
    policy.soft_mode.enabled = False
    assert eng.live_blocks() == ["192.0.2.55"]
    cat.close()


def test_a_blocked_server_does_not_end_the_search(tmp_path):
    cat, eng = setup(tmp_path)
    eng.tick(999.0)
    play(eng, "198.51.100.10", 1000.0, 10)
    assert eng._searching_since == 999.0
    play(eng, "203.0.113.10", 1010.0, 12)
    assert eng.current_match()["remote_ip"] == "203.0.113.10"
    assert eng._searching_since is None
    cat.close()


def test_late_replies_do_not_raise_the_stored_ping(tmp_path):
    cat, eng = setup(tmp_path)
    for i, ping in enumerate([0.140, 0.023, 0.022, 0.090, 0.024, 0.023, 0.300, 0.022] * 2):
        eng.observe("203.0.113.10", 30000, "outbound", 60, now=1000.0 + i)
        eng.observe("203.0.113.10", 30000, "inbound", 60, now=1000.0 + i + ping)
        cat.flush()
    stored = next(s for s in cat.servers() if s["cidr"] == "203.0.113.0/24")
    assert 21 < stored["rtt_ms"] < 26
    cat.close()


def test_servers_in_one_datacenter_share_their_ping(tmp_path):
    cat, eng = setup(tmp_path)
    cat.observe("203.0.112.10", 100)
    cat.flush()
    cat.resolve_location(cidr_for("203.0.112.10"), geo("Columbus", "OH", 39.96, -83.0))

    def probe(ip, start, ping):
        eng.observe(ip, 30000, "outbound", 60, now=start)
        eng.observe(ip, 30000, "inbound", 60, now=start + ping)

    probe("203.0.113.10", 1000.0, 0.021)
    probe("203.0.112.10", 1001.0, 0.051)
    play(eng, "203.0.112.10", 1010.0, 10)
    assert eng.current_match()["rtt_ms"] == 21
    cat.flush()
    assert {c["avg_rtt_ms"] for c in cat.clusters() if c["city"] == "Columbus"} == {21}

    # The next start begins with what is already known about the datacenter.
    again = Engine(cat, PolicyEngine(Policy(allow=AllowSpec(regions=["US-OH"]))))
    again.policy.set_clusters(cat.clusters())
    again.observe("203.0.112.10", 30000, "outbound", 60, now=2000.0)
    again.observe("203.0.112.10", 30000, "inbound", 60, now=2000.055)
    again.tick(2001.0)
    assert again._rtt_ms(again._flows["203.0.112.10", 30000]) == 21
    cat.close()


def test_pausing_after_a_match_keeps_its_reason(tmp_path):
    for extra, reason in ((0, "Allowed by region"), (5, "Filtering off")):
        cat, eng = setup(tmp_path / str(extra))
        end = play(eng, "203.0.113.10", 1000.0, 10)
        eng.set_filtering(False, now=end + 2)
        play(eng, "203.0.113.10", end + 3, extra)
        eng.observe("203.0.113.10", 30000, "inbound", 60, now=end + 9)
        eng.tick(end + 60)
        assert cat.matches()[0]["reason"] == reason
        cat.close()
