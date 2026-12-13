# weather.json — shared contract (B4UFish build 24)
URL: https://tjone7306.github.io/b4ufish-data/weather.json  (GitHub Pages, public repo tjone7306/b4ufish-data; Pages sends Access-Control-Allow-Origin: *)
Source: National Weather Service api.weather.gov ONLY. User-Agent: "B4UFish (b4u.fish, <contact email>)". Accept: application/geo+json.
Compact UTF-8 JSON. All numbers may be null. Times ISO 8601 with -07:00 (America/Phoenix, no DST).
{
 "schema_version": 1,
 "generated_at": "2026-12-08T09:15:02-07:00",      // when this run finished
 "source": "National Weather Service (api.weather.gov)",
 "credit": "Weather: National Weather Service",
 "lakes": [  // this order: the core 7 (pleasant, roosevelt, apache, canyon, saguaro, bartlett, alamo; always present), then the 8 statewide lakes (horseshoe, mead, powell, mohave, lyman, sancarlos, havasu, cragin; added Dec 12 2026, app build 41+). Readers must pick lakes BY KEY.
  { "key": "pleasant", "name": "Lake Pleasant", "lat": 33.866, "lon": -112.272,
    "grid": {"office": "PSR", "x": 0, "y": 0},
    "updated_at": "...",            // when THIS lake's data was last fetched OK (kept from previous file if this run failed for the lake)
    "stale": false,                 // true when this run failed for the lake and older data was kept
    "station": {"id": "KDVT", "name": "...", "distance_mi": 9.1},
    "observed": {"time": "...", "temp_f": 61, "wind_mph": 5, "gust_mph": 12, "wind_dir_deg": 340, "wind_dir": "NNW", "pressure_inhg": 30.06, "sky": "Clear"},
    "observed_history": [ {"time": "...", "pressure_inhg": 30.04, "wind_mph": 4, "wind_dir_deg": 330} ],   // last ~24 h of station obs, oldest first, hourly-ish (for pressure trend + 12 h wind chart)
    "daily": [  // 7 days starting today (Phoenix), built from gridpoint /forecast day+night periods (+ gridpoint raw for max wind/precip/sky)
      {"date": "2026-12-08", "name": "Tuesday", "hi_f": 66, "lo_f": 47, "wind_mph_max": 12, "wind_dir": "NNE", "gust_mph_max": 18,
       "precip_pct": 10, "sky_pct_avg": 20, "short": "Sunny", "detailed": "Sunny, with a high near 66...", "night_short": "Clear", "icon": "https://api.weather.gov/icons/..." }
    ],
    "hourly": [ // from gridpoint /forecast/hourly (+ raw skyCover), next 168 h max, hourly
      {"time": "2026-12-08T09:00:00-07:00", "temp_f": 55, "wind_mph": 6, "wind_dir_deg": 22, "wind_dir": "NNE", "gust_mph": null, "precip_pct": 0, "sky_pct": 10, "short": "Sunny"}
    ],
    "alerts": [ {"event": "Wind Advisory", "headline": "...", "severity": "Moderate", "onset": "...", "ends": "..."} ]   // active NWS alerts at the lake point; [] when none
  }
 ]
}
Rules: never invent values (null instead). If a lake fails this run, keep its previous block and set stale=true (updated_at unchanged). If ALL lakes fail, do not overwrite the file. Retry rate-limit (429) / 5xx at most once per ~60 s, max 2 retries per URL. Size target < 1 MB (15 lakes are ~430 KB). A statewide lake that fails with no previous block is left out of that run (never blocks the core 7).
