"""Application state: owns the catalog, policy, engine and workers."""

from __future__ import annotations

import dataclasses
import json
import logging
import os
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

from . import (
    catalog_update,
    firewall as firewall_mod,
    games,
    geo,
    hosts,
    netwatch,
    paths,
    policy as policy_mod,
    services,
    startup,
    titlebar,
    updates,
)
from . import __version__
from .catalog import Catalog, cidr_for, provider_label
from .legacy import unload_driver
from .engine import PLATFORM_PORT_RANGE, PLATFORM_PORTS, Engine
from .policy import PolicyEngine, parse as parse_policy, dump as dump_policy

APP_VERSION = __version__

PLATFORM_RANGES = (
    *((port, port) for port in sorted(PLATFORM_PORTS)),
    PLATFORM_PORT_RANGE,
)

# The launcher, the game and a second install can each have their own program.
MAX_GAME_EXES = 8

DEFAULT_CONFIG = {
    "filtering": True,
    "start_with_windows": False,
    "auto_geolocate": True,
    "show_seed_clusters": False,
    "wizard_done": False,
    "minimize_to_tray": True,
    "streamer_mode": False,
    "theme": "midnight",
    "check_updates": True,
    "game_exes": [],
    # Empty when the last build that ran didn't store its version yet.
    "last_version": "",
}


def clear_legacy_startup() -> None:
    """Drop autostart entries from older builds; they cannot start an elevated exe."""
    startup.clear_run_entries()


def set_run_at_startup(enabled: bool) -> tuple[bool, str]:
    return startup.enable() if enabled else startup.disable()


def _read_json(path: Path, fallback: dict) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return dict(fallback)
    merged = dict(fallback)
    merged.update({k: v for k, v in data.items() if k in fallback})
    return merged


def _write_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2), encoding="utf-8")


def relaunch_as_admin() -> bool:
    if sys.platform != "win32":
        return False
    try:
        import ctypes

        if getattr(sys, "frozen", False):
            exe, params = sys.executable, ""
        else:
            exe, params = sys.executable, "-m cod_region_filter"
        rc = ctypes.windll.shell32.ShellExecuteW(None, "runas", exe, params, None, 1)
        return rc > 32
    except Exception:
        return False


class AppState:
    def __init__(self, log=None) -> None:
        self.log = log or (lambda *_: None)
        paths.migrate_legacy()
        had_config = paths.config_path().exists()
        self.config = _read_json(paths.config_path(), DEFAULT_CONFIG)
        last_version = str(self.config["last_version"])
        # Stays set until the UI has shown it, because the app can start in the tray.
        # A config that can't be saved would bring it back on every start.
        self.just_updated = (
            had_config and updates.is_newer(APP_VERSION, last_version) and self._save_version()
        )
        if not self.just_updated and last_version != APP_VERSION:
            self.seen_update()
        self.config["theme"] = titlebar.normalise(self.config.get("theme", "midnight"))
        if self.config.get("start_with_windows"):
            # An upgrade may have kept the setting without the logon task, and
            # older builds only wrote a Run key that cannot elevate.
            startup.sync()
        self.catalog = Catalog()
        if self.catalog.is_empty():
            seeded = self.catalog.seed()
            self.log(f"seeded {seeded} ranges")
        elif self.catalog.missing_provider() > 0:
            # Catalogs written before provider tracking get the bundled list's
            # ASN data once. Seeding already fills it, so this only runs on upgrade.
            filled = self.catalog.backfill_providers()
            self.log(f"provider backfill: {filled} ranges")
        self.policy_engine = PolicyEngine(self._load_policy())
        self._guard_wake = threading.Event()
        self.engine = Engine(
            self.catalog, self.policy_engine, self.log, self._guard_wake.set
        )
        self.engine.drops_visible = True
        self.engine.set_filtering(bool(self.config["filtering"]))
        self.geo = geo.GeoWorker(self._on_geo, self.log)
        self.capture = netwatch.NetWatch(self.engine, self.log, self._guard_wake.set)
        self.firewall = firewall_mod.Firewall(self.log, self._on_drop)
        self._dropped_unlocated: set[str] = set()
        self.hosts = hosts.HostRanges(paths.local_data_dir())
        self._hosts_lock = threading.Lock()
        self._plan = firewall_mod.Plan()
        self._plan_key: tuple | None = None
        self._guard_thread: threading.Thread | None = None
        self.elevated = games.uac_enabled()
        self.driver = netwatch.available()
        self.game = games.find_game()
        self._game_cache = self.game
        self._game_checked_at = 0.0
        self.policy_error = ""
        self._stop = threading.Event()
        self._capture_started = False
        self._tick_thread: threading.Thread | None = None
        self._shutdown_lock = threading.Lock()
        self._policy_lock = threading.RLock()
        self._clusters: list[dict] = []
        self._regions: list[dict] = []
        self._seen_version = -1
        self._catalog_lock = threading.Lock()
        self._catalog_update = {
            "running": False,
            "message": "",
            "report": [],
            "finished_at": 0.0,
        }
        self._update_lock = threading.Lock()
        self._update = {
            "checking": False,
            "manual": False,
            "checked": False,
            "available": False,
            "version": "",
            "size": 0,
            "sha256": "",
            "url": "",
            "page": "",
            "downloading": False,
            "progress": 0,
            "downloaded": False,
            "installer": "",
            "installing": False,
            "error": "",
        }
        self._logger = logging.getLogger("cod-ping-king")
        # Called with the new value whenever filtering is switched on or off.
        self.on_filtering = lambda on: None
        self._read_update_result()
        self._apply_hosts()
        self._log_policy("loaded")

    def _load_policy(self) -> policy_mod.Policy:
        path = paths.policy_path()
        if not path.exists():
            p = policy_mod.default_policy()
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(dump_policy(p), encoding="utf-8")
            return p
        text = path.read_text(encoding="utf-8")
        parsed, errors = parse_policy(text)
        if parsed is None:
            self.policy_error = "; ".join(errors)
            self.log(f"policy rejected: {self.policy_error}")
            return policy_mod.default_policy()
        return parsed

    def _pin_services(self) -> None:
        if self._stop.is_set():
            return
        try:
            ips = services.resolve_services()
        except Exception as exc:
            self.log(f"service pin skipped: {type(exc).__name__}: {exc}")
            return
        if ips:
            self.catalog.mark_service(ips)
            self.policy_engine.set_service_ips(ips)
            self._guard_wake.set()
            self.log(f"service pins: {len(ips)} endpoints")

    def _log_policy(self, event: str) -> None:
        """One line with the facts every filtering report starts with."""
        p = self.policy_engine.policy
        home = "set" if p.home_lat is not None else "unset"
        soft = f"on/{p.soft_mode.relax_after_s}s" if p.soft_mode.enabled else "off"
        self.log(
            f"policy {event}: mode={p.mode} unknown={p.unknown} "
            f"soft={soft} allow={len(p.allow.regions)} regions deny={len(p.deny.cidrs)} ranges "
            f"radius={p.allow.radius_km:g}km home={home}"
        )

    def start(self) -> None:
        self.log(
            f"starting {APP_VERSION}: elevated={self.elevated} capture={self.driver} "
            f"mode=firewall filtering={bool(self.config.get('filtering'))}"
        )
        self.log(
            f"catalog: {len(self._clusters)} clusters in {len(self._regions)} regions"
        )
        self.geo.start()
        self._tick_thread = threading.Thread(
            target=self._tick_loop, name="tick", daemon=True
        )
        self._tick_thread.start()
        self.firewall.start()
        self._guard_thread = threading.Thread(
            target=self._guard_loop, name="guard", daemon=True
        )
        self._guard_thread.start()
        if self.driver and self.elevated:
            # A driver left by an older version keeps Ricochet unhappy even
            # though this build never opens a handle. Remove it once at launch.
            unload_driver(self.log)
            self.capture.start()
            self._capture_started = True
        self._start_launch_check()

    def restart_capture(self) -> dict:
        """Restart observation, e.g. after ETW was stopped by another tool."""
        self.driver = netwatch.available()
        if not self.driver:
            return {
                "ok": False,
                "error": "A part of the app is missing. Reinstall it.",
            }
        if not self.elevated:
            return {
                "ok": False,
                "error": "Restart the app as administrator first.",
            }
        old = self.capture
        old.stop()
        if old.is_alive():
            old.join(timeout=2)
        self.capture = netwatch.NetWatch(self.engine, self.log, self._guard_wake.set)
        self.capture.start()
        return {"ok": True}

    def shutdown(self) -> None:
        with self._shutdown_lock:
            if self._stop.is_set():
                return
            self._stop.set()
        self._guard_wake.set()
        self.geo.stop()
        self.capture.stop()
        if self.capture.is_alive():
            self.capture.join(timeout=2)
        self.firewall.close()
        if self._capture_started and self.elevated:
            # An upgrade from 1.x may have left the WinDivert service behind.
            unload_driver(self.log)
        thread = self._tick_thread
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=5)
            if thread.is_alive():
                # Do not close a database another thread is still writing to;
                # the process is on its way out anyway.
                self.log("tick thread did not stop in time")
                return
        try:
            self.catalog.flush()
        except Exception as exc:
            self.log(f"final flush failed: {exc}")
        self.catalog.close()

    def _tick_loop(self) -> None:
        last_flush = 0.0
        last_refresh = 0.0
        last_geo = 0.0
        last_services = -600.0
        seen_traffic = self.catalog.traffic
        last_hosts = -3600.0
        last_traffic = 0.0
        while not self._stop.is_set():
            now = time.monotonic()
            self.engine.tick()
            if now - last_flush >= 1.0:
                last_flush = now
                self.catalog.flush()
                # Flush only dirties rows it inserted, so this applies a few
                # records instead of rebuilding all 6k on the capture thread.
                self.catalog.index()
            if now - last_refresh > 5.0:
                last_refresh = now
                if self.catalog.version != self._seen_version:
                    # Only on change: this holds the GIL for a few milliseconds,
                    # and capture needs it while the game runs.
                    self._seen_version = self.catalog.version
                    seen_traffic = self.catalog.traffic
                    last_traffic = now
                    self.refresh_catalog()
                elif self.catalog.traffic != seen_traffic and now - last_traffic >= 15.0:
                    # New pings and played regions, with the same places as before.
                    seen_traffic = self.catalog.traffic
                    last_traffic = now
                    self._load_clusters()
                    if self.policy_engine.policy.max_rtt_ms:
                        self.policy_engine.set_clusters(self._clusters)
            if now - last_geo >= 1.0:
                last_geo = now
                if self.config.get("auto_geolocate", True):
                    self._queue_geo()
            if now - last_services >= 600.0:
                last_services = now
                # Demonware and the platform frontends move between addresses;
                # a pin list resolved only at launch goes stale.
                threading.Thread(
                    target=self._pin_services, name="services", daemon=True
                ).start()
            if now - last_hosts >= 3600.0:
                last_hosts = now
                self._start_host_refresh()
            self._stop.wait(1.0)

    def _guard_loop(self) -> None:
        """Keep the filters in step with rules, locations and live sessions."""
        while not self._stop.is_set():
            self._guard_wake.wait(1.0)
            self._guard_wake.clear()
            if self._stop.is_set():
                return
            try:
                self._sync_firewall()
            except Exception as exc:
                self.log(f"blocking update failed: {type(exc).__name__}: {exc}")

    def _block_plan(self) -> firewall_mod.Plan:
        soft = self.engine.soft_active
        pinned = self.engine.soft_pinned_ip
        key = (self.catalog.version, self.policy_engine.revision, soft, pinned)
        if key != self._plan_key:
            self._plan = self._build_plan(soft, pinned)
            self._plan_key = key
        return dataclasses.replace(
            self._plan, live=firewall_mod.nets(self.engine.live_blocks())
        )

    def _build_plan(self, soft: bool, pinned: str | None) -> firewall_mod.Plan:
        decide = self.policy_engine.decide
        index = self.catalog.index()
        held = index.find(pinned) if pinned else None
        service = list(self.policy_engine.service_ips())
        denied = list(self.policy_engine.policy.deny.cidrs)
        blocked: list[str] = []
        reachable: list[str] = []
        for rec in index.records():
            verdict = decide(rec.cidr.split("/")[0], rec)
            kind = verdict["kind"]
            if rec.is_service:
                service.append(rec.cidr)
            elif verdict["allow"]:
                if rec.located:
                    reachable.append(rec.cidr)
            elif kind == "deny":
                denied.append(rec.cidr)
            elif kind != "unknown":
                blocked.append(rec.cidr)
            elif (rec.located or rec.known_server) and not soft and rec != held:
                # Other unknown ranges are blocked one session at a time.
                blocked.append(rec.cidr)
        # Whole datacenters, minus the ranges the catalog places somewhere else.
        wide: dict[bool, list[str]] = {True: [], False: []}
        for rec in self.catalog.host_records():
            verdict = decide(rec.cidr.split("/")[0], rec)
            if not verdict["allow"] and verdict["kind"] != "unknown":
                wide[verdict["kind"] == "deny"].append(rec.cidr)
        denied += firewall_mod.subtract(wide[True], reachable)
        blocked += firewall_mod.subtract(wide[False], reachable)
        return firewall_mod.Plan(
            service=firewall_mod.nets(service),
            deny=firewall_mod.nets(denied),
            block=firewall_mod.nets(blocked),
            platform_ports=PLATFORM_RANGES,
        )

    def _sync_firewall(self) -> None:
        """Hand the current rules to the firewall worker.

        Game paths are remembered so the filters are in place before the game
        starts, not a moment after.
        """
        if not (self.elevated and firewall_mod.available()):
            return
        status = self.firewall.status
        self.engine.drops_visible = status["reports_drops"] or not status["active"]
        if not self.engine.filtering:
            self.firewall.request((), firewall_mod.Plan())
            return
        saved = [str(exe) for exe in self.config.get("game_exes") or ()]
        exes = list(dict.fromkeys([*self.capture.exe_paths(), *saved]))[:MAX_GAME_EXES]
        if exes != saved:
            self.config["game_exes"] = exes
            _write_json(paths.config_path(), self.config)
        if exes:
            self.firewall.request(exes, self._block_plan())

    def _refresh_hosts(self, force: bool = False) -> list[dict]:
        """Fetch the hosts' range lists when the stored copy is old."""
        with self._hosts_lock:
            if not force and not self.hosts.stale():
                return []
            report = self.hosts.refresh()
            for entry in report:
                self.log(f"host ranges: {entry['name']}: {entry['detail']}")
            if any(entry["ok"] for entry in report):
                self._apply_hosts()
            return report

    def _start_host_refresh(self) -> None:
        if self.config.get("auto_geolocate", True) and self.hosts.stale():
            threading.Thread(
                target=self._refresh_hosts, name="hosts", daemon=True
            ).start()

    def _apply_hosts(self) -> None:
        moved = self.catalog.set_hosts(self.hosts.records())
        if moved:
            self.log(f"catalog: {sum(moved.values())} ranges moved to their real region")
            self._follow_moved_regions(moved)
        self.refresh_catalog()

    def _follow_moved_regions(self, moved) -> None:
        """Carry rules over when a correction leaves their region empty."""
        gone = {old for old, _ in moved} - self.catalog.region_keys()
        policy = self.policy_engine.policy
        if not gone & {*policy.allow.regions, *policy.deny.regions}:
            return

        def follow(keys: list[str]) -> list[str]:
            targets = {new for old, new in moved if old in gone and old in keys}
            return sorted((set(keys) - gone) | targets)

        def mutate(p: policy_mod.Policy) -> None:
            p.allow.regions = follow(p.allow.regions)
            p.deny.regions = follow(p.deny.regions)

        self.update_policy(mutate)

    def _queue_geo(self) -> None:
        # Blocked ranges never show up as traffic, so they are listed separately.
        dropped, self._dropped_unlocated = self._dropped_unlocated, set()
        rows = [*dropped, *self.catalog.unlocated_observed(120)]
        if rows:
            self.geo.submit(list(dict.fromkeys(rows)))

    def _on_drop(self, ip: str, port: int) -> None:
        self.engine.note_drop(ip, port)
        rec = self.catalog.index().find(ip)
        if rec is not None and not rec.city and not rec.is_service:
            self._dropped_unlocated.add(rec.cidr)

    def _on_geo(self, cidr: str, result: dict) -> None:
        self.catalog.resolve_location(cidr, result)
        self._guard_wake.set()

    def _load_clusters(self) -> None:
        self._clusters = self.catalog.clusters()
        self._regions = self._group_regions(self._clusters)

    def refresh_catalog(self) -> None:
        self._load_clusters()
        self.policy_engine.set_clusters(self._clusters)

    @staticmethod
    def _group_regions(clusters: list[dict]) -> list[dict]:
        groups: dict[str, dict] = {}
        for c in clusters:
            key = c["region_key"]
            g = groups.get(key)
            if g is None:
                g = groups[key] = {
                    "key": key,
                    "region": c["region"],
                    "region_code": c["region_code"],
                    "country": c["country"],
                    "country_code": c["country_code"],
                    "cluster_count": 0,
                    "server_count": 0,
                    "bytes": 0,
                    "rtt_weighted": 0.0,
                    "rtt_weight": 0,
                    "lat_sum": 0.0,
                    "lon_sum": 0.0,
                    "observed": False,
                }
            g["cluster_count"] += 1
            g["server_count"] += c["server_count"]
            g["bytes"] += c["bytes"]
            g["lat_sum"] += c["lat"]
            g["lon_sum"] += c["lon"]
            g["observed"] = g["observed"] or c["observed"]
            if c.get("avg_rtt_ms"):
                weight = max(1, c["bytes"])
                g["rtt_weighted"] += c["avg_rtt_ms"] * weight
                g["rtt_weight"] += weight
        out = []
        for g in groups.values():
            n = max(1, g["cluster_count"])
            out.append(
                {
                    "key": g["key"],
                    "region": g["region"],
                    "region_code": g["region_code"],
                    "country": g["country"],
                    "country_code": g["country_code"],
                    "cluster_count": g["cluster_count"],
                    "server_count": g["server_count"],
                    "bytes": g["bytes"],
                    "avg_rtt_ms": round(g["rtt_weighted"] / g["rtt_weight"])
                    if g["rtt_weight"]
                    else None,
                    "lat": g["lat_sum"] / n,
                    "lon": g["lon_sum"] / n,
                    "observed": g["observed"],
                }
            )
        out.sort(key=lambda r: (r["country_code"], r["region"]))
        return out

    def policy_text(self) -> str:
        return dump_policy(self.policy_engine.policy)

    def save_policy_text(self, text: str) -> dict:
        parsed, errors = parse_policy(text)
        if parsed is None:
            return {"ok": False, "errors": errors, "warnings": []}
        p = parsed
        if p.home_lat is None and self.policy_engine.policy.home_lat is not None:
            p.home_lat = self.policy_engine.policy.home_lat
            p.home_lon = self.policy_engine.policy.home_lon
        warnings = policy_mod.lint(p)
        with self._policy_lock:
            try:
                paths.policy_path().parent.mkdir(parents=True, exist_ok=True)
                paths.policy_path().write_text(text, encoding="utf-8")
            except OSError as exc:
                return {
                    "ok": False,
                    "errors": [f"Couldn't save the rules file: {exc}"],
                    "warnings": [],
                }
            self.policy_engine.set_policy(p)
            self.policy_error = ""
        self._guard_wake.set()
        self._log_policy("saved")
        return {"ok": True, "errors": [], "warnings": warnings}

    def update_policy(self, mutate) -> dict:
        p = self.policy_engine.policy
        mutate(p)
        text = dump_policy(p)
        return self.save_policy_text(text)

    def set_regions(self, keys: list[str], enabled: bool) -> dict:
        def mutate(p: policy_mod.Policy) -> None:
            current = set(p.allow.regions)
            for key in keys:
                if enabled:
                    current.add(key)
                else:
                    current.discard(key)
            p.allow.regions = sorted(current)
            if enabled:
                p.deny.regions = [k for k in p.deny.regions if k not in keys]

        return self.update_policy(mutate)

    def set_region_blocked(self, key: str, blocked: bool) -> dict:
        def mutate(p: policy_mod.Policy) -> None:
            if blocked:
                p.deny.regions = sorted(set(p.deny.regions) | {key})
                p.allow.regions = [k for k in p.allow.regions if k != key]
            else:
                p.deny.regions = [k for k in p.deny.regions if k != key]
                # Only mirror the unblock into the allowlist when that is the
                # active mode; in blocklist mode it would silently seed allow rules.
                if p.mode == "allowlist":
                    p.allow.regions = sorted(set(p.allow.regions) | {key})

        return self.update_policy(mutate)

    def set_regions_blocked(self, keys: list[str], blocked: bool) -> dict:
        def mutate(p: policy_mod.Policy) -> None:
            denied = set(p.deny.regions)
            if blocked:
                denied |= set(keys)
                p.allow.regions = [k for k in p.allow.regions if k not in keys]
            else:
                denied -= set(keys)
                if p.mode == "allowlist":
                    p.allow.regions = sorted(set(p.allow.regions) | set(keys))
            p.deny.regions = sorted(denied)

        return self.update_policy(mutate)

    def clear_blocked_regions(self) -> dict:
        def mutate(p: policy_mod.Policy) -> None:
            p.deny.regions = []

        return self.update_policy(mutate)

    def block_server(self, ip: str, blocked: bool = True) -> dict:
        """Block or unblock the /24 a single match server lives in."""
        try:
            cidr = cidr_for(ip)
        except ValueError:
            return {"ok": False, "error": f"{ip} isn't a valid address."}

        rec = self.catalog.index().find(ip)
        if blocked and (
            (rec is not None and rec.is_service) or self.policy_engine.is_service_ip(ip)
        ):
            # Blocking auth, lobby or CDN endpoints breaks online play entirely.
            return {
                "ok": False,
                "error": "The game needs this server for sign-in or lobbies, so it can't be blocked.",
                "errors": ["The game needs this server for sign-in or lobbies, so it can't be blocked."],
                "warnings": [],
            }

        def mutate(p: policy_mod.Policy) -> None:
            cidrs = set(p.deny.cidrs)
            if blocked:
                cidrs.add(cidr)
            else:
                cidrs.discard(cidr)
            p.deny.cidrs = sorted(cidrs)

        result = self.update_policy(mutate)
        result["cidr"] = cidr
        if blocked and result.get("ok"):
            ports = self.engine.platform_ports(ip)
            if ports:
                result["warnings"] = list(result.get("warnings") or []) + [
                    "Lobbies run on this server too. Unblock it if they stop working."
                ]
        return result

    def set_radius(self, km: float) -> dict:
        def mutate(p: policy_mod.Policy) -> None:
            p.allow.radius_km = max(0.0, float(km))

        return self.update_policy(mutate)

    def set_home(self, lat: float, lon: float) -> dict:
        def mutate(p: policy_mod.Policy) -> None:
            p.home_lat = float(lat)
            p.home_lon = float(lon)

        return self.update_policy(mutate)

    def detect_home(self) -> dict:
        result = geo.lookup_self()
        if not result:
            return {"ok": False, "error": "Your location couldn't be found."}
        self.set_home(result["lat"], result["lon"])
        return {"ok": True, "home": result}

    def streamer_mode(self) -> bool:
        return bool(self.config.get("streamer_mode"))

    def home_payload(self) -> dict:
        p = self.policy_engine.policy
        home = {
            "lat": p.home_lat,
            "lon": p.home_lon,
            "label": "Not set",
            "hidden": False,
        }
        if p.home_lat is None or p.home_lon is None:
            return home
        if self.streamer_mode():
            # Coordinates also drive the map marker and radius ring, so they are
            # withheld rather than merely relabelled.
            return {
                "lat": None,
                "lon": None,
                "label": "Hidden by streamer mode",
                "hidden": True,
            }
        home["label"] = f"{p.home_lat:.2f}, {p.home_lon:.2f}"
        # Cluster centroids give the coordinates a place name, so a home moved by
        # an accidental map click is obvious instead of just a number.
        nearest = None
        for cluster in self._clusters:
            if cluster.get("lat") is None or cluster.get("lon") is None:
                continue
            distance = policy_mod.haversine_km(
                p.home_lat, p.home_lon, cluster["lat"], cluster["lon"]
            )
            if nearest is None or distance < nearest[0]:
                nearest = (distance, cluster)
        if nearest and nearest[0] <= 150:
            place = ", ".join(
                part
                for part in (nearest[1].get("city"), nearest[1].get("region"))
                if part
            )
            if place:
                home["near"] = place
                home["label"] = f"{place} ({home['label']})"
        return home

    def clear_home(self) -> dict:
        def mutate(p: policy_mod.Policy) -> None:
            p.home_lat = None
            p.home_lon = None
            p.allow.radius_km = 0.0

        return self.update_policy(mutate)

    def apply_recommended(self, max_rtt: int = 40) -> dict:
        """Allow regions under the RTT threshold, or the nearest ones before any data exists."""

        home_lat = self.policy_engine.policy.home_lat
        home_lon = self.policy_engine.policy.home_lon

        def mutate(p: policy_mod.Policy) -> None:
            chosen = {
                r["key"]
                for r in self._regions
                if r.get("avg_rtt_ms") is not None and r["avg_rtt_ms"] <= max_rtt
            }
            if not chosen and home_lat is not None and home_lon is not None:
                located = [r for r in self._regions if r.get("lat") is not None]
                located.sort(
                    key=lambda r: policy_mod.haversine_km(
                        home_lat, home_lon, r["lat"], r["lon"]
                    )
                )
                chosen = {r["key"] for r in located[:6]}
            if not chosen:
                # Fresh seed has no measured RTT and may not have a home yet; start
                # with the densest regions so the policy is never empty.
                densest = sorted(
                    self._regions, key=lambda r: r["server_count"], reverse=True
                )
                chosen = {r["key"] for r in densest[:6]}
            p.allow.regions = sorted(chosen)
            p.deny.regions = [k for k in p.deny.regions if k not in chosen]
            p.mode = "allowlist"
            # An allowlist that admits unknown ranges is not an allowlist. New
            # ranges are denied until geolocation classifies them; soft mode
            # remains the explicit, time-limited escape hatch.
            p.unknown = "deny"

        result = self.update_policy(mutate)
        self.config["wizard_done"] = True
        _write_json(paths.config_path(), self.config)
        return result

    def seen_update(self) -> None:
        self.just_updated = False
        self.config["last_version"] = APP_VERSION
        self._save_version()

    def _save_version(self) -> bool:
        try:
            _write_json(paths.config_path(), self.config)
        except OSError as exc:
            self.log(f"could not save the version: {exc}")
            return False
        return True

    def set_setting(self, key: str, value) -> dict:
        if key not in DEFAULT_CONFIG:
            return {"ok": False, "error": f"Unknown setting: {key}"}

        if key == "start_with_windows":
            ok, error = set_run_at_startup(bool(value))
            if not ok:
                # Keep the old value on disk so the switch reflects what Windows
                # actually has, instead of claiming a task that was never created.
                return {
                    "ok": False,
                    "error": error or "Windows didn't allow the app to start by itself.",
                    "config": self.config,
                }

        self.config[key] = value
        _write_json(paths.config_path(), self.config)
        self.log(f"setting {key}={value}")

        if key == "filtering":
            self.engine.set_filtering(bool(value))
            self._guard_wake.set()
            self.on_filtering(bool(value))
        elif key == "auto_geolocate" and value:
            self._queue_geo()
        return {"ok": True, "config": self.config}

    def set_theme(self, name: str) -> dict:
        name = titlebar.normalise(name)
        if name not in titlebar.THEMES:
            return {"ok": False, "error": f"Unknown theme: {name}"}
        result = self.set_setting("theme", name)
        titlebar.apply(name)
        return result

    def set_soft_mode(self, enabled: bool, seconds: int) -> dict:
        def mutate(p: policy_mod.Policy) -> None:
            p.soft_mode.enabled = bool(enabled)
            p.soft_mode.relax_after_s = max(10, int(seconds))

        return self.update_policy(mutate)

    def set_unknown(self, mode: str) -> dict:
        if mode not in ("allow", "deny"):
            return {
                "ok": False,
                "errors": ["unknown must be allow or deny"],
                "warnings": [],
            }

        def mutate(p: policy_mod.Policy) -> None:
            p.unknown = mode

        return self.update_policy(mutate)

    def set_provider_rule(self, provider: str, rule: str) -> dict:
        """Set one provider's rule: none, allow or deny."""
        if rule not in policy_mod.PROVIDER_RULES:
            return {
                "ok": False,
                "errors": [
                    f"rule must be one of {', '.join(policy_mod.PROVIDER_RULES)}"
                ],
            }
        name = provider_label(provider)
        if not name:
            return {"ok": False, "errors": ["provider is empty"]}

        def mutate(p: policy_mod.Policy) -> None:
            p.allow.providers = [
                x for x in p.allow.providers if provider_label(x) != name
            ]
            p.deny.providers = [
                x for x in p.deny.providers if provider_label(x) != name
            ]
            if rule == "allow":
                p.allow.providers = sorted(p.allow.providers + [name])
            elif rule == "deny":
                p.deny.providers = sorted(p.deny.providers + [name])

        return self.update_policy(mutate)

    def clusters_payload(self) -> list[dict]:
        policy = self.policy_engine.policy
        allowed_keys = set(self.policy_engine.allowed_cluster_keys())
        allow_regions = set(policy.allow.regions)
        allow_countries = set(policy.allow.countries)
        out = []
        for c in self._clusters:
            in_allow = (
                c["key"] in allowed_keys
                or c["region_key"] in allow_regions
                or c["country_code"] in allow_countries
            )
            item = dict(c)
            verdict = self.policy_engine.decide("0.0.0.0", None, c)
            item["in_allow"] = in_allow and verdict["kind"] != "deny"
            item["allowed"] = verdict["allow"]
            out.append(item)
        return out

    def regions_payload(self) -> list[dict]:
        policy = self.policy_engine.policy
        clusters = self.clusters_payload()
        in_allow_regions = {c["region_key"] for c in clusters if c["in_allow"]}
        permitted_regions = {c["region_key"] for c in clusters if c["allowed"]}
        deny_regions = set(policy.deny.regions)
        deny_countries = set(policy.deny.countries)
        out = []
        for r in self._regions:
            item = dict(r)
            item["allowed"] = r["key"] in in_allow_regions
            item["blocked"] = (
                r["key"] in deny_regions or r["country_code"] in deny_countries
            )
            item["permitted"] = r["key"] in permitted_regions
            item["label"] = r["region"] or r["country"] or "Unknown"
            out.append(item)
        return out

    def servers_payload(
        self,
        query: str = "",
        show: str = "all",
        sort: str = "bytes",
        descending: bool = True,
        limit: int = 200,
    ) -> dict:
        """One page of the server list and how many entries match in total."""
        index = self.catalog.index()
        streamer = self.streamer_mode()
        page = []
        total = 0
        for row in self.catalog.servers(query, show == "played", sort, descending):
            verdict = None
            if show in ("allowed", "blocked"):
                verdict = self._range_verdict(index, row["cidr"])
                if verdict["allow"] != (show == "allowed"):
                    continue
            total += 1
            if len(page) >= limit:
                continue
            verdict = verdict or self._range_verdict(index, row["cidr"])
            row["allowed"] = verdict["allow"]
            row["verdict"] = verdict["reason"]
            row["provider"] = provider_label(row["provider"], row["asn"])
            if streamer:
                row["cidr"] = "Hidden range"
            page.append(row)
        return {"rows": page, "total": total}

    def _range_verdict(self, index, cidr: str) -> dict:
        ip = cidr.split("/")[0]
        return self.policy_engine.decide(ip, index.find(ip))

    def providers_payload(self) -> dict:
        data = self.catalog.providers()
        policy = self.policy_engine.policy
        allowed = {provider_label(name) for name in policy.allow.providers}
        denied = {provider_label(name) for name in policy.deny.providers}
        for row in data["providers"]:
            name = row["provider"]
            # Deny wins; the policy engine relies on the same order.
            row["rule"] = (
                "deny" if name in denied else "allow" if name in allowed else "none"
            )
        return data

    def matches_payload(self, limit: int = 10) -> list[dict]:
        if self._stop.is_set():
            return []
        rows = self.catalog.matches(limit)
        engine = self.policy_engine
        denied = set(engine.policy.deny.cidrs) if engine.policy else set()
        index = self.catalog.index()
        streamer = self.streamer_mode()
        out = []
        for row in rows:
            rec = index.find(row["remote_ip"])
            if rec is not None and rec.is_service:
                continue
            row["blocked"] = row.get("cidr") in denied
            row["provider"] = provider_label(rec.provider, rec.asn) if rec else ""
            row["asn"] = rec.asn if rec else 0
            if streamer:
                row["remote_ip"] = "Hidden"
                row["cidr"] = "Hidden range"
            out.append(row)
        return out

    def _read_update_result(self) -> None:
        result = updates.read_result()
        if not result:
            return
        try:
            code = int(result.get("exit_code") or 0)
        except (TypeError, ValueError):
            return
        if code not in (0, 3010):
            self._update["error"] = (
                f"Update failed (code {code}). The previous version is still installed."
            )
            self.log(f"update failed with installer code {code}")

    def _update_payload(self) -> dict:
        with self._update_lock:
            return dict(self._update)

    def _start_launch_check(self) -> None:
        if not self.config.get("check_updates", True):
            return

        def run() -> None:
            if self._stop.wait(3.0):
                return
            self.check_updates(manual=False)

        threading.Thread(target=run, name="update-launch", daemon=True).start()

    def check_updates(self, manual: bool = True) -> dict:
        with self._update_lock:
            if (
                self._update["checking"]
                or self._update["downloading"]
                or self._update["installing"]
            ):
                return {"ok": False, "error": "An update task is already running."}
            self._update.update(
                checking=True,
                manual=bool(manual),
                checked=False,
                available=False,
                version="",
                size=0,
                sha256="",
                url="",
                page="",
                downloading=False,
                progress=0,
                downloaded=False,
                installer="",
                error="",
            )
        threading.Thread(
            target=self._run_update_check, name="update-check", daemon=True
        ).start()
        return {"ok": True}

    def _run_update_check(self) -> None:
        try:
            release = updates.latest_release()
        except updates.UpdateError as exc:
            self._finish_update_check(error=str(exc))
            return
        except Exception as exc:
            self._finish_update_check(error=f"Couldn't check for updates: {exc}")
            return
        newer = updates.is_newer(release.get("version", ""), APP_VERSION)
        with self._update_lock:
            manual = bool(self._update["manual"])
            keep_error = "" if manual else self._update["error"]
            self._update.update(
                checking=False,
                checked=True,
                available=newer,
                version=release.get("version", ""),
                size=int(release.get("size") or 0),
                sha256=release.get("sha256", ""),
                url=release.get("url", "") if newer else "",
                page=release.get("page", ""),
                error=keep_error,
            )
        self.log(
            f"update check: latest {release.get('version')} "
            f"{'available' if newer else 'already current'}"
        )

    def _finish_update_check(self, error: str) -> None:
        with self._update_lock:
            self._update.update(
                checking=False, checked=True, available=False, error=error
            )
        self.log(f"update check failed: {error}")

    def download_update(self) -> dict:
        with self._update_lock:
            if self._update["downloading"] or self._update["installing"]:
                return {"ok": False, "error": "An update task is already running."}
            if not self._update["available"] or not self._update["url"]:
                return {"ok": False, "error": "No update is available."}
            version = self._update["version"]
            url = self._update["url"]
            sha = self._update["sha256"]
            size = int(self._update["size"] or 0)
            target = updates.installer_path(version)
            if target.is_file() and sha and updates.sha256_file(target) == sha:
                self._update.update(
                    downloaded=True, progress=100, installer=str(target), error=""
                )
                return {"ok": True}
            self._update.update(
                downloading=True, progress=0, downloaded=False, error=""
            )
        threading.Thread(
            target=self._run_update_download,
            args=(url, target, sha, size),
            name="update-download",
            daemon=True,
        ).start()
        return {"ok": True}

    def _run_update_download(self, url: str, target: Path, sha: str, size: int) -> None:
        def progress(done: int, total: int) -> None:
            percent = int(done * 100 / total) if total else 0
            with self._update_lock:
                self._update["progress"] = max(0, min(percent, 99))

        try:
            updates.download(url, target, sha, size, progress)
        except updates.UpdateError as exc:
            with self._update_lock:
                self._update.update(downloading=False, progress=0, error=str(exc))
            self.log(f"update download failed: {exc}")
            return
        except Exception as exc:
            with self._update_lock:
                self._update.update(
                    downloading=False, progress=0, error=f"Download failed: {exc}"
                )
            self.log(f"update download failed: {exc}")
            return
        with self._update_lock:
            self._update.update(
                downloading=False,
                progress=100,
                downloaded=True,
                installer=str(target),
                error="",
            )
        self.log(f"update downloaded: {target.name}")

    def install_update(self) -> dict:
        with self._update_lock:
            if self._update["installing"]:
                return {"ok": False, "error": "The installer is already starting."}
            if not self._update["downloaded"] or not self._update["installer"]:
                return {"ok": False, "error": "Download the update first."}
            installer = Path(self._update["installer"])
            version = self._update["version"]
        if not self.elevated:
            return {
                "ok": False,
                "error": "Restart as administrator to install updates.",
            }
        args = [] if getattr(sys, "frozen", False) else ["-m", "cod_region_filter"]
        try:
            updates.launch_installer(
                installer, Path(sys.executable), os.getpid(), version, args
            )
        except updates.UpdateError as exc:
            return {"ok": False, "error": str(exc)}
        except OSError as exc:
            return {"ok": False, "error": f"Couldn't start the installer: {exc}"}
        with self._update_lock:
            self._update["installing"] = True
        self.log(f"update installer launched: {installer.name}")
        return {"ok": True}

    def status(self) -> dict:
        capture = self.capture.status
        # Capture already enumerates the game every five seconds.
        game = capture.get("game")
        if not game:
            now = time.monotonic()
            if now - self._game_checked_at >= 5.0:
                self._game_cache = games.find_game()
                self._game_checked_at = now
            game = self._game_cache
        self.game = game
        driver_error = ""
        if not self.elevated:
            capture["status"] = "administrator required"
        elif not self.driver:
            capture["status"] = "capture unavailable"
        elif capture.get("status") == "capture error":
            driver_error = capture.get("error") or "Windows didn't start the traffic monitor."
        engine_state = self.engine.state()
        streamer = self.streamer_mode()
        if streamer:
            if engine_state.get("current"):
                engine_state["current"]["remote_ip"] = "Hidden"
                engine_state["current"]["cidr"] = "Hidden range"
            for verdict in engine_state.get("recent", []):
                verdict["ip"] = "Hidden"
            cancelled = engine_state.get("last_cancelled")
            if cancelled:
                cancelled["ip"] = "Hidden"
                cancelled["cidr"] = "Hidden range"
        return {
            "state": engine_state,
            "game": game.get("name", "") if isinstance(game, dict) else game or "",
            "capture": capture,
            "firewall": self.firewall.status,
            "elevated": self.elevated,
            "driver": self.driver,
            "driver_error": driver_error,
            "policy_error": self.policy_error,
            "summary": self.policy_engine.summary(),
            "catalog_update": dict(self._catalog_update),
            "update": self._update_payload(),
            "streamer": streamer,
        }

    def update_catalog(self) -> dict:
        with self._catalog_lock:
            if self._catalog_update["running"]:
                return {"ok": False, "error": "An update is already running."}
            self._catalog_update.update(
                running=True,
                message="Downloading public server lists",
                report=[],
                finished_at=0.0,
            )
        threading.Thread(
            target=self._run_catalog_update, name="catalog-update", daemon=True
        ).start()
        return {"ok": True}

    def _run_catalog_update(self) -> None:
        try:
            data = catalog_update.collect()
            data["report"] = self._refresh_hosts(force=True) + data["report"]
            # Insert every range first so the unlocated ones become visible to
            # the geo worker; located rows then overwrite the blanks.
            self.catalog.import_geo(
                [{"cidr": cidr} for cidr in data["ranges"]], "community", 0.15
            )
            if data["records"]:
                self.catalog.import_geo(data["records"], "community_geo", 0.55)
            self.refresh_catalog()
            reachable = [entry for entry in data["report"] if entry["ok"]]
            if reachable:
                message = "Server list updated."
                if len(reachable) < len(data["report"]):
                    message = (
                        f"Server list updated from {len(reachable)} of "
                        f"{len(data['report'])} sources."
                    )
            else:
                message = "The server lists couldn't be reached."
            report = data["report"]
        except Exception as exc:
            self._logger.exception("catalog update failed")
            message = f"The server list couldn't be updated: {exc}"
            report = []
        with self._catalog_lock:
            self._catalog_update.update(
                running=False, message=message, report=report, finished_at=time.time()
            )

    def read_log(self, limit: int = 200_000) -> dict:
        """Tail of app.log, plus the newest rotation when it still fits."""
        path = paths.log_path()
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except FileNotFoundError:
            return {"ok": False, "error": "No log file yet."}
        except OSError as exc:
            return {"ok": False, "error": str(exc)}
        backup = path.with_name(path.name + ".1")
        if len(text) < limit and backup.exists():
            try:
                older = backup.read_text(encoding="utf-8", errors="replace")
            except OSError:
                older = ""
            text = older[-limit:] + text
        return {"ok": True, "text": text[-limit:], "path": str(path)}

    def export_csv(self) -> dict:
        target = paths.roaming_dir() / "server-catalog.csv"
        try:
            path = self.catalog.export_csv(target)
        except OSError as exc:
            return {"ok": False, "error": str(exc)}
        return {"ok": True, "path": str(path)}

    def export_discovered(self) -> dict:
        if self.streamer_mode():
            return {
                "ok": False,
                "error": "Turn off streamer mode to export server addresses.",
            }
        rows = self.catalog.discovered_ranges()
        docs = Path.home() / "Documents"
        target_dir = docs if docs.is_dir() else Path.home()
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        target = target_dir / f"cod-ping-king-discovered-{stamp}.json"
        payload = {
            "format": "cod-ping-king-discovered",
            "version": 1,
            "app_version": APP_VERSION,
            "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "count": len(rows),
            "ranges": rows,
        }
        try:
            target.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        except OSError as exc:
            return {"ok": False, "error": str(exc)}
        return {"ok": True, "path": str(target), "count": len(rows)}

    def export_policy(self) -> dict:
        if self.streamer_mode():
            return {
                "ok": False,
                "error": "Turn off streamer mode to export your rules.",
            }
        docs = Path.home() / "Documents"
        target_dir = docs if docs.is_dir() else Path.home()
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        target = target_dir / f"cod-ping-king-policy-{stamp}.yaml"
        try:
            target.write_text(self.policy_text(), encoding="utf-8")
        except OSError as exc:
            return {"ok": False, "error": str(exc)}
        return {"ok": True, "path": str(target)}

    def export_diagnostics(self, text: str) -> dict:
        docs = Path.home() / "Documents"
        target_dir = docs if docs.is_dir() else Path.home()
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        target = target_dir / f"cod-ping-king-diagnostics-{stamp}.txt"
        try:
            target.write_text(text or "", encoding="utf-8")
        except OSError as exc:
            return {"ok": False, "error": str(exc)}
        return {"ok": True, "path": str(target)}

    def reset_catalog(self) -> dict:
        self.catalog.reset()
        self.catalog.seed()
        self.refresh_catalog()
        return {"ok": True}
