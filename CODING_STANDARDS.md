# Coding Standards (Review Checklist)

Judgement-level rules enforced during `/code-review` (not loaded during implementation; deterministic checks live in `ruff`, `mypy --strict`, `bandit`, and `pytest --cov` at 100%).

## Untrusted Input & Numeric Boundaries

- **Finite floats and strict JSON:** External float parsers must reject both `NaN` and `±inf` via `math.isfinite`. JSON decoders must reject non-standard constants (`Infinity`, `NaN`) via `parse_constant` and map `RecursionError` to `BomParseError`.
- **Linear-time string parsing & guarded numeric headers:** Enforce maximum input lengths before iterative trimming or regex loops (avoiding `O(n²)` stalls on the event loop), and guard `int()` on untrusted numeric headers (such as `Retry-After`) against `ValueError` from Python's `int_max_str_digits` limit so raw parsing errors never escape `BomError`.
- **Strict HTTPS URL hygiene:** Validate DNS hostname labels (reject IPv4 literals, empty labels, and leading/trailing hyphens) and lowercase schemes (`HTTPS://` → `https://`) before deduplicating extracted links.
- **List/detail contract symmetry & shared normalisation:** If a list parser accepts looser upstream IDs than a detail method validates, batch callers (such as `get_warnings(details=True)`) must skip or degrade non-matching items rather than letting `ValueError` crash the whole call. Reuse shared field normalisers (such as `_severity_codes` for list or bare-string `severity_code`) identically across list and detail parsers.
- **HTML stripping safety:** Track skipped elements (`script`, `style`, `svg`, `template`, `noscript`) with a tag stack so mismatched closing tags cannot leak hidden content into plain text.

## Transport, Caching & Performance

- **Bounded streaming reads:** Fail fast when `Content-Length` exceeds the cap, check `len(buf) + len(chunk) > max_bytes` before extending, and avoid extra buffer copies.
- **TTL cache ordering:** Pop existing keys before reinserting so dict insertion order matches expiry order, and purge expired entries from the front before evicting live entries at capacity.
- **Hot-path parsing:** Pre-validate per-day astronomy windows once per parse rather than repeating timezone conversions on every hourly point.

## Downstream Consumer Contract (`ha-bom-australia`)

- `ha-bom-australia/tests/conftest.py` imports `bom_weather_api.parsers` directly — note parser signature or name changes in `CHANGELOG.md` and coordinate updates.
- `ha-bom-australia` Lovelace cards style warning severity from `WeatherWarning.group_type` (`"major"` → red, otherwise amber) and consume `HourlyForecastPoint.wind_bearing` and rounded `uv_index`.
