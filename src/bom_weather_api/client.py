"""Async client for Bureau of Meteorology weather data.

Forecast Locations, Observation Stations, observations and base Précis
Forecasts come from BoM's official anonymous FTP products. Hourly forecasts,
Weather Warnings and daily Forecast Extras (extended text, UV, fire danger,
sun times) come from ``api.bom.gov.au/apikey/v1``.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Iterable, Mapping, Sequence
from dataclasses import replace
from datetime import UTC, datetime
from decimal import ROUND_DOWN, Decimal
from email.utils import parsedate_to_datetime
from functools import partial
import json
import logging
import math
import re
import time
from typing import TYPE_CHECKING, Any, NoReturn, Self

import aiohttp

from .const import (
    API_BASE_URL,
    ASTRO_CACHE_TTL,
    DEFAULT_TIMEOUT,
    DEFAULT_USER_AGENT,
    FTP_FORECAST_DIR,
    FTP_LOCATIONS_PATH,
    MAX_API_RESPONSE_BYTES,
    PLACE_CACHE_TTL,
    PRECIS_PRODUCTS,
    STATE_PREFIXES,
)
from .exceptions import (
    BomConnectionError,
    BomError,
    BomNotFoundError,
    BomParseError,
    BomRateLimitError,
    BomResponseError,
    BomTimeoutError,
)
from .ftp import FileTransport, FtpTransport
from .models import (
    Coordinate,
    DailyForecast,
    ForecastLocation,
    HourlyForecast,
    Observation,
    Station,
    WarningDetails,
    WeatherWarning,
)
from .parsers import (
    AstroForecast,
    ForecastGridCell,
    merge_daily_extras,
    parse_astro,
    parse_hourly_forecast,
    parse_locations,
    parse_observation,
    parse_place_details,
    parse_place_search,
    parse_precis,
    parse_stations,
    parse_warning_details,
    parse_warnings,
)

if TYPE_CHECKING:
    from types import TracebackType

_LOGGER = logging.getLogger(__name__)
_AAC_RE = re.compile(r"^[A-Za-z0-9_]{1,32}$")
_WARNING_ID_RE = re.compile(r"^ID[A-Z][0-9]{5}$")
_MAX_WARNING_DETAIL_CONCURRENCY = 5


class _TtlCache[K, V]:
    """Bounded in-memory monotonic TTL cache."""

    def __init__(self, ttl: float, max_entries: int = 256) -> None:
        self._ttl = ttl
        self._max_entries = max_entries
        self._entries: dict[K, tuple[float, V]] = {}

    def get(self, key: K) -> V | None:
        entry = self._entries.get(key)
        if entry is None:
            return None
        expires_at, value = entry
        if time.monotonic() >= expires_at:
            del self._entries[key]
            return None
        return value

    def set(self, key: K, value: V) -> None:
        now = time.monotonic()
        self._entries.pop(key, None)
        if len(self._entries) >= self._max_entries:
            while self._entries:
                oldest_key = next(iter(self._entries))
                if self._entries[oldest_key][0] > now:
                    break
                del self._entries[oldest_key]
            if len(self._entries) >= self._max_entries:
                self._entries.pop(next(iter(self._entries)))
        self._entries[key] = (now + self._ttl, value)


def _coord_cache_key(coordinate: Coordinate) -> tuple[float, float]:
    lat, lon = coordinate.latitude, coordinate.longitude
    if (
        not (math.isfinite(lat) and math.isfinite(lon))
        or not (-90.0 <= lat <= 90.0)
        or not (-180.0 <= lon <= 180.0)
    ):
        raise ValueError(f"Invalid coordinate: ({lat}, {lon})")
    return (round(lon, 3), round(lat, 3))


def _warning_area_code(coordinate: Coordinate) -> str:
    """Format ``lon,lat`` truncated toward zero to two decimal places."""
    _coord_cache_key(coordinate)
    lon = Decimal(str(coordinate.longitude)).quantize(
        Decimal("0.01"), rounding=ROUND_DOWN
    )
    lat = Decimal(str(coordinate.latitude)).quantize(
        Decimal("0.01"), rounding=ROUND_DOWN
    )
    return f"{lon},{lat}"


def _state_prefix(state: str) -> str:
    try:
        return STATE_PREFIXES[state.upper()]
    except KeyError as err:
        raise ValueError(f"Unknown state: {state}") from err


class BomClient:
    """Client for Bureau of Meteorology weather data."""

    def __init__(
        self,
        session: aiohttp.ClientSession | None = None,
        *,
        transport: FileTransport | None = None,
        timeout: float = DEFAULT_TIMEOUT,
        user_agent: str = DEFAULT_USER_AGENT,
        api_base_url: str = API_BASE_URL,
    ) -> None:
        """Initialise the client.

        Pass an existing ``aiohttp.ClientSession`` to share connections; it is
        never closed by the client.
        """
        self._session = session
        self._owns_session = session is None
        self._transport = transport or FtpTransport(timeout=timeout)
        self._timeout = aiohttp.ClientTimeout(total=timeout)
        self._headers = {"User-Agent": user_agent, "Accept": "application/json"}
        self._api_base_url = api_base_url.rstrip("/")
        self._aac_place_cache: _TtlCache[str, ForecastGridCell] = _TtlCache(
            PLACE_CACHE_TTL
        )
        self._coord_place_cache: _TtlCache[tuple[float, float], ForecastGridCell] = (
            _TtlCache(PLACE_CACHE_TTL)
        )
        self._astro_cache: _TtlCache[tuple[float, float], AstroForecast] = _TtlCache(
            ASTRO_CACHE_TTL
        )

    async def __aenter__(self) -> Self:
        """Enter the async context manager."""
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        """Close the session if the client created it."""
        await self.close()

    async def close(self) -> None:
        """Close the HTTP session if it is owned by the client."""
        if self._owns_session and self._session is not None:
            await self._session.close()
            self._session = None

    # --- Transport helpers -------------------------------------------------

    async def _ftp[T](self, path: str, parser: Callable[[bytes], T]) -> T:
        """Download an FTP product and parse it in a worker thread."""
        content = await self._transport.fetch(path)
        return await asyncio.to_thread(_parse, lambda: parser(content))

    async def _api_get(
        self,
        path: str,
        *,
        params: Mapping[str, str] | Sequence[tuple[str, str]] | None = None,
    ) -> Mapping[str, Any]:
        """GET a BoM ``apikey/v1`` path and return the decoded JSON object."""
        if self._session is None:
            self._session = aiohttp.ClientSession()
        try:
            async with self._session.get(
                f"{self._api_base_url}{path}",
                params=params,
                headers=self._headers,
                timeout=self._timeout,
                allow_redirects=False,
            ) as response:
                if response.status == 404:
                    if _is_json_content_type(response.content_type):
                        raise BomNotFoundError(f"Not found: {path}", status=404)
                    raise BomResponseError(
                        f"Unexpected status 404 for {path}", status=404
                    )
                if response.status == 429:
                    raise BomRateLimitError(
                        "Rate limited by the BoM API",
                        status=429,
                        retry_after=_retry_after(response.headers),
                    )
                if response.status >= 300:
                    raise BomResponseError(
                        f"Unexpected status {response.status} for {path}",
                        status=response.status,
                        retry_after=(
                            _retry_after(response.headers)
                            if response.status == 503
                            else None
                        ),
                    )
                raw = await _read_bounded(response, MAX_API_RESPONSE_BYTES, path)
                try:
                    data: Any = json.loads(raw, parse_constant=_reject_json_constant)
                except (UnicodeDecodeError, ValueError, RecursionError) as err:
                    raise BomParseError(f"Invalid JSON returned for {path}") from err
        except TimeoutError as err:
            raise BomTimeoutError(f"Timeout requesting {path}") from err
        except aiohttp.ClientError as err:
            raise BomConnectionError(f"Error requesting {path}: {err}") from err
        if not isinstance(data, Mapping):
            raise BomParseError(f"Unexpected response for {path}")
        return data

    async def _resolve_location(self, location: ForecastLocation) -> ForecastGridCell:
        """Resolve a Forecast Location's grid cell, timezone and Place Hierarchy."""
        if not _AAC_RE.fullmatch(location.aac):
            raise ValueError(f"Invalid AAC: {location.aac}")
        aac_key = location.aac.upper()
        if (cached := self._aac_place_cache.get(aac_key)) is not None:
            return cached
        coord_key = _coord_cache_key(location.coordinate)
        try:
            data = await self._api_get(
                f"/locations/places/details/place/b{location.aac.lower()}"
            )
        except BomNotFoundError:
            grid = await self._resolve_coordinate(location.coordinate)
        else:
            grid = _parse(lambda: parse_place_details(data))
        self._aac_place_cache.set(aac_key, grid)
        self._coord_place_cache.set(coord_key, grid)
        return grid

    async def _resolve_coordinate(self, coordinate: Coordinate) -> ForecastGridCell:
        """Resolve an arbitrary coordinate's grid cell and timezone in one request."""
        coord_key = _coord_cache_key(coordinate)
        if (cached := self._coord_place_cache.get(coord_key)) is not None:
            return cached
        data = await self._api_get(
            "/locations/places/search",
            params={
                "coordinate": f'"{coordinate.longitude},{coordinate.latitude}"',
                "filter": "type:place",
            },
        )
        grid = _parse(lambda: parse_place_search(data))
        self._coord_place_cache.set(coord_key, grid)
        return grid

    async def _get_astro(
        self,
        coordinate: Coordinate,
        *,
        fallback_timezone: str | None = None,
    ) -> AstroForecast:
        """Fetch and cache astronomical sunrise/sunset times for a coordinate."""
        coord_key = _coord_cache_key(coordinate)
        if (cached := self._astro_cache.get(coord_key)) is not None:
            return cached
        data = await self._api_get(
            f"/forecasts/astro/{coordinate.longitude:.6f}/{coordinate.latitude:.6f}"
        )
        astro = _parse(lambda: parse_astro(data, fallback_timezone=fallback_timezone))
        self._astro_cache.set(coord_key, astro)
        return astro

    # --- Locations and stations --------------------------------------------

    async def get_forecast_locations(self) -> list[ForecastLocation]:
        """Return every town BoM issues a précis forecast for (~860 places)."""
        return await self._ftp(FTP_LOCATIONS_PATH, parse_locations)

    async def get_stations(self, state: str) -> list[Station]:
        """Return the observation stations reporting in a state.

        ``state`` is an AAC prefix (``NSW``, ``VIC``, ``QLD``, ``SA``, ``WA``,
        ``TAS`` or ``NT``); ACT stations are included in ``NSW``.
        """
        product = f"ID{_state_prefix(state)}60920.xml"
        return await self._ftp(
            f"{FTP_FORECAST_DIR}/{product}",
            partial(parse_stations, state=state.upper()),
        )

    @staticmethod
    def nearest(
        coordinate: Coordinate,
        items: Iterable[Any],
        *,
        limit: int | None = None,
    ) -> list[tuple[Any, float]]:
        """Sort locations or stations by distance (km) from a coordinate."""
        ranked = sorted(
            (
                (item, round(coordinate.distance_to(item.coordinate), 1))
                for item in items
                if item.coordinate is not None
            ),
            key=lambda pair: pair[1],
        )
        return ranked[:limit] if limit is not None else ranked

    # --- Observations ------------------------------------------------------

    async def get_observation(self, state: str, station_id: str) -> Observation:
        """Return the latest observation for a station."""
        product = f"ID{_state_prefix(state)}60920.xml"
        observation = await self._ftp(
            f"{FTP_FORECAST_DIR}/{product}",
            partial(parse_observation, station_id=station_id),
        )
        if observation is None:
            raise BomNotFoundError(f"Station {station_id} is not reporting", status=404)
        return observation

    # --- Forecasts ---------------------------------------------------------

    async def _fetch_daily_extras(
        self, location: ForecastLocation
    ) -> tuple[
        Mapping[str, Any] | None,
        Mapping[str, Any] | None,
        AstroForecast | None,
        str | None,
    ]:
        """Fetch daily UV, texts, and astro extras with independent degradation."""
        grid: ForecastGridCell | None = None
        try:
            grid = await self._resolve_location(location)
        except BomError as err:
            _LOGGER.debug("Place resolution unavailable for %s: %s", location.aac, err)

        tz_name = grid.timezone if grid is not None else location.timezone
        tasks: dict[str, Awaitable[Any]] = {
            "astro": self._get_astro(location.coordinate, fallback_timezone=tz_name),
        }
        if grid is not None:
            tasks["daily"] = self._api_get(
                f"/forecasts/daily/{grid.x}/{grid.y}",
                params={"timezone": grid.timezone},
            )
        if tz_name is not None:
            text_params = [
                *(("aac", aac) for aac in _texts_aacs(location, grid)),
                ("timezone", tz_name),
            ]
            tasks["texts"] = self._api_get("/forecasts/texts", params=text_params)

        results = await asyncio.gather(*tasks.values(), return_exceptions=True)
        resolved: dict[str, Any] = {}
        for name, result in zip(tasks, results, strict=True):
            if isinstance(result, BomError):
                _LOGGER.debug("Daily %s extras unavailable: %s", name, result)
                continue
            if isinstance(result, BaseException):
                raise result
            resolved[name] = result
        return (
            resolved.get("daily"),
            resolved.get("texts"),
            resolved.get("astro"),
            tz_name,
        )

    async def get_daily_forecast(
        self, location: ForecastLocation, *, extras: bool = True
    ) -> DailyForecast:
        """Return the daily town forecast for a location.

        With ``extras=True`` the FTP Précis Forecast is enriched with extended
        text, UV, fire danger and sun times from ``api.bom.gov.au/apikey/v1``.
        Each extras source degrades independently on ``BomError`` while keeping
        the base Précis Forecast authoritative.
        """
        try:
            product = PRECIS_PRODUCTS[location.product_state.upper()]
        except KeyError as err:
            raise ValueError(f"Unknown state: {location.product_state}") from err
        forecast_task = self._ftp(
            f"{FTP_FORECAST_DIR}/{product}.xml",
            partial(parse_precis, aac=location.aac),
        )
        if not extras:
            return await forecast_task
        forecast: DailyForecast | BaseException
        extras_result: (
            tuple[
                Mapping[str, Any] | None,
                Mapping[str, Any] | None,
                AstroForecast | None,
                str | None,
            ]
            | BaseException
        )
        forecast, extras_result = await asyncio.gather(
            forecast_task,
            self._fetch_daily_extras(location),
            return_exceptions=True,
        )
        if isinstance(forecast, BaseException):
            raise forecast
        if isinstance(extras_result, BaseException):
            raise extras_result
        daily_data, texts_data, astro_data, tz_name = extras_result
        for name, payload, apply in (
            (
                "daily",
                daily_data,
                partial(merge_daily_extras, daily=daily_data, timezone=tz_name),
            ),
            (
                "texts",
                texts_data,
                partial(merge_daily_extras, texts=texts_data, timezone=tz_name),
            ),
            ("astro", astro_data, partial(merge_daily_extras, astro=astro_data)),
        ):
            if payload is None:
                continue
            try:
                forecast = _parse(partial(apply, forecast))
            except BomError as err:
                _LOGGER.debug("Daily %s extras parse failed: %s", name, err)
        return forecast

    async def get_hourly_forecast(self, coordinate: Coordinate) -> HourlyForecast:
        """Return the hourly forecast for a coordinate."""
        grid = await self._resolve_coordinate(coordinate)
        params = {"timezone": grid.timezone}
        hourly_data: Mapping[str, Any] | BaseException
        three_hourly_data: Mapping[str, Any] | BaseException
        astro_result: AstroForecast | BaseException
        hourly_data, three_hourly_data, astro_result = await asyncio.gather(
            self._api_get(f"/forecasts/1hourly/{grid.x}/{grid.y}", params=params),
            self._api_get(f"/forecasts/3hourly/{grid.x}/{grid.y}", params=params),
            self._get_astro(coordinate, fallback_timezone=grid.timezone),
            return_exceptions=True,
        )
        if isinstance(hourly_data, BaseException):
            raise hourly_data
        if isinstance(three_hourly_data, BaseException):
            raise three_hourly_data
        astro: AstroForecast | None
        if isinstance(astro_result, BomError):
            _LOGGER.debug("Astronomical forecast unavailable: %s", astro_result)
            astro = None
        elif isinstance(astro_result, BaseException):
            raise astro_result
        else:
            astro = astro_result
        return _parse(
            lambda: parse_hourly_forecast(
                hourly_data,
                three_hourly_data,
                astro,
                fallback_timezone=grid.timezone,
            )
        )

    # --- Warnings ----------------------------------------------------------

    async def get_warnings(
        self, coordinate: Coordinate, *, details: bool = False
    ) -> list[WeatherWarning]:
        """Return active Weather Warnings for a coordinate.

        Cancellations are excluded. With ``details=True`` the structured
        ``WarningDetails`` and plain-text message of each warning are fetched
        and attached when the detail revision matches.
        """
        data = await self._api_get(
            "/warnings/list",
            params={
                "area_type": "coordinate",
                "area_code": _warning_area_code(coordinate),
            },
        )
        warnings = _parse(lambda: parse_warnings(data))
        if not details or not warnings:
            return warnings
        semaphore = asyncio.Semaphore(_MAX_WARNING_DETAIL_CONCURRENCY)

        async def _fetch_detail(warning: WeatherWarning) -> WarningDetails | None:
            if not _WARNING_ID_RE.fullmatch(warning.id):
                _LOGGER.debug(
                    "Skipping warning detail fetch for unexpected ID: %s", warning.id
                )
                return None
            async with semaphore:
                return await self.get_warning(warning.id)

        results = await asyncio.gather(
            *(_fetch_detail(warning) for warning in warnings),
            return_exceptions=True,
        )
        enriched: list[WeatherWarning] = []
        for warning, result in zip(warnings, results, strict=True):
            if isinstance(result, BaseException) and not isinstance(result, BomError):
                raise result
            if isinstance(result, WarningDetails):
                if _details_match_revision(warning, result):
                    enriched.append(
                        replace(warning, message=result.message, details=result)
                    )
                    continue
                _LOGGER.debug(
                    "Skipping stale warning details for %s (list=%s, detail=%s)",
                    warning.id,
                    warning.issued_at,
                    result.issued_at,
                )
            enriched.append(warning)
        return enriched

    async def get_warning(self, warning_id: str) -> WarningDetails:
        """Return the full structured details of a Weather Warning."""
        if not _WARNING_ID_RE.fullmatch(warning_id):
            raise ValueError(f"Invalid warning ID: {warning_id}")
        data = await self._api_get(f"/warnings/warning/{warning_id}")
        return _parse(
            lambda: parse_warning_details(data, api_base_url=self._api_base_url)
        )


def _details_match_revision(warning: WeatherWarning, details: WarningDetails) -> bool:
    return (
        warning.issued_at is None
        or details.issued_at is None
        or details.issued_at == warning.issued_at
    )


def _texts_aacs(
    location: ForecastLocation, grid: ForecastGridCell | None
) -> tuple[str, ...]:
    seen: dict[str, None] = {}
    if grid is not None:
        for aac in grid.hierarchy_aacs:
            seen[aac] = None
    for fallback_aac in (
        location.aac,
        location.public_district,
        location.fire_district,
    ):
        if fallback_aac:
            seen[fallback_aac] = None
    return tuple(seen)


def _is_json_content_type(content_type: str) -> bool:
    mime = content_type.lower()
    return mime == "application/json" or mime.endswith("+json")


def _reject_json_constant(value: str) -> NoReturn:
    raise ValueError(f"Non-standard JSON constant: {value}")


async def _read_bounded(
    response: aiohttp.ClientResponse, max_bytes: int, path: str
) -> bytearray:
    if response.content_length is not None and response.content_length > max_bytes:
        raise BomParseError(f"Response too large for {path}")
    buf = bytearray()
    async for chunk in response.content.iter_chunked(65536):
        if len(buf) + len(chunk) > max_bytes:
            raise BomParseError(f"Response too large for {path}")
        buf.extend(chunk)
    return buf


def _retry_after(headers: Mapping[str, str]) -> int | None:
    raw = headers.get("Retry-After")
    if raw is None:
        return None
    value = raw.strip()
    if value.isascii() and value.isdigit():
        try:
            return int(value)
        except ValueError:
            return None
    try:
        parsed = parsedate_to_datetime(value)
    except (TypeError, ValueError):
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    now = datetime.fromtimestamp(time.time(), tz=UTC)
    return max(0, math.ceil((parsed - now).total_seconds()))


def _parse[T](builder: Callable[[], T]) -> T:
    """Run a parser, converting unexpected response shapes to BomParseError."""
    try:
        return builder()
    except (KeyError, TypeError, AttributeError, ValueError) as err:
        raise BomParseError(f"Unexpected response format: {err}") from err
