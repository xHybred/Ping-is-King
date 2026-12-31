/* COD Ping King interface. No framework, no build step. */

const ICONS = {
  dashboard: '<rect x="4" y="4" width="6.5" height="6.5" rx="1.5"/><rect x="13.5" y="4" width="6.5" height="6.5" rx="1.5"/><rect x="4" y="13.5" width="6.5" height="6.5" rx="1.5"/><rect x="13.5" y="13.5" width="6.5" height="6.5" rx="1.5"/>',
  regions: '<path d="M12 21s7-6.1 7-11.2A7 7 0 0 0 5 9.8C5 14.9 12 21 12 21Z"/><circle cx="12" cy="9.8" r="2.5"/>',
  servers: '<rect x="3.5" y="4" width="17" height="6.5" rx="1.8"/><rect x="3.5" y="13.5" width="17" height="6.5" rx="1.8"/><path d="M7.2 7.2h.01M7.2 16.7h.01"/>',
  rules: '<path d="M4 7h9M17 7h3M4 17h3M11 17h9"/><circle cx="15" cy="7" r="2"/><circle cx="9" cy="17" r="2"/>',
  diagnostics: '<path d="M3.5 12h4l2.5-7 4 14 2.5-7h4"/>',
  settings: '<circle cx="12" cy="12" r="3.2"/><path d="M12 3.5v2.3M12 18.2v2.3M3.5 12h2.3M18.2 12h2.3M6 6l1.6 1.6M16.4 16.4 18 18M18 6l-1.6 1.6M7.6 16.4 6 18"/>',
  search: '<circle cx="11" cy="11" r="6"/><path d="m15.5 15.5 4 4"/>',
  plus: '<path d="M12 6v12M6 12h12"/>',
  heart: '<path d="M12 20 4.7 12.6a4.7 4.7 0 0 1 6.6-6.7l.7.7.7-.7a4.7 4.7 0 0 1 6.6 6.7Z"/>',
  minus: '<path d="M6 12h12"/>',
  home: '<path d="m4.5 11.5 7.5-7 7.5 7M6.5 10v9.5h11V10"/>',
  world: '<circle cx="12" cy="12" r="8"/><path d="M4 12h16M12 4c5 5 5 11 0 16M12 4c-5 5-5 11 0 16"/>',
};

const SCREENS = {
  dashboard: ["Dashboard", "The server you're on and the ones before it."],
  regions: ["Regions", "Pick the places that may host your matches."],
  servers: ["Servers", "Every server the app knows, and whether you can be put on it."],
  rules: ["Rules", "Edit the rules file directly for finer control."],
  diagnostics: ["Diagnostics", "What the app sees right now."],
  settings: ["Settings", "Changes apply right away."],
};

const params = new URLSearchParams(location.search);
// Docs screenshots pass "clean" to keep the sample data notice out of the frame.
const CLEAN = params.has("clean");
const RECOMMENDED_MS = 40;

const state = {
  boot: null,
  demo: false,
  busy: false,
  screen: "dashboard",
  dismissed: { loop: false, cancel: 0 },
  region: { filter: "all", query: "", pending: {} },
  server: { tab: "servers", filter: "all", query: "", sort: "bytes", descending: true, request: 0 },
  showAll: false,
  view: null,
  policyDirty: false,
  updateRequested: false,
  updateChecking: false,
  wizardShown: false,
};

let bridge;
function apiReady() {
  bridge ||= new Promise((resolve) => {
    const live = () => window.pywebview && window.pywebview.api;
    const useDemo = () => {
      state.demo = true;
      const script = document.createElement("script");
      script.src = "demo.js";
      script.onload = () => resolve(window.demoApi);
      document.head.appendChild(script);
    };
    if (params.has("demo")) return useDemo();
    if (live()) return resolve(window.pywebview.api);
    // pywebview adds its bridge after the page scripts have started.
    const timer = setTimeout(useDemo, 4000);
    window.addEventListener("pywebviewready", () => {
      clearTimeout(timer);
      resolve(window.pywebview.api);
    }, { once: true });
  });
  return bridge;
}

async function call(method, ...args) {
  return (await apiReady())[method](...args);
}

const $ = (selector) => document.querySelector(selector);
const $$ = (selector) => Array.from(document.querySelectorAll(selector));
const on = (selector, event, handler) => $(selector).addEventListener(event, handler);

function esc(value) {
  return String(value ?? "").replace(/[&<>"']/g, (ch) => `&#${ch.charCodeAt(0)};`);
}

// Polling repaints every two seconds. Untouched text keeps its selection,
// scroll position and hover state.
function setHTML(target, html) {
  const el = typeof target === "string" ? $(target) : target;
  if (el.lastHTML === html) return false;
  el.lastHTML = html;
  el.innerHTML = html;
  return true;
}

function setText(selector, text) {
  const el = $(selector);
  if (el.textContent !== String(text)) el.textContent = text;
}

function setSegment(selector, value) {
  $$(`${selector} button`).forEach((button) => {
    const active = button.dataset.value === value;
    button.classList.toggle("is-active", active);
    button.setAttribute("aria-pressed", active);
  });
}

function facts(selector, rows) {
  setHTML(selector, rows.map(([name, value]) => `<dt>${esc(name)}</dt><dd>${esc(value)}</dd>`).join(""));
}

const count = (n) => (n || 0).toLocaleString();
const plural = (n, word) => `${count(n)} ${word}${n === 1 ? "" : "s"}`;
const place = (...parts) => [...new Set(parts.filter(Boolean))].join(", ");

function bytes(n) {
  if (!n) return "–";
  const units = ["B", "KB", "MB", "GB", "TB"];
  let unit = 0;
  while (n >= 1024 && unit < units.length - 1) { n /= 1024; unit += 1; }
  return `${n >= 100 || unit === 0 ? Math.round(n) : n.toFixed(1)} ${units[unit]}`;
}

function duration(seconds) {
  if (seconds === null || seconds === undefined) return "–";
  const minutes = Math.floor(seconds / 60);
  const rest = Math.round(seconds % 60);
  return minutes ? `${minutes}m ${String(rest).padStart(2, "0")}s` : `${rest}s`;
}

function pingClass(ms) {
  if (!ms) return "";
  return ms <= RECOMMENDED_MS ? "good" : ms <= 80 ? "fair" : "poor";
}

const ping = (ms) => (ms ? `<span class="${pingClass(ms)}">${Math.round(ms)} ms</span>` : "–");

function when(iso) {
  const date = new Date(iso || "");
  if (Number.isNaN(date.getTime())) return "–";
  const time = date.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
  const midnight = new Date().setHours(0, 0, 0, 0);
  if (date >= midnight) return `Today, ${time}`;
  if (date >= midnight - 86_400_000) return `Yesterday, ${time}`;
  return date.toLocaleDateString([], { day: "numeric", month: "short", year: "numeric" });
}

const REASONS = [
  [/^Allowed by region$/, "In your regions"],
  [/^Allowed by country$/, "Country is allowed"],
  [/^Allowed by cluster$/, "City is allowed"],
  [/^Allowed by radius$/, "Close to home"],
  [/^Allowed by pin$/, "Address is allowed"],
  [/^Not in allowlist$/, "Outside your regions"],
  [/^Not in any rule$/, "Not on your block list"],
  [/^Denied range/, "You blocked this server"],
  [/^(Region denied|Denied region)/, "Region is blocked"],
  [/^Denied country/, "Country is blocked"],
  [/^Provider (.+) blocked$/, "$1 is blocked"],
  [/^Provider (.+) not allowed$/, "$1 isn't one of your hosts"],
  [/^RTT (\d+) ms over limit$/, "$1 ms is over your ping limit"],
  [/^Unclassified endpoint/, "Location unknown"],
  [/^Filtering off$/, "Filtering was off"],
  [/^Soft mode/, "Let through after a long search"],
  [/^Platform traffic$/, "Lobby or voice server"],
  [/^Not a game session yet$/, "Checking this server"],
  [/^Game service endpoint$/, "Game service"],
  [/^Outside your rules, not blocked/, "Outside your rules, but not blocked"],
];

function reason(text = "") {
  for (const [pattern, words] of REASONS) {
    const hit = pattern.exec(text);
    if (hit) return words.replace("$1", hit[1]);
  }
  return text;
}

function toast(message, kind = "") {
  if (!message) return;
  const el = document.createElement("div");
  el.className = `toast ${kind}`;
  el.textContent = message;
  $("#toasts").appendChild(el);
  setTimeout(() => {
    el.classList.add("leaving");
    setTimeout(() => el.remove(), 200);
  }, kind === "bad" ? 6000 : 3000);
}

function failure(result, fallback) {
  return ((result && result.errors) || []).join(" ") || (result && result.error) || fallback;
}

async function copy(text, message) {
  try {
    await navigator.clipboard.writeText(text);
  } catch {
    // file:// pages may not have clipboard permission.
    const area = document.createElement("textarea");
    area.value = text;
    document.body.appendChild(area);
    area.select();
    const copied = document.execCommand("copy");
    area.remove();
    if (!copied) return toast("Windows didn't allow access to the clipboard.", "bad");
  }
  toast(message);
}

function ask(title, text, action, danger = false) {
  const dialog = $("#confirm");
  $("#confirm-title").textContent = title;
  $("#confirm-text").textContent = text;
  $("#confirm-yes").textContent = action;
  $("#confirm-yes").className = `btn ${danger ? "btn-danger" : "btn-primary"}`;
  dialog.returnValue = "";
  dialog.showModal();
  return new Promise((resolve) => {
    dialog.addEventListener("close", () => resolve(dialog.returnValue === "yes"), { once: true });
  });
}

const blocklist = () => (state.boot.summary || {}).mode === "blocklist";

function openDonate(title) {
  $("#donate-title").textContent = title;
  $("#donate").showModal();
}

function showUpdated() {
  const { just_updated: updated, config, version } = state.boot;
  if (!updated || !config.wizard_done || document.hidden || $("dialog[open]")) return;
  state.boot.just_updated = false;
  openDonate(`Updated to ${version}`);
  call("seen_update");
}

function nav(screen) {
  state.screen = screen;
  $$(".nav-item").forEach((el) => {
    el.classList.toggle("is-active", el.dataset.screen === screen);
    el.toggleAttribute("aria-current", el.dataset.screen === screen);
  });
  $$(".screen").forEach((el) => el.classList.toggle("is-active", el.id === `screen-${screen}`));
  $$(".topbar-actions").forEach((el) => { el.hidden = el.dataset.for !== screen; });
  [$("#screen-title").textContent, $("#screen-sub").textContent] = SCREENS[screen];
  if (state.boot) refresh();
}

function render() {
  renderFrame();
  RENDER[state.screen]();
}

function renderFrame() {
  const { state: live, game, firewall = {}, update = {} } = state.boot;
  let status = ["ok", "Filtering on", game ? "Game running" : "Game not running"];
  if (!state.boot.elevated) status = ["warn", "Not filtering", "Needs administrator"];
  else if (captureError()) status = ["warn", "Not filtering", "Can't see game traffic"];
  else if (!live.filtering) status = ["warn", "Filtering off", "All servers allowed"];
  else if (firewall.error) status = ["warn", "Blocking failed", "Trying again"];
  else if (live.soft_active) status = ["warn", "Filtering on", "Unknown servers let in"];
  $("#power-dot").className = `dot ${status[0]}`;
  setText("#power-title", status[1]);
  setText("#power-sub", status[2]);
  $("#power-switch").checked = Boolean(live.filtering);
  $("#rules-badge").hidden = !state.boot.policy_error;

  const offer = $("#rail-update");
  offer.hidden = !update.available;
  offer.disabled = Boolean(update.downloading || update.installing);
  setText("#rail-update", update.installing ? "Installing update"
    : update.downloading ? `Downloading ${update.progress || 0}%`
      : `Update to ${update.version}`);
  renderNotices();
}

function captureError() {
  const { elevated, driver, driver_error: error } = state.boot;
  if (!elevated) return "";
  return error || (driver ? "" : "Reinstall the app to repair it.");
}

function renderNotices() {
  const { boot } = state;
  const live = boot.state;
  const notices = [];
  const add = (title, text, buttons = [], tone = "") => notices.push(
    `<div class="notice ${tone}"><p><strong>${esc(title)}</strong>${esc(text)}</p><div class="buttons">${buttons
      .map(([action, label]) => `<button class="btn btn-small" data-notice="${action}">${esc(label)}</button>`).join("")}</div></div>`
  );

  if (!boot.elevated) {
    add("The app needs administrator rights to block servers.", "", [["elevate", "Restart as administrator"]]);
  }
  if (captureError()) {
    add("The app can't see game traffic, so nothing is blocked.", captureError(), [["retry", "Try again"]]);
  }
  if (boot.policy_error) {
    add("Your last rules edit wasn't applied.", boot.policy_error, [["rules", "Open Rules"]]);
  }

  const info = live.blocked_info;
  const stuck = live.blocked_run >= (live.blocked_limit || 3);
  if (!stuck) state.dismissed.loop = false;
  if (live.filtering && stuck && info && !state.dismissed.loop) {
    const where = info.city || "an unknown place";
    add("No allowed server found.", `${live.blocked_run} servers were blocked in ten minutes, the last one in ${where}.`, [
      ...(info.region_key ? [["loop-allow", `Allow ${info.region || "this region"}`]] : []),
      ["loop-pause", "Turn filtering off"],
      ["loop-dismiss", "Dismiss"],
    ]);
  }

  const cancelled = live.last_cancelled;
  if (cancelled && cancelled.at !== state.dismissed.cancel && Date.now() / 1000 - cancelled.at < 600) {
    add("Match blocked.", `${cancelled.city || "The server"} isn't allowed by your rules${cancelled.duration_s ? `, so you were cut off after ${duration(cancelled.duration_s)}` : ""}.`,
      [["cancel-dismiss", "Dismiss"]]);
  }
  if (!boot.config.wizard_done && !CLEAN) {
    add("Nothing is blocked yet.", "Choose the regions you want to play in.", [["setup", "Set up"]], "info");
  }
  if (state.demo && !CLEAN) add("Preview.", "You're looking at sample data.", [], "info");
  setHTML("#notices", notices.slice(0, 2).join(""));
}

const NOTICE_ACTIONS = {
  async elevate() {
    const result = await call("relaunch_admin");
    if (!result.ok) toast(failure(result, "Windows didn't grant administrator rights."), "bad");
  },
  async retry() {
    const result = await call("restart_capture");
    if (result.ok === false) toast(failure(result, "Still no access to game traffic."), "bad");
    refresh();
  },
  rules: () => nav("rules"),
  "loop-allow": () => {
    state.dismissed.loop = true;
    const info = state.boot.state.blocked_info;
    mutate(call("set_region_blocked", info.region_key, false), `${info.region || "Region"} allowed`);
  },
  "loop-pause": () => {
    state.dismissed.loop = true;
    setFiltering(false);
  },
  "loop-dismiss": () => {
    state.dismissed.loop = true;
    renderNotices();
  },
  "cancel-dismiss": () => {
    state.dismissed.cancel = state.boot.state.last_cancelled.at;
    renderNotices();
  },
  setup: () => openWizard(1),
};

function renderDashboard() {
  const { boot } = state;
  const { current } = boot.state;

  $("#hero-foot").hidden = !current;
  $("#hero-ping-box").hidden = !(current && current.rtt_ms);
  if (current) {
    $("#hero-tag").className = `tag ${current.allowed ? "ok" : "bad"}`;
    setText("#hero-tag", current.allowed ? "Connected" : "Blocked");
    setText("#hero-why", reason(current.reason));
    setText("#hero-city", current.city || "Unknown location");
    setText("#hero-place", place(current.region, current.country) || "Looking up where this server is");
    setText("#hero-ping", Math.round(current.rtt_ms || 0));
    $("#hero-ping-box").className = `hero-ping ${pingClass(current.rtt_ms)}`;
    setText("#hero-time", duration(current.duration_s));
    setText("#hero-host", current.provider || "Unknown");
    setText("#hero-ip", current.remote_ip);
    const button = $("#hero-action");
    button.hidden = !current.region_key;
    button.className = `btn ${current.allowed ? "btn-danger" : "btn-primary"}`;
    setText("#hero-action", `${current.allowed ? "Block" : "Allow"} ${current.region || "this region"}`);
  } else {
    const denied = (boot.state.recent || []).find((entry) => entry.denied);
    const fresh = denied && Date.now() - Date.parse(denied.at) < 300_000;
    $("#hero-tag").className = "tag";
    setText("#hero-tag", boot.game ? "Ready" : "Game closed");
    setText("#hero-why", fresh ? `Just blocked a server: ${reason(denied.reason)}` : "");
    setText("#hero-city", boot.game ? "No match yet" : "Call of Duty isn't running");
    setText("#hero-place", boot.game ? "Your server shows up here when a match starts." : "Start the game and this screen fills in by itself.");
  }

  const blocking = blocklist();
  setText("#yours-title", blocking ? "Blocked regions" : "Your regions");
  const listed = (boot.regions || [])
    .filter((region) => (blocking ? region.blocked : region.allowed))
    .sort((a, b) => (a.avg_rtt_ms || 999) - (b.avg_rtt_ms || 999));
  const shown = listed.length > 6 ? listed.slice(0, 5) : listed;
  setHTML("#yours", shown.map((region) => `<div><span>${esc(region.label)}</span>${ping(region.avg_rtt_ms)}</div>`).join("")
    + (listed.length > shown.length ? `<div class="muted"><span>${listed.length - shown.length} more</span></div>` : "")
    || `<p class="muted">${blocking ? "No region is blocked, so matches can be anywhere." : "None allowed, so no match can start. Add at least one region."}</p>`);

  const matches = boot.matches || [];
  const canBlock = !boot.config.streamer_mode;
  setHTML("#matches-table tbody", matches.map((match) => `<tr>
    <td><strong>${esc(match.city || "Unknown location")}</strong><span class="sub">${esc(place(match.region, match.country))}</span></td>
    <td>${esc(match.provider || "Unknown")}<span class="sub mono">${esc(match.remote_ip)}</span></td>
    <td class="num">${ping(match.rtt_ms)}</td>
    <td class="num">${duration(match.duration_s)}</td>
    <td>${when(match.ended_at)}</td>
    <td><span class="result ${match.allowed ? "good" : "poor"}">${match.allowed ? "Played" : "Blocked"}</span><span class="sub">${esc(reason(match.reason))}</span></td>
    ${canBlock ? `<td><button class="btn btn-small" data-ip="${esc(match.remote_ip)}" data-blocked="${match.blocked ? 1 : ""}" title="${match.blocked ? "Allow this server again" : "Never play on this server again"}">${match.blocked ? "Unblock" : "Block"}</button></td>` : "<td></td>"}
  </tr>`).join(""));
  $("#matches-table").hidden = !matches.length;
  $("#matches-empty").hidden = matches.length > 0;
}

// The land outline in world.js is a Mercator projection at half height.
const WORLD = 1000;
const TOP = 30;
const BOTTOM = 735;

const mapX = (lon) => ((lon + 180) / 360) * WORLD;
const mapLon = (x) => (x / WORLD) * 360 - 180;
function mapY(lat) {
  const rad = (Math.max(-85, Math.min(85, lat)) * Math.PI) / 180;
  return ((1 - Math.log(Math.tan(rad) + 1 / Math.cos(rad)) / Math.PI) / 2) * WORLD;
}
const mapLat = (y) => (Math.atan(Math.sinh(Math.PI - (2 * Math.PI * y) / WORLD)) * 180) / Math.PI;

const map = { width: 0, height: 0, frame: 0 };

function homeOf(boot) {
  const home = boot.policy_home || {};
  return typeof home.lat === "number" ? home : null;
}

function homeName() {
  const home = state.boot.policy_home || {};
  // The label ends in coordinates, which only help when there is no place name.
  return home.hidden ? "Hidden" : homeOf(state.boot) ? home.label.replace(/ \(.*\)$/, "") : "Not set";
}

function homeView() {
  const home = homeOf(state.boot);
  return home ? { x: mapX(home.lon), y: mapY(home.lat), scale: (map.width / WORLD) * 5 } : { x: 500, y: 380, scale: 0 };
}

function clampView(view) {
  const smallest = map.width / WORLD;
  view.scale = Math.max(smallest, Math.min(smallest * 24, view.scale));
  const halfX = map.width / 2 / view.scale;
  const halfY = map.height / 2 / view.scale;
  view.x = Math.max(halfX, Math.min(WORLD - halfX, view.x));
  view.y = halfY * 2 > BOTTOM - TOP ? (TOP + BOTTOM) / 2 : Math.max(TOP + halfY, Math.min(BOTTOM - halfY, view.y));
  return view;
}

function drawMap() {
  map.frame ||= requestAnimationFrame(() => {
    map.frame = 0;
    renderMap();
  });
}

function renderMap() {
  const { boot } = state;
  if (!boot || !map.width) return;
  const view = clampView(state.view ||= homeView());
  const left = map.width / 2 - view.x * view.scale;
  const top = map.height / 2 - view.y * view.scale;
  const project = (lon, lat) => [mapX(lon) * view.scale + left, mapY(lat) * view.scale + top];
  $("#map-land").setAttribute("transform", `translate(${left.toFixed(2)} ${top.toFixed(2)}) scale(${view.scale.toFixed(4)} ${(view.scale * 2).toFixed(4)})`);

  const parts = [];
  const home = homeOf(boot);
  const radius = ((boot.summary || {}).allow || {}).radius_km || 0;
  if (home && radius) parts.push(`<polygon class="home-ring" points="${circle(home, radius, project)}"/>`);

  const dots = (boot.clusters || [])
    .filter((c) => state.showAll || c.observed || c.allowed)
    .map((c) => {
      const [x, y] = project(c.lon, c.lat);
      return { c, x, y, r: Math.min(8, 3.2 + Math.sqrt(c.server_count || 1) * 0.25) };
    })
    .filter((d) => d.x > -10 && d.x < map.width + 10 && d.y > -10 && d.y < map.height + 10)
    .sort((a, b) => a.c.allowed - b.c.allowed || a.c.bytes - b.c.bytes);
  for (const d of dots) {
    parts.push(`<g class="place ${d.c.allowed ? "ok" : ""}" data-key="${esc(d.c.key)}"><circle cx="${d.x.toFixed(1)}" cy="${d.y.toFixed(1)}" r="${d.r.toFixed(1)}"/></g>`);
  }

  const taken = dots.map((d) => [d.x - d.r, d.y - d.r, d.x + d.r, d.y + d.r]);
  const label = (text, x, y, r) => {
    const width = text.length * 6.2;
    for (const right of [true, false]) {
      const start = right ? x + r + 4 : x - r - 4 - width;
      const box = [start, y - 7, start + width, y + 7];
      if (box[0] < 4 || box[2] > map.width - 4) continue;
      if (taken.some((b) => box[0] < b[2] && box[2] > b[0] && box[1] < b[3] && box[3] > b[1])) continue;
      taken.push(box);
      parts.push(`<text x="${(right ? start : start + width).toFixed(1)}" y="${(y + 4).toFixed(1)}" ${right ? "" : 'text-anchor="end"'}>${esc(text)}</text>`);
      return;
    }
  };
  if (home) {
    const [x, y] = project(home.lon, home.lat);
    parts.push(`<circle class="home-dot" cx="${x.toFixed(1)}" cy="${y.toFixed(1)}" r="5"/>`);
    taken.push([x - 6, y - 6, x + 6, y + 6]);
    label("Home", x, y, 5);
  }
  for (const d of dots.slice().reverse().slice(0, 30)) label(d.c.city || d.c.region || "", d.x, d.y, d.r);
  setHTML("#map-marks", parts.join(""));
}

function circle(home, km, project) {
  const points = [];
  const angle = km / 6371;
  const lat = (home.lat * Math.PI) / 180;
  const lon = (home.lon * Math.PI) / 180;
  for (let i = 0; i < 72; i += 1) {
    const bearing = (i / 36) * Math.PI;
    const lat2 = Math.asin(Math.sin(lat) * Math.cos(angle) + Math.cos(lat) * Math.sin(angle) * Math.cos(bearing));
    const lon2 = lon + Math.atan2(Math.sin(bearing) * Math.sin(angle) * Math.cos(lat), Math.cos(angle) - Math.sin(lat) * Math.sin(lat2));
    points.push(project((lon2 * 180) / Math.PI, (lat2 * 180) / Math.PI).map((n) => n.toFixed(1)).join(","));
  }
  return points.join(" ");
}

function mapPoint(event) {
  const box = $("#map").getBoundingClientRect();
  const { view } = state;
  return {
    x: (event.clientX - box.left - map.width / 2) / view.scale + view.x,
    y: (event.clientY - box.top - map.height / 2) / view.scale + view.y,
  };
}

function zoomMap(factor, anchor = state.view) {
  const { view } = state;
  const before = view.scale;
  view.scale *= factor;
  clampView(view);
  const kept = before / view.scale;
  view.x = anchor.x - (anchor.x - view.x) * kept;
  view.y = anchor.y - (anchor.y - view.y) * kept;
  drawMap();
}

function showTip(event) {
  const target = event && event.target.closest(".place");
  const tip = $("#map-tip");
  tip.hidden = !target;
  if (!target) return;
  const c = state.boot.clusters.find((item) => item.key === target.dataset.key);
  if (!c) return;
  setHTML(tip, `<strong>${esc(c.city || "Unknown")}</strong><span class="muted">${esc(place(c.region, c.country))}</span><br>${c.avg_rtt_ms ? `${ping(c.avg_rtt_ms)} · ` : ""}${c.allowed ? "Allowed" : "Blocked"}`);
  const box = $("#map").getBoundingClientRect();
  const x = event.clientX - box.left;
  const y = event.clientY - box.top;
  tip.style.left = `${Math.min(x + 14, map.width - tip.offsetWidth - 8)}px`;
  tip.style.top = `${y + 16 + tip.offsetHeight > map.height ? y - tip.offsetHeight - 10 : y + 16}px`;
}

function bindMap() {
  const svg = $("#map");
  setHTML("#map-land", `<path d="${WORLD_LAND_PATH}"/>`);
  new ResizeObserver(([entry]) => {
    const { width, height } = entry.contentRect;
    if (!width) return;
    if (state.view && map.width) state.view.scale *= width / map.width;
    Object.assign(map, { width, height });
    renderMap();
  }).observe($("#map-shell"));

  svg.addEventListener("wheel", (event) => {
    event.preventDefault();
    showTip(null);
    zoomMap(event.deltaY > 0 ? 0.8 : 1.25, mapPoint(event));
  }, { passive: false });

  let drag = null;
  // Pointer capture makes the map itself the target of the events that follow.
  let pressed = null;
  svg.addEventListener("pointerdown", (event) => {
    if (event.button !== 0 || !state.view) return;
    pressed = event.target.closest(".place");
    drag = { x: event.clientX, y: event.clientY, view: { ...state.view }, place: pressed, moved: false };
    svg.setPointerCapture(event.pointerId);
  });
  svg.addEventListener("pointermove", (event) => {
    if (!drag) return showTip(event);
    const dx = event.clientX - drag.x;
    const dy = event.clientY - drag.y;
    if (!drag.moved && Math.abs(dx) + Math.abs(dy) < 4) return;
    drag.moved = true;
    svg.classList.add("is-dragging");
    showTip(null);
    state.view.x = drag.view.x - dx / state.view.scale;
    state.view.y = drag.view.y - dy / state.view.scale;
    drawMap();
  });
  const release = () => {
    if (drag && !drag.moved && drag.place) revealRegion(drag.place.dataset.key);
    drag = null;
    svg.classList.remove("is-dragging");
  };
  svg.addEventListener("pointerup", release);
  svg.addEventListener("pointercancel", () => { drag = null; svg.classList.remove("is-dragging"); });
  svg.addEventListener("pointerleave", () => showTip(null));
  svg.addEventListener("dblclick", async (event) => {
    if (pressed) return;
    if (state.boot.config.streamer_mode) return toast("Turn off streamer mode to move your home.", "bad");
    const { x, y } = mapPoint(event);
    const done = await mutate(call("set_home", mapLat(y), mapLon(x)));
    if (done) toast(`Home is now ${homeName()}`);
  });

  on("#map-zoom-in", "click", () => zoomMap(1.5));
  on("#map-zoom-out", "click", () => zoomMap(1 / 1.5));
  on("#map-world", "click", () => { state.view = { x: 500, y: 380, scale: 0 }; renderMap(); });
  on("#map-home", "click", () => {
    if (!homeOf(state.boot)) return toast("Set your home first.", "bad");
    state.view = homeView();
    renderMap();
  });
}

function regionOn(region) {
  const pending = state.region.pending[region.key];
  return pending !== undefined ? pending : blocklist() ? region.permitted : region.allowed;
}

function visibleRegions() {
  const query = state.region.query.trim().toLowerCase();
  return (state.boot.regions || [])
    .filter((region) => {
      if (state.region.filter === "played" && !region.observed) return false;
      if (state.region.filter === "allowed" && !regionOn(region)) return false;
      return !query || `${region.label} ${region.country} ${region.region_code}`.toLowerCase().includes(query);
    })
    .sort((a, b) => (a.avg_rtt_ms || 9999) - (b.avg_rtt_ms || 9999) || a.label.localeCompare(b.label));
}

function renderRegions() {
  const { boot } = state;
  const all = boot.regions || [];
  const visible = visibleRegions();
  const sizes = {};
  for (const region of all) sizes[region.country_code] = (sizes[region.country_code] || 0) + 1;
  const groups = new Map();
  for (const region of visible) {
    if (!groups.has(region.country_code)) groups.set(region.country_code, []);
    groups.get(region.country_code).push(region);
  }

  const html = [];
  const row = (region, child) => `<label class="region-row ${child ? "child" : ""}" data-key="${esc(region.key)}">
    <input type="checkbox" data-region="${esc(region.key)}" ${regionOn(region) ? "checked" : ""}>
    <span class="name">${esc(region.label)}${child || region.label === region.country ? "" : `<span>${esc(region.country)}</span>`}</span>
    <span class="side ${pingClass(region.avg_rtt_ms)}">${region.avg_rtt_ms ? `${region.avg_rtt_ms} ms` : ""}</span>
  </label>`;
  for (const [code, group] of groups) {
    if (sizes[code] === 1) {
      html.push(row(group[0], false));
      continue;
    }
    const active = group.filter(regionOn).length;
    html.push(`<label class="region-row head">
      <input type="checkbox" data-group="${esc(code)}" ${active === group.length ? "checked" : active ? "data-some" : ""}>
      <span class="name">${esc(group[0].country)}</span><span class="side">${active} of ${group.length}</span>
    </label>`, ...group.map((region) => row(region, true)));
  }

  const list = $("#region-list");
  const focused = list.contains(document.activeElement) ? document.activeElement.dataset : null;
  if (setHTML(list, html.join("") || '<p class="empty">No regions match.</p>')) {
    list.querySelectorAll("[data-some]").forEach((box) => { box.indeterminate = true; });
    if (focused) {
      const [name, value] = focused.region ? ["region", focused.region] : ["group", focused.group];
      const box = list.querySelector(`[data-${name}="${CSS.escape(value)}"]`);
      if (box) box.focus({ preventScroll: true });
    }
  }

  const active = all.filter(regionOn).length;
  setText("#region-count", `${active} of ${all.length} allowed`);
  setText("#select-visible", state.region.query || state.region.filter !== "all" ? "Allow shown" : "Allow all");
  setText("#clear-regions", blocklist() ? "Unblock all" : "Clear");
  $("#select-visible").disabled = !visible.length;

  const summary = boot.summary || {};
  const radius = Math.round((summary.allow || {}).radius_km || 0);
  const slider = $("#radius");
  if (document.activeElement !== slider || !slider.matches(":active")) {
    slider.value = String(radius);
    showRadius(radius);
  }
  const home = boot.policy_home || {};
  setText("#home-label", homeName());
  $("#home-hint").hidden = Boolean(home.hidden);
  $("#clear-home").hidden = !homeOf(boot);
  $("#show-seed").checked = state.showAll;
  renderMap();
}

function showRadius(value) {
  setText("#radius-value", value ? `Within ${count(value)} km` : "Off");
  $("#radius").style.setProperty("--fill", `${(value / 3000) * 100}%`);
}

function revealRegion(clusterKey) {
  const cluster = state.boot.clusters.find((item) => item.key === clusterKey);
  if (!cluster) return;
  if (!visibleRegions().some((region) => region.key === cluster.region_key)) {
    state.region.filter = "all";
    state.region.query = "";
    $("#region-search").value = "";
    setSegment("#region-filter", "all");
    renderRegions();
  }
  const row = $(`.region-row[data-key="${CSS.escape(cluster.region_key)}"]`);
  if (!row) return;
  row.scrollIntoView({ block: "nearest", behavior: "smooth" });
  row.classList.remove("flash");
  void row.offsetWidth;
  row.classList.add("flash");
}

async function setRegions(keys, allowed) {
  for (const key of keys) state.region.pending[key] = allowed;
  renderRegions();
  const done = await mutate(blocklist() ? call("set_regions_blocked", keys, !allowed) : call("set_regions", keys, allowed));
  for (const key of keys) delete state.region.pending[key];
  if (state.screen === "regions") renderRegions();
  if (done && state.boot.regions.some((region) => keys.includes(region.key) && regionOn(region) !== allowed)) {
    toast(allowed ? "Still blocked by your rules file." : "Still allowed by your radius or rules file.", "bad");
  }
}

async function renderServers() {
  const view = state.server;
  setSegment("#server-tabs", view.tab);
  $$("[data-tab]").forEach((el) => { el.hidden = el.dataset.tab !== view.tab; });
  if (view.tab === "hosts") return renderHosts();

  const request = ++view.request;
  const { rows, total } = await call("get_servers", view.query.trim(), view.filter, view.sort, view.descending);
  // A slower answer to an older search must not replace a newer one.
  if (request !== view.request) return;
  setHTML("#servers-table tbody", rows.map((row) => `<tr>
    <td><strong>${esc(row.city || "Unknown location")}</strong><span class="sub">${esc(place(row.region, row.country))}</span></td>
    <td>${esc(row.provider || "Unknown")}</td>
    <td class="mono">${esc(row.cidr)}</td>
    <td class="num">${ping(row.rtt_ms)}</td>
    <td class="num">${bytes(row.bytes)}</td>
    <td><span class="result ${row.allowed ? "good" : "poor"}">${row.allowed ? "Allowed" : "Blocked"}</span><span class="sub">${esc(reason(row.verdict))}</span></td>
  </tr>`).join(""));
  setText("#server-count", total > rows.length ? `First ${rows.length} of ${count(total)}` : plural(total, "server range"));
  $("#servers-table").hidden = !rows.length;
  $("#servers-empty").hidden = rows.length > 0;
  $$("#servers-table th[data-sort]").forEach((th) => {
    const active = th.dataset.sort === view.sort;
    th.classList.toggle("sorted", active);
    th.classList.toggle("asc", active && !view.descending);
  });
}

const HOST_RULES = [["none", "Allow", "ok"], ["allow", "Only", "ok"], ["deny", "Block", "bad"]];

async function renderHosts() {
  const { providers, unknown } = await call("get_providers");
  const limited = !blocklist() && providers.some((host) => host.rule === "allow");
  const tips = {
    none: limited ? "Blocked while another company is set to Only" : "Use this company's servers in your regions",
    allow: blocklist() ? "Click Use recommended on Regions first" : "Play only on companies set to Only",
    deny: "Never play on this company's servers",
  };
  setHTML("#hosts-table tbody", providers.map((host) => `<tr>
    <td><strong>${esc(host.provider)}</strong></td>
    <td class="num">${count(host.servers)}</td>
    <td class="num">${host.regions}</td>
    <td class="num">${ping(host.avg_rtt_ms)}</td>
    <td class="num">${bytes(host.bytes)}</td>
    <td><div class="segmented" data-host="${esc(host.provider)}" role="group" aria-label="Rule for ${esc(host.provider)}">${HOST_RULES
      .map(([value, label, tone]) => `<button data-value="${value}" title="${tips[value]}" ${value === "allow" && blocklist() ? "disabled" : ""} aria-pressed="${host.rule === value}" class="${host.rule === value ? `is-active ${value === "none" ? "" : tone}` : ""}">${label}</button>`).join("")}</div></td>
  </tr>`).join("") + (unknown && providers.length ? `<tr><td class="muted">Unknown company</td><td class="num">${count(unknown)}</td><td colspan="4"></td></tr>` : ""));
  $("#hosts-table").hidden = !providers.length;
  $("#hosts-empty").hidden = providers.length > 0;
}

function setPolicyState(text, kind, hint = "") {
  setText("#policy-state", text);
  $("#policy-state").className = `tag ${kind}`;
  $("#policy-editor").classList.toggle("invalid", kind === "bad");
  setText("#policy-hint", hint);
}

function renderRules() {
  const { boot } = state;
  const hidden = Boolean(boot.config.streamer_mode);
  const editor = $("#policy-editor");
  editor.disabled = hidden;
  if (hidden || !state.policyDirty) {
    const text = hidden ? "Hidden while streamer mode is on." : boot.policy_text;
    if (editor.value !== text) editor.value = text;
    if (hidden) setPolicyState("Hidden", "");
    else if (boot.policy_error) setPolicyState("Not applied", "bad", boot.policy_error);
    else setPolicyState("Saved", "ok");
  }
  $("#policy-save").disabled = $("#policy-revert").disabled = hidden || !state.policyDirty;
  setText("#policy-path", (boot.paths || {}).policy || "");

  const summary = boot.summary || {};
  const allow = summary.allow || {};
  const deny = summary.deny || {};
  const size = (list) => (list || []).length;
  const listed = blocklist() ? deny : allow;
  const listings = [
    ["Mode", blocklist() ? "Blocklist" : "Allowlist"],
    [blocklist() ? "Regions blocked" : "Regions allowed", size(listed.regions)],
    [blocklist() ? "Countries blocked" : "Countries allowed", size(listed.countries)],
    ["Servers blocked", size(deny.cidrs)],
    ["Companies set to Only", size(allow.providers)],
    ["Companies blocked", size(deny.providers)],
    ["Radius", allow.radius_km ? `${count(Math.round(allow.radius_km))} km` : "Off"],
    ["Ping limit", summary.max_rtt_ms ? `${summary.max_rtt_ms} ms` : "Off"],
    ["Unknown servers", summary.unknown === "deny" ? "Blocked" : "Allowed"],
  ];
  facts("#policy-facts", listings.filter(([, value]) => value !== 0));
  $("#policy-notice").hidden = !summary.empty_allowlist;
  setText("#policy-notice", summary.empty_allowlist ? "Nothing is allowed, so every known server is blocked." : "");
}

const CAPTURE_STATES = {
  starting: "Starting",
  watching: "Watching the game",
  "waiting for game": "Waiting for the game",
  "waiting for game to settle": "Waiting for the game",
  "administrator required": "Needs administrator",
  "capture unavailable": "Not available",
  "capture error": "Failed",
};

function renderDiagnostics() {
  const { boot } = state;
  const { state: live, capture = {}, firewall = {}, summary = {} } = boot;
  let blocking = `${count(firewall.ranges)} address ranges blocked`;
  if (!boot.elevated) blocking = "Needs administrator";
  else if (firewall.error) blocking = `Failed: ${firewall.error}`;
  else if (!live.filtering) blocking = "Filtering is off";
  else if (!firewall.active) blocking = !firewall.available ? "Not available" : boot.game ? "Nothing to block" : "Waiting for the game";
  const status = captureError() || CAPTURE_STATES[capture.status] || capture.status || "Unknown";

  facts("#status-facts", [
    ["Version", boot.version],
    ["Administrator", boot.elevated ? "Yes" : "No"],
    ["Game", boot.game || "Not running"],
    ["Traffic", status],
    ["Blocking", blocking],
    ["Game service addresses", count(summary.service_pins)],
  ]);
  facts("#session-facts", [
    ["Matches played", count(live.match_count)],
    ["Matches blocked", count(live.cancelled_total)],
    ["Packets allowed", count(live.allowed_packets)],
    ["Packets to blocked servers", count(live.denied_packets)],
    ["Packets per second", count(Math.round(capture.packets_per_second || 0))],
    ["Game ports", (capture.watched || []).join(", ") || "None"],
  ]);

  const denied = (live.recent || []).filter((entry) => entry.denied);
  setHTML("#blocked-table tbody", denied.map((entry) => `<tr>
    <td class="mono">${esc(entry.ip)}${entry.port ? `:${esc(entry.port)}` : ""}</td><td>${esc(reason(entry.reason))}</td><td>${when(entry.at)}</td>
  </tr>`).join(""));
  $("#blocked-table").hidden = !denied.length;
  $("#blocked-empty").hidden = denied.length > 0;
}

function report() {
  const { version, elevated, driver, driver_error, game, capture, firewall, summary, config, state: live } = state.boot;
  const text = JSON.stringify({ version, elevated, driver, driver_error, game, capture, firewall, summary, state: live }, null, 2);
  return config.streamer_mode ? text.replace(/\b\d{1,3}(\.\d{1,3}){3}(\/\d+)?\b/g, "Hidden") : text;
}

function renderSettings() {
  const { config, stats = {}, summary = {}, update = {}, version, catalog_update: catalog = {} } = state.boot;
  $$("#themes button").forEach((button) => button.setAttribute("aria-checked", button.dataset.value === (config.theme || "midnight")));
  $("#set-startup").checked = Boolean(config.start_with_windows);
  $("#set-tray").checked = config.minimize_to_tray !== false;
  $("#set-streamer").checked = Boolean(config.streamer_mode);
  $("#set-geo").checked = Boolean(config.auto_geolocate);
  $("#set-autoupdate").checked = config.check_updates !== false;
  setSegment("#set-unknown", summary.unknown || "allow");
  setText("#unknown-hint", blocklist() ? "Block stops every server your rules don't allow."
    : `Block keeps you off servers that might be far away${(summary.soft || {}).enabled ? ", unless a search takes too long" : ""}.`);

  const busy = Boolean(update.checking || update.downloading || update.installing);
  setText("#update-current", `Version ${version}`);
  setText("#update-status", update.installing ? "Installing. The app closes and opens again."
    : update.downloading ? `Downloading version ${update.version}: ${update.progress || 0}%`
      : update.checking ? "Checking GitHub"
        : update.error ? update.error
          : update.available ? `Version ${update.version} is ${update.downloaded ? "ready to install" : "available"}.`
            : update.checked ? "You have the latest version." : "Not checked yet.");
  $("#check-updates").disabled = busy;
  $("#check-updates").hidden = Boolean(update.available);
  $("#install-update").hidden = !update.available;
  $("#install-update").disabled = busy;

  facts("#catalog-facts", [
    ["Server ranges known", count(stats.ranges)],
    ["Seen in your matches", count(stats.observed_ranges)],
  ]);
  setText("#catalog-status", catalog.message || "Public lists of Call of Duty, Vultr and Google Cloud servers.");
  $("#update-catalog").disabled = Boolean(catalog.running);
  $("#export-discovered").disabled = $("#export-policy").disabled = $("#import-policy").disabled = Boolean(config.streamer_mode);
}

const RENDER = {
  dashboard: renderDashboard,
  regions: renderRegions,
  servers: renderServers,
  rules: renderRules,
  diagnostics: renderDiagnostics,
  settings: renderSettings,
};

async function refresh() {
  try {
    state.boot = await call("bootstrap");
    const { config } = state.boot;
    document.documentElement.dataset.theme = config.theme || "midnight";
    state.showAll = Boolean(config.show_seed_clusters);
    render();
    if (!config.wizard_done && !state.wizardShown && (!state.demo || params.has("wizard"))) {
      state.wizardShown = true;
      openWizard(1);
    }
    showUpdated();
  } catch (error) {
    toast(error.message || String(error), "bad");
  }
}

async function poll() {
  if (!state.boot || state.busy || document.hidden) return;
  try {
    const data = await call("poll");
    if (state.busy) return;
    const { catalog_update: catalog = {}, update = {} } = state.boot;
    Object.assign(state.boot, data);
    if (catalog.running && !data.catalog_update.running) {
      const reached = (data.catalog_update.report || []).some((entry) => entry.ok);
      toast(data.catalog_update.message, reached ? "" : "bad");
      return refresh();
    }
    await followUpdate(update, data.update);
    renderFrame();
    showUpdated();
    // The server list only changes on request; rebuilding it would lose the scroll position.
    if (state.screen !== "servers") RENDER[state.screen]();
  } catch {
    /* The bridge goes away before the page does when the app quits. */
  }
}

async function followUpdate(before, now) {
  if (state.updateChecking && !now.checking && (now.checked || now.error)) {
    state.updateChecking = false;
    if (now.error) toast(now.error, "bad");
    else toast(now.available ? `Version ${now.version} is available.` : "You have the latest version.");
  }
  if (!now.downloading && !now.downloaded && (before.downloading || (state.updateRequested && now.error))) {
    state.updateRequested = false;
    toast(now.error || "The update couldn't be downloaded.", "bad");
  }
  if (now.downloaded && state.updateRequested) {
    state.updateRequested = false;
    await installUpdate();
  }
}

async function installUpdate() {
  const result = await call("install_update");
  if (!result.ok) toast(failure(result, "The installer couldn't start."), "bad");
}

async function beginUpdate() {
  const { update } = state.boot;
  if (!update.available) return;
  if (!await ask(`Install version ${update.version}?`, "The app closes, updates and opens again. Your regions, rules and match history stay.", "Install")) return;
  if (update.downloaded) return installUpdate();
  const result = await call("download_update");
  if (!result.ok) return toast(failure(result, "The update couldn't be downloaded."), "bad");
  state.updateRequested = true;
  poll();
}

async function mutate(promise, message) {
  state.busy = true;
  try {
    const result = await promise;
    const ok = !(result && result.ok === false);
    if (!ok) toast(failure(result, "That change didn't save."), "bad");
    else if ((result.warnings || []).length) toast(result.warnings.join(" "), "bad");
    else toast(message);
    await refresh();
    return ok ? result || {} : false;
  } catch (error) {
    toast(error.message || String(error), "bad");
    return false;
  } finally {
    state.busy = false;
  }
}

const setFiltering = (value) => mutate(call("set_filtering", value), value ? "Filtering is on" : "Filtering is off");

function recommended() {
  const { boot } = state;
  const measured = (boot.regions || []).filter((r) => r.avg_rtt_ms && r.avg_rtt_ms <= RECOMMENDED_MS)
    .sort((a, b) => a.avg_rtt_ms - b.avg_rtt_ms);
  if (measured.length) return { text: `These regions gave you ${RECOMMENDED_MS} ms or less.`, regions: measured };
  const home = homeOf(boot);
  if ((boot.policy_home || {}).hidden) return { text: "You don't have any pings yet, so these are the six regions closest to you.", regions: [] };
  if (!home) return { text: "There are no pings to go by yet, so these are the six regions with the most servers.", regions: (boot.regions || []).slice().sort((a, b) => b.server_count - a.server_count).slice(0, 6) };
  const rad = Math.PI / 180;
  const distance = (r) => Math.acos(Math.min(1, Math.sin(r.lat * rad) * Math.sin(home.lat * rad)
    + Math.cos(r.lat * rad) * Math.cos(home.lat * rad) * Math.cos((r.lon - home.lon) * rad)));
  return { text: "There are no pings to go by yet, so these are the six regions closest to you.", regions: (boot.regions || []).slice().sort((a, b) => distance(a) - distance(b)).slice(0, 6) };
}

function openWizard(step, error = "") {
  const { boot } = state;
  const home = boot.policy_home || {};
  const known = homeOf(boot) || home.hidden;
  const rows = (list) => `<dl class="kv">${list.map(([name, value]) => `<dt>${esc(name)}</dt><dd>${value}</dd>`).join("")}</dl>`;
  let page;
  if (step === 1) {
    page = {
      title: "Choose where you play",
      body: `<p>COD Ping King keeps Call of Duty off servers in regions you don't allow.</p>${rows([
        ["Game", boot.game ? `<span class="good">${esc(boot.game)} is running</span>` : "Not running, you can start it later"],
        ["Administrator", boot.elevated ? '<span class="good">Yes</span>' : '<span class="poor">No, servers can\'t be blocked</span>'],
        ["Known server ranges", count((boot.stats || {}).ranges)],
      ])}`,
      next: "Continue",
      skip: "Skip setup",
    };
  } else if (step === 2) {
    page = {
      title: "Where are you?",
      body: `<p>Used to find the regions closest to you. Detecting it sends your IP address to an online location service.</p>${rows([["Home", esc(homeName())]])}`,
      next: known ? "Continue" : "Detect location",
      skip: known ? "" : "Skip this step",
    };
  } else {
    const choice = recommended();
    page = {
      title: "Recommended for you",
      body: `<p>${choice.text} All other regions will be blocked. You can change this at any time.</p>${rows(choice.regions.slice(0, 6)
        .map((r) => [place(r.label, r.country), ping(r.avg_rtt_ms)]).concat(choice.regions.length > 6 ? [[`${choice.regions.length - 6} more`, ""]] : []))}`,
      next: "Allow these regions",
      skip: "I'll pick my own",
    };
  }

  const dialog = $("#wizard");
  dialog.innerHTML = `<div class="steps" role="img" aria-label="Step ${step} of 3">${[1, 2, 3].map((n) => `<span class="${n <= step ? "on" : ""}"></span>`).join("")}</div>
    <h2 id="wizard-title">${page.title}</h2>${page.body}${error ? `<p class="error">${esc(error)}</p>` : ""}
    <div class="dialog-foot">
      ${page.skip ? `<button class="btn btn-ghost" data-wiz="skip">${page.skip}</button>` : ""}
      ${step > 1 ? '<button class="btn" data-wiz="back">Back</button>' : ""}
      <button class="btn btn-primary" data-wiz="next" autofocus>${page.next}</button>
    </div>`;
  if (!dialog.open) dialog.showModal();
  const button = (name) => dialog.querySelector(`[data-wiz="${name}"]`);
  button("next").focus();
  if (button("back")) button("back").onclick = () => openWizard(step - 1);
  if (button("skip")) button("skip").onclick = async () => {
    if (step === 2) return openWizard(3);
    await closeWizard();
    if (step === 3) nav("regions");
  };
  button("next").onclick = async () => {
    if (step === 1) return openWizard(2);
    if (step === 2) {
      if (known) return openWizard(3);
      button("next").disabled = true;
      setText('[data-wiz="next"]', "Looking");
      const result = await call("detect_home");
      if (!result.ok) return openWizard(2, "Your location couldn't be found. You can set it on the Regions map later.");
      state.view = null;
      await refresh();
      return openWizard(2);
    }
    button("next").disabled = true;
    const result = await call("apply_recommended", RECOMMENDED_MS);
    if (result.ok === false) return openWizard(3, failure(result, "The regions couldn't be saved."));
    await closeWizard();
    toast("You're set. Filtering is on for your regions.");
  };
}

async function closeWizard() {
  $("#wizard").close();
  await call("set_setting", "wizard_done", true);
  await refresh();
}

function segment(selector, handler) {
  on(selector, "click", (event) => {
    const button = event.target.closest("button");
    if (!button) return;
    setSegment(selector, button.dataset.value);
    handler(button.dataset.value);
  });
}

function setting(selector, key, message = () => "") {
  on(selector, "change", (event) => mutate(call("set_setting", key, event.target.checked), message(event.target.checked)));
}

async function save(method, ...args) {
  const result = await call(method, ...args);
  toast(result.ok ? `Saved to ${result.path}` : failure(result, "The file couldn't be saved."), result.ok ? "" : "bad");
}

function bindFrame() {
  on(".nav", "click", (event) => {
    const item = event.target.closest(".nav-item");
    if (item) nav(item.dataset.screen);
  });
  $$("[data-go]").forEach((el) => el.addEventListener("click", () => nav(el.dataset.go)));
  on("#power-switch", "change", (event) => setFiltering(event.target.checked));
  on("#rail-update", "click", beginUpdate);
  on("#rail-donate", "click", () => openDonate("Donate"));
  on("#donate", "click", (event) => {
    const button = event.target.closest("button");
    if (!button) return;
    $("#donate").close();
    if (button.dataset.donate) call("open_donation", button.dataset.donate);
  });
  on("#notices", "click", (event) => {
    const button = event.target.closest("[data-notice]");
    if (button) NOTICE_ACTIONS[button.dataset.notice]();
  });
  on("#confirm-yes", "click", () => $("#confirm").close("yes"));
  on("#confirm-no", "click", () => $("#confirm").close());
  // Escape closes the setup for now; the notice offers it again.
  on("#wizard", "close", () => renderNotices());

  document.addEventListener("visibilitychange", poll);
  document.addEventListener("keydown", (event) => {
    if (!event.ctrlKey || event.altKey || event.metaKey || $("dialog[open]")) return;
    const screen = Object.keys(SCREENS)[Number(event.key) - 1];
    if (screen) {
      event.preventDefault();
      nav(screen);
    } else if (event.key.toLowerCase() === "f") {
      const search = { regions: "#region-search", servers: "#server-search" }[state.screen];
      if (!search) return;
      event.preventDefault();
      $(search).select();
    }
  });
}

function bindDashboard() {
  on("#hero-action", "click", () => {
    const { current } = state.boot.state;
    if (!current) return;
    mutate(call("set_region_blocked", current.region_key, current.allowed), `${current.region || "Region"} ${current.allowed ? "blocked" : "allowed"}`);
  });
  on("#matches-table", "click", (event) => {
    const button = event.target.closest("[data-ip]");
    if (!button) return;
    const block = !button.dataset.blocked;
    mutate(call("block_server", button.dataset.ip, block), block ? "Server blocked" : "Server unblocked");
  });
}

function bindRegions() {
  bindMap();
  on("#region-search", "input", (event) => {
    state.region.query = event.target.value;
    renderRegions();
  });
  segment("#region-filter", (value) => {
    state.region.filter = value;
    renderRegions();
  });
  on("#region-list", "change", ({ target }) => {
    const keys = target.dataset.region
      ? [target.dataset.region]
      : visibleRegions().filter((r) => r.country_code === target.dataset.group).map((r) => r.key);
    setRegions(keys, target.checked);
  });
  on("#recommend-regions", "click", async () => {
    const { text, regions } = recommended();
    const names = regions.slice(0, 6).map((r) => r.label).join(", ") + (regions.length > 6 ? ` and ${regions.length - 6} more` : "");
    if (await ask("Use the recommended regions?", `${text} They replace your current choice${names ? `: ${names}` : ""}. Servers anywhere else or in an unknown place are blocked.`, "Use them")) {
      mutate(call("apply_recommended", RECOMMENDED_MS), "Recommended regions are on");
    }
  });
  on("#select-visible", "click", () => setRegions(visibleRegions().map((r) => r.key), true));
  on("#clear-regions", "click", async () => {
    if (blocklist()) return mutate(call("clear_blocked_regions"), "All regions unblocked");
    if (await ask("Clear all regions?", "Only servers allowed by your radius or rules file stay on.", "Clear", true)) {
      mutate(call("set_regions", (state.boot.regions || []).map((r) => r.key), false), "Regions cleared");
    }
  });
  on("#detect-home", "click", async (event) => {
    const button = event.currentTarget;
    button.disabled = true;
    state.view = null;
    await mutate(call("detect_home"), "Home updated");
    button.disabled = false;
  });
  on("#clear-home", "click", async () => {
    if (await ask("Clear your home?", "This also turns off the area around it.", "Clear", true)) mutate(call("clear_home"), "Home cleared");
  });
  on("#radius", "input", (event) => showRadius(Number(event.target.value)));
  on("#radius", "change", (event) => {
    const value = Number(event.target.value);
    if (value && !state.boot.config.streamer_mode && !homeOf(state.boot)) {
      toast("Set your home first.", "bad");
      return showRadius(Number(event.target.value = "0"));
    }
    mutate(call("set_radius", value));
  });
  on("#show-seed", "change", (event) => {
    state.showAll = event.target.checked;
    renderMap();
    call("set_setting", "show_seed_clusters", state.showAll);
  });
}

function bindServers() {
  const top = () => { $("#servers-table").parentElement.scrollTop = 0; };
  let timer;
  on("#server-search", "input", (event) => {
    state.server.query = event.target.value;
    clearTimeout(timer);
    timer = setTimeout(() => { top(); renderServers(); }, 120);
  });
  segment("#server-filter", (value) => {
    state.server.filter = value;
    top();
    renderServers();
  });
  segment("#server-tabs", (value) => {
    state.server.tab = value;
    renderServers();
  });
  on("#servers-table thead", "click", (event) => {
    const { sort } = (event.target.closest("[data-sort]") || {}).dataset || {};
    if (!sort) return;
    const view = state.server;
    // Names and pings are most useful from the low end, traffic from the high end.
    view.descending = view.sort === sort ? !view.descending : sort === "bytes";
    view.sort = sort;
    top();
    renderServers();
  });
  on("#hosts-table", "click", (event) => {
    const button = event.target.closest("[data-host] button");
    if (!button) return;
    const { host } = button.parentElement.dataset;
    mutate(call("set_provider_rule", host, button.dataset.value));
  });
  on("#export-catalog", "click", () => save("export_csv"));
}

function bindRules() {
  let timer;
  on("#policy-editor", "input", () => {
    state.policyDirty = true;
    $("#policy-save").disabled = $("#policy-revert").disabled = false;
    setPolicyState("Not saved", "warn");
    clearTimeout(timer);
    timer = setTimeout(async () => {
      const result = await call("validate_policy", $("#policy-editor").value);
      if (!state.policyDirty) return;
      if (result.ok) setPolicyState("Not saved", "warn", (result.warnings || [])[0]);
      else setPolicyState("Has errors", "bad", (result.errors || [])[0]);
    }, 300);
  });
  on("#policy-save", "click", async () => {
    clearTimeout(timer);
    const result = await call("save_policy", $("#policy-editor").value);
    if (!result.ok) return setPolicyState("Has errors", "bad", failure(result, "The rules couldn't be saved."));
    state.policyDirty = false;
    await refresh();
    toast((result.warnings || []).join(" ") || "Rules saved");
  });
  on("#policy-revert", "click", () => {
    clearTimeout(timer);
    state.policyDirty = false;
    refresh();
  });
}

function bindDiagnostics() {
  on("#copy-diag", "click", () => copy(report(), "Report copied"));
  on("#export-diag", "click", () => save("export_diagnostics", report()));
  on("#copy-log", "click", async () => {
    const result = await call("read_log");
    if (result.ok) copy(result.text, "Log copied");
    else toast(failure(result, "The log couldn't be read."), "bad");
  });
  on("#open-log", "click", () => call("open_folder", "log"));
  on("#quit-app", "click", async () => {
    if (await ask("Quit COD Ping King?", "Filtering stops until you open the app again.", "Quit")) call("quit");
  });
}

function bindSettings() {
  on("#themes", "click", (event) => {
    const button = event.target.closest("button");
    if (!button) return;
    document.documentElement.dataset.theme = button.dataset.value;
    mutate(call("set_theme", button.dataset.value));
  });
  setting("#set-startup", "start_with_windows");
  setting("#set-tray", "minimize_to_tray");
  setting("#set-geo", "auto_geolocate");
  setting("#set-autoupdate", "check_updates");
  on("#set-streamer", "change", (event) => {
    state.view = null;
    state.policyDirty = false;
    mutate(call("set_setting", "streamer_mode", event.target.checked));
  });
  segment("#set-unknown", (value) => mutate(call("set_unknown", value)));
  on("#check-updates", "click", async () => {
    const result = await call("check_updates");
    if (!result.ok) return toast(failure(result, "Couldn't check for updates."), "bad");
    state.updateChecking = true;
    poll();
  });
  on("#install-update", "click", beginUpdate);
  on("#update-catalog", "click", async () => {
    const result = await call("update_catalog");
    if (!result.ok) return toast(failure(result, "The update couldn't start."), "bad");
    poll();
  });
  on("#export-discovered", "click", () => save("export_discovered"));
  on("#reset-catalog", "click", async () => {
    if (await ask("Reset the server list?", "Your match history, pings and every server the app found are deleted. Your rules stay.", "Reset", true)) {
      mutate(call("reset_catalog"), "Server list reset");
    }
  });
  on("#export-policy", "click", () => save("export_policy"));
  on("#import-policy", "click", () => $("#import-policy-file").click());
  on("#import-policy-file", "change", async (event) => {
    const [file] = event.target.files;
    if (!file) return;
    const text = await file.text();
    event.target.value = "";
    if (await ask("Replace your rules?", `Your regions, home and rules are replaced with the ones in ${file.name}.`, "Replace")) {
      state.policyDirty = false;
      state.view = null;
      mutate(call("save_policy", text), "Rules imported");
    }
  });
  on("#open-folder", "click", () => call("open_folder", "policy"));
}

(async function start() {
  $$("[data-icon]").forEach((el) => { el.innerHTML = `<svg viewBox="0 0 24 24">${ICONS[el.dataset.icon]}</svg>`; });
  nav("dashboard");
  bindFrame();
  bindDashboard();
  bindRegions();
  bindServers();
  bindRules();
  bindDiagnostics();
  bindSettings();
  await refresh();
  setInterval(poll, 2000);
})();
