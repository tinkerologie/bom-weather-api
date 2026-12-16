# BoM Weather API

Async Python client providing typed access to Australian Bureau of Meteorology (BoM) observations, forecasts, and public weather warnings.

## Language

**Forecast Location**:
A BoM précis forecast town identified by an AAC (for example `QLD_PT001`) with a WGS84 coordinate, state, and IANA timezone.
_Avoid_: Place, town, city, suburb

**AAC (Area Code)**:
A Bureau of Meteorology geographic area identifier, such as `QLD_PT001` (précis town), `QLD_PW015` (public district), or `QLD_FW015` (fire district).
_Avoid_: Geocode, region code, location code

**Forecast Grid Cell**:
An integer `(x, y)` coordinate pair on BoM's gridded forecast surface used to request daily, 1-hourly, and 3-hourly forecasts.
_Avoid_: Grid ID, tile, geohash

**Place Hierarchy**:
The set of overlapping BoM Area Codes (précis, locality, metropolitan, public district, fire district, coast, and region) associated with a Forecast Location.
_Avoid_: Area tree, district list

**Observation Station**:
A physical BoM weather station identified by its Bureau station number (`station_id`, a 6-digit zero-padded string such as `"040913"`).
_Avoid_: Sensor, beacon, site

**Précis Forecast**:
The official 7-day daily town forecast published via BoM anonymous FTP (max/min temperature, icon code, short text, and rainfall chance/range).
_Avoid_: Base forecast, FTP forecast

**Forecast Extras**:
Supplementary daily forecast attributes fetched from the BoM JSON API (extended text, UV index and protection window, fire danger rating, and sunrise/sunset times) merged onto a Précis Forecast.
_Avoid_: Legacy forecast, app data, enrichment

**Weather Warning**:
An active public BoM alert or warning product (identified by a product ID such as `IDQ21013`) affecting a coordinate, excluding cancelled warnings.
_Avoid_: Advisory, notice, bulletin
