"""Tests for parsers and model helpers, focused on missing and malformed data."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta, timezone
import struct

import pytest

from bom_weather_api import (
    BomParseError,
    Coordinate,
    DailyForecast,
    DailyForecastDay,
    NowForecast,
    bearing_to_compass,
    compass_to_bearing,
    geohash_encode,
    icon_descriptor,
    strip_html,
)
from bom_weather_api.parsers import (
    AstroDay,
    AstroForecast,
    ForecastGridCell,
    _float,
    merge_daily_extras,
    parse_astro,
    parse_legacy_hourly,
    parse_legacy_warnings,
    parse_locations,
    parse_observation,
    parse_place_details,
    parse_place_search,
    parse_precis,
    parse_stations,
)

from .conftest import load_api_json

AEST = timezone(timedelta(hours=10))


@pytest.mark.parametrize(
    ("latitude", "longitude", "precision", "expected"),
    [
        (-12.463763, 130.844398, 7, "qvv117j"),
        (-27.4808, 153.0389, 6, "r7hgdm"),
        (0, 0, 6, "7zzzzz"),
    ],
)
def test_geohash(
    latitude: float, longitude: float, precision: int, expected: str
) -> None:
    assert geohash_encode(latitude, longitude, precision) == expected


def test_coordinate_helpers() -> None:
    brisbane = Coordinate(latitude=-27.4808, longitude=153.0389)
    sydney = Coordinate(latitude=-33.8688, longitude=151.2093)
    assert brisbane.geohash == "r7hgdm"
    assert brisbane.distance_to(sydney) == pytest.approx(732, abs=5)


@pytest.mark.parametrize(
    ("bearing", "expected"),
    [
        (None, None),
        (0, "N"),
        (11.24, "N"),
        (11.25, "NNE"),
        (180, "S"),
        (359, "N"),
        (720, "N"),
    ],
)
def test_bearing_to_compass(bearing: float | None, expected: str | None) -> None:
    assert bearing_to_compass(bearing) == expected


@pytest.mark.parametrize(
    ("direction", "expected"), [(None, None), ("N", 0.0), ("sw", 225.0), ("CALM", None)]
)
def test_compass_to_bearing(direction: str | None, expected: float | None) -> None:
    assert compass_to_bearing(direction) == expected


def test_icon_descriptor() -> None:
    assert icon_descriptor(3) == "mostly_sunny"
    assert icon_descriptor(18) == "heavy_shower"
    assert icon_descriptor(5) is None
    assert icon_descriptor(None) is None


def test_strip_html() -> None:
    assert strip_html("<p>Arnhem&nbsp;district.</p>\n<p></p>") == "Arnhem district."
    assert (
        strip_html("<h2>Title</h2><p>One</p><p></p><p>Two</p>") == "Title\n\nOne\n\nTwo"
    )
    assert strip_html("<p></p>") is None
    assert strip_html(None) is None


def test_float_rejects_bad_values() -> None:
    assert _float(True) is None
    assert _float("nan") is None
    assert _float("abc") is None
    assert _float(None) is None
    assert _float("1.25", 1) == 1.2


@pytest.mark.parametrize(
    ("low", "high", "expected"),
    [
        (None, None, None),
        (2.0, None, "2 mm"),
        (2.0, 2.0, "2 mm"),
        (0.0, 1.5, "0 to 1.5 mm"),
    ],
)
def test_rain_amount_range(
    low: float | None, high: float | None, expected: str | None
) -> None:
    day = DailyForecastDay(
        date=date(2026, 1, 1),
        start=datetime(2026, 1, 1, tzinfo=AEST),
        rain_amount_min=low,
        rain_amount_max=high,
    )
    assert day.rain_amount_range == expected


PRECIS = b"""<?xml version="1.0"?>
<product><amoc><issue-time-utc>bad</issue-time-utc></amoc><forecast>
<area aac="X_PT001" type="location">
  <forecast-period start-time-local="2026-10-28T05:00:00+10:00">
    <element type="precipitation_range">2 to 10 mm</element>
    <element type="forecast_icon_code">99</element>
    <text type="probability_of_precipitation">n/a</text>
  </forecast-period>
  <forecast-period start-time-local="2026-10-29T00:00:00+10:00">
    <element type="precipitation_range">5 mm</element>
    <element type="air_temperature_maximum">not a number</element>
    <text type="precis"></text>
  </forecast-period>
  <forecast-period start-time-local="garbage"/>
  <forecast-period/>
</area></forecast></product>"""


def test_parse_precis_partial_data() -> None:
    forecast = parse_precis(PRECIS, "X_PT001")
    assert forecast.issued_at is None
    assert len(forecast.days) == 2
    first, second = forecast.days
    assert (first.rain_amount_min, first.rain_amount_max) == (2.0, 10.0)
    assert first.icon_descriptor is None
    assert first.rain_chance is None
    assert (second.rain_amount_min, second.rain_amount_max) == (5.0, 5.0)
    assert second.temp_max is None
    assert second.short_text is None


def test_merge_daily_extras_fixtures_and_ftp_authority() -> None:
    precis = parse_precis(
        b"""<product>
        <amoc>
          <issue-time-utc>2026-12-15T22:00:00Z</issue-time-utc>
          <next-routine-issue-time-utc>2026-12-16T06:00:00Z</next-routine-issue-time-utc>
        </amoc>
        <forecast><area aac="QLD_PT001" type="location">
          <forecast-period start-time-local="2026-12-16T09:00:00+10:00">
            <element type="forecast_icon_code">3</element>
            <element type="air_temperature_maximum">29</element>
            <text type="precis">FTP precis text.</text>
            <text type="probability_of_precipitation">50%</text>
          </forecast-period>
          <forecast-period start-time-local="2026-12-20T00:00:00+10:00">
            <element type="forecast_icon_code">11</element>
            <element type="precipitation_range">1 to 5 mm</element>
            <element type="air_temperature_minimum">20</element>
            <element type="air_temperature_maximum">28</element>
            <text type="precis">FTP day 4.</text>
            <text type="probability_of_precipitation">60%</text>
          </forecast-period>
        </area></forecast></product>""",
        "QLD_PT001",
    )
    astro = parse_astro(load_api_json("astro.json"))
    merged = merge_daily_extras(
        precis,
        daily=load_api_json("daily.json"),
        texts=load_api_json("texts.json"),
        astro=astro,
    )

    assert merged.issued_at == datetime(2026, 12, 15, 22, 0, tzinfo=UTC)
    assert merged.next_issue_at == datetime(2026, 12, 16, 6, 0, tzinfo=UTC)
    assert merged.now is None

    day0, day4 = merged.days
    # Base FTP Précis Forecast fields remain strictly authoritative.
    assert day0.temp_max == 29.0
    assert day0.temp_min is None
    assert day0.icon_code == 3
    assert day0.short_text == "FTP precis text."
    assert day0.rain_chance == 50
    assert day0.rain_amount_min is None
    assert day0.rain_amount_max is None
    # Extras merged from daily, texts, and astro.
    assert day0.uv_index == 12.9
    assert day0.uv_category == "extreme"
    assert day0.uv_start == datetime(2026, 12, 15, 21, 20, tzinfo=UTC)
    assert day0.uv_end == datetime(2026, 12, 16, 5, 50, tzinfo=UTC)
    assert (
        day0.extended_text
        == "Partly cloudy. Medium chance of showers, most likely in the afternoon and evening. The chance of a thunderstorm in the afternoon and evening. Light winds."
    )
    assert day0.fire_danger == "Moderate"
    assert day0.sunrise == datetime(2026, 12, 15, 18, 47, 13, tzinfo=UTC)
    assert day0.sunset == datetime(2026, 12, 16, 8, 39, 34, tzinfo=UTC)

    # Day 4 has empty radiation and null fire danger in real fixtures.
    assert (day4.rain_amount_min, day4.rain_amount_max) == (1.0, 5.0)
    assert day4.uv_index is None
    assert day4.uv_category is None
    assert day4.uv_start is None
    assert day4.uv_end is None
    assert day4.fire_danger is None
    assert day4.extended_text is not None
    assert day4.sunrise == datetime(2026, 12, 19, 18, 48, 51, tzinfo=UTC)
    assert day4.sunset == datetime(2026, 12, 20, 8, 41, 49, tzinfo=UTC)


@pytest.mark.parametrize(
    ("raw_uv", "expected_index", "expected_category"),
    [
        (None, None, None),
        (-1.0, None, None),
        (float("inf"), None, None),
        (0.0, 0.0, "low"),
        (2.44, 2.4, "low"),
        (2.56, 2.6, "moderate"),
        (5.44, 5.4, "moderate"),
        (5.56, 5.6, "high"),
        (7.44, 7.4, "high"),
        (7.56, 7.6, "very_high"),
        (10.44, 10.4, "very_high"),
        (10.56, 10.6, "extreme"),
        (12.9421, 12.9, "extreme"),
    ],
)
def test_merge_daily_extras_uv_rounding_and_categories(
    raw_uv: float | None,
    expected_index: float | None,
    expected_category: str | None,
) -> None:
    forecast = parse_precis(PRECIS, "X_PT001")
    merged = merge_daily_extras(
        forecast,
        daily={
            "meta": {"local_timezone": "Australia/Brisbane"},
            "fcst": {
                "daily": [
                    {
                        "date_utc": "2026-10-27T14:00:00Z",
                        "atm": {
                            "surf_air": {"radiation": {"uv_clear_sky_max_code": raw_uv}}
                        },
                    }
                ]
            },
        },
    )
    assert merged.days[0].uv_index == expected_index
    assert merged.days[0].uv_category == expected_category
    assert merged.days[1].uv_index is None


@pytest.mark.parametrize(
    ("weather", "expected_text"),
    [
        (
            {
                "locality_text": "Locality",
                "metropolitan_text": "Metro",
                "public_district_text": "District",
                "coast_text": "Coast",
                "region_text": "Region",
            },
            "Locality",
        ),
        (
            {
                "locality_text": "  ",
                "metropolitan_text": "Metro",
                "public_district_text": "District",
            },
            "Metro",
        ),
        (
            {
                "metropolitan_text": None,
                "public_district_text": "District",
                "coast_text": "Coast",
            },
            "District",
        ),
        ({"coast_text": "Coast", "region_text": "Region"}, "Coast"),
        ({"region_text": "Region"}, "Region"),
        ({}, None),
        (None, None),
    ],
)
def test_merge_daily_extras_extended_text_priority(
    weather: dict[str, object] | None, expected_text: str | None
) -> None:
    forecast = parse_precis(PRECIS, "X_PT001")
    merged = merge_daily_extras(
        forecast,
        texts={
            "meta": {"local_timezone": "Australia/Brisbane"},
            "fcst": {
                "daily": [
                    {
                        "date_utc": "2026-10-27T14:00:00Z",
                        "atm": {"surf_air": {"weather": weather}},
                    }
                ]
            },
        },
    )
    assert merged.days[0].extended_text == expected_text


@pytest.mark.parametrize(
    ("fire_danger", "expected_fire"),
    [
        (
            {
                "rating": {
                    "fire_district_code": "High",
                    "public_district_code": "Moderate",
                },
                "locality_text": "Low",
            },
            "High",
        ),
        (
            {
                "rating": {
                    "fire_district_code": None,
                    "public_district_code": "Moderate",
                },
                "locality_text": "Low",
            },
            "Moderate",
        ),
        (
            {"rating": {}, "locality_text": "Extreme", "metropolitan_text": "High"},
            "Extreme",
        ),
        ({"metropolitan_text": "Catastrophic"}, "Catastrophic"),
        ({"public_district_text": "High"}, "High"),
        ({"region_text": "Moderate"}, "Moderate"),
        ({}, None),
    ],
)
def test_merge_daily_extras_fire_danger_priority(
    fire_danger: dict[str, object], expected_fire: str | None
) -> None:
    forecast = parse_precis(PRECIS, "X_PT001")
    merged = merge_daily_extras(
        forecast,
        texts={
            "meta": {"local_timezone": "Australia/Brisbane"},
            "fcst": {
                "daily": [
                    {
                        "date_utc": "2026-10-27T14:00:00Z",
                        "terr": {"surf_land": {"fire_danger": fire_danger}},
                    }
                ]
            },
        },
    )
    assert merged.days[0].fire_danger == expected_fire


def test_merge_daily_extras_across_dst_change() -> None:
    """ZoneInfo resolves local dates across Australia/Sydney DST transition."""
    forecast = parse_precis(
        b"""<product><area aac="NSW_PT131" type="location">
        <forecast-period start-time-local="2026-10-03T00:00:00+10:00"/>
        <forecast-period start-time-local="2026-10-05T00:00:00+11:00"/>
        </area></product>""",
        "NSW_PT131",
    )
    # 2026-10-02T14:00:00Z is 2026-10-03 00:00 +10:00 (AEST)
    # 2026-10-04T13:00:00Z is 2026-10-05 00:00 +11:00 (AEDT, after DST starts 2026-10-04)
    merged = merge_daily_extras(
        forecast,
        daily={
            "meta": {"local_timezone": "Australia/Sydney"},
            "fcst": {
                "daily": [
                    {
                        "date_utc": "2026-10-02T14:00:00Z",
                        "atm": {
                            "surf_air": {"radiation": {"uv_clear_sky_max_code": 6.2}}
                        },
                    },
                    {
                        "date_utc": "2026-10-04T13:00:00Z",
                        "atm": {
                            "surf_air": {"radiation": {"uv_clear_sky_max_code": 8.4}}
                        },
                    },
                ]
            },
        },
        texts={
            "meta": {},
            "fcst": {
                "daily": [
                    {
                        "date_utc": "2026-10-04T13:00:00Z",
                        "terr": {
                            "surf_land": {
                                "fire_danger": {
                                    "rating": {"fire_district_code": "High"}
                                }
                            }
                        },
                    }
                ]
            },
        },
        timezone="Australia/Sydney",
    )
    before_dst, after_dst = merged.days
    assert before_dst.date == date(2026, 10, 3)
    assert before_dst.uv_index == 6.2
    assert before_dst.uv_category == "high"
    assert before_dst.fire_danger is None
    assert after_dst.date == date(2026, 10, 5)
    assert after_dst.uv_index == 8.4
    assert after_dst.uv_category == "very_high"
    assert after_dst.fire_danger == "High"


def test_merge_daily_extras_gaps_missing_tz_and_clears_now() -> None:
    forecast = parse_precis(PRECIS, "X_PT001")
    with_now = DailyForecast(
        issued_at=forecast.issued_at,
        next_issue_at=forecast.next_issue_at,
        days=forecast.days,
        now=NowForecast(now_label="Max", now_temp=29.0),
    )
    # Invalid/missing timezone skips matching instead of guessing; junk entries skipped.
    no_tz = merge_daily_extras(
        with_now,
        daily={
            "meta": {"local_timezone": "Mars/Olympus"},
            "fcst": {"daily": [{"date_utc": "2026-10-27T14:00:00Z"}]},
        },
        texts={
            "meta": {"local_timezone": "Australia/Brisbane"},
            "fcst": {
                "daily": [
                    "not-a-dict",
                    {"date_utc": None},
                    {"date_utc": "2026-10-28T00:00:00"},  # naive datetime skipped
                ]
            },
        },
    )
    assert no_tz.now is None
    assert no_tz.days[0].uv_index is None
    assert no_tz.days[0].extended_text is None

    # Empty forecast days.
    empty = parse_precis(b"<product><area aac='A' type='location'/></product>", "A")
    assert merge_daily_extras(empty).days == ()


@pytest.mark.parametrize(
    ("kwargs", "match"),
    [
        ({"daily": {}}, "Daily forecast"),
        ({"daily": {"fcst": None}}, "Daily forecast"),
        ({"daily": {"fcst": {"daily": "bad"}}}, "Daily forecast"),
        ({"texts": {}}, "Forecast texts"),
        ({"texts": {"fcst": {"daily": 123}}}, "Forecast texts"),
    ],
)
def test_merge_daily_extras_malformed_raises_parse_error(
    kwargs: dict[str, object], match: str
) -> None:
    forecast = parse_precis(PRECIS, "X_PT001")
    with pytest.raises(BomParseError, match=match):
        merge_daily_extras(forecast, **kwargs)  # type: ignore[arg-type]


OBSERVATIONS = b"""<product><observations>
<station bom-id="1" description="One" lat="-27" lon="153">
  <period time-utc="2026-10-28T01:40:00+00:00"><level>
    <element type="air_temperature">-</element>
    <element type="rel-humidity">55.4</element>
    <element type="cloud_oktas">3</element>
    <element type="wind_dir">CALM</element>
  </level></period>
</station>
<station bom-id="2" stn-name="TWO"/>
<station/>
</observations></product>"""


def test_parse_stations_and_observation_gaps() -> None:
    stations = parse_stations(OBSERVATIONS, "QLD")
    assert [(s.id, s.name, s.coordinate is None) for s in stations] == [
        ("1", "One", False),
        ("2", "TWO", True),
    ]
    # "-" is not a measurement, and a station without a period observes nothing.
    assert [s.observes for s in stations] == [frozenset({"humidity"}), frozenset()]
    one = parse_observation(OBSERVATIONS, "1")
    assert one is not None
    assert one.temperature is None
    assert one.humidity == 55
    assert one.cloud_oktas == 3
    assert one.wind_direction == "CALM"
    assert one.observed_at == datetime(2026, 10, 28, 1, 40, tzinfo=UTC)
    two = parse_observation(OBSERVATIONS, "2")
    assert two is not None
    assert two.station_name == "TWO"
    assert two.observed_at is None
    assert two.humidity is None
    assert parse_observation(OBSERVATIONS, "3") is None


def test_parse_legacy_hourly_gaps() -> None:
    forecast = parse_legacy_hourly(
        {
            "data": [
                None,
                {"time": None},
                {"time": "2026-10-28T01:00:00Z", "is_night": 1, "wind": None},
            ]
        }
    )
    assert len(forecast.hours) == 1
    hour = forecast.hours[0]
    assert hour.is_night is None
    assert hour.wind_speed is None
    assert hour.wind_bearing is None
    assert forecast.issued_at is None


def test_parse_legacy_warnings_gaps() -> None:
    warnings = parse_legacy_warnings({"data": [None, {"id": ""}, {"id": 5}]})
    assert [w.id for w in warnings] == ["5"]
    assert not warnings[0].is_cancelled


def _dbf(records: list[bytes]) -> bytes:
    """Build a dBase III file with PRECIS_FLG, AAC, PT_NAME, LAT and LON fields."""
    fields = [
        (b"PRECIS_FLG", 1),
        (b"AAC", 9),
        (b"PT_NAME", 10),
        (b"LAT", 5),
        (b"LON", 5),
    ]
    header_len = 32 + 32 * len(fields) + 1
    record_len = 1 + sum(length for _, length in fields)
    header = bytearray(32)
    struct.pack_into("<IHH", header, 4, len(records), header_len, record_len)
    for name, length in fields:
        descriptor = bytearray(32)
        descriptor[: len(name)] = name
        descriptor[11] = ord("C")
        descriptor[16] = length
        header += descriptor
    return bytes(header) + b"\x0d" + b"".join(records)


def test_parse_locations_record_handling() -> None:
    def record(flag: bytes, aac: bytes, name: bytes) -> bytes:
        return flag + b"1" + aac.ljust(9) + name.ljust(10) + b"-27.5" + b"153.0"

    content = _dbf(
        [
            record(b" ", b"QLD_PT001", b"Bundaberg"),
            record(b"*", b"QLD_PT002", b"Deleted"),
            record(b" ", b"QLD_PT003", "Gympie é".encode("latin-1")),
            record(b" ", b"QLD_PT004", b"Short")[:10],
        ]
    )
    locations = parse_locations(content)
    assert [(loc.aac, loc.name) for loc in locations] == [
        ("QLD_PT001", "Bundaberg"),
        ("QLD_PT003", "Gympie é"),
    ]


def test_parse_place_details_fixture() -> None:
    grid = parse_place_details(load_api_json("place_details.json"))
    assert grid == ForecastGridCell(
        x=689,
        y=350,
        timezone="Australia/Brisbane",
        hierarchy_aacs=(
            "QLD_PT001",
            "QLD_ME001",
            "QLD_ME005",
            "QLD_ME004",
            "QLD_PW015",
            "QLD_FW015",
            "QLD_MW013",
            "AUS_FA001",
            "QLD_FA001",
        ),
    )
    # Flood, tidal, tsunami, sub_region, state, and country codes are excluded.
    for excluded in (
        "QLD_FL057",
        "QLD_TP138",
        "QLD_TW012",
        "QLD_FA004",
        "QLD_ST001",
        "AUS_CO001",
    ):
        assert excluded not in grid.hierarchy_aacs


def test_parse_place_details_partial_hierarchy() -> None:
    grid = parse_place_details(
        {
            "place": {
                "gridcells": {"forecast": {"x": 0, "y": 10}},
                "timezone": "Australia/Sydney",
                "location_hierarchy": {
                    "coast": {"aac": None},
                    "metropolitan": [{"aac": ""}, "not-a-dict", {"aac": "NSW_ME006"}],
                    "region": "not-a-list-or-dict",
                    "flood_watch_area": [{"aac": "NSW_FL049"}],
                    "tidal_location": {"aac": "NSW_TP001"},
                },
            }
        }
    )
    assert grid == ForecastGridCell(
        x=0,
        y=10,
        timezone="Australia/Sydney",
        hierarchy_aacs=("NSW_ME006",),
    )
    no_hierarchy = parse_place_details(
        {
            "place": {
                "gridcells": {"forecast": {"x": 1, "y": 2}},
                "timezone": "Australia/Perth",
                "location_hierarchy": None,
            }
        }
    )
    assert no_hierarchy.hierarchy_aacs == ()


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"place": None},
        {"place": {"timezone": "Australia/Brisbane"}},
        {
            "place": {
                "gridcells": {"forecast": {"x": True, "y": 10}},
                "timezone": "Australia/Brisbane",
            }
        },
        {
            "place": {
                "gridcells": {"forecast": {"x": -1, "y": 10}},
                "timezone": "Australia/Brisbane",
            }
        },
        {
            "place": {
                "gridcells": {"forecast": {"x": 10, "y": 1.5}},
                "timezone": "Australia/Brisbane",
            }
        },
        {
            "place": {
                "gridcells": {"forecast": {"x": 10, "y": 20}},
                "timezone": "   ",
            }
        },
    ],
)
def test_parse_place_details_malformed(payload: dict[str, object]) -> None:
    with pytest.raises(BomParseError):
        parse_place_details(payload)


def test_parse_place_search_fixture() -> None:
    grid = parse_place_search(load_api_json("place_search.json"))
    assert grid.x == 689
    assert grid.y == 350
    assert grid.timezone == "Australia/Brisbane"
    assert "QLD_PT001" in grid.hierarchy_aacs
    assert "QLD_FW015" in grid.hierarchy_aacs
    assert "QLD_FL057" not in grid.hierarchy_aacs
    assert "QLD_TP138" not in grid.hierarchy_aacs


def test_parse_place_search_prefers_coordinate_info_and_falls_back() -> None:
    # Remote coordinate where coordinate_information grid differs from nearest place.
    remote = parse_place_search(
        {
            "coordinate_information": {
                "gridcells": {"forecast": {"x": 302, "y": 400}},
                "timezone": "Australia/Darwin",
            },
            "place": {
                "gridcells": {"forecast": {"x": 316, "y": 399}},
                "timezone": "Australia/Darwin",
                "location_hierarchy": {
                    "public_district": {"aac": "NT_PW008"},
                    "metropolitan": [{"aac": ""}],
                },
            },
        }
    )
    assert remote == ForecastGridCell(
        x=302,
        y=400,
        timezone="Australia/Darwin",
        hierarchy_aacs=("NT_PW008",),
    )

    # Fallback to place when coordinate_information is missing.
    fallback = parse_place_search(
        {
            "coordinate_information": None,
            "place": {
                "gridcells": {"forecast": {"x": 624, "y": 194}},
                "timezone": "Australia/Sydney",
            },
        }
    )
    assert fallback == ForecastGridCell(
        x=624, y=194, timezone="Australia/Sydney", hierarchy_aacs=()
    )

    # Works when place is absent and only coordinate_information is present.
    coord_only = parse_place_search(
        {
            "coordinate_information": {
                "gridcells": {"forecast": {"x": 500, "y": 250}},
                "timezone": "Australia/Adelaide",
            },
            "place": None,
        }
    )
    assert coord_only == ForecastGridCell(
        x=500, y=250, timezone="Australia/Adelaide", hierarchy_aacs=()
    )


def test_parse_place_search_malformed() -> None:
    with pytest.raises(BomParseError):
        parse_place_search({"coordinate_information": {}, "place": {}})


def test_parse_astro_fixture() -> None:
    astro = parse_astro(load_api_json("astro.json"))
    assert astro.timezone == "Australia/Brisbane"
    assert len(astro.days) == 8
    assert astro.days[date(2026, 12, 16)] == AstroDay(
        date=date(2026, 12, 16),
        sunrise=datetime(2026, 12, 15, 18, 47, 13, tzinfo=UTC),
        sunset=datetime(2026, 12, 16, 8, 39, 34, tzinfo=UTC),
    )
    assert astro.days[date(2026, 12, 23)] == AstroDay(
        date=date(2026, 12, 23),
        sunrise=datetime(2026, 12, 22, 18, 50, 18, tzinfo=UTC),
        sunset=datetime(2026, 12, 23, 8, 43, 18, tzinfo=UTC),
    )


def test_parse_astro_dst_and_edge_cases() -> None:
    # Australia/Sydney switches from UTC+10 to UTC+11 on 2026-10-04.
    astro = parse_astro(
        {
            "meta": {"local_timezone": "Australia/Sydney"},
            "fcst": {
                "daily": [
                    "not-a-dict",
                    {"date_utc": None},
                    {"date_utc": "2026-10-03T00:00:00"},  # naive datetime ignored
                    {
                        "date_utc": "2026-10-02T14:00:00Z",
                        "astro": {"sunrise_utc": None, "sunset_utc": None},
                    },
                    {
                        "date_utc": "2026-10-04T13:00:00Z",
                        "astro": {
                            "sunrise_utc": "2026-10-04T19:26:00Z",
                            "sunset_utc": "2026-10-05T08:01:00Z",
                        },
                    },
                ]
            },
        }
    )
    assert astro.timezone == "Australia/Sydney"
    assert astro.days == {
        date(2026, 10, 3): AstroDay(date=date(2026, 10, 3), sunrise=None, sunset=None),
        date(2026, 10, 5): AstroDay(
            date=date(2026, 10, 5),
            sunrise=datetime(2026, 10, 4, 19, 26, tzinfo=UTC),
            sunset=datetime(2026, 10, 5, 8, 1, tzinfo=UTC),
        ),
    }

    # Fallback timezone used when meta.local_timezone is missing or invalid.
    fallback = parse_astro(
        {
            "meta": {"local_timezone": "Mars/Olympus"},
            "fcst": {
                "daily": [
                    {
                        "date_utc": "2026-12-15T16:00:00Z",
                        "astro": {"sunrise_utc": "2026-12-15T21:00:00Z"},
                    }
                ]
            },
        },
        fallback_timezone="Australia/Perth",
    )
    assert fallback.timezone == "Australia/Perth"
    assert date(2026, 12, 16) in fallback.days

    # No valid timezone yields empty days instead of raising or guessing.
    no_tz = parse_astro(
        {
            "meta": {},
            "fcst": {"daily": [{"date_utc": "2026-12-15T14:00:00Z", "astro": {}}]},
        }
    )
    assert no_tz == AstroForecast(timezone=None, days={})


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"fcst": None},
        {"fcst": {"daily": "not-a-list"}},
    ],
)
def test_parse_astro_malformed(payload: dict[str, object]) -> None:
    with pytest.raises(BomParseError):
        parse_astro(payload)
