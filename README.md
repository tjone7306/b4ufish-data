# b4ufish-data

Public data feed for B4UFish (b4u.fish and the B4UFish app), served by GitHub Pages:

https://tjone7306.github.io/b4ufish-data/weather.json

## weather.json

Forecasts, observations and active alerts for 7 lakes (pleasant, roosevelt, apache, canyon, saguaro,
bartlett, alamo), from the National Weather Service API (api.weather.gov) only.
Schema: [docs/weather-json.md](docs/weather-json.md).

## How it updates

- `scripts/fetch_weather.py` (python3 stdlib only) builds `weather.json`. A lake that fails keeps its
  previous block with `stale: true`; if every lake fails the file is not written.
- `scripts/run.sh` runs the fetcher, commits `weather.json` and pushes (never force).
  launchd (`launchd/com.tim.b4ufish-weather.plist`) fires it every 15 min. Schedule (America/Phoenix):
  04:00–19:59 every 15 min, 20:00–03:59 hourly.
- NWS grid points and nearby stations are cached in `scripts/points-cache.json` and refreshed weekly.
- Log: `~/Library/Logs/b4ufish-weather.log` (one line per run).
- Optional: put `B4UFISH_NWS_CONTACT=...` in `~/.config/b4ufish-weather.env` (outside the repo) to add a
  contact to the NWS User-Agent, as NWS requests.

Install: `cp launchd/com.tim.b4ufish-weather.plist ~/Library/LaunchAgents/ && launchctl load ~/Library/LaunchAgents/com.tim.b4ufish-weather.plist`

## Credit

Weather: National Weather Service (https://www.weather.gov/).
