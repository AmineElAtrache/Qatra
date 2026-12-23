"""Agronomy seat — Open-Meteo client.

- ET0 is computed here with FAO-56 Penman-Monteith from Open-Meteo inputs
  (source ``penman_monteith``). If an input is missing, Open-Meteo's own
  FAO ET0 is used (source ``open_meteo_et0``). If both are missing: None.
- ``observed_at`` is the time Open-Meteo reports (UTC), not the server clock.
- If the call fails, every value stays None (quality ``unavailable``), so the
  validator answers ``needs_check``. Nothing is invented.
- ``sample_weather()`` is the contract sample for tests and offline demos only.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from typing import Any

import httpx

from app.core.config import settings
from app.services.agronomy_service import et0_penman_monteith, kmh_to_ms, wind_speed_2m

DAILY_VARS = (
    "temperature_2m_max,temperature_2m_min,precipitation_sum,"
    "shortwave_radiation_sum,et0_fao_evapotranspiration"
)
HOURLY_VARS = "relative_humidity_2m,wind_speed_10m"
CURRENT_VARS = "temperature_2m,relative_humidity_2m,wind_speed_10m,precipitation"


@dataclass
class WeatherObservation:
    temperature_c: float | None
    humidity_pct: float | None
    wind_kmh: float | None  # current wind at 10 m (spraying)
    rain_mm: float | None  # rain of the day (observed + forecast)
    radiation_mj: float | None
    et0_mm_day: float | None
    et0_source: str | None
    observed_at: str | None  # Open-Meteo time, ISO UTC
    quality: str  # live | sample | unavailable
    # Daily inputs kept for audit / replay
    t_max_c: float | None = None
    t_min_c: float | None = None
    rh_max_pct: float | None = None
    rh_min_pct: float | None = None
    wind_mean_kmh: float | None = None
    elevation_m: float | None = None
    et0_open_meteo_mm: float | None = None
    fetched_at: str | None = None
    source: str = "open-meteo"
    reason: str | None = None


async def fetch_weather(
    lat: float,
    lon: float,
    *,
    client: httpx.AsyncClient | None = None,
) -> WeatherObservation:
    """Live Open-Meteo forecast for today. Never raises."""
    fetched_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    params = {
        "latitude": lat,
        "longitude": lon,
        "current": CURRENT_VARS,
        "hourly": HOURLY_VARS,
        "daily": DAILY_VARS,
        "timezone": "auto",
        "forecast_days": 1,
        "wind_speed_unit": "kmh",
    }
    url = f"{settings.open_meteo_base_url}/forecast"
    try:
        if client is None:
            async with httpx.AsyncClient(timeout=8.0) as c:
                r = await c.get(url, params=params)
        else:
            r = await client.get(url, params=params)
        r.raise_for_status()
        return parse_open_meteo(r.json(), fetched_at=fetched_at)
    except Exception as exc:  # network, HTTP or schema error
        return missing_weather(reason=f"open_meteo_error:{type(exc).__name__}", fetched_at=fetched_at)


def parse_open_meteo(data: dict[str, Any], *, fetched_at: str | None = None) -> WeatherObservation:
    """Pure parser: Open-Meteo JSON → observation. Testable without network."""
    current = data.get("current") or {}
    daily = data.get("daily") or {}
    hourly = data.get("hourly") or {}
    offset = int(data.get("utc_offset_seconds") or 0)

    t_max = _first_float(daily.get("temperature_2m_max"), minimum=-60.0, maximum=60.0)
    t_min = _first_float(daily.get("temperature_2m_min"), minimum=-60.0, maximum=60.0)
    if t_max is not None and t_min is not None and t_max < t_min:
        t_max = t_min = None
    rs = _first_float(daily.get("shortwave_radiation_sum"), minimum=0.0)
    rain = _first_float(daily.get("precipitation_sum"), minimum=0.0)
    et0_om = _first_float(daily.get("et0_fao_evapotranspiration"), minimum=0.0)
    day = _first(daily.get("time"))

    hours = hourly.get("time")
    rh_values = hourly.get("relative_humidity_2m")
    wind_values = hourly.get("wind_speed_10m")
    hour_count = len(hours) if isinstance(hours, list) and hours else None
    if (
        hour_count is None
        or not isinstance(rh_values, list)
        or len(rh_values) != hour_count
        or not isinstance(wind_values, list)
        or len(wind_values) != hour_count
    ):
        rh = []
        wind_h = []
    else:
        rh = _clean(rh_values, minimum=0.0, maximum=100.0)
        wind_h = _clean(wind_values, minimum=0.0)
        if len(rh) != hour_count or len(wind_h) != hour_count:
            rh = []
            wind_h = []
    rh_max = max(rh) if rh else None
    rh_min = min(rh) if rh else None
    wind_mean = round(sum(wind_h) / len(wind_h), 2) if wind_h else None

    lat = _float(data.get("latitude"), minimum=-90.0, maximum=90.0)
    elevation = _float(data.get("elevation"), minimum=-500.0, maximum=9000.0)
    day_of_year = None
    if isinstance(day, str):
        try:
            day_of_year = date.fromisoformat(day).timetuple().tm_yday
        except ValueError:
            pass

    et0: float | None = None
    source: str | None = None
    if None not in (t_max, t_min, rs, rh_max, rh_min, wind_mean, lat, day_of_year):
        calculated_et0 = et0_penman_monteith(
            t_max_c=t_max,
            t_min_c=t_min,
            rs_mj=rs,
            u2_ms=wind_speed_2m(kmh_to_ms(wind_mean), 10.0),
            lat_deg=lat,
            day_of_year=day_of_year,
            elevation_m=float(elevation or 0.0),
            rh_max_pct=rh_max,
            rh_min_pct=rh_min,
        )
        if math.isfinite(calculated_et0):
            et0 = calculated_et0
            source = "penman_monteith"
    if et0 is None and et0_om is not None:
        et0 = et0_om
        source = "open_meteo_et0"

    return WeatherObservation(
        temperature_c=_float(current.get("temperature_2m"), minimum=-60.0, maximum=60.0),
        humidity_pct=_float(current.get("relative_humidity_2m"), minimum=0.0, maximum=100.0),
        wind_kmh=_float(current.get("wind_speed_10m"), minimum=0.0),
        rain_mm=rain,
        radiation_mj=rs,
        et0_mm_day=et0,
        et0_source=source,
        observed_at=_to_utc_iso(current.get("time"), offset),
        quality="live" if et0 is not None else "partial",
        t_max_c=t_max,
        t_min_c=t_min,
        rh_max_pct=rh_max,
        rh_min_pct=rh_min,
        wind_mean_kmh=wind_mean,
        elevation_m=_float(elevation),
        et0_open_meteo_mm=_float(et0_om),
        fetched_at=fetched_at,
        reason=None if et0 is not None else "et0_inputs_missing",
    )


def missing_weather(reason: str = "unavailable", fetched_at: str | None = None) -> WeatherObservation:
    """Honest empty observation: every value None → validator says needs_check."""
    return WeatherObservation(
        temperature_c=None,
        humidity_pct=None,
        wind_kmh=None,
        rain_mm=None,
        radiation_mj=None,
        et0_mm_day=None,
        et0_source=None,
        observed_at=None,
        quality="unavailable",
        fetched_at=fetched_at,
        reason=reason,
    )


def sample_weather() -> WeatherObservation:
    """Contract sample (MA-001) — tests and offline demo only, flagged as sample."""
    return WeatherObservation(
        temperature_c=28.0,
        humidity_pct=45.0,
        wind_kmh=9.0,
        rain_mm=1.5,
        radiation_mj=22.0,
        et0_mm_day=4.2,
        et0_source="penman_monteith",
        observed_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
        quality="sample",
    )


# --- helpers ---------------------------------------------------------------


def _first(values: Any) -> Any:
    if isinstance(values, list) and values:
        return values[0]
    return None


def _clean(
    values: Any,
    *,
    minimum: float | None = None,
    maximum: float | None = None,
) -> list[float]:
    if not isinstance(values, list):
        return []
    cleaned = (_float(value, minimum=minimum, maximum=maximum) for value in values)
    return [value for value in cleaned if value is not None]


def _first_float(
    values: Any,
    *,
    minimum: float | None = None,
    maximum: float | None = None,
) -> float | None:
    return _float(_first(values), minimum=minimum, maximum=maximum)


def _float(
    value: Any,
    *,
    minimum: float | None = None,
    maximum: float | None = None,
) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    if not math.isfinite(number):
        return None
    if minimum is not None and number < minimum:
        return None
    if maximum is not None and number > maximum:
        return None
    return number


def _to_utc_iso(local_time: str | None, offset_seconds: int) -> str | None:
    """Open-Meteo gives local time + offset; return ISO UTC."""
    if not local_time:
        return None
    try:
        local = datetime.fromisoformat(local_time)
    except ValueError:
        return None
    return (local - timedelta(seconds=offset_seconds)).replace(tzinfo=timezone.utc).isoformat()
