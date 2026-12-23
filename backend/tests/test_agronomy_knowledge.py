"""The FAO/INRA reference pages feed Ask Qatra (and BM25 later).

They must state the same numbers as the engine, or the assistant would cite
rules the calculation does not follow. Change a constant → update the page.
"""

from pathlib import Path

import pytest

from app.services import agronomy_service as ag

KNOWLEDGE = Path(__file__).resolve().parents[1] / "knowledge"


def _page(name: str) -> str:
    return (KNOWLEDGE / name).read_text(encoding="utf-8")


def _fmt(value: float) -> str:
    return f"{value:.2f}"


@pytest.mark.parametrize("stage,kc", sorted(ag.KC_TABLE.items()))
def test_kc_page_lists_every_engine_value(stage, kc):
    assert f"| {stage} | {_fmt(kc)} |" in _page("fao/01_crop_coefficients.md")


def test_kc_page_does_not_call_project_values_fao_table():
    page = _page("fao/01_crop_coefficients.md")
    assert "project" in page.lower()
    assert "Table 12" in page


@pytest.mark.parametrize("method,eff", sorted(ag.IRRIGATION_EFFICIENCY.items()))
def test_water_balance_page_lists_engine_efficiency(method, eff):
    assert f"(`{method}`) | {_fmt(eff)} |" in _page("fao/02_water_balance.md")


def test_water_balance_page_matches_rain_rule():
    page = _page("fao/02_water_balance.md")
    assert "missing_rain" in page
    assert "fraction of `rain_forecast_mm`" not in page  # old claim the engine never applied


def test_disease_page_matches_fungal_thresholds():
    page = _page("inra/01_disease_risk.md")
    lo, hi = ag.FUNGAL_T_RANGE_C
    assert f"≥ {ag.FUNGAL_RH_MIN_PCT:g} %" in page
    assert f"{lo:g} to {hi:g} °C" in page
    assert f"≥ {ag.FUNGAL_RAIN_MIN_MM:g} mm" in page
    assert "below 5 km/h" not in page  # old rule, never in the engine


def test_disease_page_matches_spray_rules():
    page = _page("inra/01_disease_risk.md")
    assert f"at or above {ag.WIND_BLOCK_KMH:g} km/h" in page
    assert f"{ag.spray_volume_liters(1.0):g} L/ha" in page
