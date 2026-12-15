# BoM `api.bom.gov.au/apikey/v1` API Research & Gap Analysis

> **Research date:** 2026-12-16 (live probes executed 2026-12-15T23:08:57Z – 2026-12-15T23:10:00Z UTC)
> **Scope:** Complete endpoint catalogue, verified live payload schemas, operational quirks, and field-by-field mapping/gap analysis against `bom-weather-api` (`src/bom_weather_api/models.py`) and its consumer `ha-bom-australia`.
> **Status:** Research note (input to `/grill-with-docs` design review).

---

## 1. Context & Verification Summary

### 1.1 Live Status of BoM Data Surfaces (2026-12-15T23:08–23:10Z)

All three BoM endpoints relevant to `bom-weather-api` were probed live on 2026-12-15T23:08–23:10Z UTC using honest non-browser identification:

| Surface | Endpoint / Host | Live Status | Server / Transport | Notes |
|---|---|---|---|---|
| **Anonymous FTP** | `ftp.bom.gov.au` (`/anon/home/adfd/spatial/IDM00013.dbf`, `/anon/gen/fwo/IDQ11295.xml`, `/anon/gen/fwo/IDQ60920.xml`) | **LIVE (213 SIZE OK)** | Anonymous FTP | `IDM00013.dbf`: 762,030 B; `IDQ11295.xml`: 521,015 B; `IDQ60920.xml`: 482,992 B. |
| **Legacy BoM App API** | `https://api.weather.bom.gov.au/v1` (`/locations/r7hgdp/{forecasts/daily,forecasts/hourly,warnings}`) | **BLOCKED (HTTP 403)** | `AkamaiGHost` | Returns 282-byte Edgesuite HTML error (`Reference #199...`) with both `bom-weather-api/0.2.0` and `bom-weather-api/0.2.0 (+https://...)`. Hourly forecasts, daily extras (UV, extended text, fire danger, sun times, `now`), and warnings are currently broken in `bom-weather-api` 0.2.0. |
| **New BoM Place/Grid/Station API** | `https://api.bom.gov.au/apikey/v1` (all 14 endpoints probed) | **LIVE (HTTP 200)** | `istio-envoy` (behind Akamai edge) | Returns gzipped `application/json` with `Access-Control-Allow-Origin: *` and clean honest `User-Agent: bom-weather-api/0.2.0`. Despite the `/apikey/v1` path prefix, **no API key header or query parameter is required**. |

### 1.2 User-Agent, WAF & Header Findings

Live probing isolated an Akamai WAF rule in front of `api.bom.gov.au/apikey/v1` that explains why `bom-weather-api`'s current `DEFAULT_USER_AGENT` fails:

| `User-Agent` Sent | Extra Headers | HTTP Status | `Server` Header | Response Type |
|---|---|---|---|---|
| `bom-weather-api/0.2.0 (+https://github.com/tinkerologie/bom-weather-api)` | `Accept: application/json` | **404** | `AkamaiGHost` | `text/html` (1,385 B anti-scraping page) |
| `bom-weather-api/0.2.0 (+github.com/tinkerologie/bom-weather-api)` | `Accept: application/json` | **404** | `AkamaiGHost` | `text/html` (1,385 B anti-scraping page) |
| `bom-weather-api/0.2.0 https://github.com/tinkerologie/bom-weather-api` | `Accept: application/json` | **404** | `AkamaiGHost` | `text/html` (1,385 B anti-scraping page) |
| `bom-weather-api/0.2.0` | `Accept: application/json` | **200** | `istio-envoy` | `application/json` (gzip) |
| `bom-weather-api/0.2.0 (tinkerologie)` | `Accept: application/json` | **200** | `istio-envoy` | `application/json` (gzip) |
| `bom-weather-api/0.2.0` | `Accept: application/json` + `Origin: https://www.bom.gov.au` + `Referer: https://www.bom.gov.au/` | **200** | `istio-envoy` | `application/json` (identical 1,388 B body; `Access-Control-Allow-Origin` echoes `https://www.bom.gov.au` instead of `*`) |

Key operational takeaways:
1. **Trigger:** AkamaiGHost blocks User-Agent strings containing URL-like tokens (`https://`, `+`, or domain/URL substrings) with a misleading **HTTP 404** HTML page ("Your access is blocked due to the detection of a potential automated access request...") on every endpoint (verified on both `/locations/places/autocomplete` and `/forecasts/daily/316/651`).
2. **Honest non-browser UA works:** `bom-weather-api/0.2.0` (and `bom-weather-api/0.2.0 (tinkerologie)`) receives HTTP 200 without any browser impersonation. For comparison, `bremor/bureau_of_meteorology` sends `{"User-Agent": "MakeThisAPIOpenSource/1.0.0"}` (`PyBoM/api_client.py:32`).
3. **`Origin`/`Referer` are NOT required:** Although `bremor` adds `Origin: https://www.bom.gov.au` and `Referer: https://www.bom.gov.au/` on `autocomplete_places` (`PyBoM/api_client.py:183-186`), live probing confirms `/locations/places/autocomplete` returns the exact same 1,388-byte JSON payload and ETag (`"07f4f5531de85cdec2ac0be77821e398b"`) with only `User-Agent: bom-weather-api/0.2.0` and `Accept: application/json`.
4. **Distinguishing WAF 404 from real API 404:** A real API 404 comes from `Server: istio-envoy` with `Content-Type: application/json` and body `{"errors": [{"code": "DMP-...", ...}]}`. An Akamai block comes from `Server: AkamaiGHost` with `Content-Type: text/html`. Any client must avoid mapping a WAF HTML 404 to `BomNotFoundError` (which in `ha-bom-australia` triggers a "station decommissioned" repair issue!).

### 1.3 Policy Conflict with Current `AGENTS.md`

Both repositories currently prohibit `api.bom.gov.au`:
- `bom-weather-api/AGENTS.md`: *"Never use `api.bom.gov.au` (the bom.gov.au website API) or impersonate a browser. Send the honest default User-Agent."*
- `ha-bom-australia/AGENTS.md`: *"Do not access `api.bom.gov.au` (the bom.gov.au website API). It blocks automated clients, and the project does not impersonate browsers."*

That rule was written when `api.weather.bom.gov.au/v1` was functional and `api.bom.gov.au` was believed to require browser impersonation (likely because `DEFAULT_USER_AGENT` contained `+https://...`, triggering the AkamaiGHost 404 above). With `api.weather.bom.gov.au/v1` now returning HTTP 403 and `api.bom.gov.au/apikey/v1` serving JSON to an honest non-browser User-Agent (`bom-weather-api/0.2.0`), adopting `api.bom.gov.au/apikey/v1` requires an explicit architectural decision (ADR) and updating both `AGENTS.md` files (and documenting the Terms/undocumented-API caveat clearly, just as `bom-weather-api` previously did for `api.weather.bom.gov.au/v1` in `const.py:15`).

---

## 2. Endpoint Catalogue & Payload Schemas

Base URL: `https://api.bom.gov.au/apikey/v1`
Standard headers used in all live probes: `User-Agent: bom-weather-api/0.2.0`, `Accept: application/json`.
All successful responses observed live used `Server: istio-envoy`, `Content-Type: application/json`, `Content-Encoding: gzip`, `Access-Control-Allow-Origin: *`, and an `ETag`.

### 2.0 Summary of Endpoints, Caching & Error Codes

| # | Endpoint | Observed `Cache-Control` | Known Validation / Limit Gotchas |
|---|---|---|---|
| 1 | `GET /locations/places/autocomplete` | `max-age=71832` (~20h) | Returns mixed `type`: `"place"` and `"bom_stn"` (stations have no `/details/place/{id}`). |
| 2 | `GET /locations/places/search` | `max-age=86400` (24h) | `coordinate` **must be double-quoted** `"lon,lat"`; unquoted returns **HTTP 422** (`DMP-E-0001`). |
| 3 | `GET /locations/places/details/place/{place_id}` | `max-age=86400` (24h) | Accepts both `o<digits>` IDs and `b<aac.lower()>` (e.g. `bqld_pt001`). Filter affects nearby stations. |
| 4 | `GET /forecasts/daily/{x}/{y}` | `max-age=300` (5m) | `timezone` is required (**HTTP 400** `DMP-E-400` if omitted). Invalid grid returns **HTTP 404** (`DMP-FORECAST-V0001`). `astro` fields are always `null`. Returns 8 days (day 7 partial). |
| 5 | `GET /forecasts/1hourly/{x}/{y}` | `max-age=300` (5m) | `timezone` required. Returns ~168 hours across 8 day groups. No `icon_code` or `precip` here. |
| 6 | `GET /forecasts/3hourly/{x}/{y}` | `max-age=300` (5m) | `timezone` required. Returns 56 3-hour buckets across 8 days (day 7 empty). Supplies `icon_code` & `precip` for hourly mapping. |
| 7 | `GET /forecasts/astro/{lon}/{lat}` | `max-age=900` (15m) | Path order is `{lon}/{lat}` (not lat/lon!). No `timezone` param required; server derives `meta.local_timezone`. |
| 8 | `GET /forecasts/texts` | `max-age=300` (5m) | Accepts repeated `aac` params + `timezone`. Unrelated AACs (flood/tide) should not be passed (`NewAPI.md:142-143`). Returns 7 days. |
| 9 | `GET /forecasts/tidal/{aac}` | `max-age=300` (5m) | Uses `location_hierarchy.tidal_location.aac` (null for inland places like Canberra). Returns 8 days. |
| 10 | `GET /observations/latest/{station_id}/atm/surf_air` | `max-age=60` (1m) | Accepts both zero-padded (`040913`, `009021`) and unpadded (`40913`, `9021`). Unknown station returns **HTTP 404** (`DMP-OR-S0021`). |
| 11 | `GET /observations/latest-list/atm/surf_air` | `max-age=60` (1m) | Repeated `bom_stn_num` params. **Hard max 10 stations**; 11+ returns **HTTP 422** (`DMP-OR-S0034`). |
| 12 | `GET /observations/recent/{station_id}/atm/surf_air` | `max-age=60` (1m) | Requires `from_time_utc`, `to_time_utc`, `duration` (e.g. `PT30M`). Grouped by local date under `obs_recent`. |
| 13 | `GET /observations/extremes/latest/atm/surf_air` | `max-age=60` (1m) | Query param `bom_stn_num` (accepts padded or unpadded). |
| 14 | `GET /warnings/list` | `max-age=60` (1m) | `area_code={lon},{lat}` **must have ≤ 2 decimal places**; 3+ decimals returns **HTTP 400** (`DMP-WARNING-LIST-E-S0002`). |
| 15 | `GET /warnings/warning/{product_id}` | `max-age=60` (1m) | Product ID format `ID[A-Z][0-9]{5}` (e.g. `IDQ21013`). Contains HTML fragments and multi-section `warning.info[]`. |
| 16 | `GET /products/{product_id}` | *(unprobed live; `NewAPI.md:572-576`)* | Binary `image/png` graphic referenced by `warning.info[].link_image` (e.g. `/products/IDQ21047`). |

**Standard JSON Error Envelope** (observed on 400 / 404 / 422 from `istio-envoy`):
```json
{
  "errors": [
    {
      "code": "DMP-WARNING-LIST-E-S0002",
      "detail": "Validation error with parameter: areaCode; Reason: The coordinate can't exceed the maximum of 2 decimal places.; Value: 153.0251,-27.4698",
      "id": "64f4253f-9b85-481b-9b1d-2decfbfe4b44",
      "source": { "parameter": "areaCode" }
    }
  ]
}
```

---

### 2.1 `GET /locations/places/autocomplete`

- **Sources:** `bremor/PyBoM/api_client.py:172-187`, `bremor/PyBoM/places.py:29-57`, `bremor/api doc/NewAPI.md:16-54`; live probe 2026-12-15T23:08:57Z (`name=Brisbane`).
- **Query params:** `name` (required), `limit` (e.g. `5`), `website-sort=true`, `include-states=true`, `include-districts=true`.
- **Headers:** `User-Agent` + `Accept: application/json` only (`Origin`/`Referer` NOT required).
- **Gotchas:** Returns both `type: "place"` and `type: "bom_stn"` (stations do not work on `/details/place/{id}`; filter `type == "place"`). Place IDs come in two observed formats: `o<digits>` (OSM/gazetteer places, e.g. `o125679677` Spring Hill, `o6051889726` Darwin City) and `b<aac.lower()>` (BoM forecast towns, e.g. `bqld_pt001` Brisbane, `bqld_pt050` Brisbane Airport).

```json
{
  "candidates": [
    {
      "id": "bqld_pt001",               // str: "b<aac>" or "o<digits>" (or station num if type=="bom_stn")
      "coordinate": {
        "longitude": 153.0389,          // float (WGS84)
        "latitude": -27.4808            // float (WGS84)
      },
      "gridcells": {
        "forecast": { "x": 689, "y": 350 } // int, int (non-negative forecast grid coordinates)
      },
      "name": "Brisbane",               // str
      "state": "QLD",                   // str (abbrev)
      "postcode": {                     // optional (absent on bom_stn)
        "name": "4000",                 // str | null
        "description": null             // str | null
      },
      "timezone": "Australia/Brisbane", // str (IANA tz)
      "type": "place",                  // "place" | "bom_stn" | ...
      "feature_code": "place",          // str
      "is_alpine": false                // bool
    }
  ],
  "total_count": 14                     // int
}
```

---

### 2.2 `GET /locations/places/search`

- **Sources:** `bremor/PyBoM/api_client.py:189-199`, `bremor/PyBoM/places.py:60-100`; live probe 2026-12-15T23:08:57Z (`coordinate="153.025,-27.470"`).
- **Query params:**
  - `coordinate`: **must be double-quoted `"lon,lat"`** (e.g. `"153.025,-27.470"`). Unquoted `153.025,-27.470` fails with HTTP 422 `DMP-E-0001`.
  - `filter`: e.g. `type:place,nearby_type:bom_stn`
  - `radius`: metres (e.g. `100000`)
  - `website-sort`: `true`
- **Gotchas:** Returns both `coordinate_information` (grid cell & timezone at the exact queried coordinate) and `place` (the nearest named place, with `distance` in **metres** and an unfiltered `location_hierarchy`). Note that `bremor` uses `coordinate_information`'s grid when `place.distance > 12_000` m (`places.py:14,139`) and fetches `/details/place/{id}` for station-filtered hierarchy.

```json
{
  "coordinate_information": {
    "gridcells": { "forecast": { "x": 688, "y": 351 } },
    "timezone": "Australia/Brisbane"
  },
  "place": {
    "elevation": 41.0,                  // float | null (metres)
    "id": "o125679677",                 // str
    "coordinate": { "longitude": 153.025734, "latitude": -27.461442 },
    "gridcells": { "forecast": { "x": 688, "y": 351 } },
    "name": "Spring Hill",              // str
    "state": "QLD",                     // str (NOTE: top-level str here, absent on /details/place/{id}!)
    "timezone": "Australia/Brisbane",
    "postcode": { "name": "4000", "description": null },
    "type": "place",
    "distance": 954.35596,              // float (metres from queried coordinate)
    "feature_code": "place",
    "is_alpine": false,
    "location_hierarchy": { /* same structure as /details/place/{id} */ }
  }
}
```

---

### 2.3 `GET /locations/places/details/place/{place_id}`

- **Sources:** `bremor/PyBoM/api_client.py:201-218`, `bremor/api doc/NewAPI.md:56-123`; live probes 2026-12-15T23:08:57Z & 23:10Z (`o125679677`, `bqld_pt001`, `bnsw_pt027`, plus 11 AACs across all states/territories).
- **Query params:**
  - `filter` (optional):
    - Website default: `nearby_type:bom_stn,elevation:300,capability:SENSOR_TEMPERATURE_DB,match_coastal_status:true` (can exclude closer stations if coastal status or elevation differs by >300 m, e.g. dropped Hope Banks Beacon `200897` and Greenbank `140009` in Brisbane).
    - Broad picker filter (`bremor/PyBoM/api_client.py:29`): `nearby_type:bom_stn,capability:SENSOR_TEMPERATURE_DB`.
  - `radius`: metres (e.g. `100000`).
  - `nearby_limit`: int (e.g. `10`).
- **Critical discovery — `b<aac.lower()>` canonical IDs:** Every BoM précis forecast AAC tested across all 8 states/territories (11/11: `QLD_PT001`, `NSW_PT131`, `NSW_PT027` Canberra, `VIC_PT042`, `SA_PT001`, `WA_PT053`, `TAS_PT021`, `NT_PT001`, `QLD_PT002`, `WA_PT001`, `NSW_PT001`) resolved directly with **HTTP 200** via `/locations/places/details/place/b{aac.lower()}`!
- **Schema quirks:**
  - Unlike `/search` and `/autocomplete`, `/details/place/{id}` has **no top-level `place.state`** field! State lives at `place.location_hierarchy.state.abbrev` (e.g. `"QLD"`, `"ACT"`). Notice `bremor/PyBoM/api_client.py:521` reads `place.get("state", {})` which is empty on live `/details/place/{id}` responses!
  - `location_hierarchy.nearest` and `nearby[]` use unpadded numeric string `id`s (e.g. `"40913"`, `"70351"`), `distance` in **metres**, and `elevation` in metres.
  - Inland places (e.g. Canberra `bnsw_pt027`) return `{"aac": null, "description": null}` for `coast`, `marine_coast`, `tidal_location`, and omit `tsunami_warn` and `sub_region`.
  - `coast_warn` can contain placeholder objects `{"aac": "", "description": "", "startPoint": null, "endPoint": null}` — always strip/ignore empty AACs.

```json
{
  "place": {
    "elevation": 11.0,                  // float | null (m)
    "id": "bqld_pt001",                 // str
    "coordinate": { "longitude": 153.0389, "latitude": -27.4808 },
    "gridcells": { "forecast": { "x": 689, "y": 350 } },
    "name": "Brisbane",
    "postcode": { "name": "4000", "description": null },
    "timezone": "Australia/Brisbane",
    "type": "place",
    "feature_code": "place",
    "is_alpine": false,
    "location_hierarchy": {
      "region": [{ "aac": "AUS_FA001", "description": "Australia" }, { "aac": "QLD_FA001", "description": "Queensland" }],
      "sub_region": [{ "aac": "QLD_FA004", "description": "South Queensland" }], // optional
      "public_district": { "aac": "QLD_PW015", "description": "Southeast Coast" },
      "coast": { "aac": "QLD_MW013", "description": "Moreton Bay" },           // aac may be null
      "marine_coast": { "aac": "QLD_MW013", "description": "Moreton Bay" },    // aac may be null
      "fire_district": { "aac": "QLD_FW015", "description": "Southeast Coast" },
      "flood_watch_area": [{ "aac": "QLD_FL057", "description": "Lower Brisbane River" }],
      "metropolitan": [
        { "aac": "QLD_ME001", "description": "Brisbane Metropolitan Area" },
        { "aac": "QLD_ME005", "description": "Brisbane Thunderstorm Warning Area" },
        { "aac": "QLD_ME004", "description": "Brisbane and Surrounds Thunderstorm Warning Area" }
      ],
      "coast_warn": [{ "aac": "", "description": "", "startPoint": null, "endPoint": null }],
      "tidal_location": { "aac": "QLD_TP138", "description": "Brisbane Port Office" }, // aac may be null
      "nearest": {
        "elevation": 8.13,              // float | null (m)
        "id": "40913",                  // str (unpadded BoM station number!)
        "coordinate": { "longitude": 153.0389, "latitude": -27.4808 },
        "gridcells": { "forecast": { "x": 689, "y": 350 } },
        "name": "Brisbane",
        "state": "QLD",
        "timezone": "Australia/Brisbane",
        "postcode": { "name": null, "description": null },
        "type": "bom_stn",
        "distance": 0.0,                // float (metres)
        "feature_code": "bom_stn",
        "is_alpine": false
      },
      "nearby": [ /* array of bom_stn objects identical to nearest */ ],
      "national_landscape": null,
      "capital_area": { "name": "3GBRI", "description": "Greater Brisbane" },
      "post_code": { "name": "4000", "description": null },
      "suburb": { "name": "31496", "description": "Kangaroo Point (Qld)" },
      "lga": { "name": "31000", "description": "Brisbane (C)" },
      "state": { "abbrev": "QLD", "name": "QUEENSLAND", "aac": "QLD_ST001" },
      "country": { "aac": "AUS_CO001", "name": "Australia" },
      "locality_fcst": { "aac": "QLD_PT001", "description": "Brisbane" },
      "precis_fcst": { "aac": "QLD_PT001", "description": "Brisbane" },
      "tsunami_warn": { "aac": "QLD_TW012", "description": "Sunshine Coast Waters" } // optional
    }
  }
}
```

---

### 2.4 `GET /forecasts/daily/{x}/{y}`

- **Sources:** `bremor/PyBoM/api_client.py:220-224,645-740`, `bremor/api doc/NewAPI.md:129,153-192`; live probe 2026-12-15T23:08:57Z (`688/351?timezone=Australia/Brisbane`).
- **Query params:** `timezone` (required, IANA name; omitting returns HTTP 400 `DMP-E-400`).
- **Gotchas:**
  - Returns **8 daily entries** (day 0 through day 7). Day 7 (`2026-12-22`) is a **partial stub** containing only `temp_min_cel` (no `temp_max_cel`, empty `precip: {}`, `weather: {}`, `radiation: {}`).
  - `temp_max_cel` and `temp_min_cel` are raw IEEE-754 floats (e.g. `34.100002`, `22.800001`). BoM drops today's `temp_min_cel` once the morning passes, and may drop day-0 `icon_code` late in the evening.
  - `radiation` (`uv_clear_sky_max_code`, `uv_period_start`, `uv_period_end`) is populated only for **days 0–3**; days 4–7 have `{}`.
  - `astro.sunrise_utc` and `astro.sunset_utc` are **always `null`** on this endpoint (must call `/forecasts/astro/{lon}/{lat}`).
  - No `short_text`, `extended_text`, `fire_danger`, or `now` block on this endpoint (text/fire danger come from `/forecasts/texts`; `now` does not exist anywhere in `apikey/v1`).

```json
{
  "meta": {
    "issue_time_utc": "2026-12-15T23:00:11Z",      // ISO-8601 UTC
    "issue_time_next_utc": "2026-12-16T07:00:00Z", // ISO-8601 UTC | null
    "local_timezone": "Australia/Brisbane"         // IANA tz
  },
  "fcst": {
    "daily": [
      {
        "date_utc": "2026-12-15T14:00:00Z",        // local midnight expressed in UTC!
        "atm": {
          "surf_air": {
            "temp_max_cel": 34.100002,             // float | omitted (°C)
            "temp_min_cel": 23.1,                  // float | omitted (°C)
            "precip": {                            // may be {}
              "exceeding_10percentchance_total_mm": 13.0, // float | omitted (mm)
              "exceeding_25percentchance_total_mm": 4.8,  // float | omitted (mm, upper rain bound)
              "exceeding_50percentchance_total_mm": 0.2,  // float | omitted (mm, median)
              "exceeding_75percentchance_total_mm": 0.0,  // float | omitted (mm, lower rain bound)
              "any_probability_percent": 51.0,            // float | omitted (%)
              "any_restofday_probability_percent": 16.0,  // float | omitted (days 0-1 only)
              "10mm_probability_percent": 14.0,           // float | omitted (%)
              "25mm_probability_percent": 3.0             // float | omitted (%)
            },
            "weather": {
              "icon_code": 11                      // int | omitted (BoM icon code 1..19)
            },
            "radiation": {                         // {} on days 4..7
              "uv_clear_sky_max_code": 12.9421,    // float | omitted (UV index)
              "uv_period_start": "2026-12-15T21:20:00Z", // ISO-8601 UTC | omitted
              "uv_period_end": "2026-12-16T05:50:00Z"    // ISO-8601 UTC | omitted
            }
          }
        },
        "terr": { "surf_land": { "snow": {} } },
        "ocn": { "surf_water": { "sea": {} } },
        "astro": { "sunrise_utc": null, "sunset_utc": null }
      }
    ]
  }
}
```

---

### 2.5 `GET /forecasts/1hourly/{x}/{y}`

- **Sources:** `bremor/PyBoM/api_client.py:226-230,876-987`, `bremor/api doc/NewAPI.md:130,194-228`; live probe 2026-12-15T23:08:57Z (`688/351?timezone=Australia/Brisbane`).
- **Query params:** `timezone` (required).
- **Coverage observed live:** **168 hours across 8 local-day buckets** (`fcst` is a **list**, NOT a dict like `daily`!). Note: day 7 had 9 entries, only 1 of which had populated temp/wind (trailing empty/null hours exist at the tail!). `uv_clear_sky_code` is populated through mid-day 4 (98 hours) and `null`/absent on days 5–7.
- **Critical schema findings:**
  - Contains `temp_apparent_cel` AND `temp_dew_pt_cel` (not mapped by `bremor`, but directly matching `HourlyForecastPoint.apparent_temperature` and `dew_point`!).
  - Wind speeds are in **m/s** (`speed_10m_avg_mps`, `gust_speed_10m_max_mps`) AND **knots** (`*_kts`); wind direction is degrees true (`dirn_10m_deg_t`).
  - **Does NOT contain `icon_code`, `precip`, or `is_night`!** Those require joining against `/forecasts/3hourly/{x}/{y}` (for `icon_code` + `precip`) and `/forecasts/astro/{lon}/{lat}` (for `is_night`).

```json
{
  "meta": {
    "issue_time_utc": "2026-12-15T23:04:06Z",
    "issue_time_next_utc": "2026-12-16T06:00:00Z",
    "local_timezone": "Australia/Brisbane"
  },
  "fcst": [
    {
      "date_utc": "2026-12-15T14:00:00Z",
      "1hourly": [
        {
          "time_utc": "2026-12-15T23:00:00Z",
          "atm": {
            "surf_air": {
              "temp_apparent_cel": 32.8,           // float | null (°C)
              "temp_dew_pt_cel": 20.0,             // float | null (°C)
              "temp_cel": 30.5,                    // float | null (°C)
              "hum_relative_percent": 53.6,        // float | null (%)
              "wind": {
                "dirn_10m_deg_t": 332.7,           // float | null (degrees true)
                "speed_10m_avg_mps": 2.006,        // float | null (m/s -> * 3.6 = km/h)
                "speed_10m_avg_kts": 3.9,          // float | null (knots)
                "gust_speed_10m_max_mps": 4.116,   // float | null (m/s -> * 3.6 = km/h)
                "gust_speed_10m_max_kts": 8.0,     // float | null (knots)
                "mixing_height_m": 1382.0          // float | null (metres)
              },
              "radiation": {
                "uv_clear_sky_code": 8.128464      // float | null (absent/null after ~98h)
              }
            }
          }
        }
      ]
    }
  ]
}
```

---

### 2.6 `GET /forecasts/3hourly/{x}/{y}`

- **Sources:** `bremor/PyBoM/api_client.py:232-236,886-940`; live probe 2026-12-15T23:08:58Z (`688/351?timezone=Australia/Brisbane`).
- **Query params:** `timezone` (required).
- **Coverage observed live:** 56 3-hour buckets across 8 local-day groups (`start_time_utc` inclusive, `end_time_utc` exclusive). Days 0–6 fully populated (54 buckets); day 7 has 2 empty stub buckets.
- **Important differences from `daily`:**
  - Precipitation probability key is **`precip_any_probability_percent`** (NOT `any_probability_percent` as in `daily`!).
  - Precipitation amount quantiles are **`exceeding_10percentchance_total_mm`, `exceeding_25percentchance_total_mm`, `exceeding_50percentchance_total_mm`** — there is **NO `exceeding_75percentchance_total_mm`** key in 3-hourly payloads! (Because `bremor`'s `_rain_range_from_precip` looks for 75% as `low` and 25% as `high`, when 75% is absent and 25% > 0, `low` evaluates to `None` while `high` is non-null! See Section 4.2.)

```json
{
  "meta": {
    "issue_time_utc": "2026-12-15T23:00:32Z",
    "issue_time_next_utc": "2026-12-16T07:00:00Z",
    "local_timezone": "Australia/Brisbane"
  },
  "fcst": [
    {
      "date_utc": "2026-12-15T14:00:00Z",
      "3hourly": [
        {
          "start_time_utc": "2026-12-16T03:00:00Z",
          "end_time_utc": "2026-12-16T06:00:00Z",
          "atm": {
            "surf_air": {
              "precip": {
                "exceeding_10percentchance_total_mm": 3.8,
                "exceeding_25percentchance_total_mm": 0.7,
                "exceeding_50percentchance_total_mm": 0.0,
                "precip_any_probability_percent": 33.0
              },
              "radiation": { "uv_clear_sky_code": 11.2327 },
              "weather": {
                "icon_code": 11,
                "icon_rain_code": 10.0,
                "icon_fog_code": 0.0,
                "icon_frost_code": 0.0,
                "icon_snow_code": 0.0,
                "icon_thunderstorm_code": 0.0
              },
              "cloud_amt_avg_percent": 40.0
            }
          },
          "terr": {
            "surf_land": {
              "fire_danger": { "forest_fuel_dryness_factor_avg_code": 8.8 },
              "snow": {}
            }
          },
          "ocn": {
            "surf_water": {
              "wave": { "height_wind_m": null, "total_height_m": null },
              "swell": { "1st_dirn_deg_t": null, "1st_height_m": null, "2nd_dirn_deg_t": null, "2nd_height_m": null }
            }
          }
        }
      ]
    }
  ]
}
```

---

### 2.7 `GET /forecasts/astro/{lon}/{lat}`

- **Sources:** `bremor/PyBoM/api_client.py:238-242`, `bremor/api doc/NewAPI.md:132,230-249`; live probes 2026-12-15T23:08:58Z (Brisbane) & 23:09:59Z (Sydney).
- **Path params:** `{longitude}/{latitude}` (full float precision accepted; note **longitude first**).
- **Coverage:** 8 daily entries matching `daily`'s `date_utc` values.

```json
{
  "meta": {
    "local_timezone": "Australia/Brisbane"
  },
  "fcst": {
    "daily": [
      {
        "date_utc": "2026-12-15T14:00:00Z",
        "astro": {
          "sunrise_utc": "2026-12-15T18:47:19Z",
          "sunset_utc": "2026-12-16T08:39:35Z"
        }
      }
    ]
  }
}
```

---

### 2.8 `GET /forecasts/texts`

- **Sources:** `bremor/PyBoM/api_client.py:244-252,445-515`, `bremor/PyBoM/new_collector.py:132-163`, `bremor/api doc/NewAPI.md:133-144,251-279`; live probes 2026-12-15T23:08:58Z (Brisbane multi-AAC), 23:09:59Z (`QLD_PT001` only, Sydney multi-AAC, Canberra multi-AAC).
- **Query params:** One or more `aac=<CODE>` parameters + `timezone=<IANA>` (required).
- **AAC scoping behavior (verified live):**
  - Passing **only** `aac=QLD_PT001` (précis/locality AAC) returns `precis_text` (all 7 days), `locality_text` (all 7 days!), `radiation.advice_summary.locality_text` (day 0), and `terr.surf_land.fire_danger.locality_text` (day 0 only: `"Moderate"`), while `fire_danger.rating.fire_district_code` is `null` on all days.
  - Adding the `fire_district` AAC (e.g. `QLD_FW015`, `NSW_FW005`) populates `terr.surf_land.fire_danger.rating.fire_district_code` AND `fire_behaviour_index` for **days 0–3**!
  - Adding `metropolitan`, `public_district`, `coast`, `region` AACs populates the corresponding `*_text` fields and `fcst.summary.region_text` (state synoptic summary) and `heatwave.country_text`.
  - Valid forecast hierarchy fields (`new_collector.py:135-144`): `region`, `public_district`, `coast`, `marine_coast`, `fire_district`, `metropolitan`, `locality_fcst`, `precis_fcst`. Do **not** pass `flood_watch_area`, `tidal_location`, `tsunami_warn`, or empty `coast_warn` AACs.

```json
{
  "meta": {
    "issue_time_utc": "2026-12-15T23:00:00Z",
    "issue_time_next_utc": "2026-12-16T01:00:00Z",
    "local_timezone": "Australia/Brisbane"
  },
  "fcst": {
    "summary": {
      "region_text": "A ridge extends over most of the state...",
      "region_coastal_text": null, "sub_region_coastal_text": null,
      "sub_region_text": null, "public_district_text": null,
      "seas_text": null, "coast_text": null, "locality_text": null
    },
    "daily": [
      {
        "date_utc": "2026-12-15T14:00:00Z",
        "atm": {
          "surf_air": {
            "radiation": {
              "advice_summary": {
                "metropolitan_text": "Sun protection 7:30am to 3:50pm, UV Index predicted to reach 13 [Extreme]",
                "public_district_text": "Sun protection 7:30am to 3:50pm, UV Index predicted to reach 13 [Extreme]",
                "locality_text": "Sun protection 7:30am to 3:50pm, UV Index predicted to reach 13 [Extreme]"
              }
            },
            "wind": {
              "coastal": { "coast_text": "Northerly about 10 knots..." },
              "warning_summary": { "coast_text": null }
            },
            "weather": {
              "precis_text": "Shower or two.",
              "locality_text": "Partly cloudy. Medium chance of showers...",
              "region_text": "Isolated to scattered showers...",
              "public_district_text": "Partly cloudy. High chance of showers...",
              "metropolitan_text": "Partly cloudy. Medium chance of showers...",
              "seas_text": null,
              "coast_text": "Partly cloudy. The chance of a thunderstorm..."
            },
            "heatwave": { "country_text": "Severe to extreme heatwave...", "link_map_image": null },
            "tropical_system_situation": { "coast_text": null }
          }
        },
        "ocn": {
          "surf_water": {
            "caution": { "coast_text": null },
            "sea_height_summary": { "coast_text": "Below 1 metre." },
            "swell_1st_summary": { "coast_text": null },
            "swell_2nd_summary": { "coast_text": null },
            "wave_summary": { "coast_text": null },
            "surf_danger": { "metropolitan_text": null, "public_district_text": null, "locality_text": null }
          }
        },
        "terr": {
          "surf_land": {
            "fire_danger": {
              "rating": {
                "fire_district_code": "Moderate",   // str | null (populated days 0-3 with fire_district AAC)
                "public_district_code": "Moderate", // str | null (day 0)
                "fire_behaviour_index": 12          // int | omitted (days 0-3)
              },
              "metropolitan_text": "Moderate",
              "public_district_text": null,
              "locality_text": "Moderate",
              "region_text": null
            }
          }
        }
      }
    ]
  }
}
```

---

### 2.9 `GET /forecasts/tidal/{aac}`

- **Sources:** `bremor/PyBoM/api_client.py:254-256`, `bremor/api doc/NewAPI.md:350-377`; live probe 2026-12-15T23:08:59Z (`QLD_TP138`).
- **Path param:** `aac` from `place.location_hierarchy.tidal_location.aac` (null for inland places).
- **Coverage:** 8 days of high/low tide events (`height_m`, `datetime_utc`, `type: "high" | "low"`).

```json
{
  "meta": {
    "issue_time_utc": "2025-03-26T06:15:43Z",
    "local_timezone": "Australia/Brisbane"
  },
  "fcst": {
    "daily": [
      {
        "date_utc": "2026-12-15T14:00:00Z",
        "tide": [
          { "height_m": 1.49, "datetime_utc": "2026-12-15T16:19:00Z", "type": "high" },
          { "height_m": 0.49, "datetime_utc": "2026-12-15T22:06:00Z", "type": "low" }
        ]
      }
    ]
  }
}
```

---

### 2.10 `GET /observations/latest/{station_id}/atm/surf_air`

- **Sources:** `bremor/PyBoM/api_client.py:258-264,534-599`, `bremor/api doc/NewAPI.md:281-334`; live probes 2026-12-15T23:08–23:10Z (`040913`, `40913`, `40842`, `66037`, `009021`, `9021`, `014015`).
- **Query params:** `include_qc_results=false` (or `true`, which adds a sibling `qc_result` dict of integer flags inside `temp`, `pres`, `wind`, `precip`, `visibility`, `cloud`).
- **Leading-zero station ID behavior (verified live):** Passing `040913` vs `40913` and `009021` vs `9021` and `014015` all return HTTP 200 with byte-identical responses and identical ETags. However, the response's `stn.identity.bom_stn_num` is always an **unpadded JSON integer** (`40913`, `9021`, `14015`).
- **Critical schema findings vs `bremor`'s trimmed docs:** The live payload is **far richer** than `bremor`'s `NewAPI.md` sample:
  - Includes `obs.temp.dew_pnt_1min_cel`, `wet_bulb_depression_cel` (= `delta_t`!), `wet_bulb_1min_avg_cel`, `wet_bulb_globe_sun_cel`, `wet_bulb_globe_shade_cel`.
  - Includes `obs.pres` (`msl_hpa`, `qnh_hpa`, `stn_lvl_hpa`).
  - Includes `obs.precip` (`since_0900lct_total_mm`, `since_0000lct_total_mm`, `24h_0900lct_total_mm`, `10min_total_mm`, `1h_total_mm`, `24h_total_mm`).
  - Includes `obs.visibility.horiz_m` (in **metres**, populated at airports: e.g. `47711.0` at Brisbane Airport `40842`, `27128.0` at Sydney Airport `66037`, `71412.0` at Darwin Airport `14015`).
  - Includes `obs.cloud` (`base_ht_s1_m`..`base_ht_s5_m`, `total_cover_amt_text`, `{low,med,high}_layer_cover_amt_okta`, `{low,med,high}_layer_height_m`), though `total_cover_amt_text` and layer oktas were `null` across all 5 probed stations (even Sydney Airport where `base_ht_s1..s4_m` were populated at ~1500 m).
  - **CRITICAL WIND GAP:** `obs.wind` has `dirn_10m_ord` (16-point compass string, e.g. `"SSE"`) and `gust_dirn_10m_deg_t` (**gust** bearing in degrees true — observed live at Brisbane `40913`: `dirn_10m_ord: "SSE"` while `gust_dirn_10m_deg_t: 296.0` WNW!). It does **NOT** include a 10-minute mean wind bearing in degrees (`dirn_10m_deg_t` is absent on all 5 probed stations).
  - **Wind speed keys:** Live observations return `speed_10m_mps` (10-min avg), `gust_speed_10m_mps` (current 10-min gust), `gust_speed_10m_max_mps` (today's max gust), and `gust_10m_max_utc` (time of today's max gust). Note `bremor` falls back to `gust_speed_10m_max_mps` if `gust_speed_10m_mps` is `None` (`api_client.py:556-560`), which conflates current gust with daily max gust!

```json
{
  "stn": {
    "identity": {
      "bom_stn_num": 66037,                // int (unpadded!)
      "river_stn_id": null,                // str | null
      "bom_stn_name": "Sydney Airport",    // str (NOTE: sometimes ALL CAPS, e.g. "PERTH AIRPORT M.O.")
      "wmo_stn_id": 94767,                 // int | null
      "wigos_stn_id": null,                // str | null
      "ht_above_msl": 6.0,                 // float | null (m)
      "ht_barometer": 5.0                  // float | null (m)
    },
    "location": {
      "lat_dec_deg": -33.9465,             // float
      "long_dec_deg": 151.1731,            // float
      "timezone": "Australia/Sydney"       // str (IANA tz)
    }
  },
  "obs": {
    "datetime_utc": "2026-12-15T23:00:00Z",
    "temp": {
      "dry_bulb_1min_cel": 22.9,           // float | null (°C)
      "apparent_1min_cel": 21.66,          // float | null (°C, 2 d.p.!)
      "dew_pnt_1min_cel": 16.91,           // float | null (°C, 2 d.p.)
      "wet_bulb_1min_avg_cel": 19.23,      // float | null (°C)
      "wet_bulb_globe_sun_cel": 24.49,     // float | null (°C)
      "wet_bulb_globe_shade_cel": 20.33,   // float | null (°C)
      "wet_bulb_depression_cel": 3.67,     // float | null (°C == delta_t!)
      "dry_bulb_max_cel": 23.1,            // float | null (°C)
      "dry_bulb_max_time_utc": "2026-12-15T22:56:00Z",
      "dry_bulb_min_cel": 21.2,            // float | null (°C)
      "dry_bulb_min_time_utc": "2026-12-15T18:45:00Z",
      "rel_hum_percent": 69.0              // float | null (%)
    },
    "pres": {
      "stn_lvl_hpa": null,                 // float | null (hPa)
      "msl_hpa": 1018.9,                   // float | null (hPa)
      "qnh_hpa": 1018.9                    // float | null (hPa)
    },
    "wind": {
      "speed_10m_mps": 5.093,              // float | null (m/s)
      "dirn_10m_ord": "SSE",               // str | null (16-pt compass, or "CALM"?)
      "gust_speed_10m_mps": 6.688,         // float | null (m/s, current gust)
      "gust_dirn_10m_deg_t": 178.0,        // float | null (deg true of GUST, NOT mean wind!)
      "gust_speed_10m_max_mps": 10.803,    // float | null (m/s, max gust today)
      "gust_10m_max_utc": "2026-12-15T13:40:00Z",
      "run_2m_total_m": null               // float | null (m)
    },
    "precip": {
      "since_0900lct_total_mm": 0.0,       // float | null (mm)
      "since_0000lct_total_mm": 0.0,       // float | null (mm)
      "24h_0900lct_total_mm": 0.0,         // float | null (mm, 24h to 9am!)
      "10min_total_mm": 0.0,               // float | null (mm)
      "1h_total_mm": 0.0,                  // float | null (mm)
      "24h_total_mm": null                 // float | null (mm, rolling 24h)
    },
    "visibility": {
      "horiz_m": 27128.0                   // float | null (METRES -> / 1000 = km)
    },
    "cloud": {
      "base_ht_s1_m": 1499.616,            // float | null (m, ceilometer slots 1..5)
      "base_ht_s2_m": 1508.76,
      "base_ht_s3_m": 1499.616,
      "base_ht_s4_m": 1499.616,
      "base_ht_s5_m": null,
      "total_cover_amt_text": null,        // str | null
      "low_layer_cover_amt_okta": null,    // int/float | null
      "low_layer_height_m": null,          // float | null (m)
      "med_layer_cover_amt_okta": null,
      "med_layer_height_m": null,
      "high_layer_cover_amt_okta": null,
      "high_layer_height_m": null
    }
  }
}
```

---

### 2.11 `GET /observations/latest-list/atm/surf_air`

- **Sources:** `bremor/PyBoM/api_client.py:30-31,288-319`, `bremor/PyBoM/observation_stations.py:125-182`; live probes 2026-12-15T23:08:58Z (2 stations & 11 stations).
- **Query params:** Repeated `bom_stn_num=<id>` (max **10** stations per call) + `include_qc_results=false`.
- **Gotchas:**
  - **11+ stations returns HTTP 422** (`DMP-OR-S0034`: `Invalid bom_stn_num count`). Callers must batch in chunks of 10.
  - Missing/unreporting stations are silently omitted from `obs_list` rather than returning 404 (`observation_stations.py:130`).
- **Response shape:** `{"obs_list": [ { "stn": {...}, "obs": {...} }, ... ]}` — each item has the exact same `stn` + `obs` schema as `/observations/latest`.

---

### 2.12 `GET /observations/recent/{station_id}/atm/surf_air`

- **Sources:** `bremor/PyBoM/api_client.py:266-279`, `bremor/api doc/NewAPI.md:338,342-345`; live probe 2026-12-15T23:08:59Z (`40913`, 24h, `duration=PT30M`).
- **Query params:** `from_time_utc` (ISO-8601 UTC), `to_time_utc` (ISO-8601 UTC), `duration` (ISO-8601 duration, e.g. `PT30M`, `PT10M`), `include_qc_results=false`.
- **Response shape:** `{"stn": {...}, "obs_recent": [{"date": "2026-12-15", "astro": {"sunrise_utc": "...", "sunset_utc": "..."}, "obs": [ /* same obs schema */ ]}]}`.

---

### 2.13 `GET /observations/extremes/latest/atm/surf_air`

- **Sources:** `bremor/PyBoM/api_client.py:281-286`, `bremor/api doc/NewAPI.md:339`; live probe 2026-12-15T23:08:59Z (`bom_stn_num=40913` and `040913`, identical 1,270 B).
- **Query params:** `bom_stn_num` (single station ID; padded or unpadded accepted).
- **Response shape:**
```json
{
  "obs": {
    "temp": {
      "dry_bulb_max_cel": 29.9, "dry_bulb_max_time_utc": "2026-12-15T23:00:00Z",
      "dry_bulb_max_bom_stn_num": 40913, "dry_bulb_max_bom_stn_name": "Brisbane", "dry_bulb_max_bom_stn_timezone": "Australia/Brisbane",
      "dry_bulb_min_cel": 24.4, "dry_bulb_min_time_utc": "2026-12-15T17:50:00Z",
      "dry_bulb_min_bom_stn_num": 40913, "dry_bulb_min_bom_stn_name": "Brisbane", "dry_bulb_min_bom_stn_timezone": "Australia/Brisbane"
    },
    "wind": {
      "gust_speed_10m_max_mps": 6.019, "gust_speed_10m_max_time_utc": "2026-12-15T22:24:00Z",
      "gust_speed_10m_max_bom_stn_num": 40913, "gust_speed_10m_max_bom_stn_name": "Brisbane", "gust_speed_10m_max_bom_stn_timezone": "Australia/Brisbane",
      "speed_10m_max_mps": null, "speed_10m_max_time_utc": null,
      "speed_10m_max_bom_stn_num": null, "speed_10m_max_bom_stn_name": null, "speed_10m_max_bom_stn_timezone": null
    },
    "precip": {
      "24hr_total_max_mm": 0.0, "24hr_total_max_time_utc": "2026-12-15T23:00:00Z",
      "24hr_total_max_bom_stn_num": 40913, "24hr_total_max_bom_stn_name": "Brisbane", "24hr_total_max_bom_stn_timezone": "Australia/Brisbane",
      "since_0000lct_total_max_mm": 0.0, "since_0000lct_total_max_time_utc": "2026-12-15T23:00:00Z",
      "since_0000lct_total_max_bom_stn_num": 40913, "since_0000lct_total_max_bom_stn_name": "Brisbane", "since_0000lct_total_max_bom_stn_timezone": "Australia/Brisbane"
    }
  }
}
```

---

### 2.14 `GET /warnings/list`

- **Sources:** `bremor/PyBoM/api_client.py:321-331`, `bremor/PyBoM/warning_mapper.py`, `bremor/api doc/NewAPI.md:379-429`; live probes 2026-12-15T23:08:59Z (9 Australian cities; active warnings in Brisbane `IDQ21013` and Sydney `IDN21013`).
- **Query params:** `area_type=coordinate`, `area_code={lon},{lat}`.
- **CRITICAL GOTCHA (verified live):** The server **rejects coordinates with more than 2 decimal places** with **HTTP 400** (`DMP-WARNING-LIST-E-S0002`: `The coordinate can't exceed the maximum of 2 decimal places.`). Both 3 decimals (`153.025,-27.469`) and 4 decimals (`153.0251,-27.4698`) fail with HTTP 400. `bremor` truncates toward zero with `Decimal.quantize(Decimal("0.01"), rounding=ROUND_DOWN)` (`api_client.py:323-324`).
- **Empty response:** `{"warnings": []}`.

```json
{
  "warnings": [
    {
      "id": "IDN21013",                         // str (BoM product ID, e.g. ID[A-Z][0-9]{5})
      "issue_datetime_utc": "2026-12-15T04:03:59Z",
      "expires_datetime_utc": "2026-12-16T10:03:59Z",
      "title": "Heatwave warning",              // str | null
      "sub_title": "New South Wales",           // str | null
      "area_summary": null,                     // str | null
      "phenomena_summary": null,                // str | null
      "severity_code": ["EXT", "SEV"],          // list[str] (e.g. ["SEV"], ["EXT", "SEV"], ["STD"], ["CAN"])
      "issue_type": "Alert",                    // str | null ("Alert", "Update", "Final", "Cancellation", ...)
      "type": "WHW",                            // str | null (3-letter code: WST, WSW, WFL, WHW, WMS, WOW, WFW, WSG, ...)
      "area_state_code": "NSW",                 // str | null
      "link_details": null,                     // str | null
      "disturbance_name": null,                 // str | null
      "disturbance_type": null,                 // str | null
      "incident_refs": null,                    // any | null
      "dist_title": null                        // str | null
    }
  ]
}
```

---

### 2.15 `GET /warnings/warning/{product_id}` (and `GET /products/{product_id}`)

- **Sources:** `bremor/PyBoM/warning_details_api.py`, `bremor/PyBoM/warning_parser.py`, `bremor/api doc/NewAPI.md:431-581`; live probes 2026-12-15T23:08:59Z (`IDQ21013`) & 23:09:59Z (`IDN21013`).
- **Path param:** `product_id` matching `ID[A-Z][0-9]{5}`.
- **Gotchas:**
  - Text fields (`title`, `sub_title`, `phenomena_summary`, `advice`, `info[].summary`, `info[].situation`, `info[].phenomena`) may contain **HTML fragments** (e.g. `<p>...</p>`) or plain text with `\n\n`.
  - `warning.info` is a list of heterogeneous sections:
    - Hazard sections (`is_hazard: "true"` — note **string**, not boolean!) carry `phase` (`REN`, `CAN`, `FIN`, ...), `severity_code` (string, unlike list's array!), `for_text`, `area_summary`, `area[].geocode[]`, and optionally `link_image` (API-relative path `/products/IDQ21047` returning binary `image/png`), `phenomenon_list`, `flood_status`, `prediction`.
    - Non-hazard sections (`is_hazard: "false"`) often hold the **primary narrative `summary`** (verified live on both `IDQ21013` and `IDN21013`!) or `river_site_obs` (for flood warnings, with `height_m` as a string).
    - A single warning can contain both active (`phase: "REN"`) and cancelled (`phase: "CAN"`) sections for different districts (verified live on both `IDQ21013` and `IDN21013`).
  - `bremor`'s `warning_details_api.py` enforces strict bounds: 15 s timeout, 4 MiB body cap, `allow_redirects=False`, JSON content-type check, and rejects non-standard JSON constants (`NaN`/`Infinity`).

```json
{
  "ref": {
    "product": { "number": "IDQ21013", "type": "W", "link": null },
    "status": "O", "service": "WSF", "sub_service": "WHW", "type": "WHW"
  },
  "meta": {
    "source": { "copyright": "...", "disclaimer": "...", "office": "QLDRO", "region": "Queensland", "name": "Australian Government Bureau of Meteorology" },
    "issue_datetime_utc": "2026-12-15T04:10:21Z",
    "issue_next_datetime_utc": "2026-12-16T04:10:21Z",
    "valid_begin_datetime_utc": "2026-12-14T14:00:00Z",
    "valid_end_datetime_utc": "2026-12-18T13:59:59Z"
  },
  "warning": {
    "id": "IDQ21013",
    "area_state_code": "QLD",
    "issue_type": "Alert",
    "onset_datetime_utc": "2026-12-15T00:00:00Z",
    "expires_datetime_utc": "2026-12-16T10:10:21Z",
    "next_issue": "The next heatwave warning will be issued by 3:00pm EST on Wednesday 16 December 2026",
    "title": "Heatwave warning",                // may contain HTML (<p>...) on WST
    "sub_title": "Queensland",                  // may contain HTML
    "scope": "Public",
    "advice": "<p>Safety Advice:</p> ...",      // optional HTML
    "validity_text": "Valid for Tuesday 15 December 2026 to Friday 18 December 2026",
    "instruction": "For further safety information...",
    "info": [
      {
        "phase": "REN",                         // optional ("REN", "CAN", "FIN", ...)
        "type": "WHW",
        "severity_code": "SEV",                 // optional str
        "priority": "W",
        "category": "Met",
        "onset_datetime_utc": "2026-12-15T00:00:00Z",
        "end_datetime_utc": "2026-12-18T13:59:59Z",
        "index": "1",                           // optional str
        "for_text": "Severe heatwave warning for: ",
        "is_hazard": "true",                    // string "true" | "false"
        "area_summary": "Peninsula, Gulf Country, ...",
        "summary": "...",                       // optional (HTML or plain text; often in is_hazard=="false" section)
        "situation": "...",                     // optional (HTML or plain text)
        "area": [{ "geocode": [{ "type": "aac:public_district", "code": "QLD_PW015", "name": "Southeast Coast", "parent_code": "QLD_FA001" }] }]
      }
    ]
  }
}
```

---

## 3. Field-by-Field Mapping & Gap Analysis vs `models.py`

Status legend:
- **`Match`**: Direct 1:1 field in a single `apikey/v1` response, same meaning and unit.
- **`Transform`**: Present in `apikey/v1`, requires unit conversion, rounding, type coercion, or lookup mapping.
- **`Multi-call`**: Populating the field requires combining 2+ `apikey/v1` endpoints.
- **`Gap`**: Not provided by `apikey/v1` (or only partially/differently represented); requires fallback, synthesis, FTP retention, or returning `None`.
- **`Removed/N/A`**: Legacy-only artifact no longer needed if migrating off `api.weather.bom.gov.au/v1`.

### 3.1 `Coordinate` (`models.py:61-83`)

| Field & Type | Current Source | `apikey/v1` Endpoint & JSON Path | Transform / Unit | Status | Used by `ha-bom-australia`? |
|---|---|---|---|---|---|
| `latitude: float` | FTP `IDM00013.dbf` (`LAT`) / `ID*60920.xml` (`lat`) | `/places/{autocomplete,search,details}` `*.coordinate.latitude`; `/observations/latest` `stn.location.lat_dec_deg` | Direct float (WGS84) | `Match` | Yes (`config_flow.py:114-116,246`, `coordinator.py:80,518`) |
| `longitude: float` | FTP `IDM00013.dbf` (`LON`) / `ID*60920.xml` (`lon`) | `/places/{autocomplete,search,details}` `*.coordinate.longitude`; `/observations/latest` `stn.location.long_dec_deg` | Direct float (WGS84) | `Match` | Yes (`config_flow.py:114-116,247`, `coordinator.py:80,519`) |
| *(prop)* `geohash: str` | Derived (`geohash_encode(lat, lon, 6)`) | None (`apikey/v1` uses `place_id`, `(x, y)` grid, and `lon,lat` instead of geohash) | N/A | `Removed/N/A` | No (only internal to `BomClient._legacy`) |

### 3.2 `ForecastLocation` (`models.py:86-104`)

| Field & Type | Current Source | `apikey/v1` Endpoint & JSON Path | Transform / Unit | Status | Used by `ha-bom-australia`? |
|---|---|---|---|---|---|
| `aac: str` | FTP `IDM00013.dbf` (`AAC`) | `/details/place/{id}` `place.location_hierarchy.precis_fcst.aac` (or `locality_fcst.aac`) | Direct str (e.g. `QLD_PT001`). Note: `apikey/v1` places also have a `place.id` (`bqld_pt001` or `o<digits>`) not yet on `ForecastLocation`. | `Match` | Yes (`config_flow.py:160,243`, `coordinator.py:76`, `entity.py:40` — **config entry `unique_id` & all entity `unique_id`s!**) |
| `name: str` | FTP `IDM00013.dbf` (`PT_NAME`) | `/details/place/{id}` `place.name` (or `precis_fcst.description`) | Direct str | `Match` | Yes (`config_flow.py:131,241,244`, `coordinator.py:77`) |
| `state: str` | FTP `IDM00013.dbf` (`STATE_CODE`) | `/details/place/{id}` `place.location_hierarchy.state.abbrev` (`/autocomplete` & `/search` also have top-level `state`) | Direct str (`"QLD"`, `"ACT"`, etc.) | `Match` | Yes (`config_flow.py:131,245`, `coordinator.py:78`) |
| `coordinate: Coordinate` | FTP `IDM00013.dbf` (`LAT`, `LON`) | `/details/place/{id}` `place.coordinate.{latitude,longitude}` | Direct float pair | `Match` | Yes (`config_flow.py:189,246-247`, `coordinator.py:79-81,328,349,515`) |
| `timezone: str \| None` | FTP `IDM00013.dbf` (`TIME_ZONE`) | `/details/place/{id}` `place.timezone` | Direct IANA tz str | `Match` | Yes (`config_flow.py:248`, `coordinator.py:82,520`) |
| `elevation: float \| None` | FTP `IDM00013.dbf` (`ELEVATION`) | `/details/place/{id}` `place.elevation` | Direct float (m) | `Match` | Diagnostics only (`asdict(runtime.location)` in `diagnostics.py:40`) |
| `public_district: str \| None` | FTP `IDM00013.dbf` (`AAC_PW`) | `/details/place/{id}` `place.location_hierarchy.public_district.aac` | Direct str | `Match` | Diagnostics only |
| `fire_district: str \| None` | FTP `IDM00013.dbf` (`AAC_FW`) | `/details/place/{id}` `place.location_hierarchy.fire_district.aac` | Direct str | `Match` | Diagnostics only |
| *(prop)* `product_state: str` | Derived (`aac.split("_", 1)[0]`) | Not needed for `apikey/v1` (still needed if FTP is retained) | N/A for `apikey/v1` | `Removed/N/A` | Yes (`config_flow.py:184,210`, `coordinator.py:269`) |

*Note on `get_forecast_locations()` (~860 towns):* `apikey/v1` has **no bulk list-all-towns endpoint**; it is query-driven (`/autocomplete` by name or `/search` by coordinate).

### 3.3 `Station` (`models.py:107-121`)

| Field & Type | Current Source | `apikey/v1` Endpoint & JSON Path | Transform / Unit | Status | Used by `ha-bom-australia`? |
|---|---|---|---|---|---|
| `id: str` | FTP `ID*60920.xml` (`bom-id`, 6-digit zero-padded, e.g. `"040913"`) | `/details/place/{id}` `location_hierarchy.{nearest,nearby[]}.id` (unpadded str `"40913"`); `/observations/latest` `stn.identity.bom_stn_num` (unpadded int `40913`) | Pad with `.zfill(6)` if keeping FTP-compatible 6-digit IDs, or normalize when comparing | `Transform` | Yes (`config_flow.py:200,249,287`, `coordinator.py:258,269`) |
| `name: str` | FTP `ID*60920.xml` (`description` / `stn-name`) | `/details/place/{id}` `*.name`; `/observations/latest` `stn.identity.bom_stn_name` | Direct str (note: `bom_stn_name` is occasionally ALL CAPS e.g. `"PERTH AIRPORT M.O."` whereas place hierarchy names are title case) | `Match` | Yes (`config_flow.py:67,250,288`, `coordinator.py:259`) |
| `state: str` | Passed from FTP state product | `/details/place/{id}` `*.state` | Direct str (note: `/details/place` can include cross-border stations e.g. Coolangatta `NSW` near Brisbane!) | `Match` | No (indirect via `Station` object) |
| `coordinate: Coordinate \| None` | FTP `ID*60920.xml` (`lat`, `lon`) | `/details/place/{id}` `*.coordinate.{latitude,longitude}` | Direct float pair | `Match` | Yes (`config_flow.py:188-192` via `BomClient.nearest`) |
| `wmo_id: str \| None` | FTP `ID*60920.xml` (`wmo-id`) | `/observations/latest` `stn.identity.wmo_stn_id` (NOT in `/details/place/{id}`!) | `str(int)` via `/observations/latest-list` | `Multi-call` | No |
| `height: float \| None` | FTP `ID*60920.xml` (`stn-height`) | `/details/place/{id}` `*.elevation`; `/observations/latest` `stn.identity.ht_above_msl` | Direct float (m) | `Match` | No |
| `observes: frozenset[str]` | FTP `ID*60920.xml` (non-null elements in latest period) | `/observations/latest-list/atm/surf_air` (inspect non-null `dry_bulb_1min_cel`, `rel_hum_percent`, `speed_10m_mps`, `msl_hpa`, `since_0900lct_total_mm`) | Requires batch call (≤10 stations/request) after `/details/place/{id}` | `Multi-call` | Yes (`config_flow.py:68,190,196` — ranks complete stations above partial beacons!) |

*Note on `get_stations(state)`:* `apikey/v1` has **no list-all-stations-in-state endpoint**; stations are discovered per place via `/details/place/{id}` (`nearest` + up to `nearby_limit` `nearby` stations within `radius`).

### 3.4 `Observation` (`models.py:124-157`) — All 24 Fields

| Field & Type | Current Source (FTP `ID*60920.xml`) | `apikey/v1` Endpoint & JSON Path (`/observations/latest/{id}/atm/surf_air`) | Transform / Unit | Status | Used by `ha-bom-australia`? |
|---|---|---|---|---|---|
| `station_id: str` | `station@bom-id` | `stn.identity.bom_stn_num` | `int` -> `str` (note leading-zero padding vs FTP `"040913"`) | `Transform` | Yes (`sensor.py:245` attr on `observed_at`) |
| `station_name: str \| None` | `station@description` / `stn-name` | `stn.identity.bom_stn_name` | Direct str (may be ALL CAPS on some stations, e.g. `PERTH AIRPORT M.O.`) | `Match` | Yes (`sensor.py:246` attr on `observed_at`) |
| `observed_at: datetime \| None` | `period@time-utc` | `obs.datetime_utc` | `datetime.fromisoformat(...)` (UTC) | `Match` | Yes (`sensor.py:239-243` diagnostic sensor) |
| `temperature: float \| None` | `air_temperature` (°C, 1 dp) | `obs.temp.dry_bulb_1min_cel` | Direct float (°C) | `Match` | Yes (`weather.py:243`, `sensor.py:104`) |
| `apparent_temperature: float \| None` | `apparent_temp` (°C, 1 dp) | `obs.temp.apparent_1min_cel` | Raw 2 d.p. (e.g. `33.01`); round to 1 d.p. (`_float(v, 1)`) | `Transform` | Yes (`weather.py:248`, `sensor.py:112`) |
| `dew_point: float \| None` | `dew_point` (°C, 1 dp) | `obs.temp.dew_pnt_1min_cel` | Raw 2 d.p. (e.g. `20.17`); round to 1 d.p. | `Transform` | Yes (`weather.py:253`, `sensor.py:120`) |
| `delta_t: float \| None` | `delta_t` (°C, 1 dp) | `obs.temp.wet_bulb_depression_cel` | Exact physical match (`dry_bulb - wet_bulb`: `29.9 - 23.49 = 6.41`); round to 1 d.p. | `Transform` | Yes (`sensor.py:214-221`, disabled by default) |
| `humidity: int \| None` | `rel-humidity` (%) | `obs.temp.rel_hum_percent` | Float (e.g. `56.0`) -> `round()` int | `Transform` | Yes (`weather.py:258`, `sensor.py:127`) |
| `pressure: float \| None` | `msl_pres` (hPa, 1 dp) | `obs.pres.msl_hpa` | Direct float (hPa, 1 d.p.) | `Match` | Yes (`weather.py:263`, `sensor.py:134`) |
| `wind_speed: float \| None` | `wind_spd_kmh` (km/h) | `obs.wind.speed_10m_mps` | `mps * 3.6` -> km/h (round to 1 d.p. or int) | `Transform` | Yes (`weather.py:268`, `sensor.py:142`) |
| `wind_direction: str \| None` | `wind_dir` (16-pt compass / `CALM`) | `obs.wind.dirn_10m_ord` | Direct str | `Match` | Yes (`sensor.py:166`) |
| `wind_bearing: float \| None` | `wind_dir_deg` (0–360° mean wind) | **MISSING** (`obs.wind.gust_dirn_10m_deg_t` is the *gust* bearing, NOT 10-min mean wind! Observed: `SSE` vs `296.0°`) | **Cannot use `gust_dirn_10m_deg_t`!** Only coarse approximation via `compass_to_bearing(dirn_10m_ord)` (22.5° steps) or `None` | **`Gap`** | Yes (`weather.py:278`, `sensor.py:169-176` disabled by default) |
| `wind_gust: float \| None` | `gust_kmh` (km/h) | `obs.wind.gust_speed_10m_mps` | `mps * 3.6` -> km/h | `Transform` | Yes (`weather.py:273`, `sensor.py:151`) |
| `wind_gust_max: float \| None` | `maximum_gust_kmh` (km/h) | `obs.wind.gust_speed_10m_max_mps` | `mps * 3.6` -> km/h | `Transform` | Yes (`sensor.py:154-161`, disabled by default) |
| `wind_gust_max_at: datetime \| None` | `maximum_gust_kmh@time-utc` | `obs.wind.gust_10m_max_utc` | `datetime.fromisoformat(...)` (UTC) | `Match` | Yes (`sensor.py:161` attr on `wind_gust_max`) |
| `rain_since_9am: float \| None` | `rainfall` (mm) | `obs.precip.since_0900lct_total_mm` | Direct float (mm) | `Match` | Yes (`sensor.py:178-185`) |
| `rain_24h: float \| None` | `rainfall_24hr` (mm, 24h to 9am) | `obs.precip.24h_0900lct_total_mm` | Direct float (mm) | `Match` | Yes (`sensor.py:187-194`, disabled by default) |
| `temp_max: float \| None` | `maximum_air_temperature` (°C) | `obs.temp.dry_bulb_max_cel` | Direct float (°C) | `Match` | Yes (`sensor.py:196-202`, disabled by default) |
| `temp_max_at: datetime \| None` | `maximum_air_temperature@time-utc` | `obs.temp.dry_bulb_max_time_utc` | `datetime.fromisoformat(...)` (UTC) | `Match` | Yes (`sensor.py:202` attr on `temp_max`) |
| `temp_min: float \| None` | `minimum_air_temperature` (°C) | `obs.temp.dry_bulb_min_cel` | Direct float (°C) | `Match` | Yes (`sensor.py:205-211`, disabled by default) |
| `temp_min_at: datetime \| None` | `minimum_air_temperature@time-utc` | `obs.temp.dry_bulb_min_time_utc` | `datetime.fromisoformat(...)` (UTC) | `Match` | Yes (`sensor.py:211` attr on `temp_min`) |
| `visibility: float \| None` | `vis_km` (km) | `obs.visibility.horiz_m` | `horiz_m / 1000.0` -> km (round to 1 d.p.; e.g. `47711.0` -> `47.7`) | `Transform` | Yes (`weather.py:283`, `sensor.py:223-230` disabled by default) |
| `cloud: str \| None` | `cloud` (text, e.g. `"Mostly cloudy"`) | `obs.cloud.total_cover_amt_text` | Direct str (NOTE: `null` on all 5 stations probed live, including Sydney/Brisbane/Darwin/Perth airports) | `Match` *(sparse)* | Diagnostics only (no sensor) |
| `cloud_oktas: int \| None` | `cloud_oktas` (total oktas 0–8) | **MISSING** (only per-layer `{low,med,high}_layer_cover_amt_okta`, all `null` on probed stations; no total okta field) | No direct total oktas field | **`Gap`** | Yes (`sensor.py:232-237`, disabled by default) |

### 3.5 `DailyForecast`, `DailyForecastDay` & `NowForecast` (`models.py:160-220`)

| Model / Field & Type | Current Source | `apikey/v1` Endpoint & JSON Path | Transform / Unit | Status | Used by `ha-bom-australia`? |
|---|---|---|---|---|---|
| **`DailyForecast.issued_at`** (`datetime \| None`) | FTP précis `amoc/issue-time-utc` | `/forecasts/daily/{x}/{y}` `meta.issue_time_utc` | `datetime.fromisoformat(...)` | `Match` | Yes (`sensor.py:568` `forecast_issued_at` diagnostic) |
| **`DailyForecast.next_issue_at`** (`datetime \| None`) | FTP précis `amoc/next-routine-issue-time-utc` | `/forecasts/daily/{x}/{y}` `meta.issue_time_next_utc` | `datetime.fromisoformat(...)` | `Match` | Yes (`sensor.py:573` attr `next_issue`) |
| **`DailyForecast.days`** (`tuple[DailyForecastDay, ...]`) | FTP précis + legacy daily merge | `/forecasts/daily` + `/forecasts/texts` + `/forecasts/astro` | Join by local date (`date_utc` converted via `ZoneInfo(local_timezone)`); beware day-7 partial stub | `Multi-call` | Yes (`weather.py:209,310`, `sensor.py:504`) |
| **`DailyForecast.now`** (`NowForecast \| None`) | Legacy `/forecasts/daily` `data[0].now` | **NOT PROVIDED by `apikey/v1`** | None in API (can only be `None`, or synthesized approximately as `bremor` does from day 0/1 max/min & sunrise/sunset — violates `bom-weather-api` "never guess" principle if synthesized) | **`Gap`** | Yes (`sensor.py:361-390,526-548` — 4 sensors, all disabled by default) |
| `Day.date: date` | FTP `start-time-local` `.date()` | `/forecasts/daily` `fcst.daily[].date_utc` | Convert UTC instant to `ZoneInfo(meta.local_timezone)` then `.date()` (e.g. `2026-12-15T14:00:00Z` in `Australia/Brisbane` = `2026-12-16`!) | `Transform` | Yes (`weather.py:301`, `sensor.py:520`) |
| `Day.start: datetime` | FTP `start-time-local` (tz-aware local) | `/forecasts/daily` `fcst.daily[].date_utc` | `.astimezone(ZoneInfo(meta.local_timezone))` (local midnight with tzinfo) | `Transform` | Yes (`weather.py:301` uses `day.start.tzinfo`) |
| `Day.temp_max: float \| None` | FTP `air_temperature_maximum` (int °C) | `/forecasts/daily` `atm.surf_air.temp_max_cel` | Raw float (e.g. `34.100002`); BoM rounds to integer °C (see §4.2) | `Transform` | Yes (`weather.py:304`, `sensor.py:257`) |
| `Day.temp_min: float \| None` | FTP `air_temperature_minimum` (int °C) | `/forecasts/daily` `atm.surf_air.temp_min_cel` | Raw float (e.g. `22.800001`); BoM rounds to integer °C (see §4.2) | `Transform` | Yes (`weather.py:305`, `sensor.py:264`) |
| `Day.icon_code: int \| None` | FTP `forecast_icon_code` | `/forecasts/daily` `atm.surf_air.weather.icon_code` | Direct int (same 1–19 code system; see §4.1) | `Match` | Yes (via `icon_descriptor` property) |
| *(prop)* `Day.icon_descriptor: str \| None` | Derived (`ICON_DESCRIPTORS[icon_code]`) | Derived from `icon_code` | Same `ICON_DESCRIPTORS` table | `Match` | Yes (`weather.py:236,303`, `sensor.py:343`) |
| `Day.short_text: str \| None` | FTP `text[@type='precis']` | `/forecasts/texts` `atm.surf_air.weather.precis_text` | Requires `/forecasts/texts` with `precis_fcst` AAC | `Multi-call` | Yes (`sensor.py:269`) |
| `Day.extended_text: str \| None` | Legacy `/forecasts/daily` `extended_text` | `/forecasts/texts` `atm.surf_air.weather.{locality_text,metropolitan_text,public_district_text,coast_text,region_text}` | Priority fallback chain (`locality_text` first, matching town forecast) | `Multi-call` | Yes (`sensor.py:274,522`) |
| `Day.rain_chance: int \| None` | FTP `probability_of_precipitation` (`"50%"`) | `/forecasts/daily` `atm.surf_air.precip.any_probability_percent` | Float (e.g. `51.0`) -> `round()` int (note: grid gives 1% granularity vs FTP's 5% increments) | `Transform` | Yes (`weather.py:307`, `sensor.py:281`) |
| `Day.rain_amount_min: float \| None` | FTP `precipitation_range` low (or legacy `rain.amount.min`) | `/forecasts/daily` `atm.surf_air.precip.exceeding_75percentchance_total_mm` (fallback `exceeding_50percentchance_total_mm` if 75% & 25% absent) | Floor/round to mm (`max(0, math.floor(v))`; see §4.2) | `Transform` | Yes (`sensor.py:294` disabled by default; also `rain_amount_range`) |
| `Day.rain_amount_max: float \| None` | FTP `precipitation_range` high (or legacy `rain.amount.max`) | `/forecasts/daily` `atm.surf_air.precip.exceeding_25percentchance_total_mm` (fallback `exceeding_50percentchance_total_mm`) | Round to mm (`max(0, round(v))`; see §4.2) | `Transform` | Yes (`weather.py:306`, `sensor.py:302` disabled by default; also `rain_amount_range`) |
| *(prop)* `Day.rain_amount_range: str \| None` | Derived from `min`/`max` | Derived from `min`/`max` | Same property (`"1 to 6 mm"` / `"0 mm"`) | `Match` | Yes (`sensor.py:286`) |
| `Day.uv_index: float \| None` | Legacy `uv.max_index` | `/forecasts/daily` `atm.surf_air.radiation.uv_clear_sky_max_code` | Float (e.g. `12.9421`; round to int or 1 d.p.; populated days 0–3 only) | `Transform` | Yes (`weather.py:308`, `sensor.py:308`) |
| `Day.uv_category: str \| None` | Legacy `uv.category` | Derived from `uv_clear_sky_max_code` (or parsed from `texts` `advice_summary`) | Threshold map (`<3 low`, `<6 moderate`, `<8 high`, `<11 very_high`, `>=11 extreme`; see §4.2) | `Transform` | Yes (`sensor.py:311-319` ENUM, disabled by default) |
| `Day.uv_start: datetime \| None` | Legacy `uv.start_time` | `/forecasts/daily` `atm.surf_air.radiation.uv_period_start` | `datetime.fromisoformat(...)` (days 0–3) | `Match` | Yes (`sensor.py:325`, disabled by default) |
| `Day.uv_end: datetime \| None` | Legacy `uv.end_time` | `/forecasts/daily` `atm.surf_air.radiation.uv_period_end` | `datetime.fromisoformat(...)` (days 0–3) | `Match` | Yes (`sensor.py:332`, disabled by default) |
| `Day.fire_danger: str \| None` | Legacy `fire_danger` | `/forecasts/texts` `terr.surf_land.fire_danger.rating.fire_district_code` (fallback `public_district_code` / `locality_text` / `metropolitan_text`) | Requires `fire_district` AAC in `/forecasts/texts` for days 0–3 coverage | `Multi-call` | Yes (`sensor.py:337`) |
| `Day.sunrise: datetime \| None` | Legacy `astronomical.sunrise_time` | `/forecasts/astro/{lon}/{lat}` `fcst.daily[].astro.sunrise_utc` | Separate call; join on `date_utc` / local date | `Multi-call` | Yes (`sensor.py:350`, disabled by default) |
| `Day.sunset: datetime \| None` | Legacy `astronomical.sunset_time` | `/forecasts/astro/{lon}/{lat}` `fcst.daily[].astro.sunset_utc` | Separate call; join on `date_utc` / local date | `Multi-call` | Yes (`sensor.py:357`, disabled by default) |
| `NowForecast.{is_night,now_label,now_temp,later_label,later_temp}` | Legacy `/forecasts/daily` `data[0].now` | **NOT PROVIDED by `apikey/v1`** | All 5 fields missing in API | **`Gap`** | `now_label`, `now_temp`, `later_label`, `later_temp`: `sensor.py:361-390` (disabled by default). `is_night`: unused in HA. |

### 3.6 `HourlyForecast` & `HourlyForecastPoint` (`models.py:223-255`)

| Field & Type | Current Source (Legacy `/forecasts/hourly`) | `apikey/v1` Endpoint & JSON Path | Transform / Unit | Status | Used by `ha-bom-australia`? |
|---|---|---|---|---|---|
| **`HourlyForecast.issued_at`** (`datetime \| None`) | `metadata.issue_time` | `/forecasts/1hourly/{x}/{y}` `meta.issue_time_utc` | `datetime.fromisoformat(...)` | `Match` | Diagnostics only (`diagnostics.py:52`) |
| **`HourlyForecast.hours`** (`tuple[HourlyForecastPoint, ...]`) | `data[]` (~72h) | `/forecasts/1hourly` + `/forecasts/3hourly` + `/forecasts/astro` (~168h!) | Flatten `fcst[].1hourly[]`, match each `time_utc` into 3h `[start, end)` bucket and astro day | `Multi-call` | Yes (`weather.py:215,356`) |
| `Point.time: datetime` | `time` | `/forecasts/1hourly` `time_utc` | `datetime.fromisoformat(...)` (UTC) | `Match` | Yes (`weather.py:216,343,357`) |
| `Point.temperature: float \| None` | `temp` (°C) | `/forecasts/1hourly` `atm.surf_air.temp_cel` | Raw float (e.g. `34.100002`); round to 1 d.p. or int | `Transform` | Yes (`weather.py:345`) |
| `Point.apparent_temperature: float \| None` | `temp_feels_like` (°C) | `/forecasts/1hourly` `atm.surf_air.temp_apparent_cel` | Raw float (1 d.p.) | `Match` | Yes (`weather.py:346`) |
| `Point.dew_point: float \| None` | `dew_point` (°C) | `/forecasts/1hourly` `atm.surf_air.temp_dew_pt_cel` | Raw float (1 d.p.) | `Match` | Yes (`weather.py:347`) |
| `Point.humidity: int \| None` | `relative_humidity` (%) | `/forecasts/1hourly` `atm.surf_air.hum_relative_percent` | Float (e.g. `53.6`) -> `round()` int | `Transform` | Yes (`weather.py:348`) |
| `Point.wind_speed: float \| None` | `wind.speed_kilometre` (km/h) | `/forecasts/1hourly` `atm.surf_air.wind.speed_10m_avg_mps` | `mps * 3.6` -> km/h | `Transform` | Yes (`weather.py:351`) |
| `Point.wind_gust: float \| None` | `wind.gust_speed_kilometre` (km/h) | `/forecasts/1hourly` `atm.surf_air.wind.gust_speed_10m_max_mps` | `mps * 3.6` -> km/h | `Transform` | Yes (`weather.py:352`) |
| `Point.wind_direction: str \| None` | `wind.direction` (compass) | `/forecasts/1hourly` `atm.surf_air.wind.dirn_10m_deg_t` | `bearing_to_compass(deg)`! (Note: `apikey/v1` actually has exact degrees, whereas `HourlyForecastPoint` stores compass string and derives `wind_bearing` back to 22.5° steps!) | `Transform` | Indirect via `wind_bearing` |
| *(prop)* `Point.wind_bearing: float \| None` | Derived (`compass_to_bearing`) | Directly available as `dirn_10m_deg_t` (float degrees)! | Could store exact bearing or keep derived | `Transform` | Yes (`weather.py:353`) |
| `Point.rain_chance: int \| None` | `rain.chance` (%) | `/forecasts/3hourly` `atm.surf_air.precip.precip_any_probability_percent` | Match 3h bucket (`start <= t < end`), `round()` int (3-hour granularity, not 1-hour!) | `Multi-call` | Yes (`weather.py:350`) |
| `Point.rain_amount_min: float \| None` | `rain.amount.min` (mm) | `/forecasts/3hourly` `atm.surf_air.precip` | **SUBTLE GAP:** `3hourly` has NO `exceeding_75percentchance_total_mm`! Only 50% / 25% / 10%. See §4.2 | **`Gap`** *(partial)* | Diagnostics only (HA uses `rain_amount_max`) |
| `Point.rain_amount_max: float \| None` | `rain.amount.max` (mm) | `/forecasts/3hourly` `atm.surf_air.precip.exceeding_25percentchance_total_mm` (or `50%` / `10%`) | Match 3h bucket (note: 3-hour total mm, not 1-hour total!) | `Multi-call` | Yes (`weather.py:349` `native_precipitation`) |
| `Point.uv_index: float \| None` | `uv` | `/forecasts/1hourly` `atm.surf_air.radiation.uv_clear_sky_code` | Float (round to 1 d.p. or int; `None` after ~98h) | `Transform` | Yes (`weather.py:289,354` — also drives `BomWeather.uv_index`!) |
| `Point.icon_descriptor: str \| None` | `icon_descriptor` | `/forecasts/3hourly` `atm.surf_air.weather.icon_code` | Match 3h bucket, map via `ICON_DESCRIPTORS` | `Multi-call` | Yes (`weather.py:229,233,344` — also drives current `BomWeather.condition`!) |
| `Point.is_night: bool \| None` | `is_night` | `/forecasts/astro/{lon}/{lat}` `sunrise_utc` / `sunset_utc` | `time_utc < sunrise or time_utc >= sunset` for local date (`None` if astro missing) | `Multi-call` | Yes (`weather.py:230,344`) |

### 3.7 `WeatherWarning` & `WarningDetails` (`models.py:258-290`)

| Model / Field & Type | Current Source (Legacy `/warnings`) | `apikey/v1` Endpoint & JSON Path | Transform / Unit | Status | Used by `ha-bom-australia`? |
|---|---|---|---|---|---|
| `WeatherWarning.id: str` | `data[].id` | `/warnings/list` `warnings[].id` | Direct str (BoM product ID e.g. `IDQ21013`) | `Match` | Yes (`coordinator.py:352,362`, `sensor.py:605`) |
| `WeatherWarning.type: str \| None` | `data[].type` (snake_case e.g. `flood_warning`) | `/warnings/list` `warnings[].type` (3-letter code e.g. `"WHW"`, `"WST"`) | Code map (`warning_mapper.py:25-36`); unknown codes pass through raw | `Transform` | Yes (`sensor.py:606`) |
| `WeatherWarning.title: str \| None` | `data[].title` | `/warnings/list` `warnings[].title` | Direct str (strip HTML if sourced from detail) | `Match` | Yes (`sensor.py:607`) |
| `WeatherWarning.short_title: str \| None` | `data[].short_title` | **NO direct field** (closest is `warnings[].title` or `sub_title`) | Could fall back to `title` or leave `None` | **`Gap`** | Yes (`sensor.py:608` attr) |
| `WeatherWarning.state: str \| None` | `data[].state` | `/warnings/list` `warnings[].area_state_code` | Direct str (e.g. `"QLD"`, `"NSW"`) | `Match` | Diagnostics only |
| `WeatherWarning.group_type: str \| None` | `data[].warning_group_type` (`"major"` / `"minor"`) | **NO direct field** (`warnings[].severity_code` is a list of codes like `["SEV"]`, `["EXT", "SEV"]`, `["STD"]`, `["CAN"]`, not `"major"`/`"minor"`) | `None` (or map severity codes if desired, though semantics differ) | **`Gap`** | Yes (`sensor.py:610` attr) |
| `WeatherWarning.phase: str \| None` | `data[].phase` (`new`/`update`/`renewal`/`final`/`cancelled`) | `/warnings/list` `warnings[].issue_type` (`"Alert"`, `"Update"`, `"Final"`, `"Cancellation"`) + `severity_code` (`"CAN"`) | Lowercase `issue_type`; normalize `cancel*` or all-`CAN` `severity_code` -> `"cancelled"` (note `"alert"` is a new phase value vs legacy `"new"`/`"renewal"`) | `Transform` | Yes (`sensor.py:609`, `models.py:279` `is_cancelled`) |
| `WeatherWarning.issued_at: datetime \| None` | `data[].issue_time` | `/warnings/list` `warnings[].issue_datetime_utc` | `datetime.fromisoformat(...)` | `Match` | Yes (`coordinator.py:352` cache key, `sensor.py:611`) |
| `WeatherWarning.expires_at: datetime \| None` | `data[].expiry_time` | `/warnings/list` `warnings[].expires_datetime_utc` | `datetime.fromisoformat(...)` | `Match` | Yes (`sensor.py:614`) |
| `WeatherWarning.message: str \| None` | `/warnings/{id}` `data.message` (HTML stripped) | `/warnings/warning/{product_id}` `warning.info[].{summary,situation}` + optionally `warning.{advice,instruction,validity_text}` | Strip HTML across `info[]` sections, deduplicate, join with `\n\n` (see §4.4) | `Multi-call` | Yes (`coordinator.py:359-374`, `sensor.py:617`) |
| *(prop)* `WeatherWarning.is_cancelled: bool` | `phase == "cancelled"` | Same once `phase` is normalized | Beware mixed `["SEV", "CAN"]` partial cancellations (§4.4) | `Match` | Yes (`parsers.py:446` filters out cancellations) |
| `WarningDetails.id: str` | `data.id` | `/warnings/warning/{id}` `warning.id` (or `ref.product.number`) | Direct str | `Match` | Indirect (`coordinator.py:366`) |
| `WarningDetails.title: str \| None` | `data.title` | `/warnings/warning/{id}` `warning.title` | `strip_html(...)` (contains `<p>` tags on `WST`!) | `Transform` | No (only `.message` read by HA) |
| `WarningDetails.message: str \| None` | `data.message` | `/warnings/warning/{id}` `warning.info[].{summary,situation}` (+ `advice`/`instruction`?) | Strip HTML, deduplicate sections, join | `Transform` | Yes (`coordinator.py:367`) |
| `WarningDetails.issued_at: datetime \| None` | `data.issue_time` | `/warnings/warning/{id}` `meta.issue_datetime_utc` | `datetime.fromisoformat(...)` | `Match` | No |
| `WarningDetails.expires_at: datetime \| None` | `data.expiry_time` | `/warnings/warning/{id}` `warning.expires_datetime_utc` | `datetime.fromisoformat(...)` | `Match` | No |

### 3.8 Concise Gap Roll-up

Out of **80+ fields** across all 11 dataclasses in `models.py`, only **5 genuine data gaps** exist in `apikey/v1`:
1. **`Observation.wind_bearing`** (10-min mean degrees true): `obs.wind` only provides cardinal `dirn_10m_ord` and *gust* bearing `gust_dirn_10m_deg_t`. *(Resolved if observations stay on FTP, or coarse 22.5° approximation via `compass_to_bearing`.)*
2. **`Observation.cloud_oktas`** (and sparse `cloud`): No total oktas field in `obs.cloud`; layer okta fields were `null` on all probed stations. *(Resolved if observations stay on FTP.)*
3. **`DailyForecast.now` (`NowForecast`)**: Legacy app UI construct ("Max / Overnight Min / Tomorrow's Max") removed from `apikey/v1`. All 4 HA sensors using it are disabled by default.
4. **`HourlyForecastPoint.rain_amount_min`**: `3hourly` omits `exceeding_75percentchance_total_mm` (only provides 50%/25%/10%), and amounts are 3-hourly totals rather than 1-hourly. *(HA `weather.py` only uses `rain_amount_max`.)*
5. **`WeatherWarning.short_title` and `WeatherWarning.group_type`**: Replaced in `apikey/v1` by `title`/`sub_title` and `severity_code: list[str]`.

---

## 4. Icon Codes, Rounding, Timezone & Edge-Case Semantics

### 4.1 Icon Code Mapping Discrepancies

Compare `bom_weather_api/const.py:47-65`, `bremor/PyBoM/const.py:4-20`, and `ha-bom-australia/const.py:79-106`:

| BoM `icon_code` | `bom_weather_api` (`ICON_DESCRIPTORS`) | `bremor` v2.0.1 (`ICON_CODE_MAP`) | `ha-bom-australia` (`CONDITION_MAP`) | Notes |
|---:|---|---|---|---|
| `1` | `"sunny"` | `"sunny"` (→ `"clear"` at night) | `sunny` (→ `clear-night` at night) | Match |
| `2` | `"clear"` | `"clear"` (→ `"sunny"` in day) | `clear-night` (→ `sunny` in day) | Match |
| `3` | **`"mostly_sunny"`** | **`"partly_cloudy"`** (→ `partly-cloudy-day`/`night`) | Both map to `partlycloudy` | **Divergence:** `bom_weather_api` uses `"mostly_sunny"` (BoM FTP standard). Note `ha-bom-australia` `CONDITION_MAP` does NOT include `"partly-cloudy-day"` / `"partly-cloudy-night"` (with hyphens), so `bom_weather_api` MUST keep underscore descriptors (`"mostly_sunny"` / `"partly_cloudy"`)! |
| `4` | `"cloudy"` | `"cloudy"` | `cloudy` | Match |
| `6` | `"hazy"` | `"hazy"` | `fog` | Match |
| `8` | **`"light_rain"`** | **`"light_shower"`** | Both map to `rainy` | **Divergence:** BoM FTP official table maps 8 = light rain, 17 = light shower. `bremor` maps both 8 and 17 to `"light_shower"`. Keep `bom_weather_api`'s `"light_rain"`. |
| `9` | `"windy"` | `"windy"` | `windy` | Match |
| `10` | `"fog"` | `"fog"` | `fog` | Match |
| `11` | `"shower"` | `"shower"` | `rainy` | Match |
| `12` | `"rain"` | `"rain"` | `rainy` | Match |
| `13` | `"dusty"` | `"dusty"` | `fog` | Match |
| `14` | `"frost"` | `"frost"` | `snowy` | Match |
| `15` | `"snow"` | `"snow"` | `snowy` | Match |
| `16` | `"storm"` | `"storm"` | `lightning-rainy` | Match |
| `17` | `"light_shower"` | `"light_shower"` | `rainy` | Match |
| `18` | **`"heavy_shower"`** | *(missing → `None`!)* | `pouring` | **`bom_weather_api` is more complete** than `bremor` |
| `19` | **`"cyclone"`** | *(missing → `None`!)* | `exceptional` | **`bom_weather_api` is more complete** than `bremor` |

*Day/night icon handling:* `ha-bom-australia/weather.py:63-71` already converts `sunny` ↔ `clear-night` using `is_night`, so `bom_weather_api` should keep `ICON_DESCRIPTORS` clean and pass `is_night` separately on `HourlyForecastPoint` rather than emitting hyphenated `partly-cloudy-night` descriptors.

### 4.2 Rounding, Units & Quantile Rain Ranges

1. **Forecast temperatures (`temp_max_cel`, `temp_min_cel`, `temp_cel`):**
   - `apikey/v1` returns raw unrounded grid floats with float32 artifacts (e.g. `34.100002`, `22.800001`).
   - `bremor` (`api_client.py:381-391`) rounds forecast temperatures to integers using **round-half-to-odd** (`2.5 -> 3`, `1.5 -> 1` — Wait: `lower if lower % 2 else lower + 1` rounds `.5` to the nearest **odd** integer, matching BoM's website display convention).
   - `bom_weather_api` currently keeps `float | None` (FTP précis gives integer °C; legacy hourly gave integer °C). Rounding to 1 decimal place (eliminating `34.100002` noise) or integer °C is a design choice for `/grill-with-docs` — note `ha-bom-australia` expects `float | None`.
2. **Observation temperatures (`apparent_1min_cel`, `dew_pnt_1min_cel`, `wet_bulb_depression_cel`):**
   - `apikey/v1` returns 2 d.p. (e.g. `33.01`, `20.17`, `6.41`); FTP returns 1 d.p. `bom_weather_api`'s `_float(v, 1)` (standard round to 1 d.p.) or `Decimal` `ROUND_HALF_UP` to `0.1` (`bremor/api_client.py:369-378`) cleans this up cleanly.
3. **Wind speeds (`*_mps`):**
   - `apikey/v1` returns metres/second (3 d.p., e.g. `2.006`). Multiply by `3.6` for km/h (`bremor` uses `round(mps * 3.6)` integer km/h; `bom_weather_api` uses `float` km/h rounded to 1 d.p. for FTP obs and float for hourly).
4. **Precipitation ranges (CRITICAL nuance):**
   - **Daily (`/forecasts/daily`):** Provides 4 exceedance quantiles: `exceeding_75percentchance_total_mm`, `exceeding_50percentchance_total_mm`, `exceeding_25percentchance_total_mm`, `exceeding_10percentchance_total_mm`. BoM's displayed rain range corresponds to the 75% (low) to 25% (high) exceedance amounts (`bremor/api_client.py:415-430`: `low = max(0, math.floor(p75))`, `high = max(0, round(p25))`).
   - **Live cross-check (Brisbane 2026-12-18):** `p75 = 0.5`, `p50 = 5.2`, `p25 = 14.2`, `p10 = 26.6`, `any_prob = 80%`. With `floor(p75)` / `round(p25)` → `0 to 14 mm` (or unrounded `0.5 to 14.2 mm`).
   - **3-Hourly (`/forecasts/3hourly`):** Live probe proved `exceeding_75percentchance_total_mm` is **NEVER PRESENT** in `3hourly` — only `50%`, `25%`, and `10%` exist! In `bremor`'s `_rain_range_from_precip`, because `high` (`p25`) is non-null (e.g. `0.7` → `1`) and `low` (`p75`) is `None`, `low_value` stays **`None`** whenever `high_value > 0` (leaving `rain_amount_range` as `None` whenever rain is forecast!). For `bom_weather_api`, either use `p50` as `min` / `p25` as `max` on 3-hourly, or default `min = 0.0` when `p75` is absent and `p50 == 0.0`.
   - Also note: `3hourly` amounts are **3-hour cumulative totals**, so copying them verbatim onto each of the 3 constituent 1-hour points overstates summed hourly precipitation by ~3× (though HA's weather card displays per-point values, not sums).
5. **UV index & category:**
   - `uv_clear_sky_max_code` (daily) and `uv_clear_sky_code` (hourly) are high-precision floats (e.g. `12.9421`, `8.128464`).
   - WHO / BoM UV category scale (`bremor/api_client.py:401-412`, matching `ha-bom-australia/sensor.py:61` `UV_CATEGORIES`): `< 3` → `"low"`, `< 6` → `"moderate"`, `< 8` → `"high"`, `< 11` → `"very_high"` (note `bremor` uses `"veryhigh"`, whereas `bom_weather_api` & `ha-bom-australia` normalize to `"very_high"`!), `>= 11` → `"extreme"`. Watch rounding boundary: e.g. `uv = 10.6` rounds to `11` (`Extreme`) vs unrounded `10.6 < 11` (`very_high`); check against `texts` `advice_summary` ("UV Index predicted to reach 13 [Extreme]") — BoM rounds UV index to the nearest integer first, then classifies.

### 4.3 Timezone, DST & Day/Night Semantics

- **`date_utc` representation:** `daily`, `astro`, `texts`, `tidal`, `1hourly`, and `3hourly` all label each local day with `date_utc` set to **local midnight expressed in UTC** (e.g. `2026-12-15T14:00:00Z` for `2026-12-16` in `Australia/Brisbane` UTC+10, and `2026-12-15T13:00:00Z` for `2026-12-16` in `Australia/Sydney` AEDT UTC+11).
- **DST safety:** Always convert `date_utc` via `datetime.fromisoformat(s).astimezone(ZoneInfo(tz)).date()` rather than adding a fixed offset from day 0 (because DST transitions shift the offset mid-week by ±1 hour!). Compare `bom_weather_api/parsers.py:326-330` which used a `+12h` noon-shift hack because the legacy API lacked `local_timezone`; with `meta.local_timezone` + `ZoneInfo`, exact local-date resolution is straightforward.
- **Hourly `is_night` computation (`bremor` PR #480, commit `1909e66`):**
  - Parse `hour = datetime.fromisoformat(time_utc).astimezone(UTC)`.
  - Compute `local_date = hour.astimezone(ZoneInfo(local_timezone)).date()`.
  - Look up `(sunrise, sunset)` from `/forecasts/astro/{lon}/{lat}` indexed by `local_date` (validating `sunrise < sunset` and both fall on `local_date`).
  - `is_night = hour < sunrise or hour >= sunset`.
  - If timezone or astronomy for `local_date` is missing/invalid, **`is_night` MUST remain `None`** (never guessed as `False`; `ha-bom-australia/weather.py:231-232` falls back to `not sun.is_up(self.hass, now)` when `is_night is None`).

### 4.4 Warning Codes, Phases, Partial Cancellations & HTML Parsing

- **Type code mapping** (`bremor/PyBoM/warning_mapper.py:25-36`):
  - `WST` / `STW` → `severe_thunderstorm_warning`
  - `WSW` / `SWW` → `severe_weather_warning`
  - `WFL` → `flood_warning`
  - `WHW` → `heatwave_warning`
  - `WMS` → `marine_wind_warning`
  - `WOW` → `ocean_wind_warning`
  - `WFW` → `fire_weather_warning`
  - `WSG` → `sheep_graziers_warning`
  - Unknown codes (e.g. cyclone, tsunami, coastal hazard, flood watch) should pass through untouched (never raise).
- **Phase & partial cancellation subtlety:**
  - Live `IDQ21013` and `IDN21013` both contained active (`phase: "REN"`, `severity_code: "SEV"`/`"EXT"`) sections **and** a cancelled (`phase: "CAN"`, `severity_code: "CAN"`) section for a different district within the same product!
  - In `/warnings/list`, `severity_code` was scoped to the queried coordinate (`["SEV"]` for Brisbane, `["EXT", "SEV"]` for Sydney).
  - Beware `bremor`'s rule `"CAN" in severity -> phase = "cancelled"` (`warning_mapper.py:53`): if a coordinate ever receives mixed `["SEV", "CAN"]`, treating it as cancelled would suppress an active severe warning. Prefer marking cancelled only when `issue_type.lower().startswith("cancel")` or `(severity and all(code == "CAN" for code in severity))`.
- **HTML & message assembly:**
  - `bom_weather_api.models.strip_html` uses a regex (`<[^>]+>`), whereas `bremor/PyBoM/warning_parser.py` uses stdlib `HTMLParser`, ignores `<script>/<style>/<svg>`, and extracts deduplicated `summary` and `situation` from `warning.info[]` (both hazard and non-hazard sections).
  - For `WarningDetails.message`, combining deduplicated `info[].summary` + `info[].situation` (and optionally `warning.advice` / `warning.instruction` if summary/situation are empty) preserves rich plain-text messages across heatwave (`WHW`), thunderstorm (`WST`), marine (`WMS`), and flood (`WFL`) warnings.

### 4.5 Observation Freshness & Fallback Edge Cases

- `bremor/PyBoM/observation_stations.py:12-54` rejects a station observation if `dry_bulb_1min_cel` is missing/null, timestamp is in the future, or observation age exceeds **30 minutes** (`MAX_OBSERVATION_AGE = 1800`), then falls back to `nearby` stations via `latest-list`.
- Contrast with `ha-bom-australia` philosophy: the user explicitly selects a specific station (in `config_flow.py` / `reconfigure`), and if a station stops reporting (`BomNotFoundError`), HA raises a repair issue (`ISSUE_STATION_UNAVAILABLE`) rather than silently swapping to a different station 20 km away. Keep explicit station selection; do NOT silently swap stations inside `BomClient.get_observation()`.

---

## 5. New Capabilities Available in `apikey/v1`

Data available in `apikey/v1` that is **not yet represented** in `bom_weather_api/models.py`:

| Category | Endpoint | New Fields / Capabilities | Potential Value for Library / HA |
|---|---|---|---|
| **Extended Hourly Horizon** | `/forecasts/1hourly/{x}/{y}` | **168 hours (7 days)** of hourly temp, apparent temp, dew point, humidity, wind speed/gust/exact bearing (vs legacy 72h!), plus `mixing_height_m` and `*_kts` wind speeds. | Doubles+ HA's native BoM hourly forecast horizon without needing Open-Meteo fallback! |
| **3-Hourly Forecasts** | `/forecasts/3hourly/{x}/{y}` | `cloud_amt_avg_percent`, component icon codes (`icon_rain/fog/frost/snow/thunderstorm_code`), `forest_fuel_dryness_factor_avg_code`, marine `wave` & `swell` heights/directions. | Cloud cover % for solar/PV automations; marine swell forecasts for coastal users. |
| **Probabilistic Daily Rain** | `/forecasts/daily/{x}/{y}` | `10mm_probability_percent`, `25mm_probability_percent`, `any_restofday_probability_percent`, `exceeding_10percentchance_total_mm`, `exceeding_50percentchance_total_mm`. | Better irrigation & heavy-rain alerting. |
| **Rich Forecast Texts** | `/forecasts/texts` | `fcst.summary.region_text` (state synoptic overview), `terr.surf_land.fire_danger.rating.fire_behaviour_index` (AFDRS numeric FBI!), `radiation.advice_summary` (human-readable UV sun-protection text), `heatwave.country_text`, coastal wind/sea summaries. | AFDRS Fire Behaviour Index sensor is highly requested in Australia; synoptic summary. |
| **Tidal Forecasts** | `/forecasts/tidal/{aac}` | 8 days of predicted high/low tide timestamps and `height_m` for coastal locations. | New tide entity/sensor capability for coastal HA users. |
| **Richer Observations** | `/observations/latest/{id}/atm/surf_air` | `wet_bulb_1min_avg_cel`, `wet_bulb_globe_sun_cel` & `wet_bulb_globe_shade_cel` (WBGT heat stress!), `qnh_hpa`, `stn_lvl_hpa`, `10min_total_mm`, `1h_total_mm`, `since_0000lct_total_mm`, `gust_dirn_10m_deg_t`, ceilometer `cloud.base_ht_s1..s5_m`, `ht_barometer`, and optional `qc_result` quality flags (`include_qc_results=true`). | 10-min & 1-hour rainfall rates, WBGT heat-stress sensors, QNH aviation pressure. |
| **Historical / Recent Obs** | `/observations/recent/{id}/atm/surf_air` | Up to 72 hours of `PT30M` (or custom duration) observations + daily sunrise/sunset. | Backfill / trend analysis. |
| **Observed Extremes** | `/observations/extremes/latest/atm/surf_air` | Daily max/min temp, max gust, max 24h & midnight rainfall with station metadata. | Dedicated extremes endpoint. |
| **Batch Observations** | `/observations/latest-list/atm/surf_air` | Up to 10 stations in a single HTTP request (~780 B gzipped for 2 stations vs ~483 KB FTP XML for an entire state!). | Fast station capability discovery & multi-station dashboards. |
| **Place Discovery & Metadata** | `/locations/places/{autocomplete,search,details}` | Suburb/town search by name or coordinate (far finer than ~860 FTP précis towns!), `postcode`, `lga`, `suburb`, `is_alpine`, `flood_watch_area`, `tidal_location`, `tsunami_warn`, pre-sorted `nearest`/`nearby` stations with exact distances. | Suburb-level forecasts instead of only 860 précis towns; eliminates 762 KB DBF download if going full API. |
| **Structured Warning Details** | `/warnings/warning/{id}` & `/products/{id}` | Sectioned `warning.info[]` with AAC geocodes, `severity_code`, `phenomenon_list`, `advice`, `instruction`, `validity_text`, `next_issue`, flood `river_site_obs` (live river heights!), and PNG warning map graphics (`/products/{id}`). | Structured warning attributes, river height alerts, warning map camera/image entities. |

---

## 6. Architectural Implications for Design (`/grill-with-docs` Input)

### 6.1 Option A (Hybrid: FTP + `apikey/v1`) vs Option B (Full `apikey/v1`)

| Dimension | Option A: Hybrid (FTP for locations, stations, obs, base daily; `apikey/v1` for hourly, warnings, daily extras) | Option B: Full `apikey/v1` (drop FTP dependency) |
|---|---|---|
| **Immediate problem solved** | Replaces broken `api.weather.bom.gov.au/v1` (HTTP 403) with working `api.bom.gov.au/apikey/v1` while keeping official anonymous FTP as primary backbone. | Replaces both `api.weather.bom.gov.au/v1` and FTP; removes `aioftp` dependency and ~500 KB–762 KB FTP file downloads. |
| **Terms / Longevity Risk** | **Lower risk:** Core observations + base daily forecasts stay on BoM's officially supported anonymous FTP (`bom.gov.au/catalogue/data-feeds.shtml`). If `apikey/v1` ever breaks, core integration still sets up and runs (matching `ha-bom-australia/__init__.py:51-59`!). | **Higher risk:** Total dependence on an undocumented website API with an active Akamai WAF. Any WAF rule change breaks setup, observations, and forecasts completely. |
| **`models.py` Field Fidelity** | **Zero observation regressions:** Keeps exact `Observation.wind_bearing` (degrees), `Observation.cloud_oktas`, `Observation.cloud`, `Station.observes`, and `get_forecast_locations()` (~860 towns) + `get_stations(state)` intact. | **Two observation gaps:** `Observation.wind_bearing` (no mean-wind degrees) and `Observation.cloud_oktas` (missing). `get_forecast_locations()` and `get_stations(state)` have no 1:1 equivalent (API is search/place-based, not full-catalogue). |
| **Requests per refresh cycle** | Obs: 1 FTP XML (10m). Daily: 1 FTP XML + `daily`/`texts`/`astro` (30m, or only `texts`+`astro`+`daily` for UV!). Hourly: `1hourly`+`3hourly`+`astro` (30m, 3 small gzipped calls; astro cacheable 15m–24h). Warnings: `warnings/list` (5m) + detail on new ID. | Obs: 1 tiny 600 B gzipped HTTP GET (10m) vs ~483 KB FTP XML! Daily: 3 HTTP GETs (`daily`, `texts`, `astro`). Hourly: 3 HTTP GETs (`1hourly`, `3hourly`, `astro` — share `astro`). Warnings: 1 HTTP GET + details. |
| **Bandwidth & Latency** | Still downloads ~483 KB state XML every 10 min for 1 station, plus ~521 KB précis XML every 30 min. | ~100× lower bandwidth (600 B–5 KB gzipped per request) and faster (reuses HA's shared `aiohttp` connection pool; no FTP control+data handshake). |
| **Location granularity** | Tied to 860 FTP précis towns (`AAC`), unless extended. | Supports any suburb/place in Australia (`o<digits>` or `b<aac>`), plus coordinate grid fallback. |
| **Breaking changes to `bom-weather-api` 0.x API** | Minimal: `BomClient` method signatures can stay **100% backwards-compatible**! | Breaking changes to `get_forecast_locations()` / `get_stations(state)` / `ForecastLocation` unless FTP is kept as optional/deprecated or replaced with place search methods. |

> **Subtle Hybrid Optimization Note:** In Option A, FTP précis already provides `temp_max`, `temp_min`, `icon_code`, `short_text`, `rain_chance`, and `rain_amount_{min,max}`. `apikey/v1` is only needed for daily extras:
> - `uv_index` / `uv_start` / `uv_end` → `/forecasts/daily/{x}/{y}`
> - `extended_text` + `fire_danger` → `/forecasts/texts`
> - `sunrise` / `sunset` → `/forecasts/astro/{lon}/{lat}`
> Note that `astro` is shared between daily and hourly and changes slowly (`Cache-Control: max-age=900`, effectively constant per day).

### 6.2 Grid `(x, y)` and `place_id` Resolution

To call `/forecasts/{daily,1hourly,3hourly}/{x}/{y}`, the client needs integer grid coordinates `(x, y)` and an IANA `timezone` (plus hierarchy AACs for `/forecasts/texts`). Live probes verified two clean resolution paths:

1. **Direct AAC → Place Details (Zero-search path for précis towns):**
   - For any `ForecastLocation` with an AAC like `QLD_PT001` or `NSW_PT027`, `GET /locations/places/details/place/b{aac.lower()}` returned **HTTP 200 on 11/11 tested towns across all 8 states & territories**!
   - One call returns `gridcells.forecast.{x,y}`, `timezone`, `coordinate`, and the full `location_hierarchy` (`public_district`, `fire_district`, `metropolitan`, `precis_fcst`, `nearest`/`nearby` stations, `tidal_location`).
   - Cacheable for 24h (`Cache-Control: max-age=86400`), or even persisted in memory on `BomClient` keyed by `aac` / rounded `(lat, lon)`.
2. **Coordinate Search Fallback (Arbitrary `Coordinate` — e.g. `get_hourly_forecast(coordinate)`):**
   - `GET /locations/places/search?coordinate="{lon:.3f},{lat:.3f}"&filter=type:place,nearby_type:bom_stn&radius=100000&website-sort=true`
   - Directly returns `coordinate_information.gridcells.forecast.{x,y}` and `coordinate_information.timezone` in **a single HTTP call** — no second `/details` call needed for hourly forecasts!
   - Also works as a fallback if any obscure `IDM00013.dbf` AAC ever returns 404 on `b{aac.lower()}`.

### 6.3 Existing `ha-bom-australia` Config Entry Compatibility

Existing HA config entries (`config_flow.py:240-253`, `VERSION = 1, MINOR_VERSION = 1`) store:
```python
entry.unique_id = town.aac  # e.g. "QLD_PT001"
entry.data = {
    "location_aac": town.aac,
    "location_name": town.name,
    "location_state": town.state,
    "latitude": town.coordinate.latitude,
    "longitude": town.coordinate.longitude,
    "timezone": town.timezone,
    "station_id": station.id,        # e.g. "040913" (6-digit zero-padded)
    "station_name": station.name,
}
```
- **Entity unique IDs** are `{entry.unique_id}_{key}` (e.g. `QLD_PT001_observation_temperature`, `QLD_PT001_day0_temp_max`). Per `ha-bom-australia/AGENTS.md`, **existing unique IDs must never change**.
- **Zero-migration compatibility:** Because `location_aac`, `latitude`, `longitude`, `timezone`, and `station_id` are already stored:
  - In **Option A (Hybrid)**, **zero config entry migration is required!** `BomClient` can lazily resolve `b{location.aac.lower()}` (with coordinate `/search` fallback) and cache `(x, y, timezone, hierarchy_aacs)` in memory.
  - Even in **Option B (Full `apikey/v1`)**, existing entries can run without user re-onboarding because `b{location_aac.lower()}` resolves the place details and `station_id` (`"040913"`) is accepted directly by `/observations/latest/040913/atm/surf_air`!

### 6.4 Transport & Testability Seam (`FileTransport`, HTTP, 100% Coverage)

- `BomClient.__init__` already accepts `session: aiohttp.ClientSession | None = None` and `transport: FileTransport | None = None`, plus `legacy_base_url: str = LEGACY_BASE_URL` (`client.py:76-84`).
- For `apikey/v1`:
  - Replace/rename `legacy_base_url` → `api_base_url: str = API_BASE_URL` (optionally keeping `legacy_base_url` deprecated or removing it if bumping `0.3.0`).
  - Keep `aiohttp.ClientSession` injection (tested cleanly via `aioresponses` or local test server, matching existing tests and keeping `ha-bom-australia`'s `BomClient(async_get_clientsession(hass))` unchanged).
  - **WAF 404 detection in `_get_json()`:** When `response.status == 404`, inspect `Content-Type` (or `Server`) before raising `BomNotFoundError` — an HTML 404 from `AkamaiGHost` is a block (`BomResponseError(status=404)` or dedicated error), NOT a missing station (`BomNotFoundError`), preventing false "station decommissioned" repair issues in Home Assistant!
  - **User-Agent:** Change `DEFAULT_USER_AGENT` in `const.py:19-21` from `f"bom-weather-api/{__version__} (+https://github.com/tinkerologie/bom-weather-api)"` to `f"bom-weather-api/{__version__}"` (honest, non-browser, verified HTTP 200).
  - **100% coverage (`fail_under = 100`):** Keep parsers in `parsers.py` pure and synchronous, keep multi-call orchestration minimal and branch-clean, and save trimmed live `apikey/v1` fixtures (captured 2026-12-15/16) in `tests/fixtures/`.

### 6.5 `bom_stn_num` Leading Zeros

- FTP (`ID*60920.xml`) uses 6-digit zero-padded strings (`"040913"`, `"009021"`, `"014015"`).
- `apikey/v1` uses unpadded strings in `/details/place` (`"40913"`, `"70351"`) and unpadded JSON integers in `/observations/*` (`40913`, `9021`, `14015`), **while accepting both padded and unpadded IDs in request paths and query params** (verified live for `040913`/`40913`, `009021`/`9021`, `014015`).
- Note: Some newer BoM stations have 6-digit IDs without leading zeros (e.g. `140007` Redland, `200897` Hope Banks Beacon observed live in Brisbane's `nearby` list).
- **Recommendation:** Normalize numeric station IDs with `str(val).strip().zfill(6)` when constructing `Station.id` / `Observation.station_id` (if maintaining strict backwards compatibility with FTP IDs like `"040913"` and `"009021"`), and compare station IDs using stripped integer form (`s.lstrip("0") or "0"`, matching `bremor/observation_stations.py:63-70`).

### 6.6 Key Design Questions for `/grill-with-docs`

1. **Architecture:** Hybrid (Option A: FTP + `apikey/v1`) vs Full `apikey/v1` (Option B) — or Hybrid now in `0.3.0` with an optional path to Full later?
2. **Policy / ADR:** Formally supersede the `AGENTS.md` rule prohibiting `api.bom.gov.au` with an ADR documenting honest non-browser access (`bom-weather-api/{version}`), WAF behavior, and undocumented-API risk.
3. **`NowForecast`:** Return `now=None` (honest, zero guessing — 4 disabled-by-default HA sensors stay `unknown`) vs synthesize from day 0/1 max/min + astro like `bremor`?
4. **3-hourly rain `min` & hourly attribution:** How should `HourlyForecastPoint.rain_amount_min` behave when `3hourly` lacks `exceeding_75percentchance_total_mm` (use `p50` vs `0.0` when `p50==0` vs `None`)?
5. **Warning details `message` composition:** Extract `info[].{summary,situation}` only (like `bremor`'s `warning_parser.py`), or also include `warning.{advice,instruction,validity_text}`?
6. **Public API surface:** Expose any new `apikey/v1` capabilities in `0.3.0` (e.g. `place_id` / grid resolution, 168h hourly, `fire_behaviour_index`, `tidal`, `3hourly`) or keep `0.3.0` strictly focused on restoring full parity first?

---

## 7. Primary Sources Cited

### 7.1 Local Codebases (Ground Truth)
- `bom-weather-api` (`/Users/ruaandeysel/Github/bom-weather-api`):
  - `src/bom_weather_api/models.py` (lines 1–290)
  - `src/bom_weather_api/client.py` (lines 1–293)
  - `src/bom_weather_api/parsers.py` (lines 1–462)
  - `src/bom_weather_api/const.py` (lines 1–84)
  - `src/bom_weather_api/exceptions.py` (lines 1–41)
  - `src/bom_weather_api/ftp.py` (lines 1–78)
  - `src/bom_weather_api/__init__.py` (lines 1–64)
  - `src/bom_weather_api/_version.py` (`__version__ = "0.2.0"`)
  - `AGENTS.md`
- `ha-bom-australia` (`/Users/ruaandeysel/Github/ha-bom-australia`):
  - `custom_components/bom_australia/__init__.py` (lines 1–90)
  - `custom_components/bom_australia/config_flow.py` (lines 1–342)
  - `custom_components/bom_australia/coordinator.py` (lines 1–725)
  - `custom_components/bom_australia/weather.py` (lines 1–358)
  - `custom_components/bom_australia/sensor.py` (lines 1–622)
  - `custom_components/bom_australia/const.py` (lines 1–139)
  - `custom_components/bom_australia/entity.py` (lines 1–41)
  - `custom_components/bom_australia/diagnostics.py` (lines 1–65)
  - `AGENTS.md`

### 7.2 `bremor/bureau_of_meteorology` on GitHub
- Repository: `https://github.com/bremor/bureau_of_meteorology`
- Tag `v2.0.1`: commit `3b7b141b913f65ab6d1a013eaaaf67e5a827f911`
- Branch `main` (2 commits ahead of `v2.0.1`: `d9b54fd` + merge PR #480): commit `1909e6678193ccd7dcbc3ae149ae8a2859ba2005` (2026-12-15T22:40:55Z)
- Files inspected on `main`:
  - `api doc/NewAPI.md`
  - `custom_components/bureau_of_meteorology/PyBoM/api_client.py`
  - `custom_components/bureau_of_meteorology/PyBoM/const.py`
  - `custom_components/bureau_of_meteorology/PyBoM/new_collector.py`
  - `custom_components/bureau_of_meteorology/PyBoM/observation_stations.py`
  - `custom_components/bureau_of_meteorology/PyBoM/payload_validation.py`
  - `custom_components/bureau_of_meteorology/PyBoM/places.py`
  - `custom_components/bureau_of_meteorology/PyBoM/warning_details_api.py`
  - `custom_components/bureau_of_meteorology/PyBoM/warning_mapper.py`
  - `custom_components/bureau_of_meteorology/PyBoM/warning_parser.py`
  - `tests/test_warning_mapper.py`
  - `tests/test_warning_parser.py`

### 7.3 Live First-Party Probes (2026-12-15T23:08:57Z – 23:10:00Z UTC)
- `ftp.bom.gov.au`: `SIZE` on `/anon/home/adfd/spatial/IDM00013.dbf`, `/anon/gen/fwo/IDQ11295.xml`, `/anon/gen/fwo/IDQ60920.xml` (2026-12-15T23:09:58Z).
- `https://api.weather.bom.gov.au/v1/locations/r7hgdp/{forecasts/daily,forecasts/hourly,warnings}` (2026-12-15T23:08:57Z; HTTP 403 `AkamaiGHost`).
- `https://api.bom.gov.au/apikey/v1`:
  - `/locations/places/autocomplete` (UA variants, with/without `Origin`/`Referer`)
  - `/locations/places/search` (quoted vs unquoted `coordinate`)
  - `/locations/places/details/place/{o125679677,bqld_pt001,bnsw_pt131,bnsw_pt027,bvic_pt042,bsa_pt001,bwa_pt053,btas_pt021,bnt_pt001,bqld_pt002,bwa_pt001,bnsw_pt001}`
  - `/forecasts/{daily,1hourly,3hourly}/688/351?timezone=Australia/Brisbane` (plus missing `timezone` & out-of-range `9999/9999`)
  - `/forecasts/astro/{153.025734/-27.461442,151.2093/-33.8688}`
  - `/forecasts/texts` (Brisbane multi-AAC, `QLD_PT001` only, Sydney multi-AAC, Canberra multi-AAC)
  - `/forecasts/tidal/QLD_TP138`
  - `/observations/latest/{040913,40913,40842,66037,009021,9021,014015,999999}/atm/surf_air` (`include_qc_results=false` & `true`)
  - `/observations/latest-list/atm/surf_air` (2 stations & 11 stations)
  - `/observations/recent/40913/atm/surf_air` (24h, `PT30M`)
  - `/observations/extremes/latest/atm/surf_air` (`40913` & `040913`)
  - `/warnings/list` (9 Australian cities at 2 d.p., plus Brisbane at 3 d.p. and 4 d.p.)
  - `/warnings/warning/{IDQ21013,IDN21013}`
