<p align="center">
  <img src="docs/brand/banner.png" alt="COD Ping King" width="100%">
</p>

# COD Ping King (PiK)

**Ping is King**

I built this because the game kept putting me on servers I did not want, and
there was no setting to change that. COD Ping King (PiK) filters Call of Duty's
network traffic on Windows: you choose the regions you will play on, and
the game cannot reach servers elsewhere.

It is not a VPN, and it does not modify the game or read its memory. It watches
the game's network traffic with ETW and blocks servers through the Windows
Filtering Platform, the same layer Windows Firewall runs on. It installs no
driver.

<p align="center">
  <a href="docs/screenshots/dashboard.png"><img src="docs/screenshots/dashboard.png" alt="Dashboard showing the current match and recent servers" width="100%"></a>
</p>

## What it does

- Allow or block regions, or set a radius around your home.
- Block a match's server with one click. Its /24 range is cut off within about a
  second.
- Authentication, lobby, ownership and CDN endpoints are always allowed and stay
  out of the server lists.
- Streamer mode hides your location and server addresses for screenshots and
  recordings. Closing the window keeps filtering in the tray.

It does not change how the game rates you, only which servers are reachable. If
searches take too long, widen the radius or add a region.

## Requirements

- Windows 10 or 11, 64-bit.
- WebView2. Windows 11 ships with it; on Windows 10 it usually arrives with Edge.
  If the window opens blank, install the WebView2 Runtime from Microsoft.
- Administrator rights, for watching traffic and blocking servers. The app asks
  on launch.
- Call of Duty installed. Any title from Modern Warfare (2019) onward: the app
  matches `cod.exe`, `vanguard.exe` and prefixed builds such as `cod25-cod.exe`,
  so future prefixed builds are still detected.

## Install

1. Download `COD-Ping-King-2.2.0.exe` from the releases page.
2. Run it and allow the administrator prompt.
3. Pick a desktop shortcut if you want one; the Start menu entry is always
   created.
4. Launch the app. The setup wizard opens the first time.

By default the app installs to `Program Files\Hybred Tools\COD PiK`. Settings,
policy and catalog live in your Windows user profile, so reinstalling keeps
them.

## Updates

The app checks GitHub Releases when it starts, and you can run the same check from
Settings. When a newer version exists, **Update to** appears above the filtering
switch.
Installing downloads the release, verifies the SHA-256 digest when GitHub
publishes one for the asset, closes the app, runs the installer silently, and
opens the app again.
The install directory is reused, and your settings, policy and catalog are outside
it, so they survive. If the installer fails, the previous version reopens and the
Updates section shows the exit code. Automatic checks can be turned off in Settings;
the manual check still works.

## Setup, step by step

Click any screenshot to open the full-resolution version.

### 1. Check the basics

The first screen shows whether the game is running, whether the app has
administrator rights and how many server ranges it knows. The game can be started
later.

<a href="docs/screenshots/setup-1.png"><img src="docs/screenshots/setup-1.png" alt="Setup step 1: game, administrator rights and known servers" width="100%"></a>

If **Administrator** says No, close the app and start it with **Run as
administrator**. Without those rights it cannot watch traffic or block servers.

### 2. Set your home location

Click **Detect location**. If it fails, skip the step and double-click your area on
the Regions map later. The radius and the recommendations measure from this point.

<a href="docs/screenshots/setup-2.png"><img src="docs/screenshots/setup-2.png" alt="Setup step 2: home location" width="100%"></a>

The lookup goes to [ipwho.is](https://ipwho.is) over HTTPS. Nothing else about you
is sent.

### 3. Accept the recommended regions

The wizard lists the regions it recommends, with ping where it has a
measurement. **Allow these regions** allows them all and blocks servers everywhere
else. You can change the list later on Regions.

<a href="docs/screenshots/setup-3.png"><img src="docs/screenshots/setup-3.png" alt="Setup step 3: recommended regions" width="100%"></a>

Start the game and play a match.

## Using it

### Dashboard

The dashboard shows the server you are on with its city, hosting company, ping and
the reason it is allowed, next to your regions and your last ten matches. The ping
comes from the pings the game sends to a datacenter before you join, so it stays
empty for a datacenter the game never pinged.

**Block** next to a match keeps you off that server from then on; the same button
turns into **Unblock**. The switch in the bottom left corner turns filtering on and
off from any screen.

If three matches in ten minutes are blocked and none is allowed, the dashboard
shows a **No allowed server found** banner naming the city. From there you can
allow that region or turn filtering off. This is what happens when every server the
game is willing to place you on is outside your list; the banner stops the queue
from repeating the same blocked join indefinitely.

### Regions

Tick a region to allow it. The list is sorted by the ping you had there, and a
country's checkbox switches all of its regions. **Allow near home** allows
everything within a radius around your home.

The map shows the same places as dots, green for allowed and red for blocked. Drag
to pan, scroll to zoom, click a dot to find it in the list and double-click to set
your home.

<a href="docs/screenshots/regions.png"><img src="docs/screenshots/regions.png" alt="Regions screen" width="100%"></a>

With `mode: blocklist` in the rules file, every region starts ticked and unticking
one blocks it.

### Servers

This lists every server range the app knows, with its city, hosting company, ping,
traffic and whether it is allowed. Search by city, company or address and click a
column to sort. The table shows the first 200 matches; the CSV export contains all
ranges.

**Hosting companies** groups the same ranges by company. **Block** keeps you off a
company's servers. **Only** limits you to the companies set to Only. Your regions
still apply, and ranges with no known company pass.
Game services are excluded from block rules. Steam relay traffic is not, since
it shares hosting ranges with match servers, so blocking a company can leave a
lobby on "Waiting for relay".

<a href="docs/screenshots/servers.png"><img src="docs/screenshots/servers.png" alt="Servers screen" width="100%"></a>

### Rules

An editor for the rules file, with the rules in effect and the order they are
checked in next to it. A file with errors is not saved; the message names the line.
Settings can export and import the same file.

<a href="docs/screenshots/rules.png"><img src="docs/screenshots/rules.png" alt="Rules screen" width="100%"></a>

### Settings

- **Start with Windows** registers a logon task that runs elevated and opens in the
  tray. A Run key cannot show a UAC prompt at sign-in.
- **Keep running when closed** is on by default. Turn it off if the close button
  should exit.
- **Until a server is located** decides whether servers with no known location are
  allowed or blocked. Setup sets it to Block.
- **Locate new servers** looks up the city of servers you connect to and downloads
  the Vultr and Google Cloud lists once a week.
- **Server list** updates, exports or resets the known ranges.
- **Rules backup** exports and imports the rules file.

<a href="docs/screenshots/settings.png"><img src="docs/screenshots/settings.png" alt="Settings screen" width="100%"></a>

### Diagnostics

Diagnostics shows what the app is doing: administrator rights, the game it found,
how many address ranges are blocked, matches and packets this session, and the
servers it blocked with reason and time. **Save report** writes the full details to
Documents and **Copy report** copies the same text.

The log records startup settings, policy loads and saves, match starts and ends,
and blocked servers. Scan bursts are collapsed into one line, and Copy log
includes the previous rotation when the current file is short.

Ctrl+1 through Ctrl+6 switch screens, Ctrl+F focuses search, and Ctrl+Alt+P
turns filtering on or off without leaving the game.

<a href="docs/screenshots/diagnostics.png"><img src="docs/screenshots/diagnostics.png" alt="Diagnostics screen" width="100%"></a>

## How a server is blocked

The app reads the game's UDP sends and receives from ETW, the event source
Windows uses for its own network counters, and hands Windows a list of ranges the
game may not talk to. Windows drops those packets in both directions and reports
each drop back, so a server is only shown as blocked after packets to it were
really dropped.

Every endpoint is classified in this order:

1. **Game service pin** - always allow. Auth, lobby, ownership and CDN.
2. **Deny rules** - ranges, clusters, regions, countries or providers.
3. **Allow rules** - clusters, regions, countries, radius or addresses you
   added yourself.
4. **Provider allow** - if the list is not empty, only those hosts pass. Pins
   are exempt.
5. **Ping limit** - optional maximum estimated RTT.
6. **Default** - allow or deny endpoints that are not in the catalog.

Every range with a known location is blocked before the game contacts it. That
includes whole Vultr and Google Cloud datacenters, whose ranges those companies
publish. A change to your rules or to the catalog takes effect within about a
second, including on a server you are connected to.

A server nobody has located yet is let through until it looks like a real
session. If **Until a server is located** is set to Block, that address is then
blocked on its own while the app looks up where it is.

Lobby and voice ports (3074, 3478, 4379-4380 and 27000-27199) stay open on ranges
that are only outside your allowlist, because relays share hosts with match
servers. A deny rule closes every port.

The filters apply to the game's executable alone and exist only while the app
runs: Windows removes them when it exits, even after a crash. The game's location
is remembered, so blocking is already on when the game starts. Rules that 2.1.4
and earlier left in Windows Firewall are deleted on the first launch.

## Server data

The bundled catalog comes from two community lists,
[Geomate](https://github.com/hudra0/geomate) and
[cod-server-list](https://github.com/zFF2/cod-server-list), plus whatever the
app observes on your machine. The snapshot was built in October 2026 and located
at build time; newly observed ranges are looked up with
[ipwho.is](https://ipwho.is).

Vultr and Google Cloud publish where each of their ranges is hosted. The app
downloads both lists once a week, and they take precedence over the community
lists and lookups. Amazon and Microsoft ranges rely on the community lists and
lookups.

Nearby addresses are grouped into clusters, and a
cluster is what you allow or deny.

cod-server-list also records the ASN and organisation for each address, so most
ranges arrive with a provider attached. Geomate's ranges get their organisation
from the build-time lookup. Names are collapsed onto the four families that host
most Call of Duty servers (Google Cloud, Microsoft Azure, Amazon Web Services,
Vultr) plus the smaller hosts that appear in the lists.

**Settings > Update list** pulls all four lists and merges new
ranges without overwriting what the app has already learned.

## Privacy and streamer mode

The app shows your home coordinates and the addresses of servers you connect to.
Either is enough to work out roughly where you live, so both are on screen by
default.

**Settings > Streamer mode** hides:

- home coordinates and the map marker and ring,
- server addresses in the current match, the Servers table and recent matches,
- the rules text and file paths,
- the Block buttons next to recent matches.

Filtering and region selection keep working. Editing and exporting rules are
disabled while it is on because the file contains your coordinates. Turn streamer
mode on after setup; the wizard needs your real location.

The app talks to these services:

- ipwho.is for location lookups (home and newly observed ranges),
- geofeed.constant.com (Vultr) and www.gstatic.com (Google) for their range
  lists,
- GitHub for public list updates and release checks.

Turning off **Locate new servers** in Settings also stops the weekly range downloads.
Location lookups also return the network operator for that address, which
is how the Servers screen knows who hosts it. There is no telemetry and no
account.

## Troubleshooting

**"The app needs administrator rights".** Click **Restart as administrator**.
The installer launches it elevated, but a shortcut you made yourself may not.

**Game not detected.** It matches `cod.exe`, `cod_hq.exe`, `modernwarfare.exe`,
`blackopscoldwar.exe`, `vanguard.exe`, `warzone.exe`, and any `<prefix>-cod.exe`
build such as `cod24-cod.exe` or `cod25-cod.exe`. Campaign executables
(`sp24-cod.exe`) are ignored on purpose. Start the game first; the process list
is checked while filtering runs, and **Diagnostics** shows which file was
matched.

**A game closes while the app is running.** This was the WinDivert driver.
This version does not load one. If an older install left the WinDivert service
running, run `sc stop WinDivert` and `sc delete WinDivert` in an elevated
terminal, or reboot. The app also removes the stale service at startup when it
runs elevated.

**Setup lists regions without a ping.** It recommends regions where you had 40 ms or
less. Before your first matches it lists the six nearest to your home, or the six
with the most servers when no home is set. **Use recommended** on Regions picks
again once you have played.

**Stuck searching.** Check that at least one region is still allowed, then widen
the radius or add a region. If the game keeps finding the
same blocked city, a banner offers to allow it or turn filtering off.

**Stuck on "Waiting for relay".** Relay and lobby hosts run on the same hosting
providers as match servers. A relay on an unusual port, or in a region or range
you denied, is blocked along with them. Set the company back to **Allow** under
Servers > Hosting companies or remove the deny rule.

**"Unable to connect to online services."** Something is blocking a service
endpoint. Game services are pinned at startup; if the host list could not be
resolved (offline DNS, VPN), restart the app with the network connected. Do not
add Demonware or CDN addresses to a deny list.

**The installer cannot replace files.** Setup stops any old WinDivert driver
service before copying, so an upgrade from 1.3.x does not leave one behind. If
Setup reports access denied on `WinDivert64.sys`, reboot and run it again; the
old driver stays loaded until the service is gone.

**"The app can't see game traffic".** Click **Try again** first. If that fails, use
**Copy report** under Diagnostics when asking for help. Reinstalling fixes a missing
capture library.

## Limitations

- **First contact can slip.** The game can exchange a few packets with a server
  nobody has located before it is blocked, so a join may start and then fail.
- **Amazon and Microsoft are covered less completely.** Neither range list says
  which city a game server is in, so their servers are only blocked in advance
  once they are in the catalog.
- **Provider rules need a provider.** Ranges with no ASN or organisation in the
  lists pass provider rules because there is nothing to compare. Provider names
  are only as accurate as the list snapshot.
- **Geolocation is approximate.** Outside Vultr and Google Cloud, a cloud address
  often reports the provider's headquarters. Clustering nearby addresses helps,
  but a city label can still be wrong.
- **Ping is estimated** from the game's own probes. It can differ from the
  in-game number. It is only a hard rule if you enable the ping limit.
- **IPv6 is not filtered.** The app watches and blocks IPv4 only.
- **Public lists go stale.** They are community snapshots, not an official server
  directory.
- **Anti-cheat and terms of service.** The app does not read game memory, inject
  code, load a driver or change game files. Activision's terms still leave them
  free to restrict access, so keep that in mind.
- **Windows only.** ETW, the Windows Filtering Platform and the tray integration
  are Windows-specific.

## Why not a packet driver

Versions before 2.0 used WinDivert to hold every packet until the app had judged
it. Since the November 2026 Call of Duty patch, Ricochet closes the game as soon
as that driver is loaded, even when the app is idle.

The Windows Filtering Platform is part of Windows and needs no extra driver. It
decides by address, port and program, so it can block a server ahead of time but
cannot hold a packet while the app looks up where it came from.

## Build from source

Python 3.11 or newer on Windows. From a clone or the source archive:

```bat
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
```

Run it:

```bat
python main.py
```

`run.bat` does the same thing and changes to the repository folder first. Run it
as administrator if you want filtering; without elevation it only catalogs.

The first launch writes a policy and seeds the catalog from the bundled lists. To
look at the interface without the game running:

```bat
python main.py --preview
```

Tests:

```bat
python -m pytest tests -q
```

Build tools are not part of `requirements.txt`. Install PyInstaller, then build
the one-folder executable:

```bat
pip install pyinstaller
python -m PyInstaller packaging\build.spec --noconfirm
```

Output: `dist\COD Ping King\CODPingKing.exe`. Keep the whole folder; the exe does
not run on its own.

Build the installer with [Inno Setup 6](https://jrsoftware.org/isinfo.php):

```bat
"%LOCALAPPDATA%\Programs\Inno Setup 6\ISCC.exe" packaging\installer.iss
```

Output: `dist\installer\COD-Ping-King-2.2.0.exe`. Close a running copy before
rebuilding into `dist`, or Windows locks the bundled DLLs. If that happens, build
to `dist-next` and pass `/DDistDir=..\dist-next` to ISCC.

Rebuild the logo, icon, banner and donation buttons:

```bat
python tools\build_brand.py
```

## Where data lives

| What | Path |
| --- | --- |
| Policy | `%APPDATA%\cod-ping-king\policy.yaml` |
| Settings | `%APPDATA%\cod-ping-king\config.json` |
| Catalog | `%LOCALAPPDATA%\cod-ping-king\catalog.db` |
| Log | `%LOCALAPPDATA%\cod-ping-king\app.log` (rotated at 1 MB, keeping 3 backups) |
| Policy export | `%USERPROFILE%\Documents\cod-ping-king-policy-<timestamp>.yaml` |
| CSV export | `%APPDATA%\cod-ping-king\server-catalog.csv` |
| Discovered export | `%USERPROFILE%\Documents\cod-ping-king-discovered-<timestamp>.json` |
| Diagnostics export | `%USERPROFILE%\Documents\cod-ping-king-diagnostics-<timestamp>.txt` |

Nothing is written to the install folder, so updating the app does not touch your
regions or match history.

## Uninstall

Use the entry in Windows Settings or the Start menu. The uninstaller asks whether
to delete your data; answer No to keep your regions, catalog and history for a
later install. It also deletes any `COD Ping King Block` rules an older version
left in Windows Firewall.

## Project layout

```
cod_region_filter/
  app.py       entry point, window and tray wiring
  api.py       JS-to-Python bridge
  legacy.py    WinDivert service cleanup
  catalog.py   SQLite range catalog and clustering
  catalog_update.py  public list download and parsing
  cidr.py      IPv4 range arithmetic
  engine.py    flow tracking and match detection
  firewall.py  keeps the block filters in step with the policy
  games.py     process and UDP port discovery
  geo.py       HTTPS geolocation
  hosts.py     range lists published by Vultr and Google Cloud
  hotkey.py    global pause shortcut
  netwatch.py  ETW traffic observation
  paths.py     per-user data locations and migration
  policy.py    YAML policy and evaluation
  regions.py   one region code per place across all sources
  services.py  service endpoint resolution
  startup.py   logon task registration
  state.py     application state
  titlebar.py  native title bar colours
  tray.py      system tray icon and menu
  updates.py   GitHub release check, download and installer launch
  wfp.py       Windows Filtering Platform bindings
  ui/          HTML/CSS/JS interface
data/          seed ranges and community list
docs/          brand assets and screenshots
packaging/     PyInstaller spec, version info, Inno Setup script
tests/         unit tests
tools/         seed, geolocation and brand build scripts
```

## Socials & Donations

[Discord](https://discord.com/invite/dc74er8TJF) - [YouTube](https://www.youtube.com/c/Hybred) - [Twitter/X](https://x.com/TheHybred)

This tool is free and always will be. If it saves you time, you can help cover the hardware, tools and games used for testing:

<p align="center">
  <a href="https://www.patreon.com/c/Hybred"><img src="docs/brand/donate-patreon.png" alt="Support on Patreon" height="52"></a>
  &nbsp;&nbsp;
  <a href="https://ko-fi.com/hybred"><img src="docs/brand/donate-kofi.png" alt="Buy me a Ko-fi" height="52"></a>
</p>

## Trademark

Not affiliated with or endorsed by Activision Publishing, Inc. Call of Duty is a
trademark of Activision Publishing, Inc. This project ships no game assets and
uses no Call of Duty logos.
