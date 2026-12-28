"""Tests for parsers and model helpers, focused on missing and malformed data."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta, timezone
import struct
from unittest.mock import patch

import pytest

import bom_weather_api
from bom_weather_api import (
    BomParseError,
    Coordinate,
    DailyForecast,
    DailyForecastDay,
    HourlyForecastPoint,
    NowForecast,
    RiverHeight,
    WarningDetails,
    WarningImage,
    WeatherWarning,
    bearing_to_compass,
    compass_to_bearing,
    geohash_encode,
    icon_descriptor,
    strip_html,
)
import bom_weather_api.models
from bom_weather_api.parsers import (
    AstroDay,
    AstroForecast,
    ForecastGridCell,
    _float,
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
        (float("nan"), None),
        (float("inf"), None),
        (float("-inf"), None),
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


def test_hourly_forecast_point_wind_bearing() -> None:
    when = datetime(2026, 12, 15, 23, 0, tzinfo=UTC)
    exact = HourlyForecastPoint(time=when, wind_direction="NNW", wind_bearing=329.8)
    assert exact.wind_bearing == 329.8
    assert exact.wind_direction == "NNW"

    zero = HourlyForecastPoint(time=when, wind_direction="N", wind_bearing=0.0)
    assert zero.wind_bearing == 0.0

    fallback = HourlyForecastPoint(time=when, wind_direction="WSW")
    assert fallback.wind_bearing == 247.5

    calm = HourlyForecastPoint(time=when, wind_direction="CALM")
    assert calm.wind_bearing is None

    empty = HourlyForecastPoint(time=when)
    assert empty.wind_bearing is None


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
            "<template><p>Template hidden</p></template>"
            "<noscript><p>Noscript hidden</p></noscript>"
            "<p>Active warning</p>"
            "</script>"
        )
        == "Active warning"
    )
    assert (
        strip_html("<svg></script><text>Hidden</text></svg><p>Visible</p>") == "Visible"
    )
    assert (
        strip_html("<template></noscript><p>Still hidden</p></template><p>Shown</p>")
        == "Shown"
    )
    assert (
        strip_html(
            "<svg><svg><text>Inner</text></svg><text>Outer</text></svg><p>After</p>"
        )
        == "After"
    )
    assert strip_html("<p>Temp &lt; 5&deg;C &amp; rising</p>") == "Temp < 5°C & rising"
    assert strip_html("<p>Rain &lt;5 mm</p>") == "Rain <5 mm"
    assert strip_html("Para 1.\n\nPara 2.\n   \n\nPara 3.") == (
        "Para 1.\n\nPara 2.\n\nPara 3."
    )
    assert strip_html("<script>only script</script>") is None
    assert strip_html("<template>only template</template>") is None
    assert strip_html("<noscript>only noscript</noscript>") is None
    assert strip_html("<p></p>") is None
    assert strip_html(None) is None


def test_strip_html_lists_and_nesting() -> None:
    assert (
        strip_html(
            "<p>Safety:</p>\n"
            "<ul>\n"
            "  <li>Stay indoors.</li>\n"
            "  <li>Avoid floodwater.</li>\n"
            "</ul>\n"
            "<p>Call 000.</p>"
        )
        == "Safety:\n\n• Stay indoors.\n• Avoid floodwater.\n\nCall 000."
    )
    assert (
        strip_html(
            "<ul>\n"
            "  <li><p>First para</p><p>Second para</p></li>\n"
            "  <li><p>Next item</p></li>\n"
            "</ul>"
        )
        == "• First para\n\nSecond para\n• Next item"
    )
    assert strip_html("<ol><li>Alpha</li><li>Beta</li></ol>") == "1. Alpha\n2. Beta"
    assert (
        strip_html('<ol start="5"><li>Five</li><li>Six</li></ol>') == "5. Five\n6. Six"
    )
    assert strip_html('<ol start="bad"><li>One</li></ol>') == "1. One"
    assert (
        strip_html('<ol><li>One</li><li value="10">Ten</li><li>Eleven</li></ol>')
        == "1. One\n10. Ten\n11. Eleven"
    )
    assert (
        strip_html("<ol reversed><li>Third</li><li>Second</li><li>First</li></ol>")
        == "3. Third\n2. Second\n1. First"
    )
    assert (
        strip_html('<ol reversed start="5"><li>Five</li><li>Four</li></ol>')
        == "5. Five\n4. Four"
    )
    assert (
        strip_html('<ol reversed><li>A</li><li value="10">B</li><li>C</li></ol>')
        == "3. A\n10. B\n9. C"
    )
    # Nested mixed lists preserve indentation without blank lines between items.
    assert (
        strip_html(
            "<ul>"
            "  <li>Outer 1"
            "    <ol>"
            "      <li>Inner A</li>"
            "      <li>Inner B</li>"
            "    </ol>"
            "  </li>"
            "  <li>Outer 2</li>"
            "</ul>"
        )
        == "• Outer 1\n  1. Inner A\n  2. Inner B\n• Outer 2"
    )
    # Nested list inside an empty outer item preserves the preceding paragraph break.
    assert (
        strip_html("<p>Intro</p><ul><li><ul><li>Nested only</li></ul></li></ul>")
        == "Intro\n\n  • Nested only"
    )
    # Unclosed ordered list and empty items finalize cleanly.
    assert strip_html("<ol><li></li><li>One<li>Two") == "1. One\n2. Two"
    # Orphan list items and unmatched closing list tags do not crash.
    assert strip_html("<li>Orphan 1</li><li>Orphan 2</li></ul>") == (
        "Orphan 1\n\nOrphan 2"
    )
    # Deeply nested lists are bounded at 32 levels (indent capped at 31 * 2 spaces).
    deep_html = "<ul>" * 35 + "<li>Deep</li>" + "</ul>" * 35
    assert strip_html(deep_html) == ("  " * 31) + "• Deep"


def test_strip_html_hardening_and_single_line() -> None:
    # Surviving raw <tag markup returns None rather than leaking HTML.
    assert strip_html("<p>Escaped &lt;script&gt;alert(1)&lt;/script&gt;</p>") is None
    assert strip_html("<p>Escaped &lt;div&gt;text&lt;/div&gt;</p>") is None
    assert strip_html("<p>Escaped &lt;/p&gt;</p>") is None
    assert strip_html("<p>Escaped &lt;!-- comment --&gt;</p>") is None
    assert strip_html("<p>Escaped &lt;?xml?&gt;</p>") is None

    # Public API preserves strip_html on both package root and models module.
    assert bom_weather_api.strip_html is strip_html
    assert bom_weather_api.models.strip_html is strip_html

    # AssertionError from HTMLParser is caught and returns None.
    with patch(
        "bom_weather_api._html._HtmlTextExtractor.feed",
        side_effect=AssertionError("malformed declaration"),
    ):
        assert strip_html("<p>Broken</p>") is None

    # single_line collapses multi-paragraph titles onto one line.
    assert (
        strip_html(
            "<p>Severe Thunderstorm Warning</p><p>for HEAVY RAINFALL</p>",
            single_line=True,
        )
        == "Severe Thunderstorm Warning for HEAVY RAINFALL"
    )
    assert strip_html("<p></p>", single_line=True) is None


def test_float_rejects_bad_values() -> None:
    assert _float(True) is None
    assert _float("nan") is None
    assert _float(float("nan")) is None
    assert _float(float("inf")) is None
    assert _float(float("-inf")) is None
    assert _float("inf") is None
    assert _float("-inf") is None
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


def test_merge_daily_extras_date_only_and_rejects_naive_timestamps() -> None:
    forecast = parse_precis(PRECIS, "X_PT001")
    merged = merge_daily_extras(
        forecast,
        daily={
            "meta": {"local_timezone": "Australia/Brisbane"},
            "fcst": {
                "daily": [
                    {
                        "date_utc": "2026-10-28",
                        "atm": {
                            "surf_air": {
                                "radiation": {
                                    "uv_clear_sky_max_code": 9.4,
                                    # Naive datetime and date-only strings must be rejected.
                                    "uv_period_start": "2026-10-28T08:00:00",
                                    "uv_period_end": "2026-10-28",
                                }
                            }
                        },
                    },
                    {
                        "date_utc": "2026-02-30",  # invalid calendar date skipped
                        "atm": {
                            "surf_air": {"radiation": {"uv_clear_sky_max_code": 5.0}}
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
                        "date_utc": " 2026-10-29 ",
                        "atm": {
                            "surf_air": {
                                "weather": {"locality_text": "Date-only local text."}
                            }
                        },
                    }
                ]
            },
        },
    )
    assert merged.days[0].date == date(2026, 10, 28)
    assert merged.days[0].uv_index == 9.4
    assert merged.days[0].uv_start is None
    assert merged.days[0].uv_end is None
    assert merged.days[1].date == date(2026, 10, 29)
    assert merged.days[1].extended_text == "Date-only local text."


def test_parsers_reject_naive_iso_datetimes() -> None:
    precis = parse_precis(
        b"""<product>
        <amoc>
          <issue-time-utc>2026-10-28T05:00:00</issue-time-utc>
          <next-routine-issue-time-utc>2026-10-28</next-routine-issue-time-utc>
        </amoc>
        <forecast><area aac="X_PT001" type="location">
          <forecast-period start-time-local="2026-10-28T05:00:00"/>
          <forecast-period start-time-local="2026-10-28"/>
          <forecast-period start-time-local="2026-10-29T00:00:00+10:00"/>
        </area></forecast></product>""",
        "X_PT001",
    )
    assert precis.issued_at is None
    assert precis.next_issue_at is None
    assert [day.date for day in precis.days] == [date(2026, 10, 29)]

    obs = parse_observation(
        b"""<product><observations>
        <station bom-id="1" description="One">
          <period time-utc="2026-10-28T01:40:00"><level>
            <element type="maximum_air_temperature" time-utc="2026-10-28">30.0</element>
          </level></period>
        </station></observations></product>""",
        "1",
    )
    assert obs is not None
    assert obs.observed_at is None
    assert obs.temp_max_at is None

    warnings = parse_warnings(
        {
            "warnings": [
                {
                    "id": "IDQ21013",
                    "issue_datetime_utc": "2026-12-15T04:10:21",
                    "expires_datetime_utc": "2026-12-16",
                }
            ]
        }
    )
    assert warnings[0].issued_at is None
    assert warnings[0].expires_at is None

    details = parse_warning_details(
        {
            "meta": {"issue_datetime_utc": "2026-12-15T04:10:21"},
            "warning": {
                "id": "IDQ21013",
                "expires_datetime_utc": "2026-12-16",
            },
        }
    )
    assert details.issued_at is None
    assert details.expires_at is None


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


@pytest.mark.parametrize(
    ("header_len", "record_len"),
    [(0, 31), (32, 31), (65535, 31), (193, 0), (192, 31), (193, 30)],
)
def test_dbf_invalid_record_boundaries(header_len: int, record_len: int) -> None:
    content = bytearray(_dbf([]))
    struct.pack_into("<HH", content, 8, header_len, record_len)
    with pytest.raises(BomParseError, match="Invalid DBF"):
        parse_locations(bytes(content))


@pytest.mark.parametrize("offset", [32 + 16, 192])
def test_dbf_zero_width_or_missing_terminator(offset: int) -> None:
    content = bytearray(_dbf([]))
    content[offset] = 0
    with pytest.raises(BomParseError, match="Invalid DBF"):
        parse_locations(bytes(content))


def test_dbf_excessive_record_count() -> None:
    content = bytearray(_dbf([b" 1QLD_PT001Bundaberg -27.5153.0"]))
    struct.pack_into("<I", content, 4, 0xFFFFFFFF)

    # Fail before an unbounded loop can stall the test suite.
    def bounded_range(stop: int) -> range:
        assert stop <= 1
        return range(stop)

    with patch("bom_weather_api.parsers.range", bounded_range, create=True):
        locations = parse_locations(bytes(content) + b"\x1a")
    assert [loc.aac for loc in locations] == ["QLD_PT001"]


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

    # No valid timezone yields empty days for UTC timestamps instead of guessing.
    no_tz = parse_astro(
        {
            "meta": {},
            "fcst": {"daily": [{"date_utc": "2026-12-15T14:00:00Z", "astro": {}}]},
        }
    )
    assert no_tz == AstroForecast(timezone=None, days={})

    # Date-only YYYY-MM-DD date_utc values match as local dates, while naive
    # sunrise/sunset timestamps are rejected.
    date_only = parse_astro(
        {
            "meta": {"local_timezone": "Australia/Brisbane"},
            "fcst": {
                "daily": [
                    {
                        "date_utc": "2026-12-16",
                        "astro": {
                            "sunrise_utc": "2026-12-15T18:47:13Z",
                            "sunset_utc": "2026-12-16T08:39:34",  # naive rejected
                        },
                    },
                    {
                        "date_utc": "2026-02-30",  # invalid calendar date skipped
                        "astro": {"sunrise_utc": "2026-02-28T18:00:00Z"},
                    },
                ]
            },
        }
    )
    assert date_only.days == {
        date(2026, 12, 16): AstroDay(
            date=date(2026, 12, 16),
            sunrise=datetime(2026, 12, 15, 18, 47, 13, tzinfo=UTC),
            sunset=None,
        )
    }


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


def test_parse_hourly_forecast_fixtures() -> None:
    astro = parse_astro(load_api_json("astro.json"))
    forecast = parse_hourly_forecast(
        load_api_json("1hourly.json"),
        load_api_json("3hourly.json"),
        astro,
    )
    assert forecast.issued_at == datetime(2026, 12, 15, 23, 50, 1, tzinfo=UTC)
    # 10 raw entries include 2 trailing empty hours on day 7 that are trimmed.
    assert len(forecast.hours) == 8
    assert [h.time for h in forecast.hours] == sorted(h.time for h in forecast.hours)

    first = forecast.hours[0]
    assert first == HourlyForecastPoint(
        time=datetime(2026, 12, 15, 23, 0, tzinfo=UTC),
        temperature=30.4,
        apparent_temperature=32.7,
        dew_point=20.2,
        humidity=55,
        wind_speed=7.6,
        wind_gust=14.8,
        wind_direction="NNW",
        wind_bearing=329.8,
        rain_chance=2,
        rain_amount_min=None,
        rain_amount_max=0.0,
        uv_index=8.1,
        icon_descriptor="mostly_sunny",
        is_night=False,
    )

    # 00:00Z moves into [00:00Z, 03:00Z) bucket and cleans float32 temp noise.
    second = forecast.hours[1]
    assert second.time == datetime(2026, 12, 16, 0, 0, tzinfo=UTC)
    assert second.temperature == 32.1
    assert second.humidity == 50
    assert second.icon_descriptor == "shower"
    assert second.rain_chance == 16
    assert second.rain_amount_min is None
    assert second.rain_amount_max == 0.0

    # 03:00Z matches rainy 3-hourly bucket (25% exceedance).
    third = forecast.hours[2]
    assert third.rain_chance == 34
    assert third.rain_amount_min is None
    assert third.rain_amount_max == 0.6
    assert third.icon_descriptor == "shower"

    # Sunset transition on 2026-12-16 (sunset 08:39:34Z).
    assert forecast.hours[3].time == datetime(2026, 12, 16, 8, 0, tzinfo=UTC)
    assert forecast.hours[3].uv_index == 0.1
    assert forecast.hours[3].is_night is False
    assert forecast.hours[4].time == datetime(2026, 12, 16, 9, 0, tzinfo=UTC)
    assert forecast.hours[4].uv_index == 0.0
    assert forecast.hours[4].is_night is True

    # Sunrise transition on 2026-12-17 (sunrise 18:47:36Z).
    assert forecast.hours[5].wind_bearing == 189.4
    assert forecast.hours[5].wind_direction == "S"
    assert forecast.hours[5].is_night is True
    assert forecast.hours[6].dew_point == 21.3
    assert forecast.hours[6].is_night is False

    # Day 7 populated hour matches day 6's [12:00Z, 15:00Z) bucket; UV absent.
    last = forecast.hours[7]
    assert last.time == datetime(2026, 12, 22, 14, 0, tzinfo=UTC)
    assert last.temperature == 22.2
    assert last.uv_index is None
    assert last.icon_descriptor == "mostly_sunny"
    assert last.is_night is True


def test_parse_hourly_forecast_168h_order_and_trimming() -> None:
    base = datetime(2026, 12, 16, 0, 0, tzinfo=UTC)
    later_hours = [
        {
            "time_utc": (base + timedelta(hours=i)).isoformat(),
            "atm": {"surf_air": {"temp_cel": 20.0}},
        }
        for i in range(84, 168)
    ] + [
        {
            "time_utc": (base + timedelta(hours=i)).isoformat(),
            "atm": {"surf_air": {"wind": {}, "radiation": {}}},
        }
        for i in range(168, 172)
    ]
    earlier_hours = [
        {
            "time_utc": (base + timedelta(hours=i)).isoformat(),
            "atm": {"surf_air": {"temp_cel": 25.0} if i != 10 else {}},
        }
        for i in range(84)
    ]
    # Day groups intentionally out of order.
    forecast = parse_hourly_forecast(
        {
            "meta": {"local_timezone": "Australia/Brisbane"},
            "fcst": [{"1hourly": later_hours}, {"1hourly": earlier_hours}],
        }
    )
    assert len(forecast.hours) == 168
    assert forecast.hours[0].time == base
    assert forecast.hours[-1].time == base + timedelta(hours=167)
    # Mid-series empty hour is kept while trailing empty hours are trimmed.
    assert forecast.hours[10].temperature is None

    # All-empty forecast trims cleanly to empty tuple.
    empty = parse_hourly_forecast(
        {
            "fcst": [
                {
                    "1hourly": [
                        {
                            "time_utc": "2026-12-16T00:00:00Z",
                            "atm": {"surf_air": {"wind": {}, "radiation": {}}},
                        }
                    ]
                }
            ]
        }
    )
    assert empty.hours == ()


def test_parse_hourly_forecast_3hourly_buckets_and_icons() -> None:
    hourly = {
        "meta": {"local_timezone": "Australia/Brisbane"},
        "fcst": [
            {
                "1hourly": [
                    {
                        "time_utc": "2026-12-16T00:00:00Z",
                        "atm": {"surf_air": {"temp_cel": 20.0}},
                    },
                    {
                        "time_utc": "2026-12-16T03:00:00Z",
                        "atm": {"surf_air": {"temp_cel": 21.0}},
                    },
                    {
                        "time_utc": "2026-12-16T06:00:00Z",
                        "atm": {"surf_air": {"temp_cel": 22.0}},
                    },
                    {
                        "time_utc": "2026-12-16T09:00:00Z",
                        "atm": {"surf_air": {"temp_cel": 23.0}},
                    },
                    {
                        "time_utc": "2026-12-16T12:00:00Z",
                        "atm": {"surf_air": {"temp_cel": 24.0}},
                    },
                ]
            }
        ],
    }
    three_hourly = {
        "fcst": [
            "not-a-dict",
            {"3hourly": "not-a-list"},
            {
                "3hourly": [
                    "not-a-dict",
                    {"start_time_utc": None, "end_time_utc": "2026-12-16T03:00:00Z"},
                    {
                        "start_time_utc": "2026-12-16T00:00:00",  # naive ignored
                        "end_time_utc": "2026-12-16T03:00:00Z",
                    },
                    {
                        "start_time_utc": "2026-12-16T03:00:00Z",  # start >= end
                        "end_time_utc": "2026-12-16T03:00:00Z",
                    },
                    {
                        "start_time_utc": "2026-12-16T03:00:00Z",
                        "end_time_utc": "2026-12-16T06:00:00Z",
                        "atm": {
                            "surf_air": {
                                "weather": {"icon_code": 8},
                                "precip": {
                                    "precip_any_probability_percent": 44.6,
                                    "exceeding_25percentchance_total_mm": 1.240001,
                                },
                            }
                        },
                    },
                    {
                        "start_time_utc": "2026-12-16T06:00:00Z",
                        "end_time_utc": "2026-12-16T09:00:00Z",
                        "atm": {"surf_air": {"weather": {"icon_code": 18}}},
                    },
                    {
                        "start_time_utc": "2026-12-16T09:00:00Z",
                        "end_time_utc": "2026-12-16T12:00:00Z",
                        "atm": {"surf_air": {"weather": {"icon_code": 19}}},
                    },
                ]
            },
        ]
    }
    forecast = parse_hourly_forecast(hourly, three_hourly)
    # 00:00Z precedes the first valid 3-hourly bucket -> no bucket fields.
    assert forecast.hours[0].icon_descriptor is None
    assert forecast.hours[0].rain_chance is None
    assert forecast.hours[0].rain_amount_max is None
    # 03:00Z -> icon 8 ("light_rain"), rounded chance and 25% exceedance.
    assert forecast.hours[1].icon_descriptor == "light_rain"
    assert forecast.hours[1].rain_chance == 45
    assert forecast.hours[1].rain_amount_min is None
    assert forecast.hours[1].rain_amount_max == 1.2
    # 06:00Z -> icon 18 ("heavy_shower"), 09:00Z -> icon 19 ("cyclone").
    assert forecast.hours[2].icon_descriptor == "heavy_shower"
    assert forecast.hours[3].icon_descriptor == "cyclone"
    # 12:00Z is at exclusive end_time_utc of last bucket -> no match.
    assert forecast.hours[4].icon_descriptor is None


def test_parse_hourly_forecast_is_night_edge_cases() -> None:
    sunrise = datetime(2026, 10, 4, 19, 26, tzinfo=UTC)
    sunset = datetime(2026, 10, 5, 8, 1, tzinfo=UTC)
    # Australia/Sydney switches to AEDT (UTC+11) on 2026-10-04.
    astro = AstroForecast(
        timezone="Australia/Sydney",
        days={
            date(2026, 10, 5): AstroDay(
                date=date(2026, 10, 5), sunrise=sunrise, sunset=sunset
            ),
            date(2026, 10, 6): AstroDay(
                date=date(2026, 10, 6), sunrise=None, sunset=sunset
            ),
            date(2026, 10, 7): AstroDay(
                date=date(2026, 10, 7),
                sunrise=datetime(2026, 10, 7, 8, 0, tzinfo=UTC),
                sunset=datetime(2026, 10, 7, 7, 0, tzinfo=UTC),  # inverted
            ),
            date(2026, 10, 8): AstroDay(
                date=date(2026, 10, 8),
                sunrise=datetime.fromisoformat("2026-10-07T19:20:00"),  # naive
                sunset=datetime(2026, 10, 8, 8, 5, tzinfo=UTC),
            ),
            date(2026, 10, 9): AstroDay(
                date=date(2026, 10, 9),
                sunrise=sunrise,  # wrong local date (2026-10-05 != 2026-10-09)
                sunset=sunset,
            ),
        },
    )
    hourly = {
        "meta": {"local_timezone": "Mars/Olympus"},  # falls back to fallback_timezone
        "fcst": [
            {
                "1hourly": [
                    {
                        "time_utc": "2026-10-04T19:26:00Z",  # exact sunrise -> False
                        "atm": {"surf_air": {"temp_cel": 18.0}},
                    },
                    {
                        "time_utc": "2026-10-05T08:01:00Z",  # exact sunset -> True
                        "atm": {"surf_air": {"temp_cel": 21.0}},
                    },
                    {
                        "time_utc": "2026-10-06T00:00:00Z",  # missing sunrise -> None
                        "atm": {"surf_air": {"temp_cel": 20.0}},
                    },
                    {
                        "time_utc": "2026-10-07T00:00:00Z",  # sunrise >= sunset -> None
                        "atm": {"surf_air": {"temp_cel": 20.0}},
                    },
                    {
                        "time_utc": "2026-10-08T00:00:00Z",  # naive sunrise -> None
                        "atm": {"surf_air": {"temp_cel": 20.0}},
                    },
                    {
                        "time_utc": "2026-10-09T00:00:00Z",  # mismatched date -> None
                        "atm": {"surf_air": {"temp_cel": 20.0}},
                    },
                    {
                        "time_utc": "2026-10-10T00:00:00Z",  # missing date -> None
                        "atm": {"surf_air": {"temp_cel": 20.0}},
                    },
                ]
            }
        ],
    }
    forecast = parse_hourly_forecast(
        hourly, astro=astro, fallback_timezone="Australia/Sydney"
    )
    assert [h.is_night for h in forecast.hours] == [
        False,
        True,
        None,
        None,
        None,
        None,
        None,
    ]

    # When no valid timezone is available anywhere, is_night remains None.
    no_tz = parse_hourly_forecast(
        {
            "meta": {"local_timezone": "Invalid/Zone"},
            "fcst": [
                {
                    "1hourly": [
                        {
                            "time_utc": "2026-10-05T00:00:00Z",
                            "atm": {"surf_air": {"temp_cel": 20.0}},
                        }
                    ]
                }
            ],
        },
        astro=AstroForecast(timezone=None, days=astro.days),
    )
    assert no_tz.hours[0].is_night is None


def test_parse_hourly_forecast_skips_invalid_entries() -> None:
    forecast = parse_hourly_forecast(
        {
            "fcst": [
                "not-a-dict",
                {"1hourly": "not-a-list"},
                {
                    "1hourly": [
                        "not-a-dict",
                        {"time_utc": None},
                        {"time_utc": "2026-12-16T00:00:00"},  # naive ignored
                        {
                            "time_utc": "2026-12-16T00:00:00Z",
                            "atm": {"surf_air": {"temp_cel": 25.0, "wind": None}},
                        },
                    ]
                },
            ]
        }
    )
    assert len(forecast.hours) == 1
    assert forecast.hours[0].wind_speed is None
    assert forecast.hours[0].wind_bearing is None
    assert forecast.hours[0].wind_direction is None


@pytest.mark.parametrize(
    ("raw_uv", "expected"),
    [
        (-0.5, None),
        (-1, None),
        (float("inf"), None),
        (float("nan"), None),
        (0.0, 0.0),
        (5.44, 5.4),
    ],
)
def test_parse_hourly_forecast_uv_guard(raw_uv: float, expected: float | None) -> None:
    forecast = parse_hourly_forecast(
        {
            "fcst": [
                {
                    "1hourly": [
                        {
                            "time_utc": "2026-12-16T00:00:00Z",
                            "atm": {
                                "surf_air": {
                                    "temp_cel": 25.0,
                                    "radiation": {"uv_clear_sky_code": raw_uv},
                                }
                            },
                        }
                    ]
                }
            ]
        }
    )
    assert forecast.hours[0].uv_index == expected


@pytest.mark.parametrize(
    ("hourly", "three_hourly"),
    [
        ({}, None),
        ({"fcst": None}, None),
        ({"fcst": {}}, None),
        ({"fcst": []}, {}),
        ({"fcst": []}, {"fcst": "not-a-list"}),
    ],
)
def test_parse_hourly_forecast_malformed(
    hourly: dict[str, object], three_hourly: dict[str, object] | None
) -> None:
    with pytest.raises(BomParseError):
        parse_hourly_forecast(hourly, three_hourly)


def test_parse_warnings_fixture() -> None:
    warnings = parse_warnings(load_api_json("warnings_list.json"))
    assert len(warnings) == 1
    warning = warnings[0]
    assert warning.id == "IDQ21013"
    assert warning.type == "heatwave_warning"
    assert warning.type_code == "WHW"
    assert warning.title == "Heatwave warning"
    assert warning.short_title == "Heatwave Warning"
    assert warning.state == "QLD"
    assert warning.group_type == "major"
    assert warning.phase == "alert"
    assert warning.issued_at == datetime(2026, 12, 15, 4, 10, 21, tzinfo=UTC)
    assert warning.expires_at == datetime(2026, 12, 16, 10, 10, 21, tzinfo=UTC)
    assert warning.message is None
    assert not warning.is_cancelled
    assert parse_warnings(load_api_json("warnings_empty.json")) == []


@pytest.mark.parametrize(
    ("code", "expected_type", "expected_type_code", "expected_short_title"),
    [
        ("WBU", "bushwalkers_weather_alert", "WBU", "Bushwalkers Weather Alert"),
        ("WCH", "coastal_hazard_warning", "WCH", "Coastal Hazard Warning"),
        ("WFW", "fire_weather_warning", "WFW", "Fire Weather Warning"),
        ("WFL", "flood_warning", "WFL", "Flood Warning"),
        ("WFT", "flood_watch", "WFT", "Flood Watch"),
        ("WFR", "frost_warning", "WFR", "Frost Warning"),
        ("WHS", "hazardous_surf_warning", "WHS", "Hazardous Surf Warning"),
        ("WHW", "heatwave_warning", "WHW", "Heatwave Warning"),
        ("WMS", "marine_wind_warning", "WMS", "Marine Wind Warning"),
        ("WOW", "ocean_wind_warning", "WOW", "Ocean Wind Warning"),
        ("WRW", "road_weather_alert", "WRW", "Road Weather Alert"),
        ("WST", "severe_thunderstorm_warning", "WST", "Severe Thunderstorm Warning"),
        ("STW", "severe_thunderstorm_warning", "STW", "Severe Thunderstorm Warning"),
        ("WSW", "severe_weather_warning", "WSW", "Severe Weather Warning"),
        ("SWW", "severe_weather_warning", "SWW", "Severe Weather Warning"),
        ("WSG", "sheep_graziers_warning", "WSG", "Sheep Graziers Warning"),
        ("WTC", "tropical_cyclone_warning", "WTC", "Tropical Cyclone Watch/Warning"),
        ("WTW", "tsunami_warning", "WTW", "Tsunami Warning"),
        ("whw", "heatwave_warning", "whw", "Heatwave Warning"),
        (" wtc ", "tropical_cyclone_warning", "wtc", "Tropical Cyclone Watch/Warning"),
        ("WCY", "WCY", "WCY", None),
        ("flood_warning", "flood_warning", None, "Flood Warning"),
        ("Flood_Warning", "flood_warning", None, "Flood Warning"),
        ("   ", None, None, None),
        (None, None, None, None),
    ],
)
def test_parse_warnings_type_mapping(
    code: str | None,
    expected_type: str | None,
    expected_type_code: str | None,
    expected_short_title: str | None,
) -> None:
    warnings = parse_warnings({"warnings": [{"id": "IDQ21013", "type": code}]})
    assert len(warnings) == 1
    assert warnings[0].type == expected_type
    assert warnings[0].type_code == expected_type_code
    assert warnings[0].short_title == expected_short_title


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
        ("SEV", "major"),
        ("min", "minor"),
        ("   ", None),
        (123, None),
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
                # Excluded: bare-string CAN severity code.
                {
                    "id": "IDQ21006",
                    "issue_type": "Update",
                    "severity_code": "CAN",
                },
                {
                    "id": "IDQ21007",
                    "issue_type": None,
                    "severity_code": " can ",
                },
                # Retained: mixed active + CAN partial district cancellation.
                {
                    "id": "IDQ21004",
                    "issue_type": "Update",
                    "severity_code": ["SEV", "CAN"],
                    "title": "<p>Heatwave &amp; Fire</p><p>for Southeast Coast</p>",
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
    assert warnings[0].title == "Heatwave & Fire for Southeast Coast"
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


def test_warning_models_defaults_and_immutability() -> None:
    observed_at = datetime(2026, 12, 15, 4, 0, tzinfo=UTC)
    river = RiverHeight(
        location="Brisbane River at City Gauge",
        height=2.45,
        tendency="rising",
        observed_at=observed_at,
    )
    assert river.location == "Brisbane River at City Gauge"
    assert river.height == 2.45
    assert river.tendency == "rising"
    assert river.observed_at == observed_at
    assert not hasattr(river, "__dict__")
    with pytest.raises(AttributeError):
        river.height = 3.0  # type: ignore[misc]

    minimal_river = RiverHeight(location="Mary River at Gympie", height=0.0)
    assert minimal_river.tendency is None
    assert minimal_river.observed_at is None

    image = WarningImage(
        id="IDQ21047",
        url="https://api.bom.gov.au/apikey/v1/products/IDQ21047",
    )
    assert image.id == "IDQ21047"
    assert image.url == "https://api.bom.gov.au/apikey/v1/products/IDQ21047"
    assert image.content_type == "image/png"
    assert not hasattr(image, "__dict__")
    with pytest.raises(AttributeError):
        image.id = "IDQ21048"  # type: ignore[misc]

    details = WarningDetails(id="IDQ21013")
    assert details.affected_areas is None
    assert details.safety_advice is None
    assert details.validity_period is None
    assert details.next_issue is None
    assert details.reference_links == ()
    assert details.river_heights == ()
    assert details.images == ()

    warning = WeatherWarning(id="IDQ21013")
    assert warning.details is None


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
    assert details.affected_areas == (
        "Severe heatwave warning for: Peninsula, Gulf Country, Channel Country, "
        "Darling Downs and Granite Belt and Southeast Coast"
    )
    assert "Central West" not in details.affected_areas
    assert details.safety_advice is not None
    assert details.safety_advice.startswith(
        "Severe heatwaves can be dangerous for many people"
    )
    assert "Safety Advice:" not in details.safety_advice
    assert details.safety_advice.endswith(
        "https://www.qld.gov.au/health/staying-healthy/environmental/heatsafe"
    )
    assert (
        details.validity_period
        == "Valid for Tuesday 15 December 2026 to Friday 18 December 2026"
    )
    assert (
        details.next_issue
        == "The next heatwave warning will be issued by 3:00pm EST on Wednesday 16 December 2026"
    )
    assert details.reference_links == (
        "https://www.qld.gov.au/health/staying-healthy/environmental/heatsafe",
    )
    assert details.river_heights == ()
    assert details.images == ()


def test_parse_warning_details_affected_areas_and_safety_advice() -> None:
    details = parse_warning_details(
        {
            "warning": {
                "id": "IDQ21050",
                "advice": "<p>Safety Advice: Stay indoors.</p>",
                "advice_contact": "For emergency assistance call SES on 132 500.",
                "instruction": "Stay indoors.",
                "validity_text": "<p>Valid until 6:00pm EST</p>",
                "next_issue": "<p>Next issue at 5:00pm EST</p>",
                "info": [
                    {
                        "phase": "CAN",
                        "for_text": "Cancel warning for:",
                        "area_summary": "Cancelled District",
                        "flood_status": "Cancelled flood status",
                        "prediction": "Cancelled prediction",
                    },
                    {
                        "phase": "REN",
                        "for_text": "Flood warning for:",
                        "area_summary": [
                            "Brisbane River",
                            None,
                            "Bremer River",
                            "Brisbane River",
                        ],
                        "flood_status": "<p>Minor flooding is occurring.</p>",
                        "prediction": "<p>Peak expected overnight.</p>",
                    },
                    {
                        "phase": "REN",
                        "for_text": "Same text",
                        "area_summary": "Same text",
                    },
                    {
                        "phase": "REN",
                        "for_text": "<p>Line one</p><p>Line two</p>",
                        "area_summary": ["<p>Area A</p><p>Area B</p>", "Area C"],
                    },
                ],
            }
        }
    )
    assert details.affected_areas == (
        "Flood warning for: Brisbane River, Bremer River\n"
        "Minor flooding is occurring.\n"
        "Peak expected overnight.\n\n"
        "Same text\n\n"
        "Line one\n\nLine two\n"
        "Area A\n\nArea B\nArea C"
    )
    assert "Cancelled" not in details.affected_areas
    assert details.safety_advice == (
        "Stay indoors.\n\nFor emergency assistance call SES on 132 500."
    )
    assert details.validity_period == "Valid until 6:00pm EST"
    assert details.next_issue == "Next issue at 5:00pm EST"

    # Standalone "Safety Advice:" heading strips to empty, keeping contact only.
    heading_only = parse_warning_details(
        {
            "warning": {
                "id": "IDQ21051",
                "advice": "<p>Safety Advice:</p>",
                "advice_contact": "Call 000 in emergencies.",
                "info": [],
            }
        }
    )
    assert heading_only.safety_advice == "Call 000 in emergencies."

    # Heading line without colon strips cleanly, while prose starting with
    # "Safety advice for..." is preserved verbatim.
    no_colon_heading = parse_warning_details(
        {
            "warning": {
                "id": "IDQ21052",
                "advice": "<p>SAFETY ADVICE</p><p>Keep clear of floodwater.</p>",
                "info": [],
            }
        }
    )
    assert no_colon_heading.safety_advice == "Keep clear of floodwater."

    prose_advice = parse_warning_details(
        {
            "warning": {
                "id": "IDQ21053",
                "advice": "<p>Safety advice for motorists is to slow down.</p>",
                "info": [],
            }
        }
    )
    assert prose_advice.safety_advice == "Safety advice for motorists is to slow down."


def test_parse_warning_details_reference_links() -> None:
    long_url = "https://example.com/" + "a" * 2048
    details = parse_warning_details(
        {
            "warning": {
                "id": "IDQ21060",
                "advice": (
                    '<p>Visit <a href="https://www.ses.qld.gov.au/flood">SES</a>, '
                    '<a name="top">top</a>, '
                    '<a href="http://insecure.example.com">HTTP</a>, '
                    '<a href="javascript:alert(1)">JS</a>, '
                    '<a href="https://localhost/internal">Local</a>, '
                    '<a href="https://user:pass@example.com/secret">Creds</a>, '
                    '<a href="https://example.com:8443/alt">Port</a>, '
                    '<a href="https://example.com:99999/bad">BadPort</a>, '
                    '<a href="https://example.com:443/ok">HTTPS443</a>, '
                    '<a href="https://example.com/a\\b">Backslash</a>, '
                    '<a href="https://example.com/a\x07b">Ctrl</a>, '
                    f'<a href="{long_url}">TooLong</a>.</p>'
                    '<template><a href="https://hidden.example.com/tpl">Hidden</a></template>'
                ),
                "instruction": (
                    "Check (https://example.com/guide.), [https://example.com/alert], "
                    "https://en.wikipedia.org/wiki/Flood_(Australia)., "
                    "https://www.ses.qld.gov.au/flood, and http://ignore.example.com/x."
                ),
                "validity_text": '<a href="https://broken.example.com">x</a> &lt;div&gt;',
                "info": [
                    {
                        "phase": "CAN",
                        "summary": "Cancelled link https://cancelled.example.com/old",
                    },
                    {
                        "phase": "REN",
                        "summary": "Live updates at https://www.bom.gov.au/qld/warnings/.",
                    },
                ],
            }
        }
    )
    assert details.reference_links == (
        "https://www.bom.gov.au/qld/warnings/",
        "https://www.ses.qld.gov.au/flood",
        "https://example.com:443/ok",
        "https://example.com/guide",
        "https://example.com/alert",
        "https://en.wikipedia.org/wiki/Flood_(Australia)",
    )

    # Cap at 32 deduplicated HTTPS links across hrefs and plain text.
    many_urls = " ".join(f"https://example.com/p/{i}" for i in range(40))
    capped = parse_warning_details(
        {
            "warning": {
                "id": "IDQ21061",
                "instruction": many_urls,
                "info": [],
            }
        }
    )
    assert len(capped.reference_links) == 32
    assert capped.reference_links[0] == "https://example.com/p/0"
    assert capped.reference_links[-1] == "https://example.com/p/31"


def test_parse_warning_details_reference_links_nested_and_oversized() -> None:
    details = parse_warning_details(
        {
            "warning": {
                "id": "IDQ21062",
                "info": [
                    {
                        "summary": (
                            "See [info (https://www.bom.gov.au/a)]. "
                            "Also [ref (https://www.bom.gov.au/b.).]. "
                            "Wiki [link (https://en.wikipedia.org/wiki/Flood_(Australia))]. "
                            "Bracketed https://example.com/path[1]. "
                            f"Many parens https://www.bom.gov.au/fast{')' * 500} "
                            f"Huge adversarial https://www.bom.gov.au/huge{')' * 50_000}"
                        ),
                    }
                ],
            }
        }
    )
    assert details.reference_links == (
        "https://www.bom.gov.au/a",
        "https://www.bom.gov.au/b",
        "https://en.wikipedia.org/wiki/Flood_(Australia)",
        "https://example.com/path[1]",
        "https://www.bom.gov.au/fast",
    )


def test_parse_warning_details_reference_links_hostname_and_scheme() -> None:
    label_64 = "a" * 64
    host_254 = f"{'a' * 63}.{'b' * 63}.{'c' * 63}.{'d' * 58}.com"
    host_253 = f"{'a' * 63}.{'b' * 63}.{'c' * 63}.{'d' * 57}.com"
    assert len(host_254) == 254
    assert len(host_253) == 253

    details = parse_warning_details(
        {
            "warning": {
                "id": "IDQ21063",
                "advice": (
                    '<p><a href="HTTPS://www.bom.gov.au/a">BoM</a> '
                    '<a href="https://127.0.0.1/status">IPv4</a> '
                    '<a href="https://example.123/a">NumTLD</a> '
                    '<a href="https://./a">Dot</a> '
                    '<a href="https://../a">DotDot</a> '
                    '<a href="https://.com/a">LeadDot</a> '
                    '<a href="https://a..b/a">EmptyLabel</a> '
                    '<a href="https://example.com./a">TrailDot</a> '
                    '<a href="https://-a.b/a">LeadHyphen</a> '
                    '<a href="https://a-.b/a">TrailHyphen</a> '
                    '<a href="https://a.-b/a">TldHyphen</a> '
                    f'<a href="https://{label_64}.com/a">LongLabel</a> '
                    f'<a href="https://{host_254}/a">LongHost</a> '
                    '<a href="https://[::1]/a">IPv6</a> '
                    f'<a href="https://{host_253}/ok">MaxHost</a> '
                    '<a href="https://a-1.b/ok">ShortValid</a></p>'
                ),
                "instruction": (
                    "Duplicate https://www.bom.gov.au/a and "
                    "Https://www.ses.qld.gov.au/Flood and "
                    "https://www.ses.qld.gov.au/Flood."
                ),
            }
        }
    )
    assert details.reference_links == (
        "https://www.bom.gov.au/a",
        f"https://{host_253}/ok",
        "https://a-1.b/ok",
        "https://www.ses.qld.gov.au/Flood",
    )


def test_parse_warning_details_river_heights() -> None:
    details = parse_warning_details(
        {
            "ref": {"product": {"number": "IDQ20829"}, "type": "WFL"},
            "warning": {
                "id": "IDQ20829",
                "title": "Flood Warning for the Brisbane River",
                "info": [
                    # Valid rising observation with aware timestamp & entity in name.
                    {
                        "phase": "REN",
                        "type": "WFL",
                        "area": [
                            {
                                "geocode": [
                                    {
                                        "type": "aac:river_basin",
                                        "code": "QLD_RC170",
                                        "name": "Brisbane River",
                                    },
                                    {
                                        "type": "aac:river_obs_site",
                                        "code": "QLD_RO001",
                                        "name": "  Brisbane River &amp; City   Gauge ",
                                    },
                                ]
                            }
                        ],
                        "river_site_obs": [
                            {
                                "height_m": "3.45",
                                "height_change_tendency": " Rising ",
                                "height_obs_datetime_utc": "2026-12-15T04:00:00Z",
                            }
                        ],
                    },
                    # Valid zero height, falling tendency, naive timestamp rejected.
                    {
                        "type": "wfl",
                        "area": [
                            {
                                "geocode": [
                                    {
                                        "type": "aac:river_obs_site",
                                        "name": "Bremer River at Ipswich",
                                    }
                                ]
                            }
                        ],
                        "river_site_obs": [
                            {
                                "height_m": 0,
                                "height_change_tendency": "FALLING",
                                "height_obs_datetime_utc": "2026-12-15T04:00:00",
                            }
                        ],
                    },
                    # Valid negative height, steady tendency, missing timestamp.
                    {
                        "type": "WFL",
                        "area": [
                            {
                                "geocode": [
                                    {
                                        "type": "aac:river_obs_site",
                                        "name": "Lockyer Creek at Gatton",
                                    }
                                ]
                            }
                        ],
                        "river_site_obs": [
                            {
                                "height_m": -0.25,
                                "height_change_tendency": "steady",
                            }
                        ],
                    },
                    # Valid height with unrecognised tendency -> tendency=None.
                    {
                        "type": "WFL",
                        "area": [
                            {
                                "geocode": [
                                    {
                                        "type": "aac:river_obs_site",
                                        "name": "Stanley River at Woodford",
                                    }
                                ]
                            }
                        ],
                        "river_site_obs": [
                            {
                                "height_m": 1.2,
                                "height_change_tendency": "peaking",
                            }
                        ],
                    },
                    # Skipped: cancelled section.
                    {
                        "phase": "CAN",
                        "type": "WFL",
                        "area": [
                            {
                                "geocode": [
                                    {
                                        "type": "aac:river_obs_site",
                                        "name": "Cancelled Gauge",
                                    }
                                ]
                            }
                        ],
                        "river_site_obs": [{"height_m": 4.0}],
                    },
                    # Skipped: non-WFL section type.
                    {
                        "type": "WHW",
                        "area": [
                            {
                                "geocode": [
                                    {
                                        "type": "aac:river_obs_site",
                                        "name": "Wrong Type Gauge",
                                    }
                                ]
                            }
                        ],
                        "river_site_obs": [{"height_m": 4.0}],
                    },
                    # Skipped: multiple river_site_obs rows.
                    {
                        "type": "WFL",
                        "area": [
                            {
                                "geocode": [
                                    {
                                        "type": "aac:river_obs_site",
                                        "name": "Two Rows Gauge",
                                    }
                                ]
                            }
                        ],
                        "river_site_obs": [{"height_m": 1.0}, {"height_m": 2.0}],
                    },
                    # Skipped: non-dict river_site_obs row.
                    {
                        "type": "WFL",
                        "area": [
                            {
                                "geocode": [
                                    {
                                        "type": "aac:river_obs_site",
                                        "name": "Bad Row Gauge",
                                    }
                                ]
                            }
                        ],
                        "river_site_obs": ["not-a-dict"],
                    },
                    # Skipped: multiple aac:river_obs_site geocodes.
                    {
                        "type": "WFL",
                        "area": [
                            {
                                "geocode": [
                                    {"type": "aac:river_obs_site", "name": "Site A"},
                                    {"type": "aac:river_obs_site", "name": "Site B"},
                                ]
                            }
                        ],
                        "river_site_obs": [{"height_m": 2.0}],
                    },
                    # Skipped: forecast site only (no river_obs_site).
                    {
                        "type": "WFL",
                        "area": [
                            {
                                "geocode": [
                                    {
                                        "type": "aac:river_fcst_site",
                                        "name": "Forecast Site",
                                    }
                                ]
                            }
                        ],
                        "river_site_obs": [{"height_m": 2.0}],
                    },
                    # Skipped: malformed area / geocode structures.
                    {
                        "type": "WFL",
                        "area": None,
                        "river_site_obs": [{"height_m": 2.0}],
                    },
                    {
                        "type": "WFL",
                        "area": ["not-a-dict"],
                        "river_site_obs": [{"height_m": 2.0}],
                    },
                    {
                        "type": "WFL",
                        "area": [{"geocode": "not-a-list"}],
                        "river_site_obs": [{"height_m": 2.0}],
                    },
                    {
                        "type": "WFL",
                        "area": [{"geocode": ["not-a-dict"]}],
                        "river_site_obs": [{"height_m": 2.0}],
                    },
                    # Skipped: invalid/non-finite heights and blank site name.
                    {
                        "type": "WFL",
                        "area": [
                            {
                                "geocode": [
                                    {"type": "aac:river_obs_site", "name": "NaN Gauge"}
                                ]
                            }
                        ],
                        "river_site_obs": [{"height_m": float("nan")}],
                    },
                    {
                        "type": "WFL",
                        "area": [
                            {
                                "geocode": [
                                    {"type": "aac:river_obs_site", "name": "Inf Gauge"}
                                ]
                            }
                        ],
                        "river_site_obs": [{"height_m": float("inf")}],
                    },
                    {
                        "type": "WFL",
                        "area": [
                            {
                                "geocode": [
                                    {"type": "aac:river_obs_site", "name": "Bool Gauge"}
                                ]
                            }
                        ],
                        "river_site_obs": [{"height_m": True}],
                    },
                    {
                        "type": "WFL",
                        "area": [
                            {"geocode": [{"type": "aac:river_obs_site", "name": "   "}]}
                        ],
                        "river_site_obs": [{"height_m": 1.5}],
                    },
                ],
            },
        }
    )
    assert details.river_heights == (
        RiverHeight(
            location="Brisbane River & City Gauge",
            height=3.45,
            tendency="rising",
            observed_at=datetime(2026, 12, 15, 4, 0, tzinfo=UTC),
        ),
        RiverHeight(
            location="Bremer River at Ipswich",
            height=0.0,
            tendency="falling",
            observed_at=None,
        ),
        RiverHeight(
            location="Lockyer Creek at Gatton",
            height=-0.25,
            tendency="steady",
            observed_at=None,
        ),
        RiverHeight(
            location="Stanley River at Woodford",
            height=1.2,
            tendency=None,
            observed_at=None,
        ),
    )


def test_parse_warning_details_images() -> None:
    payload = {
        "warning": {
            "id": "IDQ21047",
            "info": [
                {"phase": "CAN", "link_image": "/products/IDQ21000"},
                {"phase": "REN", "link_image": "/products/IDQ21047"},
                {"phase": "REN", "link_image": "/products/IDQ21047"},
                {"phase": "REN", "link_image": "/products/IDQ21048"},
                {"phase": "REN", "link_image": None},
                {"phase": "REN", "link_image": "/products/idq21049"},
                {"phase": "REN", "link_image": "/products/IDQ21049?foo=bar"},
                {"phase": "REN", "link_image": "/products/../IDQ21049"},
                {
                    "phase": "REN",
                    "link_image": "https://evil.example/products/IDQ21049",
                },
                {"phase": "REN", "link_image": "/products/IDQ2104"},
                {"phase": "REN", "link_image": " /products/IDQ21049 "},
            ],
        }
    }
    details = parse_warning_details(payload)
    assert details.images == (
        WarningImage(
            id="IDQ21047",
            url="https://api.bom.gov.au/apikey/v1/products/IDQ21047",
            content_type="image/png",
        ),
        WarningImage(
            id="IDQ21048",
            url="https://api.bom.gov.au/apikey/v1/products/IDQ21048",
            content_type="image/png",
        ),
    )

    custom = parse_warning_details(
        payload, api_base_url="https://proxy.example.com/bom/"
    )
    assert custom.images == (
        WarningImage(
            id="IDQ21047",
            url="https://proxy.example.com/bom/products/IDQ21047",
            content_type="image/png",
        ),
        WarningImage(
            id="IDQ21048",
            url="https://proxy.example.com/bom/products/IDQ21048",
            content_type="image/png",
        ),
    )

    # Cap at 8 distinct images per warning.
    many_images = parse_warning_details(
        {
            "warning": {
                "id": "IDQ21047",
                "info": [{"link_image": f"/products/IDQ2100{i}"} for i in range(10)],
            }
        }
    )
    assert len(many_images.images) == 8
    assert [img.id for img in many_images.images] == [f"IDQ2100{i}" for i in range(8)]


def test_parse_warning_details_sections_dedup_and_html_stripping() -> None:
    details = parse_warning_details(
        {
            "meta": {"issue_datetime_utc": "2026-12-15T04:10:21Z"},
            "warning": {
                "id": "IDQ21047",
                "title": (
                    "<p>Severe Thunderstorm Warning</p>"
                    "<p>for HEAVY RAINFALL</p>"
                    "<script>x()</script>"
                ),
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
                        "severity_code": ["CAN"],
                        "type": "WFL",
                        "summary": "<p>Cancelled by list severity https://cancelled.example.com/list</p>",
                        "situation": "<p>Cancelled situation</p>",
                        "area_summary": "Cancelled district",
                        "link_image": "/products/IDQ21099",
                        "area": [
                            {
                                "geocode": [
                                    {
                                        "type": "aac:river_obs_site",
                                        "name": "Cancelled List Gauge",
                                    }
                                ]
                            }
                        ],
                        "river_site_obs": [{"height_m": 5.0}],
                    },
                    {
                        "severity_code": ["SEV", "CAN"],
                        "summary": "<p>Partially cancelled stays active.</p>",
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
    assert details.title == "Severe Thunderstorm Warning for HEAVY RAINFALL"
    assert details.message == (
        "Partially cancelled stays active.\n\n"
        "Damaging winds likely.\n\n"
        "Storm moving east.\n\n"
        "Heavy rainfall possible."
    )
    assert details.affected_areas is None
    assert details.river_heights == ()
    assert details.images == ()
    assert details.reference_links == ()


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
    assert details.safety_advice == "Stay cool.\n\nVisit health website."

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
