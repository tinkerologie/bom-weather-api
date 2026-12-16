"""Tests for parsers and model helpers, focused on missing and malformed data."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta, timezone
import struct

import pytest

from bom_weather_api import (
    BomParseError,
    Coordinate,
    DailyForecastDay,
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
    merge_legacy_daily,
    parse_astro,
    parse_legacy_hourly,
    parse_locations,
    parse_observation,
    parse_place_details,
    parse_place_search,
    parse_precis,
    parse_stations,
    parse_warning_details,
    parse_warnings,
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
    assert strip_html("<p>Line 1<br>Line 2<br/>Line 3</p>") == "Line 1\nLine 2\nLine 3"
    assert (
        strip_html('<p>Visit <a href="https://bom.gov.au">BoM</a> &amp; stay safe.</p>')
        == "Visit BoM & stay safe."
    )
    assert (
        strip_html(
            "<style>.x { color: red; }</style>"
            "<script>alert('xss')</script>"
            "<svg><g><text>Map</text></g></svg>"
            "<p>Active warning</p>"
            "</script>"
        )
        == "Active warning"
    )
    assert strip_html("<p>Temp &lt; 5&deg;C &amp; rising</p>") == "Temp < 5°C & rising"
    assert strip_html("<script>only script</script>") is None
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


def test_merge_legacy_daily_handles_gaps() -> None:
    forecast = parse_precis(PRECIS, "X_PT001")
    merged = merge_legacy_daily(
        forecast,
        {
            "data": [
                "junk",
                {"date": None},
                {
                    "date": "2026-10-27T14:00:00Z",
                    "uv": {"category": "veryhigh", "max_index": 9},
                    "rain": {"amount": {"min": 0, "max": 3}},
                    "now": {"is_night": "no", "temp_now": None},
                },
            ]
        },
    )
    first, second = merged.days
    assert first.uv_category == "very_high"
    assert first.uv_index == 9
    # The précis range wins over the app API amounts.
    assert (first.rain_amount_min, first.rain_amount_max) == (2.0, 10.0)
    assert second.uv_category is None
    assert merged.now is not None
    assert merged.now.is_night is None
    assert merged.now.now_temp is None


def test_merge_legacy_daily_empty_forecast() -> None:
    forecast = parse_precis(b"<product><area aac='A' type='location'/></product>", "A")
    merged = merge_legacy_daily(
        forecast, {"data": [{"date": "2026-10-27T14:00:00Z", "uv": None}]}
    )
    assert merged.days == ()
    assert merged.now is None


def test_merge_legacy_daily_across_dst_change() -> None:
    """Dates still match when the UTC offset changes during the forecast."""
    forecast = parse_precis(
        b"""<product><area aac="A" type="location">
        <forecast-period start-time-local="2026-10-04T00:00:00+11:00"/>
        </area></product>""",
        "A",
    )
    merged = merge_legacy_daily(
        forecast, {"data": [{"date": "2026-10-03T14:00:00Z", "fire_danger": "High"}]}
    )
    assert merged.days[0].fire_danger == "High"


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


def test_parse_warnings_fixture() -> None:
    warnings = parse_warnings(load_api_json("warnings_list.json"))
    assert len(warnings) == 1
    warning = warnings[0]
    assert warning.id == "IDQ21013"
    assert warning.type == "heatwave_warning"
    assert warning.title == "Heatwave warning"
    assert warning.short_title is None
    assert warning.state == "QLD"
    assert warning.group_type == "major"
    assert warning.phase == "alert"
    assert warning.issued_at == datetime(2026, 12, 15, 4, 10, 21, tzinfo=UTC)
    assert warning.expires_at == datetime(2026, 12, 16, 10, 10, 21, tzinfo=UTC)
    assert warning.message is None
    assert not warning.is_cancelled
    assert parse_warnings(load_api_json("warnings_empty.json")) == []


@pytest.mark.parametrize(
    ("code", "expected"),
    [
        ("WST", "severe_thunderstorm_warning"),
        ("STW", "severe_thunderstorm_warning"),
        ("WSW", "severe_weather_warning"),
        ("SWW", "severe_weather_warning"),
        ("WFL", "flood_warning"),
        ("WHW", "heatwave_warning"),
        ("WMS", "marine_wind_warning"),
        ("WOW", "ocean_wind_warning"),
        ("WFW", "fire_weather_warning"),
        ("WSG", "sheep_graziers_warning"),
        ("whw", "heatwave_warning"),
        ("WCY", "WCY"),
        (None, None),
    ],
)
def test_parse_warnings_type_mapping(code: str | None, expected: str | None) -> None:
    warnings = parse_warnings({"warnings": [{"id": "IDQ21013", "type": code}]})
    assert len(warnings) == 1
    assert warnings[0].type == expected
    assert warnings[0].short_title is None


@pytest.mark.parametrize(
    ("severity_code", "expected_group"),
    [
        (["EXT"], "major"),
        (["SEV"], "major"),
        (["MAJ"], "major"),
        (["EXT", "SEV"], "major"),
        (["STD", "SEV"], "major"),
        (["SEV", "CAN"], "major"),
        (["STD"], "minor"),
        (["MIN"], "minor"),
        (["MOD"], "minor"),
        (["MOD", "CAN"], "minor"),
        (["UNK"], None),
        ([], None),
        (None, None),
        ("SEV", None),
        ([None, "", "MIN"], "minor"),
    ],
)
def test_parse_warnings_group_type(
    severity_code: object, expected_group: str | None
) -> None:
    warnings = parse_warnings(
        {
            "warnings": [
                {
                    "id": "IDQ21013",
                    "issue_type": "Alert",
                    "severity_code": severity_code,
                }
            ]
        }
    )
    assert len(warnings) == 1
    assert warnings[0].group_type == expected_group


def test_parse_warnings_cancellations_and_gaps() -> None:
    warnings = parse_warnings(
        {
            "warnings": [
                "not-a-dict",
                {"id": None},
                {"id": "   "},
                # Excluded: issue_type starts with cancel (even with SEV severity).
                {
                    "id": "IDQ21001",
                    "issue_type": "Cancellation",
                    "severity_code": ["SEV"],
                },
                # Excluded: every severity code is CAN.
                {
                    "id": "IDQ21002",
                    "issue_type": "Update",
                    "severity_code": ["CAN"],
                },
                {
                    "id": "IDQ21003",
                    "issue_type": None,
                    "severity_code": ["CAN", "can"],
                },
                # Retained: mixed active + CAN partial district cancellation.
                {
                    "id": "IDQ21004",
                    "issue_type": "Update",
                    "severity_code": ["SEV", "CAN"],
                    "title": "<p>Heatwave &amp; Fire</p>",
                },
                # Retained: missing issue_type and empty severity list.
                {
                    "id": "IDQ21005",
                    "issue_type": None,
                    "severity_code": [],
                },
            ]
        }
    )
    assert [w.id for w in warnings] == ["IDQ21004", "IDQ21005"]
    assert warnings[0].phase == "update"
    assert warnings[0].group_type == "major"
    assert warnings[0].title == "Heatwave & Fire"
    assert warnings[1].phase is None
    assert warnings[1].group_type is None


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"warnings": None},
        {"warnings": "not-a-list"},
    ],
)
def test_parse_warnings_malformed(payload: dict[str, object]) -> None:
    with pytest.raises(BomParseError):
        parse_warnings(payload)


def test_parse_warning_details_fixture() -> None:
    details = parse_warning_details(load_api_json("warning_detail.json"))
    assert details.id == "IDQ21013"
    assert details.title == "Heatwave warning"
    assert details.issued_at == datetime(2026, 12, 15, 4, 10, 21, tzinfo=UTC)
    assert details.expires_at == datetime(2026, 12, 16, 10, 10, 21, tzinfo=UTC)
    assert details.message is not None
    assert details.message.startswith(
        "Maximum temperatures in the mid thirties to low forties"
    )
    assert "Brisbane Metropolitan Area" in details.message
    assert "Safety Advice:" not in details.message
    assert "<" not in details.message


def test_parse_warning_details_sections_dedup_and_html_stripping() -> None:
    details = parse_warning_details(
        {
            "meta": {"issue_datetime_utc": "2026-12-15T04:10:21Z"},
            "warning": {
                "id": "IDQ21047",
                "title": "<p>Severe Thunderstorm Warning</p><script>x()</script>",
                "expires_datetime_utc": "2026-12-15T07:10:21Z",
                "advice": "<p>Fallback advice not used</p>",
                "info": [
                    "not-a-dict",
                    {
                        "phase": "CAN",
                        "severity_code": "SEV",
                        "summary": "<p>Cancelled by phase</p>",
                    },
                    {
                        "phase": "REN",
                        "severity_code": "CAN",
                        "summary": "<p>Cancelled by severity</p>",
                    },
                    {
                        "phase": "REN",
                        "severity_code": "SEV",
                        "summary": "<p>Damaging winds likely.</p><style>.a{}</style>",
                        "situation": "<p>Storm moving east.</p><svg><text>Map</text></svg>",
                    },
                    {
                        "is_hazard": "false",
                        "summary": "<p>Damaging winds likely.</p>",
                        "situation": "<p>Heavy rainfall possible.</p>",
                    },
                ],
            },
        }
    )
    assert details.id == "IDQ21047"
    assert details.title == "Severe Thunderstorm Warning"
    assert details.message == (
        "Damaging winds likely.\n\nStorm moving east.\n\nHeavy rainfall possible."
    )


def test_parse_warning_details_fallback_advice_instruction_and_ref_id() -> None:
    details = parse_warning_details(
        {
            "ref": {"product": {"number": "IDN21013"}},
            "warning": {
                "title": "Heatwave warning",
                "advice": "<p>Safety Advice:</p><p>Stay cool.</p>",
                "instruction": "<p>Visit health website.</p>",
                "info": [
                    {"phase": "CAN", "summary": "Cancelled summary"},
                    {"phase": "REN", "summary": None, "situation": ""},
                ],
            },
        }
    )
    assert details.id == "IDN21013"
    assert details.issued_at is None
    assert details.expires_at is None
    assert details.message == "Safety Advice:\n\nStay cool.\n\nVisit health website."

    empty = parse_warning_details(
        {
            "warning": {
                "id": "IDN21014",
                "info": None,
                "advice": None,
                "instruction": "   ",
            }
        }
    )
    assert empty.id == "IDN21014"
    assert empty.title is None
    assert empty.message is None


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"warning": None},
        {"warning": "not-a-dict"},
        {"warning": {}},
        {"warning": {"id": "   "}, "ref": {"product": {"number": None}}},
    ],
)
def test_parse_warning_details_malformed(payload: dict[str, object]) -> None:
    with pytest.raises(BomParseError):
        parse_warning_details(payload)
