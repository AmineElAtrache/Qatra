"""Recent Dynamic World land cover screening for agricultural analysis eligibility."""
from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from app.core.config import settings
from app.services.satellite_service import EarthEngineUnavailable, _initialize_ee

DYNAMIC_WORLD_COLLECTION = "GOOGLE/DYNAMICWORLD/V1"
LAND_COVER_CLASSES = {
    0: "water", 1: "trees", 2: "grass", 3: "flooded_vegetation",
    4: "crops", 5: "shrub_and_scrub", 6: "built", 7: "bare_ground", 8: "snow_and_ice",
}


def classify_suitability(*, observations: int, valid_coverage_pct: float | None,
                         proportions: dict[str, float] | None) -> dict[str, Any]:
    """Classify evidence conservatively; bare/fallow/tree cover remains eligible."""
    result = {"dataset": DYNAMIC_WORLD_COLLECTION, "observations": int(observations),
              "valid_coverage_pct": valid_coverage_pct, "land_cover_proportions": proportions,
              "thresholds": {"minimum_observations": settings.land_suitability_min_observations,
                             "minimum_valid_coverage_pct": settings.land_suitability_min_valid_coverage_pct,
                             "incompatible_class_pct": settings.land_suitability_incompatible_class_pct,
                             "combined_incompatible_pct": settings.land_suitability_combined_incompatible_pct}}
    if observations <= 0 or proportions is None or valid_coverage_pct is None:
        return {**result, "status": "unavailable", "reason": "no_valid_dynamic_world_observations"}
    built = float(proportions.get("built", 0.0))
    water = float(proportions.get("water", 0.0))
    if (built * 100 >= settings.land_suitability_incompatible_class_pct
            or water * 100 >= settings.land_suitability_incompatible_class_pct
            or (built + water) * 100 >= settings.land_suitability_combined_incompatible_pct):
        reason = "predominantly_built_up" if built >= water else "predominantly_water"
        return {**result, "status": "incompatible", "reason": reason}
    if (observations < settings.land_suitability_min_observations
            or valid_coverage_pct < settings.land_suitability_min_valid_coverage_pct):
        return {**result, "status": "uncertain", "reason": "insufficient_recent_valid_observations"}
    return {**result, "status": "compatible", "reason": None}


def assess_plot_suitability(geojson: dict, *, as_of: date | None = None) -> dict[str, Any]:
    """Reduce Dynamic World class probabilities over a plot across recent scenes."""
    try:
        import ee  # type: ignore
    except ImportError:
        return classify_suitability(observations=0, valid_coverage_pct=None, proportions=None) | {"reason": "earthengine_not_installed"}
    if not settings.gee_project_id:
        return classify_suitability(observations=0, valid_coverage_pct=None, proportions=None) | {"reason": "gee_project_id_missing"}
    try:
        _initialize_ee(ee, settings.gee_project_id, settings.gee_credentials_path)
        geometry_json = geojson.get("geometry", geojson)
        region = ee.Geometry(geometry_json)
        end = as_of or date.today()
        start = end - timedelta(days=settings.land_suitability_lookback_days)
        collection = (ee.ImageCollection(DYNAMIC_WORLD_COLLECTION).filterBounds(region)
                      .filterDate(start.isoformat(), (end + timedelta(days=1)).isoformat())
                      .select("label"))
        count = int(collection.size().getInfo())
        if count <= 0:
            return classify_suitability(observations=0, valid_coverage_pct=None, proportions=None)
        valid_count = collection.count().select("label")
        coverage_image = valid_count.gt(0).rename("valid")
        coverage_stats = coverage_image.reduceRegion(ee.Reducer.mean(), region, 10,
                                                       maxPixels=1_000_000, bestEffort=True).getInfo()
        coverage_raw = coverage_stats.get("valid")
        coverage = None if coverage_raw is None else round(float(coverage_raw) * 100, 2)
        class_bands = []
        for class_id, class_name in LAND_COVER_CLASSES.items():
            band_name = f"class_{class_name}"
            class_bands.append(collection.map(lambda image, value=class_id, name=band_name:
                                                ee.Image(image).eq(value).rename(name)).mean())
        probability = class_bands[0]
        for image in class_bands[1:]:
            probability = probability.addBands(image)
        stats = probability.reduceRegion(ee.Reducer.mean(), region, 10,
                                         maxPixels=1_000_000, bestEffort=True).getInfo()
        values = {name: stats.get(f"class_{name}") for name in LAND_COVER_CLASSES.values()}
        valid_values = [float(value) for value in values.values() if value is not None]
        if not valid_values:
            return classify_suitability(observations=count, valid_coverage_pct=coverage, proportions=None)
        total = sum(valid_values)
        if total <= 0:
            return classify_suitability(observations=count, valid_coverage_pct=coverage, proportions=None)
        proportions = {name: (None if value is None else float(value) / total) for name, value in values.items()}
        proportions = {name: (float(value) if value is not None else 0.0) for name, value in proportions.items()}
        return classify_suitability(observations=count, valid_coverage_pct=coverage, proportions=proportions) | {
            "observation_window": {"start_date": start.isoformat(), "end_date": end.isoformat()}}
    except Exception as exc:
        # Do not turn provider, credentials, quota, or network failures into a suitability guess.
        return classify_suitability(observations=0, valid_coverage_pct=None, proportions=None) | {
            "reason": _safe_unavailable_reason(exc)}


def _safe_unavailable_reason(exc: Exception) -> str:
    text = str(exc).lower()
    for code in ("earth_engine_permission_denied", "earth_engine_authentication_failed",
                 "gee_project_id_missing", "earth_engine_api_disabled", "earth_engine_project_not_registered"):
        if code.replace("_", " ") in text or code in text:
            return code
    return "dynamic_world_unavailable"


def require_suitable_for_analysis(result: dict[str, Any], *, confirmed_uncertain: bool,
                                  block_incompatible: bool = True) -> None:
    from fastapi import HTTPException
    if result["status"] == "incompatible" and block_incompatible:
        raise HTTPException(422, detail={"code": "plot_not_agricultural", "suitability": result})
    if result["status"] in {"uncertain", "unavailable"} and not confirmed_uncertain:
        raise HTTPException(409, detail={"code": "suitability_confirmation_required", "suitability": result})
