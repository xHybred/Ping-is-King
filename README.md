<p align="center">
  <img src="docs/brand/banner.png" alt="COD Ping King" width="100%">
</p>

# COD Ping King (PiK)

**Ping is King**

SBMM loves putting you on distant servers with bad ping. PiK stops that: tick the
regions you want to play on, and Call of Duty can't connect you to the rest.

**[Download the latest version](https://github.com/xHybred/Ping-is-King/releases/latest)** for Windows 10 and 11.

<p align="center">
  <a href="docs/screenshots/dashboard.png"><img src="docs/screenshots/dashboard.png" alt="Dashboard showing the current match and recent servers" width="100%"></a>
</p>

## What you can do

- Allow or block regions on a map, or allow everything within a radius of home.
- See the city, hosting company and ping of the server you're on.
- Block the server you're on with one click, even mid-match.
- Block a whole hosting company.
- Hide your location and server addresses while you stream.

The fewer regions you allow, the longer it can take to find a match. If it's
taking too long, add a region or widen the radius.

## Install

1. Download the installer from the
   [releases page](https://github.com/xHybred/Ping-is-King/releases/latest).
2. Run it and say yes when Windows asks for administrator rights. The app needs
   them to block servers.
3. Open the app and follow the setup.

It works with Modern Warfare (2019) and every Call of Duty since. If the window
opens blank on Windows 10, install Microsoft's
[WebView2 Runtime](https://developer.microsoft.com/microsoft-edge/webview2/).

When there's a new version, an **Update to** button shows up above the filtering
switch. Updating keeps your settings and match history.

## Setup

The first screen checks that the app is ready. You don't need the game open yet.

<a href="docs/screenshots/setup-1.png"><img src="docs/screenshots/setup-1.png" alt="Setup step 1: game, administrator rights and known servers" width="100%"></a>

Next, click **Detect location** so the app knows which servers are close to you.
If it gets it wrong, double-click your area on the Regions map later.

<a href="docs/screenshots/setup-2.png"><img src="docs/screenshots/setup-2.png" alt="Setup step 2: home location" width="100%"></a>

Then you get a list of recommended regions. **Allow these regions** turns them on
and blocks everything else. You can change them whenever you like.

<a href="docs/screenshots/setup-3.png"><img src="docs/screenshots/setup-3.png" alt="Setup step 3: recommended regions" width="100%"></a>

## The app

### Dashboard

Shows the server you're on, why it's allowed, and your last ten matches. **Block**
next to a match keeps you off that server from then on. The switch in the bottom
left turns filtering on and off, and so does Ctrl+Alt+P in game.

If the game keeps trying to put you on servers you've blocked, a banner names the
city and lets you allow it or turn filtering off.

### Regions

Tick a region to allow it. They're sorted by the ping you've had there. On the
map, green is allowed and red is blocked. Click a dot to find it in the list, or
double-click anywhere to set your home.

<a href="docs/screenshots/regions.png"><img src="docs/screenshots/regions.png" alt="Regions screen" width="100%"></a>

### Servers

Every server range the app knows about. Search by city, company or address, and
click a column to sort. **Hosting companies** is where you block a company, or
pick **Only** to stick to the ones you choose.

<a href="docs/screenshots/servers.png"><img src="docs/screenshots/servers.png" alt="Servers screen" width="100%"></a>

### Rules

Your regions and blocks are saved in one text file, and you can edit it here. If
you make a mistake, the app tells you which line it's on and keeps your old rules.

If you'd rather start with everything allowed and block regions one by one, set
`mode: blocklist`.

<a href="docs/screenshots/rules.png"><img src="docs/screenshots/rules.png" alt="Rules screen" width="100%"></a>

### Settings

- **Start with Windows** opens the app in the tray when you sign in.
- **Keep running when closed** is on by default, so closing the window doesn't
  stop filtering.
- **Until a server is located** decides what happens with a server when nobody
  knows where it is yet. Setup sets it to Block.
- **Streamer mode** hides your home, server addresses and the rules file. Turn it
  on before you go live, because the app normally shows enough to work out
  roughly where you live.

<a href="docs/screenshots/settings.png"><img src="docs/screenshots/settings.png" alt="Settings screen" width="100%"></a>

### Diagnostics

Look here when something's off. It shows which game was found and what's been
blocked. If you're asking for help on
[Discord](https://discord.com/invite/dc74er8TJF), hit **Copy report** and paste it
in. The report has server addresses in it, so turn on Streamer mode first if you
don't want to share those.

<a href="docs/screenshots/diagnostics.png"><img src="docs/screenshots/diagnostics.png" alt="Diagnostics screen" width="100%"></a>

## How it works

The app watches which servers the game talks to and gives Windows a list of
addresses to block for the game's exe. Servers with a known location get blocked
before the game ever contacts them. Changes take about a second, and all blocks
are gone when you quit the app.

Login and matchmaking servers are never blocked. Lobby and voice ports (3074,
3478, 4379-4380 and 27000-27199) stay open in regions you haven't ticked, because
lobbies often run on the same hosts as matches. If you block something directly,
those ports close too.

Server locations come from [Geomate](https://github.com/hudra0/geomate),
[cod-server-list](https://github.com/zFF2/cod-server-list), the address lists
Vultr and Google Cloud publish, and lookups on [ipwho.is](https://ipwho.is) for
anything new.

## What goes online

There's no account and no telemetry. The app contacts:

- ipwho.is, to find your home and locate new servers
- Vultr and Google, for their address lists once a week
- GitHub, for app and server list updates

You can turn off **Locate new servers** and update checks in Settings.

## If something's wrong

**It says it needs administrator rights.** Click **Restart as administrator**.

**The game isn't detected.** Start the game first, then check Diagnostics. The
campaign is ignored on purpose.

**It never finds a match.** Allow another region or widen the radius.

**Stuck on "Waiting for relay".** You've probably blocked a hosting company that
also runs the lobby. Set it back to **Allow** under Servers > Hosting companies.

**"Unable to connect to online services".** Restart the app while you're online.
If you've added your own deny rules, make sure they don't cover Demonware.

**The game closes by itself after updating from 1.x.** Restart your PC. Part of
the old version stays loaded until you do.

**"The app can't see game traffic".** Click **Try again**. If that doesn't help,
reinstall it.

## Good to know

- A server nobody's seen before can get through for a moment, so you might start
  joining a match and get dropped.
- Amazon and Microsoft don't say which city their servers are in. Those locations
  come from the community lists and can be missing or wrong.
- Ping is estimated and won't always match the number in game.
- Only IPv4 is filtered.
- The app doesn't touch the game's files or memory, but I can't speak for
  Activision. Use it at your own risk.

## Uninstall

Uninstall it from Windows Settings. It asks if you want to delete your settings
and match history too.

## Build it yourself

You need Python 3.11 or newer.

```bat
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
python main.py
```

Run it as administrator to block servers. `python main.py --preview` opens the
interface with sample data.

Run the tests:

```bat
python -m pytest tests -q
```

Build the app, then the installer with
[Inno Setup 6](https://jrsoftware.org/isinfo.php):

```bat
pip install pyinstaller
python -m PyInstaller packaging\build.spec --noconfirm
"%LOCALAPPDATA%\Programs\Inno Setup 6\ISCC.exe" packaging\installer.iss
```

The installer ends up in `dist\installer`. Close the app before you rebuild, or
Windows locks the files.

`python tools\build_brand.py` redraws the logo, icon, banner and donation buttons.

Your rules and settings are in `%APPDATA%\cod-ping-king`. The server list, match
history and log are in `%LOCALAPPDATA%\cod-ping-king`.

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
trademark of Activision Publishing, Inc.
