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

# Undocumented JSON API that backs the BoM app (legacy; removed after migration).
LEGACY_BASE_URL: Final = "https://api.weather.bom.gov.au/v1"

DEFAULT_TIMEOUT: Final = 30.0
DEFAULT_USER_AGENT: Final = f"bom-weather-api/{__version__}"

# In-memory monotonic cache TTLs (seconds) and bounded API response limit.
PLACE_CACHE_TTL: Final = 24 * 60 * 60
ASTRO_CACHE_TTL: Final = 15 * 60
MAX_API_RESPONSE_BYTES: Final = 2 * 1024 * 1024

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

# Official icon codes used by the BoM, mapped to the descriptor names used by
# the BoM app API.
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

# 3-letter BoM apikey/v1 warning type codes mapped to canonical snake_case names.
WARNING_TYPES: Final[dict[str, str]] = {
    "WST": "severe_thunderstorm_warning",
    "STW": "severe_thunderstorm_warning",
    "WSW": "severe_weather_warning",
    "SWW": "severe_weather_warning",
    "WFL": "flood_warning",
    "WHW": "heatwave_warning",
    "WMS": "marine_wind_warning",
    "WOW": "ocean_wind_warning",
    "WFW": "fire_weather_warning",
    "WSG": "sheep_graziers_warning",
}

# Severity codes from /warnings/list mapped to WeatherWarning.group_type.
WARNING_MAJOR_SEVERITIES: Final[frozenset[str]] = frozenset({"EXT", "SEV", "MAJ"})
WARNING_MINOR_SEVERITIES: Final[frozenset[str]] = frozenset({"STD", "MIN", "MOD"})
