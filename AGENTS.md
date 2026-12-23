# Agent instructions

`bom-weather-api`: async client for Australian Bureau of Meteorology data,
published to PyPI and used by the `ha-bom-australia` Home Assistant
integration. Python 3.12+, `src/` layout, hatchling, uv.

## Layout

- `src/bom_weather_api/client.py`: `BomClient`, the only public entry point for I/O
- `ftp.py`: `FtpTransport` (aioftp) and the `FileTransport` protocol used to inject fakes in tests
- `parsers.py`: pure, synchronous parsers (DBF, précis XML, observation XML, `apikey/v1` JSON). XML is parsed with `defusedxml`.
- `models.py`: frozen, slotted dataclasses. Every field except identifiers is optional.
- `tests/fixtures/`: real BoM FTP responses captured on 2026-10-28 and `apikey/v1` responses captured on 2026-12-15/16 (trimmed)
- Downstream consumer (`ha-bom-australia`): imports `bom_weather_api.parsers` directly in `tests/conftest.py` and styles warning severity in its Lovelace cards from `WeatherWarning.group_type` (`"major"` vs `"minor"`).

## Rules

- Never raise on missing or `null` values; return `None`. Raise `BomParseError` only when a response has the wrong shape.
- Map transport errors to the `BomError` hierarchy; never leak `aiohttp` or `aioftp` exceptions.
- Follow ADR-0001 (Hybrid FTP + `https://api.bom.gov.au/apikey/v1`): keep Forecast Locations, Observation Stations, observations, and base Précis Forecasts on official anonymous FTP; use `api.bom.gov.au/apikey/v1` for hourly forecasts, Weather Warnings, and daily Forecast Extras. Send the honest `bom-weather-api/{version}` User-Agent (no URLs or `+`) and never impersonate a browser or send spoofed `Origin`/`Referer` headers.
- Keep the public API exported from `__init__.py` and typed (`mypy --strict` must pass).
- Coverage must stay at 100% (enforced by `fail_under = 100`).

## Commands

```bash
uv sync
uv run pytest --cov
uv run ruff format . && uv run ruff check . && uv run mypy
uvx bandit --recursive src
```

## Releases

Bump `src/bom_weather_api/_version.py` (SemVer), update `CHANGELOG.md`, then
publish a GitHub release tagged `vX.Y.Z`. The release workflow checks the tag
against the version and publishes to PyPI with trusted publishing.

## Agent skills

### Issue tracker

GitHub Issues via the `gh` CLI (PRs as a request surface: no). See `docs/agents/issue-tracker.md`.

### Triage labels

Default five canonical labels (`needs-triage`, `needs-info`, `ready-for-agent`, `ready-for-human`, `wontfix`). See `docs/agents/triage-labels.md`.

### Domain docs

Single-context (`GLOSSARY.md` and `docs/adr/` at repo root). See `docs/agents/domain.md`. Review checklist: `CODING_STANDARDS.md`.
