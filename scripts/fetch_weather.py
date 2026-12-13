#!/usr/bin/env python3
"""Build weather.json for the 15 B4UFish lakes (7 core + 8 statewide) from the National Weather Service (api.weather.gov).

Contract: docs/weather-json.md. Python 3.9+, stdlib only.

Per lake: /points -> gridpoint /forecast, /forecast/hourly, raw /gridpoints (sky, gust, PoP, wind)
-> nearest observation station latest + last 24 h -> /alerts/active?point=.
A lake whose forecast fetch fails keeps its previous block with stale=true. If every lake fails,
the file is not written and the script exits 1. A STATEWIDE lake that fails with no previous block is
left out of this run (it never blocks the core seven); a core lake with no previous block still fails the run. The output is written atomically (tmp + rename).

User-Agent: "B4UFish (b4u.fish)". NWS asks for a contact in the User-Agent; set it outside the
repo with the env var B4UFISH_NWS_CONTACT (run.sh reads ~/.config/b4ufish-weather.env).
"""
import json
import math
import os
import re
import sys
import tempfile
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "weather.json"
POINTS_CACHE = ROOT / "scripts" / "points-cache.json"
LOG_FILE = Path.home() / "Library" / "Logs" / "b4ufish-weather.log"
API = "https://api.weather.gov"
MST = timezone(timedelta(hours=-7))  # America/Phoenix, no DST
MAX_BYTES = 1024 * 1024  # 15 lakes are ~430 KB (7 were ~200 KB)
MIN_BYTES = 2 * 1024
POINTS_MAX_AGE = timedelta(days=7)

_contact = os.environ.get("B4UFISH_NWS_CONTACT", "").strip()
UA = "B4UFish (b4u.fish" + (", " + _contact if _contact else "") + ")"

# Order is part of the contract. Names/coords copied from fishing-dashboard/lakes.json.
LAKES = [
    ("pleasant", "Lake Pleasant", 33.877, -112.2733),
    ("roosevelt", "Roosevelt", 33.67, -111.15),
    ("apache", "Apache", 33.58, -111.2333),
    ("canyon", "Canyon", 33.54, -111.46),
    ("saguaro", "Saguaro", 33.568, -111.545),
    ("bartlett", "Bartlett", 33.8167, -111.6333),
    ("alamo", "Alamo", 34.234, -113.578),
    # Statewide lakes (Dec 12 2026, app build 41+): appended AFTER the core seven so the core order is
    # unchanged. Coordinates = the app's StatewideCatalog (Shared/Feed/StatewideLakes.swift).
    ("horseshoe", "Horseshoe Lake", 33.99788479, -111.72353901),
    ("mead", "Lake Mead", 36.13164568, -114.4425973),
    ("powell", "Lake Powell", 36.99261838, -111.47845079),
    ("mohave", "Lake Mohave", 35.42989177, -114.64757333),
    ("lyman", "Lyman Lake", 34.37448424, -109.3848182),
    ("sancarlos", "San Carlos Lake", 33.1753361, -110.5280194),
    ("havasu", "Lake Havasu", 34.450302, -114.370267),
    ("cragin", "C.C. Cragin (Blue Ridge)", 34.55226568, -111.18849707),
]
CORE_KEYS = {"pleasant", "roosevelt", "apache", "canyon", "saguaro", "bartlett", "alamo"}

DIRS16 = ["N", "NNE", "NE", "ENE", "E", "ESE", "SE", "SSE",
          "S", "SSW", "SW", "WSW", "W", "WNW", "NW", "NNW"]

NOW = datetime.now(MST)
REQUESTS = 0


# ---------------------------------------------------------------- http
class HttpFail(Exception):
    pass


def get_json(path_or_url, retries=2):
    """GET with NWS headers. 429/5xx/network errors: retry at most `retries` times, ~60 s apart."""
    global REQUESTS
    url = path_or_url if path_or_url.startswith("http") else API + path_or_url
    last = None
    for attempt in range(retries + 1):
        if attempt:
            time.sleep(60)
        try:
            REQUESTS += 1
            req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/geo+json"})
            with urllib.request.urlopen(req, timeout=30) as r:
                data = json.loads(r.read().decode("utf-8"))
            time.sleep(0.25)  # be polite
            return data
        except urllib.error.HTTPError as e:
            last = "HTTP %d" % e.code
            if e.code != 429 and e.code < 500:
                break
        except (urllib.error.URLError, OSError, ValueError) as e:
            last = type(e).__name__
    raise HttpFail("%s: %s" % (url.replace(API, ""), last))


# ---------------------------------------------------------------- helpers
def parse_t(s):
    if not s:
        return None
    s = s.replace("Z", "+00:00")
    try:
        return datetime.fromisoformat(s)
    except ValueError:
        return None


def iso(dt):
    return dt.astimezone(MST).isoformat(timespec="seconds") if dt else None


def rnd(v, nd=0):
    if v is None:
        return None
    return int(round(v)) if nd == 0 else round(v, nd)


def to_mph(q):
    """NWS quantity -> mph."""
    if not isinstance(q, dict) or q.get("value") is None:
        return None
    v, u = float(q["value"]), q.get("unitCode", "")
    if u.endswith("km_h-1"):
        return v * 0.621371
    if u.endswith("m_s-1"):
        return v * 2.236936
    if u.endswith("kn"):
        return v * 1.150779
    return None


def to_f(q):
    if not isinstance(q, dict) or q.get("value") is None:
        return None
    v, u = float(q["value"]), q.get("unitCode", "")
    if u.endswith("degC"):
        return v * 9 / 5 + 32
    if u.endswith("degF"):
        return v
    return None


def to_inhg(q):
    if not isinstance(q, dict) or q.get("value") is None:
        return None
    v, u = float(q["value"]), q.get("unitCode", "")
    if u.endswith(":Pa"):
        return v / 3386.389
    if u.endswith("hPa"):
        return v / 33.86389
    return None


def deg_to_dir(d):
    if d is None:
        return None
    return DIRS16[int(round(d / 22.5)) % 16]


def dir_to_deg(s):
    if not s or s not in DIRS16:
        return None
    return int(DIRS16.index(s) * 22.5)


def mph_from_text(s):
    """'5 mph' / '5 to 10 mph' -> max number (NWS forecast default units are mph)."""
    nums = [int(n) for n in re.findall(r"\d+", s or "")]
    return max(nums) if nums else None


def haversine_mi(lat1, lon1, lat2, lon2):
    r = 3958.8
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def expand_raw(layer):
    """Raw gridpoint layer -> {utc hour datetime: value} (validTime 'start/PT3H' or 'start/P1DT2H')."""
    out = {}
    if not isinstance(layer, dict):
        return out
    uom = layer.get("uom", "")
    for v in layer.get("values") or []:
        try:
            start, dur = v["validTime"].split("/")
            t0 = parse_t(start).astimezone(timezone.utc)
            m = re.match(r"P(?:(\d+)D)?(?:T(?:(\d+)H)?)?", dur)
            hours = int(m.group(1) or 0) * 24 + int(m.group(2) or 0) if m else 1
            val = v.get("value")
            if val is not None and uom:
                val = to_mph({"value": val, "unitCode": uom}) if "_h-1" in uom or "m_s-1" in uom else val
            for k in range(max(1, hours)):
                out[t0 + timedelta(hours=k)] = val
        except Exception:  # noqa: BLE001
            continue
    return out


def by_local_date(series):
    d = {}
    for t, v in series.items():
        lt = t.astimezone(MST)
        d.setdefault(lt.date().isoformat(), []).append((lt.hour, v))
    return d


# ---------------------------------------------------------------- points cache
def load_points_cache():
    try:
        return json.loads(POINTS_CACHE.read_text())
    except Exception:  # noqa: BLE001
        return {}


def save_points_cache(cache):
    tmp = POINTS_CACHE.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(cache, indent=1, sort_keys=True) + "\n")
    os.replace(tmp, POINTS_CACHE)


def point_info(key, lat, lon, cache):
    c = cache.get(key)
    fresh = False
    if c and c.get("lat") == lat and c.get("lon") == lon:
        ts = parse_t(c.get("fetched_at"))
        fresh = bool(ts and NOW - ts < POINTS_MAX_AGE)
    if fresh:
        return c
    try:
        p = get_json("/points/%.4f,%.4f" % (lat, lon))["properties"]
        st = get_json(p["observationStations"])
        cands = []
        for f in st.get("features") or []:
            try:
                slon, slat = f["geometry"]["coordinates"][:2]
                pr = f["properties"]
                cands.append({"id": pr["stationIdentifier"], "name": pr.get("name"),
                              "distance_mi": round(haversine_mi(lat, lon, slat, slon), 1)})
            except Exception:  # noqa: BLE001
                continue
        cands.sort(key=lambda s: s["distance_mi"])
        c = {"lat": lat, "lon": lon, "office": p["gridId"], "x": p["gridX"], "y": p["gridY"],
             "stations": cands[:5], "fetched_at": iso(NOW)}
        cache[key] = c
        return c
    except Exception:
        if c:  # stale cache beats nothing
            return c
        raise


# ---------------------------------------------------------------- observations
def obs_row(pr):
    wmph = to_mph(pr.get("windSpeed"))
    wdeg = (pr.get("windDirection") or {}).get("value")
    press = to_inhg(pr.get("barometricPressure")) or to_inhg(pr.get("seaLevelPressure"))
    return {
        "t": parse_t(pr.get("timestamp")),
        "temp_f": rnd(to_f(pr.get("temperature"))),
        "wind_mph": rnd(wmph),
        "gust_mph": rnd(to_mph(pr.get("windGust"))),
        "wind_dir_deg": rnd(wdeg),
        "wind_dir": deg_to_dir(wdeg) if (wdeg is not None and (wmph or 0) > 0) else None,
        "pressure_inhg": rnd(press, 2),
        "sky": pr.get("textDescription") or None,
    }


def observations(stations):
    """Nearest station (of the 3 closest) whose latest ob is < 3 h old and has temp AND wind;
    else the nearest with a recent temp."""
    usable = []
    for s in stations[:3]:
        try:
            row = obs_row(get_json("/stations/%s/observations/latest" % s["id"])["properties"])
        except HttpFail as e:
            log_warn("obs %s: %s" % (s["id"], e))
            continue
        if row["t"] and NOW - row["t"] <= timedelta(hours=3) and row["temp_f"] is not None:
            usable.append((s, row))
            if row["wind_mph"] is not None:
                break
    if not usable:
        return None, None, []
    s, row = next(((s, r) for s, r in usable if r["wind_mph"] is not None), usable[0])
    hist = []
    try:
        start = (NOW - timedelta(hours=24)).astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        feats = get_json("/stations/%s/observations?start=%s" % (s["id"], start)).get("features") or []
        rows = [obs_row(f["properties"]) for f in feats]
        per_hour = {}
        for r in sorted((r for r in rows if r["t"]), key=lambda r: r["t"]):
            per_hour[r["t"].astimezone(MST).strftime("%Y-%m-%dT%H")] = r  # last ob in each hour
        hist = [{"time": iso(r["t"]), "pressure_inhg": r["pressure_inhg"], "wind_mph": r["wind_mph"],
                 "wind_dir_deg": r["wind_dir_deg"]} for _, r in sorted(per_hour.items())]
    except HttpFail as e:
        log_warn("history %s: %s" % (s["id"], e))
    observed = {"time": iso(row["t"]), "temp_f": row["temp_f"], "wind_mph": row["wind_mph"],
                "gust_mph": row["gust_mph"], "wind_dir_deg": row["wind_dir_deg"], "wind_dir": row["wind_dir"],
                "pressure_inhg": row["pressure_inhg"], "sky": row["sky"]}
    return dict(s), observed, hist


# ---------------------------------------------------------------- forecast
def build_hourly(hr_periods, sky, gust):
    out = []
    for p in hr_periods:
        t = parse_t(p.get("startTime"))
        if not t or t < NOW - timedelta(hours=1):
            continue
        tu = t.astimezone(timezone.utc).replace(minute=0, second=0, microsecond=0)
        wd = p.get("windDirection") or None
        out.append({
            "time": iso(t), "temp_f": p.get("temperature"), "wind_mph": mph_from_text(p.get("windSpeed")),
            "wind_dir_deg": dir_to_deg(wd), "wind_dir": wd,
            "gust_mph": rnd(gust.get(tu)), "precip_pct": (p.get("probabilityOfPrecipitation") or {}).get("value"),
            "sky_pct": rnd(sky.get(tu)), "short": p.get("shortForecast") or None,
        })
        if len(out) >= 168:
            break
    return out


def build_daily(periods, raw):
    sky = by_local_date(expand_raw(raw.get("skyCover")))
    gust = by_local_date(expand_raw(raw.get("windGust")))
    pop = by_local_date(expand_raw(raw.get("probabilityOfPrecipitation")))
    wind = by_local_date(expand_raw(raw.get("windSpeed")))
    out = []
    for k in range(7):
        d = (NOW + timedelta(days=k)).date()
        ds = d.isoformat()

        def per(day):
            for p in periods:
                t = parse_t(p.get("startTime"))
                if t and t.astimezone(MST).date() == d and bool(p.get("isDaytime")) == day:
                    return p
            return None
        dp, np_ = per(True), per(False)
        src = dp or np_ or {}

        def vals(series, hours=range(24)):
            return [v for h, v in series.get(ds, []) if v is not None and h in hours]
        w, g, pp = vals(wind), vals(gust), vals(pop)
        sk = vals(sky, range(6, 19)) or vals(sky)
        period_winds = [mph_from_text(p.get("windSpeed")) for p in (dp, np_) if p]
        period_winds = [x for x in period_winds if x is not None]
        wmax = max(w) if w else (max(period_winds) if period_winds else None)
        period_pops = [(p.get("probabilityOfPrecipitation") or {}).get("value") for p in (dp, np_) if p]
        period_pops = [x for x in period_pops if x is not None]
        out.append({
            "date": ds, "name": src.get("name") or d.strftime("%A"),
            "hi_f": dp.get("temperature") if dp else None,
            "lo_f": np_.get("temperature") if np_ else None,
            "wind_mph_max": rnd(wmax), "wind_dir": src.get("windDirection") or None,
            "gust_mph_max": rnd(max(g)) if g else None,
            "precip_pct": rnd(max(pp)) if pp else (max(period_pops) if period_pops else None),
            "sky_pct_avg": rnd(sum(sk) / len(sk)) if sk else None,
            "short": src.get("shortForecast") or None, "detailed": src.get("detailedForecast") or None,
            "night_short": np_.get("shortForecast") if np_ else None, "icon": src.get("icon") or None,
        })
    return out


def alerts_for(lat, lon):
    feats = get_json("/alerts/active?point=%.4f,%.4f" % (lat, lon)).get("features") or []
    out = []
    for f in feats:
        pr = f.get("properties") or {}
        out.append({"event": pr.get("event"), "headline": pr.get("headline"), "severity": pr.get("severity"),
                    "onset": iso(parse_t(pr.get("onset"))),
                    "ends": iso(parse_t(pr.get("ends") or pr.get("expires")))})
    return out


def fetch_lake(key, name, lat, lon, cache, prev):
    pi = point_info(key, lat, lon, cache)
    o, x, y = pi["office"], pi["x"], pi["y"]
    fc = get_json("/gridpoints/%s/%d,%d/forecast" % (o, x, y))["properties"]["periods"]
    hr = get_json("/gridpoints/%s/%d,%d/forecast/hourly" % (o, x, y))["properties"]["periods"]
    raw = get_json("/gridpoints/%s/%d,%d" % (o, x, y))["properties"]
    if not fc or not hr:
        raise HttpFail("empty forecast")
    station, observed, hist = observations(pi.get("stations") or [])
    try:
        alerts = alerts_for(lat, lon)
    except HttpFail as e:
        # keep previous alerts that have not ended rather than claim "none"
        log_warn("alerts %s: %s (kept previous unexpired)" % (key, e))
        alerts = [a for a in (prev or {}).get("alerts") or []
                  if not a.get("ends") or (parse_t(a["ends"]) and parse_t(a["ends"]) > NOW)]
    return {
        "key": key, "name": name, "lat": lat, "lon": lon, "grid": {"office": o, "x": x, "y": y},
        "updated_at": iso(datetime.now(MST)), "stale": False, "station": station, "observed": observed,
        "observed_history": hist,
        "daily": build_daily(fc, raw),
        "hourly": build_hourly(hr, expand_raw(raw.get("skyCover")), expand_raw(raw.get("windGust"))),
        "alerts": alerts,
    }


# ---------------------------------------------------------------- main
WARNINGS = []


def log_warn(msg):
    WARNINGS.append(msg)
    print("WARN " + msg, file=sys.stderr, flush=True)


def log_line(msg):
    try:
        LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
        with open(LOG_FILE, "a") as f:
            f.write("%s %s\n" % (iso(datetime.now(MST)), msg))
    except OSError:
        pass


def validate(doc, raw):
    assert doc.get("schema_version") == 1
    keys = [lk["key"] for lk in doc["lakes"]]
    # Contract order (LAKES); a statewide lake may be missing (failed with no previous block).
    assert keys == [k for k, _, _, _ in LAKES if k in keys], "lake order"
    assert CORE_KEYS.issubset(keys), "core lakes"
    assert MIN_BYTES <= len(raw) <= MAX_BYTES, "size %d" % len(raw)
    for lk in doc["lakes"]:
        assert isinstance(lk.get("daily"), list) and isinstance(lk.get("hourly"), list), lk["key"]


def main():
    t0 = time.time()
    try:
        prev = json.loads(OUT.read_text())
        prev_by = {lk["key"]: lk for lk in prev.get("lakes", [])}
    except Exception:  # noqa: BLE001
        prev_by = {}
    cache = load_points_cache()
    lakes, ok, stale, missing = [], 0, [], []
    for key, name, lat, lon in LAKES:
        try:
            lakes.append(fetch_lake(key, name, lat, lon, cache, prev_by.get(key)))
            ok += 1
        except Exception as e:  # noqa: BLE001
            log_warn("lake %s failed: %s" % (key, e))
            old = prev_by.get(key)
            if old:
                old = dict(old)
                old["stale"] = True
                lakes.append(old)
                stale.append(key)
            elif key in CORE_KEYS:
                missing.append(key)
            else:
                log_warn("statewide lake %s left out (no previous block)" % key)
    try:
        save_points_cache(cache)
    except OSError as e:
        log_warn("points cache not saved: %s" % e)
    secs = round(time.time() - t0)
    if ok == 0 or missing:
        why = "all lakes failed" if ok == 0 else "no previous data for " + ",".join(missing)
        log_line("FAIL %s; weather.json not written; requests=%d secs=%d" % (why, REQUESTS, secs))
        print("FAIL: " + why, file=sys.stderr)
        return 1
    doc = {"schema_version": 1, "generated_at": iso(datetime.now(MST)),
           "source": "National Weather Service (api.weather.gov)",
           "credit": "Weather: National Weather Service", "lakes": lakes}
    raw = (json.dumps(doc, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8")
    try:
        validate(doc, raw)
    except AssertionError as e:
        log_line("FAIL validation: %s; weather.json not written" % e)
        print("FAIL validation: %s" % e, file=sys.stderr)
        return 1
    fd, tmp = tempfile.mkstemp(prefix=".weather.", suffix=".tmp", dir=str(ROOT))
    with os.fdopen(fd, "wb") as f:
        f.write(raw)
    os.chmod(tmp, 0o644)
    os.replace(tmp, OUT)
    log_line("ok=%d stale=%s bytes=%d requests=%d warnings=%d secs=%d"
             % (ok, ",".join(stale) or "-", len(raw), REQUESTS, len(WARNINGS), secs))
    print("weather.json: %d bytes, %d fresh, stale=%s" % (len(raw), ok, stale or "none"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
