"""Constants for the Bureau of Meteorology API client."""

from __future__ import annotations

from typing import Final

from ._version import __version__

# Official anonymous FTP products ("free to access and are not for commercial
# use", see https://www.bom.gov.au/catalogue/data-feeds.shtml).
FTP_HOST: Final = "ftp.bom.gov.au"
FTP_FORECAST_DIR: Final = "/anon/gen/fwo"
FTP_LOCATIONS_PATH: Final = "/anon/home/adfd/spatial/IDM00013.dbf"

# Undocumented JSON API that backs the BoM website (hourly forecasts, warnings,
# and daily forecast extras).
API_BASE_URL: Final = "https://api.bom.gov.au/apikey/v1"

DEFAULT_TIMEOUT: Final = 30.0
DEFAULT_USER_AGENT: Final = f"bom-weather-api/{__version__}"

# In-memory monotonic cache TTLs (seconds) and bounded API response limit.
PLACE_CACHE_TTL: Final = 24 * 60 * 60
ASTRO_CACHE_TTL: Final = 15 * 60
MAX_API_RESPONSE_BYTES: Final = 2 * 1024 * 1024
MAX_FTP_RESPONSE_BYTES: Final = 16 * 1024 * 1024

# AAC prefix -> state product identifier prefix. ACT locations use NSW codes.
STATE_PREFIXES: Final[dict[str, str]] = {
    "NSW": "N",
    "VIC": "V",
    "QLD": "Q",
    "SA": "S",
    "WA": "W",
    "TAS": "T",
    "NT": "D",
}

# Town (précis) forecast product for each state.
PRECIS_PRODUCTS: Final[dict[str, str]] = {
    "NSW": "IDN11060",
    "VIC": "IDV10753",
    "QLD": "IDQ11295",
    "SA": "IDS10044",
    "WA": "IDW14199",
    "TAS": "IDT16710",
    "NT": "IDD10207",
}

# Official icon codes used by the BoM, mapped to canonical descriptor names.
ICON_DESCRIPTORS: Final[dict[int, str]] = {
    1: "sunny",
    2: "clear",
    3: "mostly_sunny",
    4: "cloudy",
    6: "hazy",
    8: "light_rain",
    9: "windy",
    10: "fog",
    11: "shower",
    12: "rain",
    13: "dusty",
    14: "frost",
    15: "snow",
    16: "storm",
    17: "light_shower",
    18: "heavy_shower",
    19: "cyclone",
}

COMPASS_POINTS: Final[tuple[str, ...]] = (
    "N",
    "NNE",
    "NE",
    "ENE",
    "E",
    "ESE",
    "SE",
    "SSE",
    "S",
    "SSW",
    "SW",
    "WSW",
    "W",
    "WNW",
    "NW",
    "NNW",
)

# All 16 official BoM Warning Family codes (plus aliases STW/SWW) mapped to
# canonical snake_case names.
WARNING_TYPES: Final[dict[str, str]] = {
    "WBU": "bushwalkers_weather_alert",
    "WCH": "coastal_hazard_warning",
    "WFW": "fire_weather_warning",
    "WFL": "flood_warning",
    "WFT": "flood_watch",
    "WFR": "frost_warning",
    "WHS": "hazardous_surf_warning",
    "WHW": "heatwave_warning",
    "WMS": "marine_wind_warning",
    "WOW": "ocean_wind_warning",
    "WRW": "road_weather_alert",
    "WST": "severe_thunderstorm_warning",
    "STW": "severe_thunderstorm_warning",
    "WSW": "severe_weather_warning",
    "SWW": "severe_weather_warning",
    "WSG": "sheep_graziers_warning",
    "WTC": "tropical_cyclone_warning",
    "WTW": "tsunami_warning",
}

# Canonical Warning Family snake_case names mapped to official concise labels.
WARNING_SHORT_TITLES: Final[dict[str, str]] = {
    "bushwalkers_weather_alert": "Bushwalkers Weather Alert",
    "coastal_hazard_warning": "Coastal Hazard Warning",
    "fire_weather_warning": "Fire Weather Warning",
    "flood_warning": "Flood Warning",
    "flood_watch": "Flood Watch",
    "frost_warning": "Frost Warning",
    "hazardous_surf_warning": "Hazardous Surf Warning",
    "heatwave_warning": "Heatwave Warning",
    "marine_wind_warning": "Marine Wind Warning",
    "ocean_wind_warning": "Ocean Wind Warning",
    "road_weather_alert": "Road Weather Alert",
    "severe_thunderstorm_warning": "Severe Thunderstorm Warning",
    "severe_weather_warning": "Severe Weather Warning",
    "sheep_graziers_warning": "Sheep Graziers Warning",
    "tropical_cyclone_warning": "Tropical Cyclone Watch/Warning",
    "tsunami_warning": "Tsunami Warning",
}

# Severity codes from /warnings/list mapped to WeatherWarning.group_type.
WARNING_MAJOR_SEVERITIES: Final[frozenset[str]] = frozenset({"EXT", "SEV", "MAJ"})
WARNING_MINOR_SEVERITIES: Final[frozenset[str]] = frozenset({"STD", "MIN", "MOD"})
