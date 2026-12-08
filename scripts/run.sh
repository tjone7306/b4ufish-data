#!/bin/bash
# B4UFish weather publisher. launchd fires this every 15 min (com.tim.b4ufish-weather).
# Schedule (America/Phoenix): 04:00-19:59 every invocation; 20:00-03:59 only when minute < 15 (hourly).
# Never force-pushes. A lock dir prevents overlapping runs.
set -u
export PATH="/usr/bin:/bin:/usr/sbin:/sbin:/usr/local/bin:/opt/homebrew/bin"
REPO="$(cd "$(dirname "$0")/.." && pwd)"
LOCK=/tmp/b4ufish-weather.lock
LOG="$HOME/Library/Logs/b4ufish-weather.log"

# Optional, kept out of the repo: B4UFISH_NWS_CONTACT=... (contact for the NWS User-Agent)
[ -f "$HOME/.config/b4ufish-weather.env" ] && . "$HOME/.config/b4ufish-weather.env" && export B4UFISH_NWS_CONTACT

H=$(TZ=America/Phoenix date +%H); M=$(TZ=America/Phoenix date +%M)
H=$((10#$H)); M=$((10#$M))
if [ "$H" -lt 4 ] || [ "$H" -ge 20 ]; then
  [ "$M" -lt 15 ] || exit 0
fi

if ! mkdir "$LOCK" 2>/dev/null; then
  echo "$(TZ=America/Phoenix date +%FT%T%z) SKIP previous run still holds $LOCK" >> "$LOG"
  exit 0
fi
trap 'rmdir "$LOCK" 2>/dev/null' EXIT INT TERM

cd "$REPO" || exit 1
/usr/bin/python3 scripts/fetch_weather.py || exit 1
git add weather.json
if git diff --cached --quiet; then
  exit 0
fi
git commit -q -m "weather $(TZ=America/Phoenix date '+%Y-%m-%d %H:%M MST')" || exit 1
if ! git push -q origin main; then
  git pull -q --rebase origin main && git push -q origin main || {
    echo "$(TZ=America/Phoenix date +%FT%T%z) PUSH FAILED (left committed locally)" >> "$LOG"; exit 1; }
fi
