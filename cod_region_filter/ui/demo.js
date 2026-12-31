/* Sample data for --preview and the screenshots in the README. */

window.demoApi = (() => {
  const query = new URLSearchParams(location.search);
  const VERSION = "2.2.0";
  const offer = query.has("update") ? "2.3.0" : "";
  let updated = query.has("updated");
  const ago = (minutes) => new Date(Date.now() - minutes * 60_000).toISOString();
  const OK = { ok: true, errors: [], warnings: [] };

  // key, region, city, country, lat, lon, ping, server ranges, played
  const regions = [
    ["US-OH", "Ohio", "Columbus", "United States", 39.96, -83.0, 22, 212, 1],
    ["US-VA", "Virginia", "Ashburn", "United States", 39.04, -77.49, 28, 486, 1],
    ["US-NY", "New York", "New York", "United States", 40.71, -74.0, 31, 174, 1],
    ["CA-ON", "Ontario", "Toronto", "Canada", 43.65, -79.38, 34, 118, 1],
    ["US-IL", "Illinois", "Chicago", "United States", 41.88, -87.63, 38, 241, 1],
    ["US-GA", "Georgia", "Atlanta", "United States", 33.75, -84.39, 47, 163, 1],
    ["US-TX", "Texas", "Dallas", "United States", 32.78, -96.8, 53, 327, 1],
    ["US-CA", "California", "Los Angeles", "United States", 34.05, -118.24, 68, 402, 1],
    ["US-WA", "Washington", "Seattle", "United States", 47.61, -122.33, 74, 96, 1],
    ["CA-QC", "Quebec", "Montreal", "Canada", 45.5, -73.57, null, 71, 0],
    ["US-FL", "Florida", "Miami", "United States", 25.76, -80.19, null, 88, 0],
    ["GB-ENG", "England", "London", "United Kingdom", 51.51, -0.13, 91, 254, 1],
    ["DE-HE", "Hesse", "Frankfurt", "Germany", 50.11, 8.68, null, 298, 0],
    ["NL-NH", "North Holland", "Amsterdam", "Netherlands", 52.37, 4.9, null, 187, 0],
    ["FR-IDF", "Île-de-France", "Paris", "France", 48.86, 2.35, null, 142, 0],
    ["BR-SP", "São Paulo", "São Paulo", "Brazil", -23.55, -46.63, null, 109, 0],
    ["JP-13", "Tokyo", "Tokyo", "Japan", 35.68, 139.69, null, 176, 0],
    ["SG-SG", "Singapore", "Singapore", "Singapore", 1.35, 103.82, null, 133, 0],
    ["AU-NSW", "New South Wales", "Sydney", "Australia", -33.87, 151.21, null, 94, 0],
  ].map(([key, region, city, country, lat, lon, ping, size, played], i) => ({
    key, region, city, country, lat, lon,
    label: region,
    country_code: key.split("-")[0],
    region_code: key.split("-")[1],
    region_key: key,
    cluster_count: 1,
    server_count: size,
    avg_rtt_ms: ping,
    observed: Boolean(played),
    bytes: played ? (12 - i) * 48_000_000 : 0,
  }));

  const hosts = ["Vultr", "Google Cloud", "Microsoft Azure", "Amazon Web Services", "i3D.net"];
  // 198.18.0.0/15 is reserved for documentation and tests.
  const servers = regions.flatMap((region, i) => Array.from({ length: 12 }, (_, n) => ({
    cidr: `198.18.${i * 12 + n}.0/24`,
    city: region.city,
    region: region.region,
    region_key: region.key,
    country: region.country,
    country_code: region.country_code,
    provider: hosts[(i + n) % hosts.length],
    packets: region.observed && n < 2 ? 18_000 - i * 900 : 0,
    bytes: region.observed && n < 2 ? Math.round(region.bytes / (n + 2)) : 0,
    rtt_ms: region.observed && n < 2 ? region.avg_rtt_ms + n : null,
    last_seen: null,
  })));

  const match = (key, n, ping, seconds, minutes) => {
    const row = servers.find((s) => s.region_key === key);
    const index = servers.indexOf(row) + n;
    return { ...servers[index], rtt_ms: ping, duration_s: seconds, ended_at: ago(minutes), remote_ip: servers[index].cidr.replace("0/24", String(24 + n * 7)) };
  };
  const matches = [
    match("US-VA", 0, 29, 612, 6), match("US-OH", 1, 22, 498, 21), match("US-NY", 0, 33, 731, 34),
    match("US-TX", 0, 54, 4, 47), match("US-VA", 1, 28, 655, 60), match("US-CA", 1, 71, 3, 1500),
    match("CA-ON", 0, 35, 702, 1520),
  ];

  const home = { lat: 39.7684, lon: -86.1581, label: "Indianapolis, Indiana (39.77, -86.16)", hidden: false };
  const policy = {
    mode: query.get("mode") || "allowlist",
    unknown: "deny",
    allow: { regions: ["US-OH", "US-VA", "US-NY", "CA-ON"], clusters: [], countries: [], pins: [], providers: [], radius_km: 0 },
    deny: { regions: query.get("mode") === "blocklist" ? ["US-CA", "GB-ENG"] : [], clusters: [], countries: [], providers: [], cidrs: [] },
    max_rtt_ms: 0,
  };
  const config = {
    filtering: true,
    start_with_windows: false,
    auto_geolocate: true,
    show_seed_clusters: false,
    wizard_done: !query.has("wizard"),
    minimize_to_tray: true,
    streamer_mode: false,
    check_updates: true,
    theme: query.get("theme") || "midnight",
  };
  let update = { checking: false, checked: true, available: Boolean(offer), version: offer || VERSION, downloading: false, progress: 0, downloaded: false, installing: false, error: "" };
  let catalog = { running: false, message: "", report: [], finished_at: 0 };
  const live = {
    soft_active: false, allowed_packets: 148_233, denied_packets: 1_284, match_count: 5, cancelled_total: 2,
    last_cancelled: query.has("cancel") ? { at: Date.now() / 1000 - 20, city: "Dallas", region: "Texas", duration_s: 4 } : null,
    blocked_run: query.has("loop") ? 3 : 0,
    blocked_limit: 3,
    blocked_info: query.has("loop") ? { city: "Los Angeles", region: "California", region_key: "US-CA" } : null,
  };

  const near = (region) => {
    if (home.lat === null || !policy.allow.radius_km) return false;
    const rad = Math.PI / 180;
    const cos = Math.sin(region.lat * rad) * Math.sin(home.lat * rad)
      + Math.cos(region.lat * rad) * Math.cos(home.lat * rad) * Math.cos((region.lon - home.lon) * rad);
    return Math.acos(Math.min(1, cos)) * 6371 <= policy.allow.radius_km;
  };

  function verdict(row) {
    const { allow, deny } = policy;
    if (!config.filtering) return [true, "Filtering off"];
    if (deny.cidrs.includes(row.cidr)) return [false, `Denied range ${row.cidr}`];
    if (deny.regions.includes(row.region_key)) return [false, `Denied region ${row.region_key}`];
    if (deny.providers.includes(row.provider)) return [false, `Provider ${row.provider} blocked`];
    if (policy.mode === "blocklist") return [true, "Not in any rule"];
    const listed = allow.regions.includes(row.region_key);
    if (!listed && !near(regions.find((r) => r.key === row.region_key))) return [false, "Not in allowlist"];
    if (allow.providers.length && !allow.providers.includes(row.provider)) return [false, `Provider ${row.provider} not allowed`];
    return [true, listed ? "Allowed by region" : "Allowed by radius"];
  }
  const hide = (row) => (config.streamer_mode ? { ...row, remote_ip: "Hidden", cidr: "Hidden range" } : row);
  const judged = (row) => {
    const [allowed, why] = verdict(row);
    return hide({ ...row, allowed, reason: why, verdict: why });
  };
  const regionRows = () => regions.map((region) => {
    const blocked = policy.deny.regions.includes(region.key);
    const permitted = policy.mode === "blocklist" ? !blocked : !blocked && (policy.allow.regions.includes(region.key) || near(region));
    return { ...region, blocked, permitted, allowed: permitted };
  });
  const summary = () => ({
    ...policy,
    service_pins: 61,
    soft: { enabled: true, relax_after_s: 45 },
    empty_allowlist: policy.mode === "allowlist" && !policy.allow.regions.length && !policy.allow.radius_km,
  });
  const text = () => {
    const list = (values) => (values.length ? `\n${values.map((v) => `  - ${v}`).join("\n")}` : " []");
    return `# COD Ping King rules
mode: ${policy.mode}
unknown: ${policy.unknown}
home:
  lat: ${home.lat}
  lon: ${home.lon}
allow:
  regions:${list(policy.allow.regions)}
  clusters: []
  countries: []
  radius_km: ${policy.allow.radius_km}
  pins: []
  providers:${list(policy.allow.providers)}
deny:
  regions:${list(policy.deny.regions)}
  clusters: []
  countries: []
  cidrs:${list(policy.deny.cidrs)}
  providers:${list(policy.deny.providers)}
max_rtt_ms: ${policy.max_rtt_ms}
`;
  };
  const toggle = (list, key, wanted) => (wanted ? [...new Set([...list, key])] : list.filter((item) => item !== key));
  const allowed = (key) => { policy.deny.regions = toggle(policy.deny.regions, key, false); };

  const api = {
    poll: () => ({
      elevated: true,
      driver: true,
      driver_error: "",
      policy_error: "",
      game: query.has("closed") ? null : "cod.exe",
      capture: { running: true, status: "watching", error: "", watched: [3074, 30012, 44998], packets_per_second: 62.4 },
      firewall: { available: true, active: true, ranges: 4180, error: "" },
      summary: summary(),
      catalog_update: { ...catalog },
      update: { ...update },
      state: {
        ...live,
        filtering: config.filtering,
        current: query.has("idle") || query.has("closed") ? null : { ...judged(match("US-VA", 2, 28, 0, 0)), duration_s: 254 + Math.round(performance.now() / 1000), port: 30012 },
        recent: matches.filter((m) => !judged(m).allowed).map((m) => ({ ip: hide(m).remote_ip, port: 30012, reason: judged(m).reason, at: m.ended_at, denied: true })),
      },
      matches: matches.map((m) => ({ ...judged(m), blocked: policy.deny.cidrs.includes(m.cidr) })),
      regions: regionRows(),
    }),
    bootstrap: () => ({
      ...api.poll(),
      version: VERSION,
      just_updated: updated,
      config: { ...config },
      streamer: config.streamer_mode,
      policy_text: config.streamer_mode ? "" : text(),
      policy_home: config.streamer_mode ? { lat: null, lon: null, label: "Hidden by streamer mode", hidden: true } : { ...home },
      stats: { ranges: 6442, observed_ranges: 214 },
      clusters: regionRows(),
      paths: { policy: "%APPDATA%\\cod-ping-king\\policy.yaml" },
    }),
    get_servers(search = "", show = "all", sort = "bytes", descending = true) {
      const words = search.toLowerCase();
      const rows = servers.map(judged).filter((row) => (!words || `${row.cidr} ${row.city} ${row.region} ${row.country} ${row.provider}`.toLowerCase().includes(words))
        && (show === "all" || (show === "played" ? row.packets : row.allowed === (show === "allowed"))));
      const empty = (row) => row[sort] === null || row[sort] === "" || row[sort] === 0;
      rows.sort((a, b) => empty(a) - empty(b) || (a[sort] > b[sort] ? 1 : a[sort] < b[sort] ? -1 : 0) * (descending ? -1 : 1));
      return { rows: rows.slice(0, 200), total: rows.length };
    },
    get_providers: () => ({
      unknown: 38,
      providers: hosts.map((provider, i) => ({
        provider, servers: [2140, 1986, 1204, 731, 343][i], regions: [21, 19, 17, 12, 8][i],
        avg_rtt_ms: [31, 34, 41, 58, null][i], bytes: [1.3e9, 9.2e8, 4.4e8, 2.1e8, 0][i],
        rule: policy.deny.providers.includes(provider) ? "deny" : policy.allow.providers.includes(provider) ? "allow" : "none",
      })),
    }),
    validate_policy: () => OK,
    save_policy: () => OK,
    set_regions(keys, on) {
      for (const key of keys) {
        policy.allow.regions = toggle(policy.allow.regions, key, on);
        if (on) allowed(key);
      }
      return OK;
    },
    set_regions_blocked(keys, blocked) {
      for (const key of keys) {
        policy.deny.regions = toggle(policy.deny.regions, key, blocked);
        if (policy.mode === "allowlist" || blocked) policy.allow.regions = toggle(policy.allow.regions, key, !blocked);
      }
      return OK;
    },
    set_region_blocked: (key, blocked) => api.set_regions_blocked([key], blocked),
    clear_blocked_regions() { policy.deny.regions = []; return OK; },
    apply_recommended(limit) {
      policy.mode = "allowlist";
      policy.allow.regions = regions.filter((r) => r.avg_rtt_ms && r.avg_rtt_ms <= limit).map((r) => r.key);
      return OK;
    },
    set_radius(km) { policy.allow.radius_km = km; return OK; },
    set_home(lat, lon) {
      Object.assign(home, { lat, lon, label: `${lat.toFixed(2)}, ${lon.toFixed(2)}` });
      return OK;
    },
    detect_home() {
      Object.assign(home, { lat: 39.7684, lon: -86.1581, label: "Indianapolis, Indiana (39.77, -86.16)" });
      return OK;
    },
    clear_home() {
      Object.assign(home, { lat: null, lon: null, label: "Not set" });
      policy.allow.radius_km = 0;
      return OK;
    },
    set_setting(key, value) { config[key] = value; return OK; },
    set_theme: (name) => api.set_setting("theme", name),
    set_filtering: (value) => api.set_setting("filtering", value),
    set_unknown(value) { policy.unknown = value; return OK; },
    set_provider_rule(provider, rule) {
      policy.allow.providers = toggle(policy.allow.providers, provider, rule === "allow");
      policy.deny.providers = toggle(policy.deny.providers, provider, rule === "deny");
      return OK;
    },
    block_server(ip, blocked) {
      policy.deny.cidrs = toggle(policy.deny.cidrs, ip.replace(/\d+$/, "0/24"), blocked);
      return OK;
    },
    check_updates() {
      update = { ...update, checking: true, checked: false };
      setTimeout(() => { update = { ...update, checking: false, checked: true }; }, 700);
      return OK;
    },
    download_update() {
      update = { ...update, downloading: true, progress: 0 };
      const timer = setInterval(() => {
        update.progress = Math.min(100, update.progress + 18);
        if (update.progress < 100) return;
        clearInterval(timer);
        update = { ...update, downloading: false, downloaded: true };
      }, 240);
      return OK;
    },
    install_update() { update = { ...update, installing: true }; return OK; },
    update_catalog() {
      catalog = { running: true, message: "Downloading public server lists", report: [] };
      setTimeout(() => { catalog = { running: false, message: "Server list updated.", report: [{ ok: true }] }; }, 1500);
      return OK;
    },
    reset_catalog: () => OK,
    restart_capture: () => OK,
    read_log: () => ({ ok: true, text: "Sample log" }),
    open_folder: () => OK,
    open_donation: () => OK,
    seen_update: () => { updated = false; return OK; },
    relaunch_admin: () => ({ ok: false, error: "Not available in the preview." }),
    quit: () => OK,
    export_csv: () => ({ ok: true, path: "%APPDATA%\\cod-ping-king\\server-catalog.csv" }),
    export_discovered: () => ({ ok: true, path: "%USERPROFILE%\\Documents\\cod-ping-king-discovered.json" }),
    export_policy: () => ({ ok: true, path: "%USERPROFILE%\\Documents\\cod-ping-king-policy.yaml" }),
    export_diagnostics: () => ({ ok: true, path: "%USERPROFILE%\\Documents\\cod-ping-king-diagnostics.txt" }),
  };
  return api;
})();
