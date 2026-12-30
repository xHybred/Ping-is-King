<p align="center">
  <img src="docs/brand/banner.png" alt="COD Ping King" width="100%">
</p>

# COD Ping King (PiK)

PiK (Ping is King, or Ping King) stops Call of Duty from putting you into distant servers with higher ping as a part of its SBMM matchmaking process. Pick the regions you want to play in & the rest get blocked. Ping should always be #1 regardless of a player's skill level.

**[Download the latest version](https://github.com/xHybred/Ping-is-King/releases/latest)** (Windows 10 & 11)

Works with Modern Warfare (2019) and every COD on PC since.

![Regions](docs/screenshots/regions.png)

## Features

- Allow regions one by one on a map, or everything within a radius of your home
- See the city, hosting company & ping of the server you're on
- Block a region mid-match, or a single server from your recent matches
- Block a whole hosting company
- Ctrl+Alt+P turns filtering on & off in game
- Streamer mode, which hides your home and server addresses

![Dashboard](docs/screenshots/dashboard.png)

## Known issues

- Sometimes a new server slips through and you get dropped while joining.
- Some Amazon & Microsoft server locations are wrong.
- Stuck on "Waiting for relay" usually means you blocked a hosting company that also runs the lobby.

An Activision patch has blocked this tool before, and it isn't affiliated with or endorsed by them. Use it at your own risk.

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

If you like my content, consider donating on either [Patreon](https://www.patreon.com/c/Hybred) or [Ko-fi](https://ko-fi.com/hybred). I make all my content for free, but it costs me a lot of time to maintain these tools.

[YouTube](https://www.youtube.com/c/Hybred) - [Twitter/X](https://x.com/TheHybred)

Call of Duty is a trademark of Activision Publishing, Inc.
