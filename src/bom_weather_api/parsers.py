"""Parsers for BoM FTP products and ``api.bom.gov.au/apikey/v1`` JSON responses.

The parsers are synchronous and side-effect free; ``BomClient`` runs the XML
and DBF parsers in a worker thread.
"""

from __future__ import annotations

from bisect import bisect_right
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import date, datetime
import math
import re
import struct
from typing import TYPE_CHECKING, Any, Final
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from defusedxml import ElementTree

from ._html import _extract_html, strip_html
from .const import (
    API_BASE_URL,
    WARNING_MAJOR_SEVERITIES,
    WARNING_MINOR_SEVERITIES,
    WARNING_SHORT_TITLES,
    WARNING_TYPES,
)
from .exceptions import BomParseError
from .models import (
    Coordinate,
    DailyForecast,
    DailyForecastDay,
    ForecastLocation,
    HourlyForecast,
    HourlyForecastPoint,
    Observation,
    RiverHeight,
    Station,
    WarningDetails,
    WarningImage,
    WeatherWarning,
    bearing_to_compass,
    icon_descriptor,
)

if TYPE_CHECKING:
    # Type annotation only: all parsing goes through defusedxml.
    from xml.etree.ElementTree import Element  # nosec B405

_RANGE_RE = re.compile(r"(\d+(?:\.\d+)?)(?:\s*to\s*(\d+(?:\.\d+)?))?\s*mm")
_PERCENT_RE = re.compile(r"(\d+)\s*%")
_DATE_ONLY_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_DBF_TERMINATOR = 0x0D
_MAX_REFERENCE_LINKS: Final = 32
_MAX_LINK_LENGTH: Final = 2048
_MAX_RAW_LINK_LENGTH: Final = _MAX_LINK_LENGTH + 64
_MAX_HOSTNAME_LENGTH: Final = 253
_TRAILING_LINK_PUNCT: Final = ".,;:!?"
_HTTPS_LINK_RE = re.compile(r"(?<![\w:/])https://[^\s<>\"']+", re.IGNORECASE)
_DNS_LABEL_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?$")
_SAFETY_ADVICE_PREFIX_RE = re.compile(
    r"^safety\s+advice(?::(?:\s+|$)|(?:\s*\n+|$))",
    re.IGNORECASE,
)
_RIVER_TENDENCIES: Final[frozenset[str]] = frozenset({"rising", "falling", "steady"})
_LINK_IMAGE_RE = re.compile(r"^/products/(ID[A-Z][0-9]{5})$")
_MAX_WARNING_IMAGES: Final = 8


def _float(value: Any, ndigits: int | None = None) -> float | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, str):
        try:
            value = float(value)
        except ValueError:
            return None
    if not isinstance(value, int | float) or not math.isfinite(value):
        return None
    return round(float(value), ndigits) if ndigits is not None else float(value)


def _int(value: Any) -> int | None:
    number = _float(value)
    return round(number) if number is not None else None


def _str(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    return value.strip() or None


def _datetime(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    return parsed if parsed.utcoffset() is not None else None


def _local_date(value: Any, tz: ZoneInfo | None) -> date | None:
    if not isinstance(value, str):
        return None
    stripped = value.strip()
    if _DATE_ONLY_RE.fullmatch(stripped):
        try:
            return date.fromisoformat(stripped)
        except ValueError:
            return None
    if tz is None:
        return None
    parsed = _datetime(stripped)
    return parsed.astimezone(tz).date() if parsed is not None else None


def _get(data: Any, *path: str) -> Any:
    for key in path:
        if not isinstance(data, Mapping):
            return None
        data = data.get(key)
    return data


def _xml(content: bytes) -> Element:
    try:
        root: Element = ElementTree.fromstring(content)
    except ElementTree.ParseError as err:
        raise BomParseError(f"Invalid XML: {err}") from err
    return root


# --- Forecast locations (IDM00013.dbf) ---------------------------------------


def _dbf_records(content: bytes) -> Iterator[dict[str, str]]:
    """Yield the records of a dBase III file as dicts of stripped strings."""
    try:
        count, header_len, record_len = struct.unpack_from("<IHH", content, 4)
        if not 33 <= header_len <= len(content) or record_len == 0:
            raise BomParseError("Invalid DBF header")

        fields: list[tuple[str, int]] = []
        width = 1  # Deletion flag.
        offset = 32
        while content[offset] != _DBF_TERMINATOR:
            # Leave room for the descriptor terminator inside the header.
            if offset + 32 >= header_len:
                raise BomParseError("Invalid DBF header")
            name = content[offset : offset + 11].split(b"\0", 1)[0].decode("ascii")
            length = content[offset + 16]
            width += length
            if not length or width > record_len:
                raise BomParseError("Invalid DBF field length")
            fields.append((name, length))
            offset += 32
    except (struct.error, UnicodeDecodeError) as err:
        raise BomParseError("Invalid DBF header") from err

    # Preserve complete records in truncated files without trusting the count.
    count = min(count, (len(content) - header_len) // record_len)
    for index in range(count):
        start = header_len + index * record_len
        record = content[start : start + record_len]
        if record[:1] == b"*":
            continue
        position = 1
        values: dict[str, str] = {}
        for name, length in fields:
            raw = record[position : position + length]
            try:
                values[name] = raw.decode("utf-8").strip()
            except UnicodeDecodeError:
                values[name] = raw.decode("latin-1").strip()
            position += length
        yield values


def parse_locations(content: bytes) -> list[ForecastLocation]:
    """Parse the précis forecast locations file (IDM00013.dbf)."""
    locations: list[ForecastLocation] = []
    for record in _dbf_records(content):
        latitude = _float(record.get("LAT"))
        longitude = _float(record.get("LON"))
        aac = record.get("AAC")
        if (
            record.get("PRECIS_FLG") != "1"
            or not aac
            or latitude is None
            or longitude is None
        ):
            continue
        locations.append(
            ForecastLocation(
                aac=aac,
                name=record.get("PT_NAME") or aac,
                state=record.get("STATE_CODE") or aac.split("_", 1)[0],
                coordinate=Coordinate(
                    latitude=round(latitude, 4), longitude=round(longitude, 4)
                ),
                timezone=_str(record.get("TIME_ZONE")),
                elevation=_float(record.get("ELEVATION"), 1),
                public_district=_str(record.get("AAC_PW")),
                fire_district=_str(record.get("AAC_FW")),
            )
        )
    return locations


# --- Town forecasts (précis XML) ---------------------------------------------


def _typed(period: Element, tag: str) -> dict[str, str]:
    return {
        item.get("type", ""): (item.text or "").strip() for item in period.iter(tag)
    }


def _rain_range(value: str | None) -> tuple[float | None, float | None]:
    if not value or not (match := _RANGE_RE.search(value)):
        return None, None
    low = float(match.group(1))
    return low, float(match.group(2)) if match.group(2) else low


def parse_precis(content: bytes, aac: str) -> DailyForecast:
    """Parse a state précis forecast product for one location."""
    root = _xml(content)
    area = next((a for a in root.iter("area") if a.get("aac") == aac), None)
    if area is None:
        raise BomParseError(f"Location {aac} not found in forecast product")

    days: list[DailyForecastDay] = []
    for period in area.iter("forecast-period"):
        start = _datetime(period.get("start-time-local"))
        if start is None:
            continue
        elements = _typed(period, "element")
        texts = _typed(period, "text")
        low, high = _rain_range(elements.get("precipitation_range"))
        chance = _PERCENT_RE.search(texts.get("probability_of_precipitation", ""))
        days.append(
            DailyForecastDay(
                date=start.date(),
                start=start,
                temp_max=_float(elements.get("air_temperature_maximum")),
                temp_min=_float(elements.get("air_temperature_minimum")),
                icon_code=_int(elements.get("forecast_icon_code")),
                short_text=_str(texts.get("precis")),
                rain_chance=int(chance.group(1)) if chance else None,
                rain_amount_min=low,
                rain_amount_max=high,
            )
        )

    return DailyForecast(
        issued_at=_datetime(root.findtext("amoc/issue-time-utc")),
        next_issue_at=_datetime(root.findtext("amoc/next-routine-issue-time-utc")),
        days=tuple(days),
    )


# --- Observations (state observation XML) ------------------------------------


# Observation element types that show a station measures each quantity.
_MEASUREMENTS = {
    "air_temperature": "temperature",
    "rel-humidity": "humidity",
    "wind_spd_kmh": "wind",
    "msl_pres": "pressure",
    "rainfall": "rain",
}


def _observes(element: Element) -> frozenset[str]:
    period = element.find("period")
    if period is None:
        return frozenset()
    return frozenset(
        _MEASUREMENTS[kind]
        for item in period.iter("element")
        if (kind := item.get("type", "")) in _MEASUREMENTS
        and _float(item.text) is not None
    )


def _station(element: Element, state: str) -> Station | None:
    station_id = _str(element.get("bom-id"))
    if not station_id:
        return None
    latitude = _float(element.get("lat"))
    longitude = _float(element.get("lon"))
    return Station(
        id=station_id,
        name=_str(element.get("description"))
        or _str(element.get("stn-name"))
        or station_id,
        state=state,
        coordinate=Coordinate(latitude=latitude, longitude=longitude)
        if latitude is not None and longitude is not None
        else None,
        wmo_id=_str(element.get("wmo-id")),
        height=_float(element.get("stn-height")),
        observes=_observes(element),
    )


def parse_stations(content: bytes, state: str) -> list[Station]:
    """Parse the stations listed in a state observation product."""
    return [
        station
        for element in _xml(content).iter("station")
        if (station := _station(element, state))
    ]


def parse_observation(content: bytes, station_id: str) -> Observation | None:
    """Parse the latest observation for a station from a state product.

    Returns None if the station is not in the product.
    """
    for element in _xml(content).iter("station"):
        if element.get("bom-id") == station_id:
            return _observation(element, station_id)
    return None


def _observation(station: Element, station_id: str) -> Observation:
    period = station.find("period")
    items: dict[str, Element] = {}
    if period is not None:
        items = {item.get("type", ""): item for item in period.iter("element")}

    def value(name: str, ndigits: int | None = 1) -> float | None:
        item = items.get(name)
        return _float(item.text, ndigits) if item is not None else None

    def text(name: str) -> str | None:
        item = items.get(name)
        return _str(item.text) if item is not None else None

    def time(name: str) -> datetime | None:
        item = items.get(name)
        return _datetime(item.get("time-utc")) if item is not None else None

    humidity = value("rel-humidity", None)
    oktas = value("cloud_oktas", None)
    return Observation(
        station_id=station_id,
        station_name=_str(station.get("description")) or _str(station.get("stn-name")),
        observed_at=_datetime(period.get("time-utc")) if period is not None else None,
        temperature=value("air_temperature"),
        apparent_temperature=value("apparent_temp"),
        dew_point=value("dew_point"),
        delta_t=value("delta_t"),
        humidity=round(humidity) if humidity is not None else None,
        pressure=value("msl_pres"),
        wind_speed=value("wind_spd_kmh"),
        wind_direction=text("wind_dir"),
        wind_bearing=value("wind_dir_deg", 0),
        wind_gust=value("gust_kmh"),
        wind_gust_max=value("maximum_gust_kmh"),
        wind_gust_max_at=time("maximum_gust_kmh"),
        rain_since_9am=value("rainfall"),
        rain_24h=value("rainfall_24hr"),
        temp_max=value("maximum_air_temperature"),
        temp_max_at=time("maximum_air_temperature"),
        temp_min=value("minimum_air_temperature"),
        temp_min_at=time("minimum_air_temperature"),
        visibility=value("vis_km"),
        cloud=text("cloud"),
        cloud_oktas=round(oktas) if oktas is not None else None,
    )


# --- BoM apikey/v1 daily Forecast Extras (JSON) ------------------------------


_EXTENDED_TEXT_KEYS: Final[tuple[str, ...]] = (
    "locality_text",
    "metropolitan_text",
    "public_district_text",
    "coast_text",
    "region_text",
)
_FIRE_RATING_KEYS: Final[tuple[str, ...]] = (
    "fire_district_code",
    "public_district_code",
)
_FIRE_TEXT_KEYS: Final[tuple[str, ...]] = (
    "locality_text",
    "metropolitan_text",
    "public_district_text",
    "region_text",
)


def _first_str(mapping: Any, keys: tuple[str, ...]) -> str | None:
    if not isinstance(mapping, Mapping):
        return None
    for key in keys:
        if (value := _str(mapping.get(key))) is not None:
            return value
    return None


def _uv_index(value: Any) -> float | None:
    uv = _float(value, 1)
    return uv if uv is not None and uv >= 0 else None


def _uv_category_from_index(uv_index: float | None) -> str | None:
    if uv_index is None:
        return None
    rounded = round(uv_index)
    if rounded < 3:
        return "low"
    if rounded < 6:
        return "moderate"
    if rounded < 8:
        return "high"
    if rounded < 11:
        return "very_high"
    return "extreme"


def _daily_entries_by_date(
    data: Mapping[str, Any],
    *,
    label: str,
    fallback_timezone: str | None,
) -> dict[date, Mapping[str, Any]]:
    daily = _get(data, "fcst", "daily")
    if not isinstance(daily, list):
        raise BomParseError(f"{label} response has no daily forecast list")
    tz = _zoneinfo(_str(_get(data, "meta", "local_timezone"))) or _zoneinfo(
        _str(fallback_timezone)
    )
    by_date: dict[date, Mapping[str, Any]] = {}
    for entry in daily:
        if not isinstance(entry, Mapping):
            continue
        local_date = _local_date(entry.get("date_utc"), tz)
        if local_date is None:
            continue
        by_date[local_date] = entry
    return by_date


def merge_daily_extras(
    forecast: DailyForecast,
    *,
    daily: Mapping[str, Any] | None = None,
    texts: Mapping[str, Any] | None = None,
    astro: AstroForecast | None = None,
    timezone: str | None = None,
) -> DailyForecast:
    """Merge ``apikey/v1`` daily UV, texts, and astro onto a Précis Forecast."""
    daily_by_date = (
        _daily_entries_by_date(
            daily, label="Daily forecast", fallback_timezone=timezone
        )
        if daily is not None
        else {}
    )
    texts_by_date = (
        _daily_entries_by_date(
            texts, label="Forecast texts", fallback_timezone=timezone
        )
        if texts is not None
        else {}
    )
    astro_by_date = astro.days if astro is not None else {}

    days: list[DailyForecastDay] = []
    for day in forecast.days:
        updates: dict[str, Any] = {}
        if (daily_entry := daily_by_date.get(day.date)) is not None:
            radiation = _get(daily_entry, "atm", "surf_air", "radiation")
            uv_index = _uv_index(_get(radiation, "uv_clear_sky_max_code"))
            updates.update(
                uv_index=uv_index,
                uv_category=_uv_category_from_index(uv_index),
                uv_start=_datetime(_get(radiation, "uv_period_start")),
                uv_end=_datetime(_get(radiation, "uv_period_end")),
            )
        if (texts_entry := texts_by_date.get(day.date)) is not None:
            weather = _get(texts_entry, "atm", "surf_air", "weather")
            fire_danger = _get(texts_entry, "terr", "surf_land", "fire_danger")
            updates.update(
                extended_text=_first_str(weather, _EXTENDED_TEXT_KEYS),
                fire_danger=(
                    _first_str(_get(fire_danger, "rating"), _FIRE_RATING_KEYS)
                    or _first_str(fire_danger, _FIRE_TEXT_KEYS)
                ),
            )
        if (astro_day := astro_by_date.get(day.date)) is not None:
            updates.update(sunrise=astro_day.sunrise, sunset=astro_day.sunset)
        days.append(replace(day, **updates) if updates else day)
    return replace(forecast, days=tuple(days), now=None)


# --- BoM apikey/v1 place, grid and astronomical parsers ----------------------

# Valid forecast-related Place Hierarchy keys for /forecasts/texts.
# Excludes flood_watch_area, tidal_location, tsunami_warn, and coast_warn.
_FORECAST_HIERARCHY_KEYS: Final[tuple[str, ...]] = (
    "precis_fcst",
    "locality_fcst",
    "metropolitan",
    "public_district",
    "fire_district",
    "coast",
    "marine_coast",
    "region",
)


@dataclass(frozen=True, slots=True, kw_only=True)
class ForecastGridCell:
    """Resolved Forecast Grid Cell, IANA timezone, and Place Hierarchy AACs."""

    x: int
    y: int
    timezone: str
    hierarchy_aacs: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True, kw_only=True)
class AstroDay:
    """Sunrise and sunset instants (UTC) for a single local calendar date."""

    date: date
    sunrise: datetime | None = None
    sunset: datetime | None = None


@dataclass(frozen=True, slots=True, kw_only=True)
class AstroForecast:
    """Astronomical forecast indexed by local calendar date."""

    timezone: str | None
    days: Mapping[date, AstroDay]


def _zoneinfo(name: str | None) -> ZoneInfo | None:
    if name is None:
        return None
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError):
        return None


def _grid_coord(value: Any) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        return None
    return value


def _extract_grid_xy(source: Any) -> tuple[int | None, int | None]:
    return (
        _grid_coord(_get(source, "gridcells", "forecast", "x")),
        _grid_coord(_get(source, "gridcells", "forecast", "y")),
    )


def _extract_hierarchy_aacs(hierarchy: Any) -> tuple[str, ...]:
    if not isinstance(hierarchy, Mapping):
        return ()
    seen: dict[str, None] = {}
    for key in _FORECAST_HIERARCHY_KEYS:
        entry = hierarchy.get(key)
        items = entry if isinstance(entry, list) else [entry]
        for item in items:
            if isinstance(item, Mapping) and (aac := _str(item.get("aac"))):
                seen[aac] = None
    return tuple(seen)


def parse_place_details(data: Mapping[str, Any]) -> ForecastGridCell:
    """Parse ``/locations/places/details/place/{id}`` into a ForecastGridCell."""
    place = data.get("place")
    if not isinstance(place, Mapping):
        raise BomParseError("Place details response has no place")
    x, y = _extract_grid_xy(place)
    tz_name = _str(place.get("timezone"))
    if x is None or y is None or tz_name is None:
        raise BomParseError(
            "Place details response has no forecast grid cell or timezone"
        )
    return ForecastGridCell(
        x=x,
        y=y,
        timezone=tz_name,
        hierarchy_aacs=_extract_hierarchy_aacs(place.get("location_hierarchy")),
    )


def parse_place_search(data: Mapping[str, Any]) -> ForecastGridCell:
    """Parse ``/locations/places/search`` into a ForecastGridCell."""
    coord_info = data.get("coordinate_information")
    place = data.get("place")
    x, y = _extract_grid_xy(coord_info)
    if x is None or y is None:
        x, y = _extract_grid_xy(place)
    tz_name = _str(_get(coord_info, "timezone")) or _str(_get(place, "timezone"))
    if x is None or y is None or tz_name is None:
        raise BomParseError(
            "Place search response has no forecast grid cell or timezone"
        )
    return ForecastGridCell(
        x=x,
        y=y,
        timezone=tz_name,
        hierarchy_aacs=_extract_hierarchy_aacs(_get(place, "location_hierarchy")),
    )


def parse_astro(
    data: Mapping[str, Any], *, fallback_timezone: str | None = None
) -> AstroForecast:
    """Parse ``/forecasts/astro/{lon}/{lat}`` indexed by local calendar date."""
    daily = _get(data, "fcst", "daily")
    if not isinstance(daily, list):
        raise BomParseError("Astro response has no daily forecast list")
    tz_name = _str(_get(data, "meta", "local_timezone"))
    tz = _zoneinfo(tz_name)
    if tz is None:
        tz_name = _str(fallback_timezone)
        tz = _zoneinfo(tz_name)
    if tz is None:
        tz_name = None

    days: dict[date, AstroDay] = {}
    for entry in daily:
        if not isinstance(entry, Mapping):
            continue
        local_date = _local_date(entry.get("date_utc"), tz)
        if local_date is None:
            continue
        days[local_date] = AstroDay(
            date=local_date,
            sunrise=_datetime(_get(entry, "astro", "sunrise_utc")),
            sunset=_datetime(_get(entry, "astro", "sunset_utc")),
        )
    return AstroForecast(timezone=tz_name, days=days)


# --- BoM apikey/v1 hourly forecast parser ------------------------------------


@dataclass(frozen=True, slots=True, kw_only=True)
class _ThreeHourlyBucket:
    """Weather icon and precipitation summary for a 3-hour UTC interval."""

    start: datetime
    end: datetime
    icon_descriptor: str | None
    rain_chance: int | None
    rain_amount_max: float | None


def _mps_to_kmh(value: Any) -> float | None:
    mps = _float(value)
    return round(mps * 3.6, 1) if mps is not None else None


def _resolve_tz(*names: Any) -> ZoneInfo | None:
    for name in names:
        if (tz := _zoneinfo(_str(name))) is not None:
            return tz
    return None


def _parse_three_hourly_buckets(
    data: Mapping[str, Any] | None,
) -> tuple[list[datetime], list[_ThreeHourlyBucket]]:
    if data is None:
        return [], []
    fcst = data.get("fcst")
    if not isinstance(fcst, list):
        raise BomParseError("3-hourly forecast response has no fcst list")
    buckets: list[_ThreeHourlyBucket] = []
    for day in fcst:
        if not isinstance(day, Mapping):
            continue
        entries = day.get("3hourly")
        if not isinstance(entries, list):
            continue
        for entry in entries:
            if not isinstance(entry, Mapping):
                continue
            start = _datetime(entry.get("start_time_utc"))
            end = _datetime(entry.get("end_time_utc"))
            if start is None or end is None or start >= end:
                continue
            surf_air = _get(entry, "atm", "surf_air")
            precip = _get(surf_air, "precip")
            buckets.append(
                _ThreeHourlyBucket(
                    start=start,
                    end=end,
                    icon_descriptor=icon_descriptor(
                        _int(_get(surf_air, "weather", "icon_code"))
                    ),
                    rain_chance=_int(_get(precip, "precip_any_probability_percent")),
                    rain_amount_max=_float(
                        _get(precip, "exceeding_25percentchance_total_mm"), 1
                    ),
                )
            )
    buckets.sort(key=lambda bucket: bucket.start)
    return [bucket.start for bucket in buckets], buckets


def _match_bucket(
    when: datetime,
    starts: list[datetime],
    buckets: list[_ThreeHourlyBucket],
) -> _ThreeHourlyBucket | None:
    index = bisect_right(starts, when) - 1
    if index >= 0 and when < buckets[index].end:
        return buckets[index]
    return None


def _valid_sun_windows(
    astro: AstroForecast | None,
    tz: ZoneInfo | None,
) -> dict[date, tuple[datetime, datetime]]:
    if astro is None or tz is None:
        return {}
    windows: dict[date, tuple[datetime, datetime]] = {}
    for local_date, day in astro.days.items():
        if (
            day.sunrise is not None
            and day.sunset is not None
            and day.sunrise.tzinfo is not None
            and day.sunset.tzinfo is not None
            and day.sunrise < day.sunset
            and day.sunrise.astimezone(tz).date() == local_date
            and day.sunset.astimezone(tz).date() == local_date
        ):
            windows[local_date] = (day.sunrise, day.sunset)
    return windows


def _is_night(
    when: datetime,
    sun_windows: Mapping[date, tuple[datetime, datetime]],
    tz: ZoneInfo | None,
) -> bool | None:
    if tz is None or not sun_windows:
        return None
    window = sun_windows.get(when.astimezone(tz).date())
    if window is None:
        return None
    sunrise, sunset = window
    return when < sunrise or when >= sunset


def _has_hourly_atmosphere(point: HourlyForecastPoint) -> bool:
    return any(
        value is not None
        for value in (
            point.temperature,
            point.apparent_temperature,
            point.dew_point,
            point.humidity,
            point.wind_speed,
            point.wind_gust,
            point.wind_bearing,
            point.uv_index,
        )
    )


def parse_hourly_forecast(
    hourly_data: Mapping[str, Any],
    three_hourly_data: Mapping[str, Any] | None = None,
    astro: AstroForecast | None = None,
    *,
    fallback_timezone: str | None = None,
) -> HourlyForecast:
    """Parse ``/forecasts/1hourly/{x}/{y}`` merged with 3-hourly and astro data."""
    fcst = hourly_data.get("fcst")
    if not isinstance(fcst, list):
        raise BomParseError("Hourly forecast response has no fcst list")

    starts, buckets = _parse_three_hourly_buckets(three_hourly_data)
    tz = _resolve_tz(
        _get(hourly_data, "meta", "local_timezone"),
        fallback_timezone,
        astro.timezone if astro is not None else None,
    )
    sun_windows = _valid_sun_windows(astro, tz)

    hours: list[HourlyForecastPoint] = []
    for day in fcst:
        if not isinstance(day, Mapping):
            continue
        entries = day.get("1hourly")
        if not isinstance(entries, list):
            continue
        for entry in entries:
            if not isinstance(entry, Mapping):
                continue
            when = _datetime(entry.get("time_utc"))
            if when is None:
                continue
            surf_air = _get(entry, "atm", "surf_air")
            wind = _get(surf_air, "wind")
            wind_bearing = _float(_get(wind, "dirn_10m_deg_t"), 1)
            bucket = _match_bucket(when, starts, buckets)
            hours.append(
                HourlyForecastPoint(
                    time=when,
                    temperature=_float(_get(surf_air, "temp_cel"), 1),
                    apparent_temperature=_float(_get(surf_air, "temp_apparent_cel"), 1),
                    dew_point=_float(_get(surf_air, "temp_dew_pt_cel"), 1),
                    humidity=_int(_get(surf_air, "hum_relative_percent")),
                    wind_speed=_mps_to_kmh(_get(wind, "speed_10m_avg_mps")),
                    wind_gust=_mps_to_kmh(_get(wind, "gust_speed_10m_max_mps")),
                    wind_direction=bearing_to_compass(wind_bearing),
                    wind_bearing=wind_bearing,
                    rain_chance=bucket.rain_chance if bucket is not None else None,
                    rain_amount_min=None,
                    rain_amount_max=(
                        bucket.rain_amount_max if bucket is not None else None
                    ),
                    uv_index=_uv_index(
                        _get(surf_air, "radiation", "uv_clear_sky_code")
                    ),
                    icon_descriptor=(
                        bucket.icon_descriptor if bucket is not None else None
                    ),
                    is_night=_is_night(when, sun_windows, tz),
                )
            )

    hours.sort(key=lambda point: point.time)
    while hours and not _has_hourly_atmosphere(hours[-1]):
        hours.pop()

    return HourlyForecast(
        issued_at=_datetime(_get(hourly_data, "meta", "issue_time_utc")),
        hours=tuple(hours),
    )


# --- BoM apikey/v1 Weather Warnings ------------------------------------------


def _severity_codes(raw: Any) -> list[str]:
    if isinstance(raw, str):
        code = _str(raw)
        return [code.upper()] if code is not None else []
    if isinstance(raw, list):
        return [code.upper() for entry in raw if (code := _str(entry)) is not None]
    return []


def _warning_group_type(severity_codes: Sequence[str]) -> str | None:
    if any(code in WARNING_MAJOR_SEVERITIES for code in severity_codes):
        return "major"
    if any(code in WARNING_MINOR_SEVERITIES for code in severity_codes):
        return "minor"
    return None


def parse_warnings(data: Mapping[str, Any]) -> list[WeatherWarning]:
    """Parse ``/warnings/list`` into active Weather Warnings."""
    raw_warnings = data.get("warnings")
    if not isinstance(raw_warnings, list):
        raise BomParseError("Warnings response has no warnings list")

    warnings: list[WeatherWarning] = []
    for item in raw_warnings:
        if not isinstance(item, Mapping):
            continue
        warning_id = _str(item.get("id"))
        if warning_id is None:
            continue

        raw_type = _str(item.get("type"))
        warning_type: str | None = None
        type_code: str | None = None
        if raw_type is not None:
            lower_type = raw_type.lower()
            if lower_type in WARNING_SHORT_TITLES:
                warning_type = lower_type
            else:
                type_code = raw_type
                warning_type = WARNING_TYPES.get(raw_type.upper(), raw_type)
        short_title = (
            WARNING_SHORT_TITLES.get(warning_type) if warning_type is not None else None
        )

        severity_codes = _severity_codes(item.get("severity_code"))

        issue_type = _str(item.get("issue_type"))
        issue_lower = issue_type.lower() if issue_type is not None else None
        is_cancelled = (
            issue_lower is not None and issue_lower.startswith("cancel")
        ) or (bool(severity_codes) and all(code == "CAN" for code in severity_codes))
        phase = "cancelled" if is_cancelled else issue_lower

        warning = WeatherWarning(
            id=warning_id,
            type=warning_type,
            type_code=type_code,
            title=strip_html(item.get("title"), single_line=True),
            short_title=short_title,
            state=_str(item.get("area_state_code")),
            group_type=_warning_group_type(severity_codes),
            phase=phase,
            issued_at=_datetime(item.get("issue_datetime_utc")),
            expires_at=_datetime(item.get("expires_datetime_utc")),
        )
        if not warning.is_cancelled:
            warnings.append(warning)
    return warnings


def _is_cancelled_info(section: Mapping[str, Any]) -> bool:
    phase = _str(section.get("phase"))
    if phase is not None and phase.upper().startswith("CAN"):
        return True
    codes = _severity_codes(section.get("severity_code"))
    return bool(codes) and all(code == "CAN" for code in codes)


def _is_valid_hostname(hostname: str) -> bool:
    if len(hostname) > _MAX_HOSTNAME_LENGTH:
        return False
    labels = hostname.split(".")
    return (
        len(labels) >= 2
        and not labels[-1].isdigit()
        and all(_DNS_LABEL_RE.fullmatch(label) is not None for label in labels)
    )


def _add_reference_link(links: dict[str, None], candidate: str) -> None:
    if (
        len(links) >= _MAX_REFERENCE_LINKS
        or not candidate
        or len(candidate) > _MAX_LINK_LENGTH
        or "\\" in candidate
        or any(ch.isspace() or ord(ch) < 32 or ord(ch) == 127 for ch in candidate)
    ):
        return
    try:
        parsed = urlsplit(candidate)
        port = parsed.port
    except ValueError:
        return
    if (
        parsed.scheme == "https"
        and parsed.hostname is not None
        and _is_valid_hostname(parsed.hostname)
        and parsed.username is None
        and parsed.password is None
        and port in (None, 443)
    ):
        links[f"https{candidate[5:]}"] = None


def _trim_text_link(candidate: str) -> str:
    end = len(candidate)
    paren_balance = candidate.count(")") - candidate.count("(")
    bracket_balance = candidate.count("]") - candidate.count("[")
    while True:
        ch = candidate[end - 1]
        if ch in _TRAILING_LINK_PUNCT:
            end -= 1
        elif ch == ")" and paren_balance > 0:
            end -= 1
            paren_balance -= 1
        elif ch == "]" and bracket_balance > 0:
            end -= 1
            bracket_balance -= 1
        else:
            break
    return candidate[:end]


def _collect_text_links(links: dict[str, None], text: str) -> None:
    for match in _HTTPS_LINK_RE.finditer(text):
        if len(links) >= _MAX_REFERENCE_LINKS:
            break
        if match.end() - match.start() > _MAX_RAW_LINK_LENGTH:
            continue
        _add_reference_link(links, _trim_text_link(match.group()))


def _clean_detail_text(value: Any, links: dict[str, None]) -> str | None:
    text, hrefs = _extract_html(value, collect_links=True)
    if text is None:
        return None
    for href in hrefs:
        _add_reference_link(links, href)
    _collect_text_links(links, text)
    return text


def _section_affected_areas(
    section: Mapping[str, Any], links: dict[str, None]
) -> str | None:
    label = _clean_detail_text(section.get("for_text"), links)
    raw_area = section.get("area_summary")
    if isinstance(raw_area, list):
        area_items = list(
            dict.fromkeys(
                item
                for entry in raw_area
                if (item := _clean_detail_text(entry, links)) is not None
            )
        )
        area_sep = "\n" if any("\n" in item for item in area_items) else ", "
        area: str | None = area_sep.join(area_items) or None
    else:
        area = _clean_detail_text(raw_area, links)
    if label is not None and label == area:
        area = None
    context_parts = [part for part in (label, area) if part is not None]
    context_sep = "\n" if any("\n" in part for part in context_parts) else " "
    context = context_sep.join(context_parts) or None
    section_parts: dict[str, None] = {}
    for text in (
        context,
        _clean_detail_text(section.get("flood_status"), links),
        _clean_detail_text(section.get("prediction"), links),
    ):
        if text is not None:
            section_parts[text] = None
    return "\n".join(section_parts) or None


def _strip_safety_advice_heading(advice: str) -> str | None:
    return _SAFETY_ADVICE_PREFIX_RE.sub("", advice, count=1).strip() or None


def _river_site_name(section: Mapping[str, Any]) -> str | None:
    areas = section.get("area")
    if not isinstance(areas, list):
        return None
    sites: list[Mapping[str, Any]] = []
    for area in areas:
        if not isinstance(area, Mapping):
            return None
        geocodes = area.get("geocode")
        if not isinstance(geocodes, list):
            return None
        for geocode in geocodes:
            if not isinstance(geocode, Mapping):
                return None
            if geocode.get("type") == "aac:river_obs_site":
                sites.append(geocode)
    if len(sites) != 1:
        return None
    return strip_html(sites[0].get("name"), single_line=True)


def _parse_river_height(section: Mapping[str, Any]) -> RiverHeight | None:
    section_type = _str(section.get("type"))
    if section_type is None or section_type.upper() != "WFL":
        return None
    rows = section.get("river_site_obs")
    if not isinstance(rows, list) or len(rows) != 1 or not isinstance(rows[0], Mapping):
        return None
    location = _river_site_name(section)
    row = rows[0]
    height = _float(row.get("height_m"))
    if location is None or height is None:
        return None
    raw_tendency = _str(row.get("height_change_tendency"))
    tendency = (
        raw_tendency.lower()
        if raw_tendency is not None and raw_tendency.lower() in _RIVER_TENDENCIES
        else None
    )
    return RiverHeight(
        location=location,
        height=height,
        tendency=tendency,
        observed_at=_datetime(row.get("height_obs_datetime_utc")),
    )


def _parse_warning_image(
    section: Mapping[str, Any],
    base_url: str,
    seen_image_ids: set[str],
) -> WarningImage | None:
    if len(seen_image_ids) >= _MAX_WARNING_IMAGES:
        return None
    raw_image = section.get("link_image")
    if not isinstance(raw_image, str):
        return None
    image_match = _LINK_IMAGE_RE.fullmatch(raw_image)
    if image_match is None or (image_id := image_match.group(1)) in seen_image_ids:
        return None
    seen_image_ids.add(image_id)
    return WarningImage(id=image_id, url=f"{base_url}{raw_image}")


def _join_paragraphs(values: Sequence[str | None]) -> str | None:
    distinct = dict.fromkeys(value for value in values if value is not None)
    return "\n\n".join(distinct) or None


def parse_warning_details(
    data: Mapping[str, Any],
    *,
    api_base_url: str = API_BASE_URL,
) -> WarningDetails:
    """Parse ``/warnings/warning/{product_id}`` into WarningDetails."""
    warning = data.get("warning")
    if not isinstance(warning, Mapping):
        raise BomParseError("Warning response has no warning data")
    warning_id = _str(warning.get("id")) or _str(_get(data, "ref", "product", "number"))
    if warning_id is None:
        raise BomParseError("Warning response has no warning ID")

    base_url = api_base_url.rstrip("/")
    links: dict[str, None] = {}
    parts: dict[str, None] = {}
    affected_parts: dict[str, None] = {}
    river_heights: list[RiverHeight] = []
    seen_image_ids: set[str] = set()
    images: list[WarningImage] = []
    raw_info = warning.get("info")
    if isinstance(raw_info, list):
        for section in raw_info:
            if not isinstance(section, Mapping) or _is_cancelled_info(section):
                continue
            for field in ("summary", "situation"):
                if (text := _clean_detail_text(section.get(field), links)) is not None:
                    parts[text] = None
            if (area_text := _section_affected_areas(section, links)) is not None:
                affected_parts[area_text] = None
            if (river_height := _parse_river_height(section)) is not None:
                river_heights.append(river_height)
            if (
                image := _parse_warning_image(section, base_url, seen_image_ids)
            ) is not None:
                images.append(image)

    raw_advice = _clean_detail_text(warning.get("advice"), links)
    advice_contact = _clean_detail_text(warning.get("advice_contact"), links)
    instruction = _clean_detail_text(warning.get("instruction"), links)
    validity_period = _clean_detail_text(warning.get("validity_text"), links)
    next_issue = _clean_detail_text(warning.get("next_issue"), links)

    message = "\n\n".join(parts) or _join_paragraphs((raw_advice, instruction))
    advice_body = (
        _strip_safety_advice_heading(raw_advice) if raw_advice is not None else None
    )

    return WarningDetails(
        id=warning_id,
        title=strip_html(warning.get("title"), single_line=True),
        message=message,
        issued_at=_datetime(_get(data, "meta", "issue_datetime_utc")),
        expires_at=_datetime(warning.get("expires_datetime_utc")),
        affected_areas="\n\n".join(affected_parts) or None,
        safety_advice=_join_paragraphs((advice_body, advice_contact, instruction)),
        validity_period=validity_period,
        next_issue=next_issue,
        reference_links=tuple(links),
        river_heights=tuple(river_heights),
        images=tuple(images),
    )
