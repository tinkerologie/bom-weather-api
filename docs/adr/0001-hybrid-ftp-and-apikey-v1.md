---
status: accepted
---

# Use Hybrid Anonymous FTP and `api.bom.gov.au/apikey/v1`

`bom-weather-api` uses BoM's official anonymous FTP (`ftp.bom.gov.au`) for Forecast Locations, Observation Stations, observations, and base Précis Forecasts, and `https://api.bom.gov.au/apikey/v1` with an honest non-browser `User-Agent` (`bom-weather-api/{version}`) for hourly forecasts, Weather Warnings, and daily Forecast Extras.

## Context

In December 2026, BoM's legacy app JSON API (`api.weather.bom.gov.au/v1`) began returning HTTP 403 (`AkamaiGHost`) for all requests, breaking hourly forecasts, warnings, and daily extras. Earlier repo instructions prohibited `api.bom.gov.au` under the assumption it required browser impersonation; live verification showed Akamai only blocks URLs/`+` inside `User-Agent` (returning a misleading HTML 404), whereas a plain honest `bom-weather-api/{version}` receives HTTP 200 JSON without `Origin`/`Referer` or browser spoofing.

## Considered Options

1. **Hybrid FTP + `api.bom.gov.au/apikey/v1` (chosen):** Keep sanctioned anonymous FTP for locations, stations, observations, and base daily précis forecasts; replace only the dead `api.weather.bom.gov.au/v1` calls with `api.bom.gov.au/apikey/v1`.
2. **Full migration to `api.bom.gov.au/apikey/v1` (drop FTP):** Lower bandwidth and removes the port-21 FTP requirement, but creates total reliance on an undocumented WAF-fronted API, drops exact mean `Observation.wind_bearing` and `Observation.cloud_oktas`, and breaks bulk `get_forecast_locations()` / `get_stations(state)` discovery.

## Consequences

- Core observations and 7-day Précis Forecasts remain resilient on BoM's official anonymous FTP even if the undocumented `apikey/v1` changes or blocks requests.
- Zero regressions on observation fields (`wind_bearing`, `cloud_oktas`) and zero breaking changes to `ha-bom-australia` config entries or entity unique IDs.
- `DEFAULT_USER_AGENT` drops the `(+https://...)` suffix so requests remain honest and non-browser without triggering Akamai's URL-in-UA block.
- HTTP 404 responses are mapped to `BomNotFoundError` only when the response has a JSON content type; HTML/non-JSON 404s (Akamai WAF blocks) raise `BomResponseError(status=404)` so callers never mistake a WAF block for a missing resource or decommissioned station.
- `DailyForecast.now` (`NowForecast`) is returned as `None` because `apikey/v1` does not provide it and `bom-weather-api` never synthesizes missing BoM data.
- Both `bom-weather-api/AGENTS.md` and `ha-bom-australia/AGENTS.md` will be updated to reflect this policy.
