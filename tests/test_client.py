"""Tests for BomClient."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from datetime import UTC, date, datetime
import re
from typing import Any
from unittest.mock import patch

import aiohttp
from aiointercept import aiointercept
import pytest

from bom_weather_api import (
    BomClient,
    BomConnectionError,
    BomNotFoundError,
    BomParseError,
    BomRateLimitError,
    BomResponseError,
    BomTimeoutError,
    Coordinate,
    ForecastLocation,
    WarningDetails,
    WarningImage,
    __version__,
)
from bom_weather_api.client import _read_bounded, _TtlCache
from bom_weather_api.const import (
    API_BASE_URL,
    ASTRO_CACHE_TTL,
    DEFAULT_USER_AGENT,
    PLACE_CACHE_TTL,
)
from bom_weather_api.parsers import merge_daily_extras

from .conftest import (
    FakeTransport,
    api_url,
    ftp_file,
    load_api_json,
)

BRISBANE = Coordinate(latitude=-27.4808, longitude=153.0389)


def _astro_url(coord: Coordinate) -> re.Pattern[str]:
    return api_url(f"/forecasts/astro/{coord.longitude:.6f}/{coord.latitude:.6f}")


def _brisbane_precis_dec2026() -> bytes:
    """Shift IDQ11295.xml dates to 2026-12-16..2026-12-22 to match API fixtures."""
    xml = ftp_file("IDQ11295.xml").decode("utf-8")
    for old, new in (
        ("2026-10-28", "2026-12-16"),
        ("2026-10-29", "2026-12-17"),
        ("2026-10-30", "2026-12-18"),
        ("2026-10-31", "2026-12-19"),
        ("2026-11-01", "2026-12-20"),
        ("2026-11-02", "2026-12-21"),
        ("2026-11-03", "2026-12-22"),
        ("2026-11-04", "2026-12-23"),
    ):
        xml = xml.replace(old, new)
    return xml.encode("utf-8")


async def _brisbane(client: BomClient) -> ForecastLocation:
    locations = await client.get_forecast_locations()
    return next(loc for loc in locations if loc.aac == "QLD_PT001")


async def test_get_forecast_locations(client: BomClient) -> None:
    locations = await client.get_forecast_locations()
    # TAS_PT014 is a fire-weather-only point (PRECIS_FLG=0) and is excluded.
    assert [loc.aac for loc in locations] == [
        "QLD_PT045",
        "QLD_PT001",
        "QLD_PT021",
        "NSW_PT027",
    ]
    brisbane = locations[1]
    assert brisbane.name == "Brisbane"
    assert brisbane.state == "QLD"
    assert brisbane.coordinate == BRISBANE
    assert brisbane.timezone == "Australia/Brisbane"
    assert brisbane.public_district == "QLD_PW015"
    assert brisbane.fire_district == "QLD_FW015"
    canberra = locations[3]
    assert canberra.state == "ACT"
    assert canberra.product_state == "NSW"


async def test_nearest(client: BomClient) -> None:
    locations = await client.get_forecast_locations()
    ranked = BomClient.nearest(
        Coordinate(latitude=-27.47, longitude=153.02), locations, limit=2
    )
    assert [(loc.name, distance) for loc, distance in ranked] == [
        ("Brisbane", 2.2),
        ("Boonah", 66.8),
    ]
    assert len(BomClient.nearest(BRISBANE, locations)) == 4


async def test_get_stations(client: BomClient, transport: FakeTransport) -> None:
    stations = await client.get_stations("qld")
    assert {s.id for s in stations} == {
        "040913",
        "040211",
        "040842",
        "041529",
        "250048",
        "040926",
    }
    brisbane = next(s for s in stations if s.id == "040913")
    assert brisbane.name == "Brisbane"
    assert brisbane.state == "QLD"
    assert brisbane.wmo_id == "94576"
    assert brisbane.coordinate == BRISBANE
    assert brisbane.observes == {"temperature", "humidity", "wind", "pressure", "rain"}
    # A portable fire-weather station and a navigation beacon report only part
    # of a full observation.
    by_id = {s.id: s for s in stations}
    assert by_id["250048"].observes == {"temperature", "humidity", "rain"}
    assert by_id["040926"].observes == {"wind"}
    assert transport.requests == ["/anon/gen/fwo/IDQ60920.xml"]


async def test_get_observation(client: BomClient) -> None:
    obs = await client.get_observation("QLD", "040913")
    assert obs.station_id == "040913"
    assert obs.station_name == "Brisbane"
    assert obs.observed_at == datetime(2026, 10, 28, 1, 40, tzinfo=UTC)
    assert obs.temperature == 28.6
    assert obs.apparent_temperature == 28.4
    assert obs.dew_point == 12.9
    assert obs.delta_t == 9.2
    assert obs.humidity == 38
    assert obs.pressure == 1015.7
    assert obs.wind_speed == 6.0
    assert obs.wind_direction == "WNW"
    assert obs.wind_bearing == 294.0
    assert obs.wind_gust == 13.0
    assert obs.wind_gust_max == 19.0
    assert obs.wind_gust_max_at == datetime(2026, 10, 28, 0, 0, tzinfo=UTC)
    assert obs.rain_since_9am == 0.0
    assert obs.rain_24h == 1.0
    assert obs.temp_max == 28.7
    assert obs.temp_max_at == datetime(2026, 10, 28, 1, 35, tzinfo=UTC)
    assert obs.temp_min == 20.5


async def test_get_observation_unknown_station(client: BomClient) -> None:
    with pytest.raises(BomNotFoundError):
        await client.get_observation("QLD", "999999")


async def test_unknown_state(client: BomClient) -> None:
    with pytest.raises(ValueError, match="Unknown state"):
        await client.get_stations("XX")


async def test_get_daily_forecast(
    client: BomClient, transport: FakeTransport, mock_api: aiointercept
) -> None:
    transport.files["/anon/gen/fwo/IDQ11295.xml"] = _brisbane_precis_dec2026()
    mock_api.get(
        api_url("/locations/places/details/place/bqld_pt001"),
        payload=load_api_json("place_details.json"),
    )
    mock_api.get(
        api_url("/forecasts/daily/689/350"),
        payload=load_api_json("daily.json"),
    )
    mock_api.get(
        api_url("/forecasts/texts"),
        payload=load_api_json("texts.json"),
    )
    mock_api.get(
        _astro_url(BRISBANE),
        payload=load_api_json("astro.json"),
    )
    forecast = await client.get_daily_forecast(await _brisbane(client))

    # FTP Précis metadata and base fields remain strictly authoritative.
    assert forecast.issued_at == datetime(2026, 12, 16, 1, 30, 41, tzinfo=UTC)
    assert forecast.next_issue_at == datetime(2026, 12, 16, 5, 10, tzinfo=UTC)
    assert forecast.now is None
    assert len(forecast.days) == 7

    today = forecast.days[0]
    assert today.date == date(2026, 12, 16)
    assert today.temp_max == 29.0
    assert today.temp_min is None
    assert today.icon_code == 11
    assert today.icon_descriptor == "shower"
    assert today.short_text == "Shower or two."
    assert today.rain_chance == 50
    assert today.rain_amount_min is None
    assert today.rain_amount_max is None
    assert today.rain_amount_range is None
    assert (
        today.extended_text
        == "Partly cloudy. Medium chance of showers, most likely in the afternoon and evening. The chance of a thunderstorm in the afternoon and evening. Light winds."
    )
    assert today.uv_index == 12.9
    assert today.uv_category == "extreme"
    assert today.uv_start == datetime(2026, 12, 15, 21, 20, tzinfo=UTC)
    assert today.uv_end == datetime(2026, 12, 16, 5, 50, tzinfo=UTC)
    assert today.fire_danger == "Moderate"
    assert today.sunrise == datetime(2026, 12, 15, 18, 47, 13, tzinfo=UTC)
    assert today.sunset == datetime(2026, 12, 16, 8, 39, 34, tzinfo=UTC)

    tomorrow = forecast.days[1]
    assert tomorrow.date == date(2026, 12, 17)
    assert tomorrow.temp_min == 17.0
    assert tomorrow.temp_max == 28.0
    assert tomorrow.uv_index == 12.4
    assert tomorrow.uv_category == "extreme"
    assert tomorrow.fire_danger == "Moderate"
    assert tomorrow.extended_text is not None
    assert tomorrow.sunrise == datetime(2026, 12, 16, 18, 47, 36, tzinfo=UTC)

    day4 = forecast.days[4]
    assert (day4.rain_amount_min, day4.rain_amount_max) == (0.0, 6.0)
    assert day4.uv_index is None
    assert day4.fire_danger is None


async def test_get_daily_forecast_query_params_and_cache(
    client: BomClient, transport: FakeTransport, mock_api: aiointercept
) -> None:
    transport.files["/anon/gen/fwo/IDQ11295.xml"] = _brisbane_precis_dec2026()
    place_mock = mock_api.get(
        api_url("/locations/places/details/place/bqld_pt001"),
        payload=load_api_json("place_details.json"),
    )
    daily_mock = mock_api.get(
        api_url("/forecasts/daily/689/350"),
        payload=load_api_json("daily.json"),
        repeat=True,
    )
    texts_mock = mock_api.get(
        api_url("/forecasts/texts"),
        payload=load_api_json("texts.json"),
        repeat=True,
    )
    astro_mock = mock_api.get(
        _astro_url(BRISBANE),
        payload=load_api_json("astro.json"),
    )
    location = await _brisbane(client)
    await client.get_daily_forecast(location)

    # Verify query params on daily and texts (Place Hierarchy excludes flood/tide).
    all_calls = [call for calls in mock_api.requests.values() for call in calls]
    daily_call = next(c for c in all_calls if "/forecasts/daily/689/350" in c.path)
    assert daily_call.kwargs["query"] == {"timezone": ["Australia/Brisbane"]}
    texts_call = next(c for c in all_calls if c.path.endswith("/forecasts/texts"))
    assert texts_call.kwargs["query"]["timezone"] == ["Australia/Brisbane"]
    aacs = texts_call.kwargs["query"]["aac"]
    assert "QLD_PT001" in aacs
    assert "QLD_FW015" in aacs
    assert "QLD_PW015" in aacs
    assert "QLD_FL057" not in aacs
    assert "QLD_TP138" not in aacs

    # Second call reuses 24h place cache and 15m astro cache.
    await client.get_daily_forecast(location)
    assert place_mock.call_count == 1
    assert astro_mock.call_count == 1
    assert daily_mock.call_count == 2
    assert texts_mock.call_count == 2


async def test_get_daily_forecast_extras_unavailable(
    client: BomClient, mock_api: aiointercept
) -> None:
    mock_api.get(
        api_url("/locations/places/details/place/bqld_pt001"),
        status=500,
    )
    mock_api.get(api_url("/forecasts/texts"), status=500)
    mock_api.get(
        _astro_url(BRISBANE),
        status=500,
    )
    with patch(
        "bom_weather_api.client.merge_daily_extras", wraps=merge_daily_extras
    ) as merge_spy:
        forecast = await client.get_daily_forecast(await _brisbane(client))
    assert merge_spy.call_count == 0
    assert len(forecast.days) == 7
    assert forecast.days[0].short_text == "Shower or two."
    assert forecast.days[0].extended_text is None
    assert forecast.days[0].uv_index is None
    assert forecast.days[0].sunrise is None
    assert forecast.now is None


@pytest.mark.parametrize("failing", ["daily", "texts", "astro"])
async def test_get_daily_forecast_partial_extras_degrade_independently(
    client: BomClient,
    transport: FakeTransport,
    mock_api: aiointercept,
    failing: str,
) -> None:
    transport.files["/anon/gen/fwo/IDQ11295.xml"] = _brisbane_precis_dec2026()
    mock_api.get(
        api_url("/locations/places/details/place/bqld_pt001"),
        payload=load_api_json("place_details.json"),
    )
    if failing == "daily":
        mock_api.get(api_url("/forecasts/daily/689/350"), status=503)
    else:
        mock_api.get(
            api_url("/forecasts/daily/689/350"), payload=load_api_json("daily.json")
        )
    if failing == "texts":
        mock_api.get(api_url("/forecasts/texts"), status=503)
    else:
        mock_api.get(api_url("/forecasts/texts"), payload=load_api_json("texts.json"))
    if failing == "astro":
        mock_api.get(
            _astro_url(BRISBANE),
            status=503,
        )
    else:
        mock_api.get(
            _astro_url(BRISBANE),
            payload=load_api_json("astro.json"),
        )

    with patch(
        "bom_weather_api.client.merge_daily_extras", wraps=merge_daily_extras
    ) as merge_spy:
        forecast = await client.get_daily_forecast(await _brisbane(client))
    assert merge_spy.call_count == 2
    today = forecast.days[0]
    assert today.short_text == "Shower or two."
    assert (today.uv_index is None) is (failing == "daily")
    assert (today.extended_text is None) is (failing == "texts")
    assert (today.sunrise is None) is (failing == "astro")


@pytest.mark.parametrize("malformed", ["daily", "texts"])
async def test_get_daily_forecast_malformed_extras_preserves_other_extras(
    client: BomClient,
    transport: FakeTransport,
    mock_api: aiointercept,
    malformed: str,
) -> None:
    transport.files["/anon/gen/fwo/IDQ11295.xml"] = _brisbane_precis_dec2026()
    mock_api.get(
        api_url("/locations/places/details/place/bqld_pt001"),
        payload=load_api_json("place_details.json"),
    )
    mock_api.get(
        api_url("/forecasts/daily/689/350"),
        payload={"fcst": "broken"}
        if malformed == "daily"
        else load_api_json("daily.json"),
    )
    mock_api.get(
        api_url("/forecasts/texts"),
        payload={"fcst": None} if malformed == "texts" else load_api_json("texts.json"),
    )
    mock_api.get(
        _astro_url(BRISBANE),
        payload=load_api_json("astro.json"),
    )
    # Minimal ForecastLocation without district AACs (as constructed by HA).
    minimal_location = ForecastLocation(
        aac="QLD_PT001",
        name="Brisbane",
        state="QLD",
        coordinate=BRISBANE,
        timezone="Australia/Brisbane",
    )
    forecast = await client.get_daily_forecast(minimal_location)
    today = forecast.days[0]
    assert (today.uv_index is None) is (malformed == "daily")
    assert (today.extended_text is None) is (malformed == "texts")
    assert today.sunrise == datetime(2026, 12, 15, 18, 47, 13, tzinfo=UTC)


async def test_get_daily_forecast_place_failure_keeps_texts_and_astro(
    client: BomClient, transport: FakeTransport, mock_api: aiointercept
) -> None:
    transport.files["/anon/gen/fwo/IDQ11295.xml"] = _brisbane_precis_dec2026()
    mock_api.get(
        api_url("/locations/places/details/place/bqld_pt001"),
        status=404,
        body="<html>Access blocked</html>",
        headers={"Content-Type": "text/html"},
    )
    texts_mock = mock_api.get(
        api_url("/forecasts/texts"), payload=load_api_json("texts.json")
    )
    mock_api.get(
        _astro_url(BRISBANE),
        payload=load_api_json("astro.json"),
    )
    forecast = await client.get_daily_forecast(await _brisbane(client))
    today = forecast.days[0]
    assert today.uv_index is None
    assert today.extended_text is not None
    assert today.fire_danger == "Moderate"
    assert today.sunrise == datetime(2026, 12, 15, 18, 47, 13, tzinfo=UTC)
    assert texts_mock.call_count == 1

    # When location has no timezone and place resolution fails, texts is skipped
    # while astro still merges.
    no_tz_location = ForecastLocation(
        aac="QLD_PT001", name="Brisbane", state="QLD", coordinate=BRISBANE
    )
    mock_api.get(
        api_url("/locations/places/details/place/bqld_pt001"),
        status=503,
    )
    forecast_no_tz = await client.get_daily_forecast(no_tz_location)
    assert forecast_no_tz.days[0].uv_index is None
    assert forecast_no_tz.days[0].extended_text is None
    assert forecast_no_tz.days[0].sunrise == datetime(
        2026, 12, 15, 18, 47, 13, tzinfo=UTC
    )


async def test_get_daily_forecast_without_extras(
    client: BomClient, mock_api: aiointercept
) -> None:
    forecast = await client.get_daily_forecast(await _brisbane(client), extras=False)
    assert forecast.days[0].temp_max == 29.0
    assert not mock_api.requests


async def test_get_daily_forecast_ftp_failure(
    client: BomClient, transport: FakeTransport, mock_api: aiointercept
) -> None:
    location = await _brisbane(client)
    transport.files["/anon/gen/fwo/IDQ11295.xml"] = BomConnectionError("down")
    mock_api.get(
        api_url("/locations/places/details/place/bqld_pt001"),
        status=500,
    )
    mock_api.get(api_url("/forecasts/texts"), status=500)
    mock_api.get(
        _astro_url(BRISBANE),
        status=500,
    )
    with pytest.raises(BomConnectionError):
        await client.get_daily_forecast(location)


async def test_get_daily_forecast_unexpected_error(
    client: BomClient, mock_api: aiointercept
) -> None:
    location = await _brisbane(client)
    with (
        patch.object(client, "_resolve_location", side_effect=RuntimeError("boom")),
        pytest.raises(RuntimeError, match="boom"),
    ):
        await client.get_daily_forecast(location)

    mock_api.get(
        api_url("/locations/places/details/place/bqld_pt001"),
        payload=load_api_json("place_details.json"),
    )
    with (
        patch.object(client, "_get_astro", side_effect=RuntimeError("astro boom")),
        pytest.raises(RuntimeError, match="astro boom"),
    ):
        await client.get_daily_forecast(location)


async def test_get_daily_forecast_location_missing(client: BomClient) -> None:
    location = ForecastLocation(
        aac="QLD_PT999", name="Nowhere", state="QLD", coordinate=BRISBANE
    )
    with pytest.raises(BomParseError, match="not found"):
        await client.get_daily_forecast(location, extras=False)


async def test_get_daily_forecast_state_validation_and_case(
    client: BomClient,
) -> None:
    bad_state = ForecastLocation(
        aac="XX_PT001", name="Unknown", state="XX", coordinate=BRISBANE
    )
    with pytest.raises(ValueError, match="Unknown state: XX"):
        await client.get_daily_forecast(bad_state, extras=False)

    lower_state = ForecastLocation(
        aac="qld_pt999", name="Lowercase", state="qld", coordinate=BRISBANE
    )
    with pytest.raises(BomParseError, match="Location qld_pt999 not found"):
        await client.get_daily_forecast(lower_state, extras=False)


async def test_get_daily_forecast_astro_uses_fallback_timezone(
    client: BomClient, transport: FakeTransport, mock_api: aiointercept
) -> None:
    transport.files["/anon/gen/fwo/IDQ11295.xml"] = _brisbane_precis_dec2026()
    mock_api.get(
        api_url("/locations/places/details/place/bqld_pt001"),
        payload=load_api_json("place_details.json"),
    )
    mock_api.get(
        api_url("/forecasts/daily/689/350"), payload=load_api_json("daily.json")
    )
    mock_api.get(api_url("/forecasts/texts"), payload=load_api_json("texts.json"))
    astro_no_tz = load_api_json("astro.json")
    astro_no_tz["meta"] = {}
    mock_api.get(_astro_url(BRISBANE), payload=astro_no_tz)
    forecast = await client.get_daily_forecast(await _brisbane(client))
    assert forecast.days[0].sunrise == datetime(2026, 12, 15, 18, 47, 13, tzinfo=UTC)
    assert forecast.days[0].sunset == datetime(2026, 12, 16, 8, 39, 34, tzinfo=UTC)


async def test_get_daily_forecast_date_only_date_utc(
    client: BomClient, transport: FakeTransport, mock_api: aiointercept
) -> None:
    transport.files["/anon/gen/fwo/IDQ11295.xml"] = _brisbane_precis_dec2026()
    mock_api.get(
        api_url("/locations/places/details/place/bqld_pt001"),
        payload=load_api_json("place_details.json"),
    )
    mock_api.get(
        api_url("/forecasts/daily/689/350"),
        payload={
            "meta": {"local_timezone": "Australia/Brisbane"},
            "fcst": {
                "daily": [
                    {
                        "date_utc": "2026-12-16",
                        "atm": {
                            "surf_air": {
                                "radiation": {
                                    "uv_clear_sky_max_code": 11.2,
                                    "uv_period_start": "2026-12-15T21:20:00Z",
                                    "uv_period_end": "2026-12-16T05:50:00Z",
                                }
                            }
                        },
                    }
                ]
            },
        },
    )
    mock_api.get(
        api_url("/forecasts/texts"),
        payload={
            "meta": {"local_timezone": "Australia/Brisbane"},
            "fcst": {
                "daily": [
                    {
                        "date_utc": "2026-12-16",
                        "atm": {
                            "surf_air": {
                                "weather": {"locality_text": "Date-only daily text."}
                            }
                        },
                    }
                ]
            },
        },
    )
    mock_api.get(
        _astro_url(BRISBANE),
        payload={
            "meta": {"local_timezone": "Australia/Brisbane"},
            "fcst": {
                "daily": [
                    {
                        "date_utc": "2026-12-16",
                        "astro": {
                            "sunrise_utc": "2026-12-15T18:47:13Z",
                            "sunset_utc": "2026-12-16T08:39:34Z",
                        },
                    }
                ]
            },
        },
    )

    forecast = await client.get_daily_forecast(await _brisbane(client))
    today = forecast.days[0]
    assert today.date == date(2026, 12, 16)
    assert today.uv_index == 11.2
    assert today.extended_text == "Date-only daily text."
    assert today.sunrise == datetime(2026, 12, 15, 18, 47, 13, tzinfo=UTC)
    assert today.sunset == datetime(2026, 12, 16, 8, 39, 34, tzinfo=UTC)


async def test_get_hourly_forecast(client: BomClient, mock_api: aiointercept) -> None:
    search_mock = mock_api.get(
        api_url("/locations/places/search"),
        payload=load_api_json("place_search.json"),
    )
    hourly_mock = mock_api.get(
        api_url("/forecasts/1hourly/689/350"),
        payload=load_api_json("1hourly.json"),
        repeat=True,
    )
    three_hourly_mock = mock_api.get(
        api_url("/forecasts/3hourly/689/350"),
        payload=load_api_json("3hourly.json"),
        repeat=True,
    )
    astro_mock = mock_api.get(
        _astro_url(BRISBANE),
        payload=load_api_json("astro.json"),
    )

    forecast = await client.get_hourly_forecast(BRISBANE)
    assert forecast.issued_at == datetime(2026, 12, 15, 23, 50, 1, tzinfo=UTC)
    assert len(forecast.hours) == 8
    first = forecast.hours[0]
    assert first.time == datetime(2026, 12, 15, 23, 0, tzinfo=UTC)
    assert first.temperature == 30.4
    assert first.apparent_temperature == 32.7
    assert first.dew_point == 20.2
    assert first.humidity == 55
    assert first.wind_speed == 7.6
    assert first.wind_gust == 14.8
    assert first.wind_direction == "NNW"
    assert first.wind_bearing == 329.8
    assert first.rain_chance == 2
    assert first.rain_amount_min is None
    assert first.rain_amount_max == 0.0
    assert first.uv_index == 8.1
    assert first.icon_descriptor == "mostly_sunny"
    assert first.is_night is False
    assert forecast.hours[2].rain_amount_max == 0.6
    assert any(hour.is_night for hour in forecast.hours)

    # Verify timezone query param passed to both 1hourly and 3hourly.
    for path in ("/forecasts/1hourly/689/350", "/forecasts/3hourly/689/350"):
        matching = [
            call
            for calls in mock_api.requests.values()
            for call in calls
            if call.path.endswith(path)
        ]
        assert matching[0].kwargs["query"]["timezone"] == ["Australia/Brisbane"]

    # Second call reuses cached place grid cell and cached astro forecast.
    await client.get_hourly_forecast(BRISBANE)
    assert search_mock.call_count == 1
    assert astro_mock.call_count == 1
    assert hourly_mock.call_count == 2
    assert three_hourly_mock.call_count == 2


async def test_get_hourly_forecast_astro_unavailable(
    client: BomClient, mock_api: aiointercept
) -> None:
    mock_api.get(
        api_url("/locations/places/search"),
        payload=load_api_json("place_search.json"),
    )
    mock_api.get(
        api_url("/forecasts/1hourly/689/350"),
        payload=load_api_json("1hourly.json"),
    )
    mock_api.get(
        api_url("/forecasts/3hourly/689/350"),
        payload=load_api_json("3hourly.json"),
    )
    mock_api.get(
        _astro_url(BRISBANE),
        status=503,
    )
    forecast = await client.get_hourly_forecast(BRISBANE)
    assert len(forecast.hours) == 8
    assert all(hour.is_night is None for hour in forecast.hours)


async def test_get_hourly_forecast_astro_uses_fallback_timezone(
    client: BomClient, mock_api: aiointercept
) -> None:
    mock_api.get(
        api_url("/locations/places/search"),
        payload=load_api_json("place_search.json"),
    )
    mock_api.get(
        api_url("/forecasts/1hourly/689/350"), payload=load_api_json("1hourly.json")
    )
    mock_api.get(
        api_url("/forecasts/3hourly/689/350"), payload=load_api_json("3hourly.json")
    )
    astro_no_tz = load_api_json("astro.json")
    astro_no_tz["meta"] = {}
    mock_api.get(_astro_url(BRISBANE), payload=astro_no_tz)
    forecast = await client.get_hourly_forecast(BRISBANE)
    assert forecast.hours[0].is_night is False
    assert any(hour.is_night for hour in forecast.hours)


@pytest.mark.parametrize(
    "failing_path",
    ["/forecasts/1hourly/689/350", "/forecasts/3hourly/689/350"],
)
async def test_get_hourly_forecast_endpoint_errors(
    client: BomClient, mock_api: aiointercept, failing_path: str
) -> None:
    mock_api.get(
        api_url("/locations/places/search"),
        payload=load_api_json("place_search.json"),
    )
    for path, fixture in (
        ("/forecasts/1hourly/689/350", "1hourly.json"),
        ("/forecasts/3hourly/689/350", "3hourly.json"),
    ):
        if path == failing_path:
            mock_api.get(api_url(path), status=503)
        else:
            mock_api.get(api_url(path), payload=load_api_json(fixture))
    mock_api.get(
        _astro_url(BRISBANE),
        payload=load_api_json("astro.json"),
    )
    with pytest.raises(BomResponseError):
        await client.get_hourly_forecast(BRISBANE)


async def test_get_hourly_forecast_astro_unexpected_error(
    client: BomClient, mock_api: aiointercept
) -> None:
    mock_api.get(
        api_url("/locations/places/search"),
        payload=load_api_json("place_search.json"),
    )
    mock_api.get(
        api_url("/forecasts/1hourly/689/350"),
        payload=load_api_json("1hourly.json"),
    )
    mock_api.get(
        api_url("/forecasts/3hourly/689/350"),
        payload=load_api_json("3hourly.json"),
    )
    with (
        patch.object(client, "_get_astro", side_effect=RuntimeError("boom")),
        pytest.raises(RuntimeError),
    ):
        await client.get_hourly_forecast(BRISBANE)


async def test_get_warnings(client: BomClient, mock_api: aiointercept) -> None:
    mock_api.get(api_url("/warnings/list"), payload=load_api_json("warnings_list.json"))
    # Truncates toward zero to 2 decimal places (ROUND_DOWN): 153.0251 -> 153.02, -27.4698 -> -27.46.
    warnings = await client.get_warnings(
        Coordinate(latitude=-27.4698, longitude=153.0251)
    )
    assert len(warnings) == 1
    warning = warnings[0]
    assert warning.id == "IDQ21013"
    assert warning.type == "heatwave_warning"
    assert warning.title == "Heatwave warning"
    assert warning.short_title == "Heatwave Warning"
    assert warning.state == "QLD"
    assert warning.group_type == "major"
    assert warning.phase == "alert"
    assert warning.issued_at == datetime(2026, 12, 15, 4, 10, 21, tzinfo=UTC)
    assert warning.expires_at == datetime(2026, 12, 16, 10, 10, 21, tzinfo=UTC)
    assert warning.message is None
    assert warning.details is None

    ((_, calls),) = mock_api.requests.items()
    assert calls[0].kwargs["query"] == {
        "area_type": ["coordinate"],
        "area_code": ["153.02,-27.46"],
    }


async def test_get_warnings_maps_all_families_and_short_title(
    client: BomClient, mock_api: aiointercept
) -> None:
    mock_api.get(
        api_url("/warnings/list"),
        payload={
            "warnings": [
                {"id": "IDQ21001", "type": "WTC", "issue_type": "Alert"},
                {"id": "IDQ21002", "type": "WTW", "issue_type": "Alert"},
                {"id": "IDQ21003", "type": "WFT", "issue_type": "Alert"},
                {"id": "IDQ21004", "type": "WHS", "issue_type": "Alert"},
                {"id": "IDQ21005", "type": "WFR", "issue_type": "Alert"},
                {"id": "IDQ21006", "type": "WCH", "issue_type": "Alert"},
                {"id": "IDQ21007", "type": "WRW", "issue_type": "Alert"},
                {"id": "IDQ21008", "type": "WBU", "issue_type": "Alert"},
                {"id": "IDQ21009", "type": "STW", "issue_type": "Alert"},
                {"id": "IDQ21010", "type": "WCY", "issue_type": "Alert"},
            ]
        },
    )
    warnings = await client.get_warnings(BRISBANE)
    assert [(w.type, w.short_title) for w in warnings] == [
        ("tropical_cyclone_warning", "Tropical Cyclone Watch/Warning"),
        ("tsunami_warning", "Tsunami Warning"),
        ("flood_watch", "Flood Watch"),
        ("hazardous_surf_warning", "Hazardous Surf Warning"),
        ("frost_warning", "Frost Warning"),
        ("coastal_hazard_warning", "Coastal Hazard Warning"),
        ("road_weather_alert", "Road Weather Alert"),
        ("bushwalkers_weather_alert", "Bushwalkers Weather Alert"),
        ("severe_thunderstorm_warning", "Severe Thunderstorm Warning"),
        ("WCY", None),
    ]


async def test_get_warnings_none(client: BomClient, mock_api: aiointercept) -> None:
    mock_api.get(
        api_url("/warnings/list"),
        payload=load_api_json("warnings_empty.json"),
    )
    assert await client.get_warnings(BRISBANE, details=True) == []
    ((_, calls),) = mock_api.requests.items()
    assert calls[0].kwargs["query"] == {
        "area_type": ["coordinate"],
        "area_code": ["153.03,-27.48"],
    }


async def test_get_warnings_with_details(
    client: BomClient, mock_api: aiointercept
) -> None:
    mock_api.get(
        api_url("/warnings/list"),
        payload={
            "warnings": [
                {
                    "id": "IDQ21013",
                    "type": "WHW",
                    "issue_type": "Alert",
                    "severity_code": ["SEV"],
                },
                {
                    "id": "IDN21013",
                    "type": "WHW",
                    "issue_type": "Update",
                    "severity_code": ["SEV", "CAN"],
                },
                {
                    "id": "IDQ99999",
                    "type": "WST",
                    "issue_type": "Update",
                    "severity_code": ["STD"],
                },
                {
                    "id": "IDQ21098",
                    "type": "WHW",
                    "issue_type": "Cancellation",
                    "severity_code": ["SEV"],
                },
                {
                    "id": "IDQ21099",
                    "type": "WHW",
                    "issue_type": "Update",
                    "severity_code": ["CAN"],
                },
            ]
        },
    )
    mock_api.get(
        api_url("/warnings/warning/IDQ21013"),
        payload=load_api_json("warning_detail.json"),
    )
    mock_api.get(
        api_url("/warnings/warning/IDN21013"),
        payload={
            "warning": {
                "id": "IDN21013",
                "title": "<p>Heatwave warning</p>",
                "advice": "<p>Stay cool.</p>",
                "info": [],
            }
        },
    )
    mock_api.get(
        api_url("/warnings/warning/IDQ99999"),
        status=404,
        body='{"errors":[{"code":"DMP-WARNING-ID-S0002"}]}',
        headers={"Content-Type": "application/json"},
    )
    warnings = await client.get_warnings(BRISBANE, details=True)
    assert [w.id for w in warnings] == ["IDQ21013", "IDN21013", "IDQ99999"]
    assert warnings[0].message is not None
    assert "Maximum temperatures in the mid thirties" in warnings[0].message
    assert "<" not in warnings[0].message
    assert warnings[0].details is not None
    assert warnings[0].details.message == warnings[0].message
    assert warnings[0].details.affected_areas is not None
    assert "Central West" not in warnings[0].details.affected_areas
    assert warnings[0].details.reference_links == (
        "https://www.qld.gov.au/health/staying-healthy/environmental/heatsafe",
    )
    assert warnings[1].message == "Stay cool."
    assert warnings[1].details is not None
    assert warnings[1].details.safety_advice == "Stay cool."
    assert warnings[1].group_type == "major"
    assert warnings[2].message is None
    assert warnings[2].details is None
    assert warnings[2].group_type == "minor"


async def test_get_warnings_details_revision_verification_and_custom_base_url(
    transport: FakeTransport, mock_api: aiointercept
) -> None:
    custom_base = "https://custom.bom.example/apikey/v1"
    mock_api.get(
        re.compile(rf"^{re.escape(custom_base)}/warnings/list(?:\?|$)"),
        payload={
            "warnings": [
                # Exact matching UTC revision (with graphic).
                {
                    "id": "IDQ21013",
                    "type": "WHW",
                    "issue_type": "Alert",
                    "issue_datetime_utc": "2026-12-15T04:10:21Z",
                },
                # Matching instant expressed with +10:00 offset.
                {
                    "id": "IDQ21014",
                    "type": "WST",
                    "issue_type": "Update",
                    "issue_datetime_utc": "2026-12-15T14:10:21+10:00",
                },
                # Stale CDN detail response (earlier issued_at than list).
                {
                    "id": "IDQ21015",
                    "type": "WFL",
                    "issue_type": "Update",
                    "issue_datetime_utc": "2026-12-15T06:00:00Z",
                },
                # Detail missing issued_at -> still attached.
                {
                    "id": "IDQ21016",
                    "type": "WFW",
                    "issue_type": "Alert",
                    "issue_datetime_utc": "2026-12-15T06:00:00Z",
                },
            ]
        },
    )
    mock_api.get(
        f"{custom_base}/warnings/warning/IDQ21013",
        payload=load_api_json("warning_detail.json"),
    )
    mock_api.get(
        f"{custom_base}/warnings/warning/IDQ21014",
        payload={
            "meta": {"issue_datetime_utc": "2026-12-15T04:10:21Z"},
            "warning": {
                "id": "IDQ21014",
                "title": "Severe Thunderstorm Warning",
                "info": [
                    {
                        "phase": "REN",
                        "summary": "Damaging winds.",
                        "link_image": "/products/IDQ21047",
                    }
                ],
            },
        },
    )
    mock_api.get(
        f"{custom_base}/warnings/warning/IDQ21015",
        payload={
            "meta": {"issue_datetime_utc": "2026-12-15T05:00:00Z"},
            "warning": {
                "id": "IDQ21015",
                "title": "Stale Flood Warning",
                "info": [{"phase": "REN", "summary": "Old summary."}],
            },
        },
    )
    mock_api.get(
        f"{custom_base}/warnings/warning/IDQ21016",
        payload={
            "warning": {
                "id": "IDQ21016",
                "title": "Fire Weather Warning",
                "info": [{"phase": "REN", "summary": "Extreme fire danger."}],
            },
        },
    )
    async with (
        aiohttp.ClientSession() as session,
        BomClient(
            session, transport=transport, api_base_url=f"{custom_base}/"
        ) as custom_client,
    ):
        warnings = await custom_client.get_warnings(BRISBANE, details=True)

    assert [w.id for w in warnings] == ["IDQ21013", "IDQ21014", "IDQ21015", "IDQ21016"]

    # Matching UTC revision attached.
    assert warnings[0].details is not None
    assert warnings[0].message == warnings[0].details.message

    # Matching offset-equivalent revision attached with custom base URL on image.
    assert warnings[1].message == "Damaging winds."
    assert warnings[1].details is not None
    assert warnings[1].details.images == (
        WarningImage(
            id="IDQ21047",
            url=f"{custom_base}/products/IDQ21047",
            content_type="image/png",
        ),
    )

    # Stale revision skipped: neither details nor message attached.
    assert warnings[2].message is None
    assert warnings[2].details is None

    # Detail without issued_at attached when list issued_at cannot be disproved.
    assert warnings[3].message == "Extreme fire danger."
    assert warnings[3].details is not None


async def test_get_warnings_details_unexpected_error(
    client: BomClient, mock_api: aiointercept
) -> None:
    mock_api.get(
        api_url("/warnings/list"),
        payload={"warnings": [{"id": "IDQ21013", "issue_type": "Alert"}]},
    )
    with (
        patch.object(client, "get_warning", side_effect=RuntimeError("boom")),
        pytest.raises(RuntimeError),
    ):
        await client.get_warnings(BRISBANE, details=True)


async def test_get_warnings_details_skips_invalid_upstream_id(
    client: BomClient, mock_api: aiointercept
) -> None:
    mock_api.get(
        api_url("/warnings/list"),
        payload={
            "warnings": [
                {"id": "IDQ21013", "type": "WHW", "issue_type": "Alert"},
                {"id": "QLD_RC170_IDQ20829", "type": "WFL", "issue_type": "Update"},
                {"id": "../evil", "type": "WST", "issue_type": "Alert"},
            ]
        },
    )
    valid_mock = mock_api.get(
        api_url("/warnings/warning/IDQ21013"),
        payload=load_api_json("warning_detail.json"),
    )
    warnings = await client.get_warnings(BRISBANE, details=True)
    assert [w.id for w in warnings] == ["IDQ21013", "QLD_RC170_IDQ20829", "../evil"]
    assert warnings[0].message is not None
    assert warnings[1].message is None
    assert warnings[2].message is None
    assert valid_mock.call_count == 1


async def test_get_warnings_details_bounds_concurrency(
    client: BomClient, mock_api: aiointercept
) -> None:
    ids = [f"IDQ2100{i}" for i in range(8)]
    mock_api.get(
        api_url("/warnings/list"),
        payload={"warnings": [{"id": wid, "issue_type": "Alert"} for wid in ids]},
    )
    in_flight = 0
    max_in_flight = 0

    async def fake_get_warning(warning_id: str) -> WarningDetails:
        nonlocal in_flight, max_in_flight
        in_flight += 1
        max_in_flight = max(max_in_flight, in_flight)
        try:
            await asyncio.sleep(0.01)
            return WarningDetails(id=warning_id, message=f"msg-{warning_id}")
        finally:
            in_flight -= 1

    with patch.object(client, "get_warning", side_effect=fake_get_warning):
        warnings = await client.get_warnings(BRISBANE, details=True)
    assert max_in_flight == 5
    assert [w.message for w in warnings] == [f"msg-{wid}" for wid in ids]


async def test_get_warnings_invalid_coordinate(
    client: BomClient, mock_api: aiointercept
) -> None:
    with pytest.raises(ValueError, match="Invalid coordinate"):
        await client.get_warnings(Coordinate(latitude=95.0, longitude=153.0))
    assert not mock_api.requests


async def test_get_warning(client: BomClient, mock_api: aiointercept) -> None:
    mock_api.get(
        api_url("/warnings/warning/IDQ21013"),
        payload=load_api_json("warning_detail.json"),
    )
    details = await client.get_warning("IDQ21013")
    assert details.id == "IDQ21013"
    assert details.title == "Heatwave warning"
    assert details.issued_at == datetime(2026, 12, 15, 4, 10, 21, tzinfo=UTC)
    assert details.expires_at == datetime(2026, 12, 16, 10, 10, 21, tzinfo=UTC)
    assert details.message is not None
    assert "Brisbane Metropolitan Area" in details.message


async def test_get_warning_propagates_custom_api_base_url_to_images(
    transport: FakeTransport, mock_api: aiointercept
) -> None:
    custom_base = "https://custom.bom.example/apikey/v1"
    mock_api.get(
        f"{custom_base}/warnings/warning/IDQ21047",
        payload={
            "warning": {
                "id": "IDQ21047",
                "title": "Severe Thunderstorm Warning",
                "info": [
                    {
                        "phase": "REN",
                        "summary": "Damaging winds.",
                        "link_image": "/products/IDQ21047",
                    }
                ],
            }
        },
    )
    async with (
        aiohttp.ClientSession() as session,
        BomClient(
            session, transport=transport, api_base_url=f"{custom_base}/"
        ) as custom_client,
    ):
        details = await custom_client.get_warning("IDQ21047")
    assert details.images == (
        WarningImage(
            id="IDQ21047",
            url=f"{custom_base}/products/IDQ21047",
            content_type="image/png",
        ),
    )


async def test_get_warning_errors(client: BomClient, mock_api: aiointercept) -> None:
    mock_api.get(api_url("/warnings/warning/IDQ21013"), payload={"warning": None})
    with pytest.raises(BomParseError):
        await client.get_warning("IDQ21013")

    mock_api.get(
        api_url("/warnings/warning/IDQ99999"),
        status=404,
        body='{"errors":[{"code":"DMP-WARNING-ID-S0002"}]}',
        headers={"Content-Type": "application/json"},
    )
    with pytest.raises(BomNotFoundError):
        await client.get_warning("IDQ99999")

    mock_api.get(
        api_url("/warnings/warning/IDQ99998"),
        status=404,
        body="<html>Access blocked</html>",
        headers={"Content-Type": "text/html"},
    )
    with pytest.raises(BomResponseError) as exc:
        await client.get_warning("IDQ99998")
    assert type(exc.value) is BomResponseError
    assert exc.value.status == 404


@pytest.mark.parametrize(
    "bad_id",
    [
        "",
        "x",
        "idq21013",
        "../evil",
        "IDQ21013/extra",
        "IDQ21013?foo=bar",
        "QLD_RC170_IDQ20829",
    ],
)
async def test_get_warning_rejects_invalid_product_id(
    client: BomClient, mock_api: aiointercept, bad_id: str
) -> None:
    with pytest.raises(ValueError, match="Invalid warning ID"):
        await client.get_warning(bad_id)
    assert not mock_api.requests


async def test_rate_limit(client: BomClient, mock_api: aiointercept) -> None:
    path = api_url("/warnings/list")
    mock_api.get(path, status=429, headers={"Retry-After": "120"})
    with pytest.raises(BomRateLimitError) as exc:
        await client.get_warnings(BRISBANE)
    assert exc.value.retry_after == 120
    assert exc.value.status == 429
    mock_api.get(path, status=429)
    with pytest.raises(BomRateLimitError) as exc:
        await client.get_warnings(BRISBANE)
    assert exc.value.retry_after is None


async def test_invalid_ftp_content(client: BomClient, transport: FakeTransport) -> None:
    transport.files["/anon/gen/fwo/IDQ60920.xml"] = b"<not xml"
    with pytest.raises(BomParseError):
        await client.get_stations("QLD")
    transport.files["/anon/home/adfd/spatial/IDM00013.dbf"] = b"\x03"
    with pytest.raises(BomParseError):
        await client.get_forecast_locations()


async def test_owned_session(transport: FakeTransport, mock_api: aiointercept) -> None:
    mock_api.get(
        api_url("/warnings/list"), payload=load_api_json("warnings_empty.json")
    )
    async with BomClient(transport=transport, user_agent="test-agent/1.0") as client:
        assert await client.get_warnings(BRISBANE) == []
        session = client._session
        assert session is not None
    assert session.closed
    ((_, calls),) = mock_api.requests.items()
    headers = calls[0].headers
    assert headers["User-Agent"] == "test-agent/1.0"
    assert headers["Accept"] == "application/json"
    assert "Origin" not in headers
    assert "Referer" not in headers


async def test_external_session_not_closed(transport: FakeTransport) -> None:
    async with aiohttp.ClientSession() as session:
        client = BomClient(session, transport=transport)
        await client.close()
        assert not session.closed


def test_default_transport() -> None:
    client = BomClient()
    assert type(client._transport).__name__ == "FtpTransport"


async def test_unexpected_response_shape(
    client: BomClient, mock_api: aiointercept
) -> None:
    """Parser failures on unexpected shapes surface as BomParseError."""
    mock_api.get(
        api_url("/locations/places/search"),
        payload=load_api_json("place_search.json"),
    )
    mock_api.get(api_url("/forecasts/1hourly/689/350"), payload={"fcst": []})
    mock_api.get(api_url("/forecasts/3hourly/689/350"), payload={"fcst": []})
    mock_api.get(
        _astro_url(BRISBANE),
        payload=load_api_json("astro.json"),
    )
    with (
        patch(
            "bom_weather_api.client.parse_hourly_forecast", side_effect=KeyError("time")
        ),
        pytest.raises(BomParseError, match="Unexpected response format"),
    ):
        await client.get_hourly_forecast(BRISBANE)


async def test_api_default_headers_and_custom_base_url(
    transport: FakeTransport, mock_api: aiointercept
) -> None:
    expected_ua = f"bom-weather-api/{__version__}"
    assert API_BASE_URL == "https://api.bom.gov.au/apikey/v1"
    assert expected_ua == DEFAULT_USER_AGENT
    assert "http" not in DEFAULT_USER_AGENT
    assert "+" not in DEFAULT_USER_AGENT

    mock_api.get(api_url("/ping"), payload={"ok": True})
    async with BomClient(transport=transport) as owned_client:
        result = await owned_client._api_get("/ping")
        assert result == {"ok": True}
        session = owned_client._session
        assert session is not None
    assert session.closed

    ((_, calls),) = mock_api.requests.items()
    headers = calls[0].headers
    assert headers["User-Agent"] == f"bom-weather-api/{__version__}"
    assert headers["Accept"] == "application/json"
    assert "Origin" not in headers
    assert "Referer" not in headers

    custom_base = "https://custom.bom.example/apikey/v1"
    mock_api.get(f"{custom_base}/ping", payload={"custom": True})
    async with (
        aiohttp.ClientSession() as session,
        BomClient(
            session, transport=transport, api_base_url=f"{custom_base}/"
        ) as custom_client,
    ):
        assert await custom_client._api_get("/ping") == {"custom": True}


@pytest.mark.parametrize(
    "content_type",
    ["application/json", "application/json; charset=utf-8", "application/problem+json"],
)
async def test_api_get_json_404_raises_not_found(
    client: BomClient, mock_api: aiointercept, content_type: str
) -> None:
    mock_api.get(
        api_url("/missing"),
        status=404,
        body='{"errors":[{"code":"DMP-E-S0003"}]}',
        headers={"Content-Type": content_type},
    )
    with pytest.raises(BomNotFoundError) as exc:
        await client._api_get("/missing")
    assert exc.value.status == 404


@pytest.mark.parametrize(
    ("body", "headers"),
    [
        ("<html><body>Access Denied</body></html>", {"Content-Type": "text/html"}),
        ("not found", {"Content-Type": "text/plain; charset=utf-8"}),
        ("", {"Content-Type": "application/octet-stream"}),
    ],
)
async def test_api_get_waf_non_json_404_raises_response_error(
    client: BomClient,
    mock_api: aiointercept,
    body: str,
    headers: dict[str, str],
) -> None:
    mock_api.get(api_url("/blocked"), status=404, body=body, headers=headers)
    with pytest.raises(BomResponseError) as exc:
        await client._api_get("/blocked")
    assert type(exc.value) is BomResponseError
    assert exc.value.status == 404


async def test_api_get_does_not_follow_redirects(
    client: BomClient, mock_api: aiointercept
) -> None:
    redirect_target = mock_api.get(api_url("/redirected"), payload={"ok": True})
    mock_api.get(
        api_url("/moved"),
        status=302,
        headers={"Location": f"{API_BASE_URL}/redirected"},
    )
    with pytest.raises(BomResponseError) as exc:
        await client._api_get("/moved")
    assert exc.value.status == 302
    assert redirect_target.call_count == 0


async def test_api_get_rate_limit(client: BomClient, mock_api: aiointercept) -> None:
    mock_api.get(api_url("/limited"), status=429, headers={"Retry-After": " 90 "})
    with pytest.raises(BomRateLimitError) as exc:
        await client._api_get("/limited")
    assert exc.value.status == 429
    assert exc.value.retry_after == 90

    mock_api.get(api_url("/limited"), status=429, headers={"Retry-After": "0"})
    with pytest.raises(BomRateLimitError) as exc:
        await client._api_get("/limited")
    assert exc.value.retry_after == 0

    for bad_value in ("bad", "-5", "Wed, 99 Oct 2026 07:28:00 GMT", "9" * 5000):
        mock_api.get(
            api_url("/limited"), status=429, headers={"Retry-After": bad_value}
        )
        with pytest.raises(BomRateLimitError) as exc:
            await client._api_get("/limited")
        assert exc.value.retry_after is None

    fixed_now = datetime(2026, 12, 16, 1, 0, 0, tzinfo=UTC).timestamp()
    with patch("bom_weather_api.client.time.time", return_value=fixed_now):
        # IMF-fixdate in the future.
        mock_api.get(
            api_url("/limited"),
            status=429,
            headers={"Retry-After": "Wed, 16 Dec 2026 01:02:30 GMT"},
        )
        with pytest.raises(BomRateLimitError) as exc:
            await client._api_get("/limited")
        assert exc.value.status == 429
        assert exc.value.retry_after == 150

        # ANSI C asctime() HTTP-date (naive -> treated as UTC per RFC 9110).
        mock_api.get(
            api_url("/limited"),
            status=429,
            headers={"Retry-After": "Wed Dec 16 01:01:00 2026"},
        )
        with pytest.raises(BomRateLimitError) as exc:
            await client._api_get("/limited")
        assert exc.value.retry_after == 60

        # Past HTTP-date clamps to 0.
        mock_api.get(
            api_url("/limited"),
            status=429,
            headers={"Retry-After": "Wed, 16 Dec 2026 00:55:00 GMT"},
        )
        with pytest.raises(BomRateLimitError) as exc:
            await client._api_get("/limited")
        assert exc.value.retry_after == 0


async def test_api_get_service_unavailable_retry_after(
    client: BomClient, mock_api: aiointercept
) -> None:
    path = api_url("/warnings/list")
    mock_api.get(path, status=503, headers={"Retry-After": "45"})
    with pytest.raises(BomResponseError) as exc:
        await client.get_warnings(BRISBANE)
    assert type(exc.value) is BomResponseError
    assert exc.value.status == 503
    assert exc.value.retry_after == 45

    fixed_now = datetime(2026, 12, 16, 1, 0, 0, tzinfo=UTC).timestamp()
    with patch("bom_weather_api.client.time.time", return_value=fixed_now):
        mock_api.get(
            path,
            status=503,
            headers={"Retry-After": "Wed, 16 Dec 2026 01:03:00 GMT"},
        )
        with pytest.raises(BomResponseError) as exc:
            await client.get_warnings(BRISBANE)
        assert type(exc.value) is BomResponseError
        assert exc.value.status == 503
        assert exc.value.retry_after == 180

        mock_api.get(
            path,
            status=503,
            headers={"Retry-After": "Wed, 16 Dec 2026 00:59:00 GMT"},
        )
        with pytest.raises(BomResponseError) as exc:
            await client.get_warnings(BRISBANE)
        assert exc.value.status == 503
        assert exc.value.retry_after == 0

    mock_api.get(path, status=503, headers={"Retry-After": "9" * 5000})
    with pytest.raises(BomResponseError) as exc:
        await client.get_warnings(BRISBANE)
    assert type(exc.value) is BomResponseError
    assert exc.value.status == 503
    assert exc.value.retry_after is None

    mock_api.get(path, status=503)
    with pytest.raises(BomResponseError) as exc:
        await client.get_warnings(BRISBANE)
    assert type(exc.value) is BomResponseError
    assert exc.value.status == 503
    assert exc.value.retry_after is None

    # Other 5xx statuses do not extract Retry-After.
    mock_api.get(path, status=500, headers={"Retry-After": "60"})
    with pytest.raises(BomResponseError) as exc:
        await client.get_warnings(BRISBANE)
    assert exc.value.status == 500
    assert exc.value.retry_after is None


@pytest.mark.parametrize(
    ("kwargs", "error"),
    [
        ({"status": 503}, BomResponseError),
        ({"status": 400}, BomResponseError),
        ({"exception": True}, BomConnectionError),
        ({"body": "<html>not json"}, BomParseError),
        ({"body": b"\xff\xfe"}, BomParseError),
        ({"body": '{"a": NaN}'}, BomParseError),
        ({"body": '{"a": Infinity}'}, BomParseError),
        ({"body": '{"a": -Infinity}'}, BomParseError),
        ({"payload": ["not", "an", "object"]}, BomParseError),
    ],
)
async def test_api_get_errors(
    client: BomClient,
    mock_api: aiointercept,
    kwargs: dict[str, Any],
    error: type[Exception],
) -> None:
    mock_api.get(api_url("/err"), **kwargs)
    with pytest.raises(error):
        await client._api_get("/err")


async def test_api_get_json_recursion_error(
    client: BomClient, mock_api: aiointercept
) -> None:
    mock_api.get(api_url("/deep"), body="{}")
    with (
        patch(
            "bom_weather_api.client.json.loads",
            side_effect=RecursionError("maximum recursion depth exceeded"),
        ),
        pytest.raises(BomParseError, match="Invalid JSON"),
    ):
        await client._api_get("/deep")


async def test_api_get_timeout(client: BomClient) -> None:
    with (
        patch.object(aiohttp.ClientSession, "get", side_effect=TimeoutError),
        pytest.raises(BomTimeoutError),
    ):
        await client._api_get("/slow")


async def test_api_get_response_size_limit(
    client: BomClient, mock_api: aiointercept
) -> None:
    body = "{" + "a" * 200 + "}"
    mock_api.get(
        api_url("/huge"),
        body=body,
        headers={"Content-Length": str(len(body))},
    )
    with (
        patch("bom_weather_api.client.MAX_API_RESPONSE_BYTES", 64),
        pytest.raises(BomParseError, match="Response too large"),
    ):
        await client._api_get("/huge")


async def test_read_bounded_streaming_and_zero_copy() -> None:
    class FakeContent:
        def __init__(self, chunks: list[bytes]) -> None:
            self._chunks = chunks
            self.consumed = 0

        async def iter_chunked(self, _size: int) -> AsyncIterator[bytes]:
            for chunk in self._chunks:
                self.consumed += 1
                yield chunk

    class FakeResponse:
        def __init__(self, chunks: list[bytes], content_length: int | None) -> None:
            self.content = FakeContent(chunks)
            self.content_length = content_length

    # Content-Length fast-fail never consumes response stream.
    too_large_header = FakeResponse([b"{}"], content_length=100)
    with pytest.raises(BomParseError, match="Response too large"):
        await _read_bounded(too_large_header, 64, "/huge")  # type: ignore[arg-type]
    assert too_large_header.content.consumed == 0

    # Chunked/unknown Content-Length stops before exceeding max_bytes.
    streaming_overflow = FakeResponse([b"a" * 40, b"b" * 30, b"c" * 10], None)
    with pytest.raises(BomParseError, match="Response too large"):
        await _read_bounded(streaming_overflow, 64, "/stream")  # type: ignore[arg-type]
    assert streaming_overflow.content.consumed == 2

    # Valid response returns bytearray without extra copy.
    ok_response = FakeResponse([b'{"ok":', b" true}"], content_length=12)
    raw = await _read_bounded(ok_response, 64, "/ok")  # type: ignore[arg-type]
    assert isinstance(raw, bytearray)
    assert raw == bytearray(b'{"ok": true}')


async def test_api_get_repeated_query_params(
    client: BomClient, mock_api: aiointercept
) -> None:
    mock_api.get(api_url("/forecasts/texts"), payload={"fcst": {}})
    result = await client._api_get(
        "/forecasts/texts",
        params=[
            ("aac", "QLD_PT001"),
            ("aac", "QLD_FW015"),
            ("timezone", "Australia/Brisbane"),
        ],
    )
    assert result == {"fcst": {}}
    ((_, calls),) = mock_api.requests.items()
    assert calls[0].kwargs["query"] == {
        "aac": ["QLD_PT001", "QLD_FW015"],
        "timezone": ["Australia/Brisbane"],
    }


async def test_resolve_location_and_24h_cache(
    client: BomClient, mock_api: aiointercept
) -> None:
    location = await _brisbane(client)
    details_mock = mock_api.get(
        api_url("/locations/places/details/place/bqld_pt001"),
        payload=load_api_json("place_details.json"),
        repeat=True,
    )
    now = 1_000.0
    with patch("bom_weather_api.client.time.monotonic", side_effect=lambda: now):
        grid = await client._resolve_location(location)
        assert (grid.x, grid.y) == (689, 350)
        assert grid.timezone == "Australia/Brisbane"
        assert "QLD_PT001" in grid.hierarchy_aacs
        assert "QLD_FW015" in grid.hierarchy_aacs
        assert details_mock.call_count == 1

        # Cached by AAC and warmed in the coordinate cache within 24 hours.
        now += PLACE_CACHE_TTL - 1
        assert await client._resolve_location(location) == grid
        assert await client._resolve_coordinate(location.coordinate) == grid
        assert details_mock.call_count == 1

        # Expires at 24h monotonic TTL.
        now += 1
        assert await client._resolve_location(location) == grid
        assert details_mock.call_count == 2


async def test_resolve_location_falls_back_to_coordinate_search_on_json_404(
    client: BomClient, mock_api: aiointercept
) -> None:
    location = ForecastLocation(
        aac="QLD_PT999",
        name="Fallback Town",
        state="QLD",
        coordinate=BRISBANE,
    )
    details_mock = mock_api.get(
        api_url("/locations/places/details/place/bqld_pt999"),
        status=404,
        body='{"errors":[{"code":"DMP-E-S0003"}]}',
        headers={"Content-Type": "application/json"},
    )
    search_mock = mock_api.get(
        api_url("/locations/places/search"),
        payload=load_api_json("place_search.json"),
    )
    grid = await client._resolve_location(location)
    assert (grid.x, grid.y) == (689, 350)
    assert grid.timezone == "Australia/Brisbane"
    assert details_mock.call_count == 1
    assert search_mock.call_count == 1

    # Verify double-quoted "lon,lat" coordinate parameter.
    search_calls = [
        call
        for calls in mock_api.requests.values()
        for call in calls
        if call.path.endswith("/locations/places/search")
    ]
    assert search_calls[0].kwargs["query"]["coordinate"] == [
        f'"{BRISBANE.longitude},{BRISBANE.latitude}"'
    ]

    # Subsequent call hits AAC cache without another HTTP request.
    assert await client._resolve_location(location) == grid
    assert details_mock.call_count == 1
    assert search_mock.call_count == 1


async def test_resolve_location_does_not_fallback_on_waf_html_404(
    client: BomClient, mock_api: aiointercept
) -> None:
    location = await _brisbane(client)
    mock_api.get(
        api_url("/locations/places/details/place/bqld_pt001"),
        status=404,
        body="<html>Access blocked</html>",
        headers={"Content-Type": "text/html"},
    )
    search_mock = mock_api.get(
        api_url("/locations/places/search"),
        payload=load_api_json("place_search.json"),
    )
    with pytest.raises(BomResponseError) as exc:
        await client._resolve_location(location)
    assert type(exc.value) is BomResponseError
    assert exc.value.status == 404
    assert search_mock.call_count == 0


@pytest.mark.parametrize("bad_aac", ["", "../evil", "QLD/PT001", "QLD PT001", "A" * 33])
async def test_resolve_location_rejects_invalid_aac(
    client: BomClient, bad_aac: str
) -> None:
    location = ForecastLocation(
        aac=bad_aac, name="Bad", state="QLD", coordinate=BRISBANE
    )
    with pytest.raises(ValueError, match="Invalid AAC"):
        await client._resolve_location(location)


async def test_resolve_coordinate_single_request_and_3dp_cache(
    client: BomClient, mock_api: aiointercept
) -> None:
    search_mock = mock_api.get(
        api_url("/locations/places/search"),
        payload=load_api_json("place_search.json"),
        repeat=True,
    )
    first = Coordinate(latitude=-27.48081, longitude=153.03891)
    nearby = Coordinate(latitude=-27.48084, longitude=153.03894)
    now = 2_000.0
    with patch("bom_weather_api.client.time.monotonic", side_effect=lambda: now):
        grid = await client._resolve_coordinate(first)
        assert (grid.x, grid.y) == (689, 350)
        assert search_mock.call_count == 1

        # Rounds to the same 3 d.p. coordinate -> cache hit.
        assert await client._resolve_coordinate(nearby) == grid
        assert search_mock.call_count == 1

        # Expires after 24 hours.
        now += PLACE_CACHE_TTL
        assert await client._resolve_coordinate(nearby) == grid
        assert search_mock.call_count == 2


@pytest.mark.parametrize(
    ("latitude", "longitude"),
    [
        (float("nan"), 153.0),
        (-27.0, float("inf")),
        (91.0, 153.0),
        (-27.0, -181.0),
    ],
)
async def test_coordinate_validation(
    client: BomClient, latitude: float, longitude: float
) -> None:
    bad = Coordinate(latitude=latitude, longitude=longitude)
    with pytest.raises(ValueError, match="Invalid coordinate"):
        await client._resolve_coordinate(bad)


async def test_get_astro_and_15m_cache(
    client: BomClient, mock_api: aiointercept
) -> None:
    astro_mock = mock_api.get(
        _astro_url(BRISBANE),
        payload=load_api_json("astro.json"),
        repeat=True,
    )
    now = 5_000.0
    with patch("bom_weather_api.client.time.monotonic", side_effect=lambda: now):
        astro = await client._get_astro(BRISBANE)
        assert astro.timezone == "Australia/Brisbane"
        assert date(2026, 12, 16) in astro.days
        assert astro_mock.call_count == 1

        # Nearby coordinate rounding to same 3 d.p. hits 15m cache.
        now += ASTRO_CACHE_TTL - 1
        nearby = Coordinate(latitude=-27.48084, longitude=153.03894)
        assert await client._get_astro(nearby) == astro
        assert astro_mock.call_count == 1

        # Expires at 15 minutes.
        now += 1
        astro_nearby_mock = mock_api.get(
            _astro_url(nearby),
            payload=load_api_json("astro.json"),
        )
        assert await client._get_astro(nearby) == astro
        assert astro_nearby_mock.call_count == 1

    # Formats small coordinates cleanly without scientific notation.
    sci_coord = Coordinate(latitude=1e-05, longitude=153.0)
    sci_mock = mock_api.get(
        api_url("/forecasts/astro/153.000000/0.000010"),
        payload=load_api_json("astro.json"),
    )
    await client._get_astro(sci_coord)
    assert sci_mock.call_count == 1


def test_ttl_cache_bounds_entries() -> None:
    now = 100.0
    cache: _TtlCache[str, int] = _TtlCache(ttl=60.0, max_entries=2)
    with patch("bom_weather_api.client.time.monotonic", side_effect=lambda: now):
        cache.set("a", 1)
        now += 10.0
        cache.set("b", 2)
        now += 10.0
        # Refreshing existing key moves it to the back (newest expiry).
        cache.set("a", 10)
        assert cache.get("a") == 10
        assert cache.get("b") == 2
        # Exceeding max_entries evicts oldest live entry ("b"), keeping refreshed "a".
        now += 10.0
        cache.set("c", 3)
        assert cache.get("b") is None
        assert cache.get("a") == 10
        assert cache.get("c") == 3

        # At capacity with one expired entry at front: purges expired, keeps live "c".
        now = 185.0  # "a" expired at 180.0; "c" expires at 190.0 (live)
        cache.set("d", 4)
        assert cache.get("a") is None
        assert cache.get("c") == 3
        assert cache.get("d") == 4

        # At capacity with all entries expired: purges all expired entries cleanly.
        now = 300.0
        cache.set("e", 5)
        assert cache.get("c") is None
        assert cache.get("d") is None
        assert cache.get("e") == 5
