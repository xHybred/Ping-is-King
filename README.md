<p align="center">
  <img src="docs/brand/banner.png" alt="COD Ping King" width="100%">
</p>

# COD Ping King (PiK)

PiK (Ping is King) stops Call of Duty from putting you into distant servers with higher ping as a part of its SBMM matchmaking process. Pick the low-ping regions you want to play in & the rest get blocked. Ping should always be #1 regardless of a player's skill level.

Disclaimer: This tool is not designed to 'defeat' SBMM like other tools that intentionally send some packets to low populated servers. This only restricts matchmaking to servers close to you, which is a functionality some routers already have. Only allowing regions that are far away will not work with this app, its focus is purely on connection quality.

**[Download the latest version](https://github.com/xHybred/Ping-is-King/releases/latest)** (Windows 10 & 11)

Works starting from Modern Warfare (2019) onward.

Everything I make is free. If this app helped you, you can say thanks with a donation on [Ko-fi](https://ko-fi.com/hybred) or [Patreon](https://www.patreon.com/c/Hybred). It goes toward the hardware, tools & games I test with.

<p>
  <a href="https://ko-fi.com/hybred"><img src="docs/images/donate-kofi.png" alt="Donate $5 on Ko-fi" height="44"></a>
  &nbsp;
  <a href="https://www.patreon.com/c/Hybred"><img src="docs/images/donate-patreon.png" alt="Support on Patreon" height="44"></a>
</p>

![Regions](docs/screenshots/regions.png)

## Features

- Allow regions one by one on a map, or everything within a radius of your home
- See the city, hosting company & ping of the server you're on
- Block a region mid-match, or a single server from your recent matches
- Block a whole hosting company
- Ctrl+Alt+P turns filtering on & off in game
- Streamer mode (for content creators reviewing the app) which hides your home and server addresses

![Dashboard](docs/screenshots/dashboard.png)

## Known issues

- Sometimes a new server slips through and you get dropped while joining.
- Some Amazon & Microsoft server locations are wrong.
- Stuck on "Waiting for relay" usually means you blocked a hosting company that also runs the lobby.

For anything else, ask on [Discord](https://discord.com/invite/dc74er8TJF).

## Privacy

Your IP goes to [ipwho.is](https://ipwho.is) when you detect your home, and so do the addresses of servers the app doesn't recognize. Update checks & server lists come from GitHub, Vultr and Google.

## Building

Needs Python 3.11+.

```bat
pip install -r requirements.txt
python main.py
```

## Credits

Server lists by [hudra0 (Geomate)](https://github.com/hudra0/geomate) and [zFF2 (cod-server-list)](https://github.com/zFF2/cod-server-list).

[YouTube](https://www.youtube.com/c/Hybred) - [Twitter/X](https://x.com/TheHybred)

Call of Duty is a trademark of Activision Publishing, Inc.

This tool isn't affiliated with or endorsed by any relevant party affiliated with Call of Duty, including Activision.
