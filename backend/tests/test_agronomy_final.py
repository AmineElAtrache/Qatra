"""Agronomy seat, final week — missing values, zero values and dose eligibility.

A zero is a measurement (no rain, no wind, no need). A missing value is not.
These tests lock the boundary between the two, through the engine, the
validator and the orchestrator, plus the season totals.
"""

import asyncio
import math
from datetime import date, datetime, timedelta, timezone

import pytest

from app.core.geo import default_ma001_geojson
from app.services import orchestrator, satellite_service, weather_service
from app.services.agronomy_service import (
    AgronomyInput,
    replay_input,
    run_agronomy,
    season_totals,
)
from app.services.satellite_service import SatelliteObservation
from app.services.validator import ValidationInput, validate
from app.services.weather_service import WeatherObservation

MA001 = dict(
    et0_mm_day=4.2,
    stage="fruit_growth",
    irrigation_method="drip",
    effective_rain_mm=1.5,
    wind_kmh=9,
    area_ha=1.2,
)


# --- Engine: zero versus missing --------------------------------------------


def test_zero_rain_is_a_measurement_and_gives_a_dose():
    out = run_agronomy(AgronomyInput(**{**MA001, "effective_rain_mm": 0.0}))
    assert out.net_irrigation_mm == 3.15
    assert out.gross_irrigation_mm == 3.5
    assert out.dose_computable is True
    assert "rain" not in out.missing
    assert "rain_reduces_need" not in out.reasons


def test_missing_rain_gives_no_dose_and_says_why():
    out = run_agronomy(AgronomyInput(**{**MA001, "effective_rain_mm": None}))
    assert out.etc_mm == 3.15  # the need of the trees is still known
    assert out.net_irrigation_mm is None
    assert out.gross_irrigation_mm is None
    assert out.dose_computable is False
    assert "rain" in out.missing
    assert "missing_rain" in out.reasons


def test_omitted_inputs_are_not_invented():
    """Fields left out of AgronomyInput stay unknown: no 0 mm rain, no calm wind."""
    out = run_agronomy(AgronomyInput(et0_mm_day=4.2, stage="fruit_growth", irrigation_method="drip"))
    assert out.gross_irrigation_mm is None
    assert out.spray_blocked is True
    assert out.spray_volume_l is None
    assert {"rain", "wind"} <= set(out.missing)


@pytest.mark.parametrize("bad", [-2.0, math.nan, math.inf])
def test_broken_rain_is_reported_not_clamped(bad):
    out = run_agronomy(AgronomyInput(**{**MA001, "effective_rain_mm": bad}))
    assert out.gross_irrigation_mm is None
    assert "invalid_rain" in out.reasons


@pytest.mark.parametrize("bad", [-1.0, math.nan])
def test_broken_et0_gives_no_etc(bad):
    out = run_agronomy(AgronomyInput(**{**MA001, "et0_mm_day": bad}))
    assert out.etc_mm is None
    assert out.gross_irrigation_mm is None
    assert "invalid_et0" in out.reasons


def test_zero_et0_is_a_valid_zero_need():
    out = run_agronomy(AgronomyInput(**{**MA001, "et0_mm_day": 0.0}))
    assert out.etc_mm == 0.0
    assert out.gross_irrigation_mm == 0.0
    assert out.dose_computable is True


def test_zero_wind_allows_spray_but_broken_wind_blocks_it():
    calm = run_agronomy(AgronomyInput(**{**MA001, "wind_kmh": 0}))
    assert calm.spray_blocked is False
    assert calm.spray_volume_l == 480.0
    broken = run_agronomy(AgronomyInput(**{**MA001, "wind_kmh": -5}))
    assert broken.spray_blocked is True
    assert broken.spray_volume_l is None
    assert "invalid_wind" in broken.reasons


def test_unknown_area_gives_no_spray_volume():
    out = run_agronomy(AgronomyInput(**{**MA001, "area_ha": None}))
    assert out.spray_blocked is False
    assert out.spray_volume_l is None
    # the dose in mm does not need the area: (3.15 - 1.5) / 0.90
    assert out.gross_irrigation_mm == run_agronomy(AgronomyInput(**MA001)).gross_irrigation_mm == 1.83


def test_out_of_range_humidity_makes_fungal_risk_unknown():
    out = run_agronomy(AgronomyInput(**{**MA001, "humidity_pct": 140, "temperature_c": 20}))
    assert out.fungal_risk is None


def test_replay_does_not_invent_an_area():
    payload = {**MA001, "area_ha": None}
    assert replay_input(payload).area_ha is None


# --- Validator: a dose must exist before it can be shown --------------------


def _fresh_inputs(**changes):
    now = datetime.now(timezone.utc)
    base = dict(
        stage="fruit_growth",
        irrigation_method="drip",
        weather_observed_at=now.isoformat(),
        ndvi=0.68,
        ndvi_observed_at=now.date().isoformat(),
        valid_pixel_pct=90.0,
        et0_mm_day=4.2,
    )
    return ValidationInput(**{**base, **changes})


def test_validator_blocks_a_dose_that_was_not_computed():
    res = validate(_fresh_inputs(dose_computable=False, agronomy_missing=("rain",)))
    assert res.status == "needs_check"
    assert res.reasons == ["missing_rain", "dose_not_computable"]


def test_validator_unchanged_for_callers_without_the_gate():
    assert validate(_fresh_inputs()).status == "show_dose"
    assert validate(_fresh_inputs(dose_computable=True)).status == "show_dose"


def test_stale_weather_still_needs_check_even_with_a_dose():
    old = (datetime.now(timezone.utc) - timedelta(hours=49)).isoformat()
    res = validate(_fresh_inputs(weather_observed_at=old, dose_computable=True))
    assert res.status == "needs_check"
    assert "weather_stale" in res.reasons


# --- Orchestrator: the bug this week fixes ----------------------------------


def _run_with(monkeypatch, *, rain_mm):
    now = datetime.now(timezone.utc).isoformat()

    async def weather(lat, lon):
        return WeatherObservation(
            temperature_c=25.0, humidity_pct=50.0, wind_kmh=8.0, rain_mm=rain_mm,
            radiation_mj=20.0, et0_mm_day=4.2, et0_source="penman_monteith",
            observed_at=now, quality="live",
        )

    async def satellite(**_):
        return SatelliteObservation(
            ndvi=0.68, ndwi=0.1, ndvi_observed_at=date.today().isoformat(),
            valid_pixel_pct=90.0, satellite_source="sentinel-2", quality="live",
        )

    monkeypatch.setattr(weather_service, "fetch_weather", weather)
    monkeypatch.setattr(satellite_service, "fetch_indices", satellite)
    return asyncio.run(
        orchestrator.run_recommendation(
            plot_id="T", crop="citrus", stage="fruit_growth", irrigation_method="drip",
            area_ha=1.2, geojson=default_ma001_geojson(),
        )
    )


def test_missing_rain_with_fresh_data_is_needs_check(monkeypatch):
    """Before the fix: status show_dose, reasons ['ok'], display_dose None."""
    payload = _run_with(monkeypatch, rain_mm=None)
    assert payload["status"] == "needs_check"
    assert payload["display_dose"] is None
    assert "missing_rain" in payload["reasons"]
    assert "dose_not_computable" in payload["reasons"]
    assert "ok" not in payload["reasons"]


def test_zero_rain_with_fresh_data_shows_the_dose(monkeypatch):
    payload = _run_with(monkeypatch, rain_mm=0.0)
    assert payload["status"] == "show_dose"
    assert payload["display_dose"] == 3.5


# --- Season totals: need, advice and measured water stay apart --------------

TODAY = date(2026, 9, 5)  # five days into the campaign


def _day(d, **payload):
    return (date(2026, 9, d), payload)


def test_season_missing_rain_is_not_zero_rain():
    out = season_totals(
        [
            _day(1, etc_mm=3.0, effective_rain_mm=2.0, status="show_dose", display_dose=1.1),
            _day(2, etc_mm=3.0, effective_rain_mm=None, status="needs_check", display_dose=None),
        ],
        today=TODAY,
        area_ha=1.0,
    )
    assert out.rain_mm == 2.0
    assert out.days_missing_rain == 1


def test_season_rain_unknown_on_every_day_stays_null():
    out = season_totals([_day(1, etc_mm=3.0, effective_rain_mm=None, status="needs_check")], today=TODAY, area_ha=1.0)
    assert out.rain_mm is None


def test_season_reports_completeness():
    out = season_totals(
        [
            _day(1, etc_mm=3.0, effective_rain_mm=0.0, status="show_dose", display_dose=3.3),
            _day(3, etc_mm=None, effective_rain_mm=0.0, status="needs_check", display_dose=None),
        ],
        today=TODAY,
        area_ha=1.2,
    )
    assert out.days_elapsed == 5
    assert out.days_counted == 2
    assert out.days_without_record == 3
    assert out.days_with_dose == 1
    assert out.days_needs_check == 1
    assert out.days_missing_etc == 1
    assert out.complete is False
    assert out.etc_mm == 3.0  # partial sum over known days, not a full-season need
    assert out.water_advised_mm == 3.3


def test_season_complete_only_when_every_day_is_known():
    rows = [_day(d, etc_mm=3.0, effective_rain_mm=0.0, status="show_dose", display_dose=3.3) for d in range(1, 6)]
    out = season_totals(rows, today=TODAY, area_ha=1.0)
    assert out.complete is True
    assert out.days_without_record == 0


def test_season_advised_is_not_measured_consumption():
    out = season_totals(
        [_day(1, etc_mm=3.0, effective_rain_mm=0.0, status="show_dose", display_dose=3.3)],
        today=TODAY,
        area_ha=1.0,
    )
    assert out.water_advised_mm == 3.3
    assert out.water_applied_mm is None  # no field record: unknown, not zero
    assert out.days_with_applied == 0


def test_season_sums_reported_applied_water_separately():
    out = season_totals(
        [
            _day(1, etc_mm=3.0, effective_rain_mm=0.0, status="show_dose", display_dose=3.3, irrigation_applied_mm=3.0),
            _day(2, etc_mm=3.0, effective_rain_mm=0.0, status="show_dose", display_dose=3.3),
        ],
        today=TODAY,
        area_ha=1.0,
    )
    assert out.water_advised_mm == 6.6
    assert out.water_applied_mm == 3.0
    assert out.days_with_applied == 1


def test_season_shown_status_without_dose_is_unknown_not_zero():
    out = season_totals(
        [_day(1, etc_mm=3.0, effective_rain_mm=0.0, status="show_dose", display_dose=None)],
        today=TODAY,
        area_ha=1.0,
    )
    assert out.water_advised_mm is None
    assert out.water_advised_m3 is None


def test_season_empty_keeps_totals_null_and_counts_gaps():
    out = season_totals([], today=TODAY, area_ha=1.0)
    assert (out.etc_mm, out.rain_mm, out.water_advised_mm, out.water_applied_mm) == (None, None, None, None)
    assert out.days_without_record == 5
    assert out.complete is False


# --- Fungal risk: unknown rain is not "no rain" -----------------------------


def test_fungal_risk_unknown_when_missing_rain_could_change_it():
    from app.services.agronomy_service import fungal_risk

    assert fungal_risk(humidity_pct=88, temperature_c=20, rain_mm=None) is None  # medium or high?
    assert fungal_risk(humidity_pct=88, temperature_c=35, rain_mm=None) is None  # low or medium?
    assert fungal_risk(humidity_pct=40, temperature_c=35, rain_mm=None) == "low"  # low either way
    assert fungal_risk(humidity_pct=88, temperature_c=20, rain_mm=0.0) == "medium"
