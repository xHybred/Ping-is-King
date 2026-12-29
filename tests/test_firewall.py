import pytest

from cod_region_filter import firewall as fw
from cod_region_filter import wfp

EXE = "C:\\game\\cod.exe"


class FakeSession:
    """Stands in for Windows: keeps filters by id and applies all or nothing."""

    def __init__(self) -> None:
        self.filters: dict[int, wfp.Rule] = {}
        self.next_id = 1
        self.changes = 0
        self.fail = False
        self.closed = False
        self.on_drop = None

    def app_id(self, exe):
        return None if "missing" in exe else exe.encode()

    def replace(self, remove, apps, rules):
        if self.fail:
            raise wfp.WfpError(5, "refused")
        self.changes += 1
        for filter_id in remove:
            del self.filters[filter_id]
        out = []
        for rule in rules:
            ids = [self.next_id, self.next_id + 1]
            self.next_id += 2
            for filter_id in ids:
                self.filters[filter_id] = rule
            out.append(ids)
        return out

    def subscribe(self, on_drop):
        self.on_drop = on_drop

    def close(self):
        self.closed = True


@pytest.fixture
def sessions():
    return []


@pytest.fixture
def worker(sessions):
    def factory():
        sessions.append(FakeSession())
        return sessions[-1]

    drops = []
    firewall = fw.Firewall(
        on_drop=lambda ip, port: drops.append((ip, port)), session_factory=factory
    )
    firewall.drops = drops
    return firewall


def plan(*blocked, **groups):
    return fw.Plan(block=fw.nets(blocked), **groups)


def verdict(session, ip, port=30000):
    """Evaluate like Windows does: highest weight first, first match decides."""
    address = int(fw.ipaddress.ip_address(ip))
    for rule in sorted(session.filters.values(), key=lambda r: -r.weight):
        if rule.nets and not any(address & mask == net for net, mask in rule.nets):
            continue
        if rule.ports and not any(low <= port <= high for low, high in rule.ports):
            continue
        return rule.action
    return wfp.PERMIT


def test_ranges_are_merged_and_other_families_skipped():
    merged = fw.nets(["10.0.0.0/25", "10.0.0.128/25", "2001:db8::/48", "bad"])
    assert merged == ((0x0A000000, 0xFFFFFF00),)


def test_subtract_cuts_holes_out_of_wide_ranges():
    assert fw.subtract(["10.0.0.0/22"], ["10.0.1.0/24"]) == ["10.0.0.0/24", "10.0.2.0/23"]
    assert fw.subtract(["10.0.0.0/24"], ["10.0.0.0/16"]) == []
    assert fw.subtract(["10.0.0.0/24"], []) == ["10.0.0.0/24"]
    assert fw.subtract(["10.0.0.0/23", "10.0.4.0/24"], ["10.0.0.0/24", "10.0.4.0/25"]) == [
        "10.0.1.0/24",
        "10.0.4.128/25",
    ]


def test_order_service_then_deny_then_platform_then_block(worker, sessions):
    worker.request(
        [EXE],
        fw.Plan(
            service=fw.nets(["45.0.1.1/32"]),
            deny=fw.nets(["45.0.2.0/24"]),
            block=fw.nets(["45.0.0.0/16"]),
            platform_ports=((3074, 3074), (27000, 27199)),
        ),
    )
    assert worker.apply_pending()
    windows = sessions[0]
    assert verdict(windows, "45.0.9.9") == wfp.BLOCK
    assert verdict(windows, "45.0.9.9", 3074) == wfp.PERMIT
    assert verdict(windows, "45.0.9.9", 27050) == wfp.PERMIT
    assert verdict(windows, "45.0.2.9", 3074) == wfp.BLOCK
    assert verdict(windows, "45.0.1.1") == wfp.PERMIT
    assert verdict(windows, "46.0.0.1") == wfp.PERMIT


def test_large_lists_are_split(worker, sessions):
    cidrs = [f"45.{a}.{b}.0/24" for a in range(8) for b in range(0, 256, 2)]
    worker.request([EXE], plan(*cidrs))
    worker.apply_pending()
    rules = set(sessions[0].filters.values())
    assert max(len(rule.nets) for rule in rules) == fw.CHUNK
    assert sum(len(rule.nets) for rule in rules) == len(cidrs)
    assert worker.status["ranges"] == len(cidrs)


def test_live_block_leaves_the_large_list_alone(worker, sessions):
    worker.request([EXE], plan("45.0.0.0/16"))
    worker.apply_pending()
    before = set(sessions[0].filters)
    worker.request([EXE], plan("45.0.0.0/16", live=fw.nets(["99.1.1.1/32"])))
    worker.apply_pending()
    assert before < set(sessions[0].filters)
    assert verdict(sessions[0], "99.1.1.1") == wfp.BLOCK


def test_unchanged_plan_is_not_applied_twice(worker, sessions):
    worker.request([EXE], plan("45.0.0.0/16"))
    worker.apply_pending()
    worker.request([EXE], plan("45.0.0.0/16"))
    worker.apply_pending()
    assert sessions[0].changes == 1


def test_pause_removes_every_filter(worker, sessions):
    worker.request([EXE], plan("45.0.0.0/16", service=fw.nets(["1.2.3.4/32"])))
    worker.apply_pending()
    worker.request([], fw.Plan())
    worker.apply_pending()
    assert sessions[0].filters == {}
    assert worker.status["active"] is False


def test_missing_game_file_blocks_nothing_and_never_matches_all_programs(worker, sessions):
    worker.request(["C:\\missing.exe"], plan("45.0.0.0/16"))
    worker.apply_pending()
    assert sessions[0].filters == {}
    assert worker.status["ranges"] == 0


def test_nothing_to_block_opens_no_session(worker, sessions):
    worker.request([EXE], fw.Plan(service=fw.nets(["1.2.3.4/32"])))
    worker.apply_pending()
    assert sessions == []


def test_failure_is_reported_and_retried_with_a_new_session(worker, sessions):
    worker.request([EXE], plan("45.0.0.0/16"))
    worker.apply_pending()
    sessions[0].fail = True
    worker.request([EXE], plan("46.0.0.0/16"))
    assert worker.apply_pending() is False
    assert sessions[0].closed
    assert "refused" in worker.status["error"]
    assert worker.status["ranges"] == 0

    assert worker.apply_pending()
    assert verdict(sessions[1], "46.0.0.1") == wfp.BLOCK
    assert worker.status["error"] == ""


def test_only_drops_by_our_own_filters_are_counted(worker, sessions):
    worker.request([EXE], plan("45.0.0.0/16"))
    worker.apply_pending()
    windows = sessions[0]
    own = next(iter(windows.filters))
    windows.on_drop(own, 0x2D000001, 30000)
    windows.on_drop(99999, 0x2D000002, 30000)
    assert worker.drops == [("45.0.0.1", 30000)]

    worker.request([EXE], plan("45.0.0.0/16", "46.0.0.0/16"))
    worker.apply_pending()
    windows.on_drop(own, 0x2D000003, 30000)
    assert worker.drops[-1] == ("45.0.0.3", 30000)


def test_filter_structures_match_the_windows_layout():
    import ctypes

    assert ctypes.sizeof(wfp._Filter) == 200
    assert ctypes.sizeof(wfp._Condition) == 40
    assert wfp._Event.filter_id.offset == 112
    assert wfp._EventHeader.remote_port.offset == 54


def test_legacy_rules_are_deleted_by_name(monkeypatch, tmp_path):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    names = ["COD Ping King Block Set 1 0 In", "COD Ping King Block Set 1 0 Out"]
    left = list(names)
    commands = []

    def run(command, **_):
        commands.append(command)
        left.remove(command[-1].removeprefix("name="))

    monkeypatch.setattr(fw, "legacy_rule_names", lambda: list(left))
    monkeypatch.setattr(fw.subprocess, "run", run)
    lines = []
    fw.remove_legacy_rules(lines.append)
    assert [c[-1] for c in commands] == [f"name={n}" for n in names]
    assert lines == ["removed 2 of 2 old firewall rules"]


def test_one_unreadable_game_file_does_not_stop_the_others(worker, sessions):
    worker.request(["C:\\missing.exe", EXE], plan("45.0.0.0/16"))
    worker._session = FakeSession()
    sessions.append(worker._session)
    readable = worker._session.app_id

    def app_id(exe):
        if "missing" in exe:
            raise wfp.WfpError(5, "denied")
        return readable(exe)

    worker._session.app_id = app_id
    assert worker.apply_pending()
    assert verdict(sessions[0], "45.0.0.1") == wfp.BLOCK
    assert worker._skipped == {"C:\\missing.exe"}


def test_failing_cleanup_of_old_rules_does_not_stop_blocking(worker, sessions, monkeypatch):
    def fail(_):
        raise PermissionError("in use")

    monkeypatch.setattr(fw, "remove_legacy_rules", fail)
    worker.request([EXE], plan("45.0.0.0/16"))
    worker.start()
    for _ in range(100):
        if worker.status["active"]:
            break
        worker._stop_event.wait(0.02)
    assert worker.status["active"]
    worker.close()
    assert sessions[0].closed
