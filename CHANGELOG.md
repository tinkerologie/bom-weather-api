# Changelog

All notable changes to this project are documented in this file. The format
is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the
project follows [Semantic Versioning](https://semver.org/).

## [Unreleased]

## [0.5.0] - 2026-12-28

### Added

- Added `WeatherWarning.type_code` to preserve BoM's original Warning Family
  code (such as `"WCH"`, legacy `"STW"`, or unknown codes) alongside the
  normalised `WeatherWarning.type`. Already-normalised canonical Warning Family
  names keep `type_code=None` rather than reverse-mapping.

### Fixed

- FTP downloads now stop with `BomParseError` if the response exceeds 16 MiB.
- The forecast locations parser now validates DBF field boundaries and stops
  at the last complete record when the header overstates the record count.
  Earlier locations are still returned if the final record is truncated.

## [0.4.0] - 2026-12-23

### Added

- Exported frozen, slotted `RiverHeight` and `WarningImage` dataclasses from
  the package root, extended `WarningDetails` with structured optional fields
  (`affected_areas`, `safety_advice`, `validity_period`, `next_issue`,
  `reference_links`, `river_heights`, and `images`), and added
  `WeatherWarning.details`.
- Extended `parse_warning_details` with an optional `api_base_url` parameter
  (propagated from `BomClient`, backwards compatible with existing callers) to
  extract affected areas, safety advice (stripping redundant leading
  `Safety Advice:` headings plus `advice_contact` and `instruction`), validity
  period, next-issue notice, deduplicated `https://` reference links, active
  `WFL` flood `RiverHeight` observations, and validated
  `/products/ID[A-Z][0-9]{5}` `WarningImage` Warning Graphic metadata (capped
  at 8) while excluding cancelled `info` sections.
- Mapped all 16 official BoM Warning Families (`WBU`, `WCH`, `WFW`, `WFL`,
  `WFT`, `WFR`, `WHS`, `WHW`, `WMS`, `WOW`, `WRW`, `WST`/`STW`, `WSW`/`SWW`,
  `WSG`, `WTC`, `WTW`) in `const.WARNING_TYPES` and added
  `const.WARNING_SHORT_TITLES` to populate `WeatherWarning.short_title`
  deterministically (leaving unknown codes verbatim for `type` and `None` for
  `short_title`).

### Changed

- Updated `BomClient.get_warnings(details=True)` to attach structured
  `WarningDetails` to `WeatherWarning.details` alongside `message`, verifying
  that `details.issued_at` matches `warning.issued_at` when both are present
  and skipping stale mismatched detail responses.
- Hardened `strip_html` to skip `<template>` and `<noscript>` blocks (with
  tag-stack tracking), preserve `<ul>` bullets and `<ol>` numbering (`start`,
  `value`, `reversed`, and nesting bounded at depth 32), catch `AssertionError`
  from the HTML parser, return `None` when raw `<tag` markup survives parsing,
  and support `single_line=True` (used to collapse multi-paragraph warning
  titles onto one line).
- Hardened ISO datetime parsing to reject naive datetimes (`utcoffset() is
  None` returns `None`) while allowing date-only `YYYY-MM-DD` `date_utc` values
  as local dates in daily Forecast Extras and astronomy parsing.
- Updated `parse_warnings` to accept both list and bare-string `severity_code`
  values (such as `"CAN"` or `"SEV"`) when classifying cancellations and
  `group_type`.
- Extended `Retry-After` parsing to support RFC 9110 HTTP-date values (clamping
  past dates to `0`) in addition to integer seconds, and added optional
  `retry_after` to `BomResponseError` (populated on HTTP `503` responses as
  well as `429` via `BomRateLimitError`).

## [0.3.0] - 2026-12-16

### Changed

- Migrated hourly forecasts, Weather Warnings (and warning details), and daily
  Forecast Extras (extended text, UV index/category/protection window, fire
  danger rating, sunrise/sunset) from the discontinued
  `api.weather.bom.gov.au/v1` endpoint to `https://api.bom.gov.au/apikey/v1`,
  keeping Forecast Locations, Observation Stations, observations, and base
  Précis Forecasts on BoM's official anonymous FTP feeds (ADR-0001).
- Updated `DEFAULT_USER_AGENT` to `bom-weather-api/{version}` (honest
  non-browser User-Agent without a repository URL) and sent
  `Accept: application/json` without spoofed `Origin`/`Referer` headers.
- Expanded `get_hourly_forecast` to up to ~168 hours (7 days) by merging
  1-hourly atmospheric values, 3-hourly icons and rainfall chance/maximum
  amount (`rain_amount_min` is `None`), and astronomical day/night status,
  with trailing empty hours trimmed.
- `get_daily_forecast(extras=True)` now fetches daily UV, forecast texts, and
  astronomy concurrently and degrades each source independently on `BomError`,
  matching calendar dates via IANA timezones (`ZoneInfo`) while keeping the FTP
  Précis Forecast authoritative; `DailyForecast.now` is returned as `None`.
- Mapped HTTP 404 responses to `BomNotFoundError` only when the response has a
  JSON content type; non-JSON/HTML 404 responses (such as WAF blocks) raise
  `BomResponseError(status=404)`. Disabled unexpected redirects and bounded
  API response sizes.
- Updated Weather Warnings to query `/warnings/list` by coordinate truncated
  toward zero to two decimal places, map 3-letter BoM warning type codes to
  canonical snake_case names (passing unknown codes through verbatim), handle
  partial district cancellations accurately (`["SEV", "CAN"]` remains active),
  and derive `group_type` (`major`/`minor`) from active severity codes.
- Upgraded `strip_html` to use Python's stdlib `html.parser` (stripping
  `<script>`, `<style>`, and `<svg>` blocks) and assemble
  `WarningDetails.message` from deduplicated non-cancelled summary and
  situation sections (falling back to advice/instruction).

### Added

- `BomClient(..., api_base_url=...)` and `const.API_BASE_URL`
  (`https://api.bom.gov.au/apikey/v1`).
- Lazy in-memory monotonic TTL caches on `BomClient` for Forecast Grid Cell /
  Place Hierarchy resolution (24 hours, with direct `b{aac}` lookup and
  coordinate search fallback) and astronomical forecasts (15 minutes).
- `HourlyForecastPoint.wind_bearing` preserving exact numeric wind bearing from
  the grid API (falling back to compass-derived bearing when absent).
- Pure parsers in `bom_weather_api.parsers`: `merge_daily_extras`,
  `parse_hourly_forecast`, `parse_warnings`, `parse_warning_details`,
  `parse_place_details`, `parse_place_search`, and `parse_astro`.

### Removed

- Removed dead legacy `api.weather.bom.gov.au/v1` scaffolding:
  `const.LEGACY_BASE_URL`, `BomClient(..., legacy_base_url=...)`, internal
  `_legacy` transport helper, and `*_legacy_*` parsers.

## [0.2.0] - 2026-10-28

### Added

- `Station.observes`: the measurements in a station's latest observation
  (`temperature`, `humidity`, `wind`, `pressure`, `rain`). Beacons and portable
  stations often report only some of them, so callers can prefer stations
  with complete observations.

## [0.1.0] - 2026-10-28

### Added

- `BomClient` with forecast locations, observation stations, observations,
  daily town forecasts (FTP), hourly forecasts and warnings (BoM app API).
- Typed, null-safe models and parsers for the BoM FTP products and app API.
- Support for Python 3.12 to 3.15.
- Anonymous FTP transport built on `aioftp`, with injectable transports for
  testing.
