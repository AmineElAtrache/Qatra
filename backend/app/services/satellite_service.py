"""Reusable satellite observation service.

The live adapter uses Google Earth Engine (GEE) without triggering an
interactive login.  Shared-contract fields are exposed by
``to_contract_dict``; rendering and quality details remain internal here.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import logging
import math
import os
import re
import urllib.request
import uuid
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Mapping, Protocol, Sequence

from shapely.geometry import shape
from shapely.geometry.base import BaseGeometry

logger = logging.getLogger(__name__)

OPTICAL_COLLECTION = "COPERNICUS/S2_SR_HARMONIZED"
RADAR_COLLECTION = "COPERNICUS/S1_GRD"
MIN_VALID_PIXEL_PCT = 70.0
DEFAULT_LOOKBACK_DAYS = 10
MAX_OBSERVATION_AGE_DAYS = 10
MAX_ANALYSIS_RANGE_DAYS = 366
DEFAULT_ANALYSIS_MAX_ACQUISITIONS = 50
REQUIRED_OPTICAL_BANDS = ("B4", "B8", "B11")
SCL_INVALID_CLASSES = frozenset({0, 1, 2, 3, 8, 9, 10, 11})
NATIVE_BAND_RESOLUTION_M = {"B4": 10, "B8": 10, "B11": 20, "SCL": 20}
REQUESTED_PROCESSING_RESOLUTION_M = 10
PNG_VISUALIZATION_MAX_DIMENSION_PX = 1024
OVERLAY_PALETTES = {
    "ndvi": ("#440154", "#21918c", "#fde725"),
    "ndmi": ("#8c510a", "#f6e8c3", "#5ab4ac", "#01665e"),
    "ndvi_delta": ("#b2182b", "#f7f7f7", "#2166ac"),
    "ndmi_delta": ("#b2182b", "#f7f7f7", "#2166ac"),
}
OVERLAY_FORMULAS = {
    "ndvi": "(B08-B04)/(B08+B04)",
    "ndmi": "gao_ndwi_ndmi:(B08-B11)/(B08+B11)",
    "ndvi_delta": "NDVI_later-NDVI_earlier",
    "ndmi_delta": "NDMI_later-NDMI_earlier",
}
SAFE_ACQUISITION_QUALITY_FIELDS = frozenset({
    "cloud_mask",
    "excluded_scl_classes",
    "required_bands",
    "index_definitions",
    "native_band_resolution_m",
    "nominal_processing_resolution_m",
    "effective_reduction_scale_m",
    "resampling",
    "best_effort",
    "best_effort_limitation",
    "png_visualization_max_dimension_px",
    "processing",
})


def _scientific_quality_details(*, processing: str) -> dict[str, Any]:
    """Metadata safe for reports; scale is nominal unless EE reports otherwise."""
    return {
        "cloud_mask": "Sentinel-2 SCL; pixels outside the parcel and masked pixels remain transparent",
        "excluded_scl_classes": sorted(SCL_INVALID_CLASSES),
        "required_bands": list(REQUIRED_OPTICAL_BANDS),
        "index_definitions": {
            "ndvi": OVERLAY_FORMULAS["ndvi"],
            "ndmi": OVERLAY_FORMULAS["ndmi"],
        },
        "native_band_resolution_m": dict(NATIVE_BAND_RESOLUTION_M),
        "nominal_processing_resolution_m": REQUESTED_PROCESSING_RESOLUTION_M,
        "effective_reduction_scale_m": None,
        "resampling": {
            "B11": "Native 20 m values are sampled onto the requested 10 m B8 grid using Earth Engine's default nearest-neighbor behavior; this adds no native detail.",
            "SCL": "Native 20 m mask is sampled onto the requested 10 m grid; this adds no native detail.",
        },
        "best_effort": True,
        "best_effort_limitation": "Earth Engine may coarsen the effective reduction scale; the effective scale is not returned by this workflow.",
        "png_visualization_max_dimension_px": PNG_VISUALIZATION_MAX_DIMENSION_PX,
        "processing": processing,
    }


class SatelliteServiceError(RuntimeError):
    """Controlled error raised by the satellite adapter."""


class EarthEngineUnavailable(SatelliteServiceError):
    """GEE is not installed, configured, authenticated, or reachable."""


class InvalidGeoJSON(SatelliteServiceError):
    """The supplied value is not a valid polygon GeoJSON object."""


class IncompatibleSatelliteObservations(SatelliteServiceError):
    """Raised when two observations cannot be compared safely."""


@dataclass
class SatelliteAcquisition:
    """One optical Sentinel-2 acquisition for temporal analysis."""

    scene_id: str | None
    observed_at: str | None
    ndvi: float | None
    ndmi: float | None
    valid_pixel_pct: float | None
    quality: str
    satellite_source: str = "sentinel-2"
    bounds: tuple[float, float, float, float] | None = None
    quality_details: dict[str, Any] = field(default_factory=dict)


@dataclass
class SatelliteComparison:
    """Difference between two compatible optical acquisitions."""

    earlier_scene_id: str | None
    later_scene_id: str | None
    earlier_observed_at: str
    later_observed_at: str
    ndvi_change: float
    ndmi_change: float
    valid_pixel_pct: float
    quality: str
    bounds: tuple[float, float, float, float] | None = None


@dataclass
class SatelliteSpatialDifference:
    """Pixel-wise differences between two compatible Sentinel-2 scenes."""

    earlier_scene_id: str
    later_scene_id: str
    earlier_observed_at: str
    later_observed_at: str
    delta_ndvi_map_path: str | None
    delta_ndmi_map_path: str | None
    shared_valid_pixel_pct: float
    earlier_valid_pixel_pct: float
    later_valid_pixel_pct: float
    quality: str
    bounds: tuple[float, float, float, float]
    quality_details: dict[str, Any] = field(default_factory=dict)


@dataclass
class AcquisitionBatch:
    """Chronological, bounded acquisitions with collection-level selection metadata."""

    acquisitions: list[SatelliteAcquisition]
    total_available_count: int
    truncated: bool
    selection_policy: str
    max_acquisitions: int | None
    explicitly_requested_scene_ids: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "total_available_count": self.total_available_count,
            "returned_count": len(self.acquisitions),
            "truncated": self.truncated,
            "selection_policy": self.selection_policy,
            "max_acquisitions": self.max_acquisitions,
            "explicitly_requested_scene_ids": list(self.explicitly_requested_scene_ids),
        }


@dataclass
class SatelliteObservation:
    ndvi: float | None
    ndwi: float | None
    ndvi_observed_at: str | None
    valid_pixel_pct: float | None
    satellite_source: str | None
    quality: str
    reason: str | None = None
    radar_fallback: bool = False
    vigor_map_path: str | None = None
    ndmi_map_path: str | None = None
    bounds: tuple[float, float, float, float] | None = None
    quality_details: dict[str, Any] = field(default_factory=dict)

    def to_contract_dict(self) -> dict[str, Any]:
        """Return only fields currently approved in ``docs/contract.json``."""
        return {
            "ndvi": self.ndvi,
            "ndwi": self.ndwi,
            "ndvi_observed_at": self.ndvi_observed_at,
            "valid_pixel_pct": self.valid_pixel_pct,
            "satellite_source": self.satellite_source,
        }


class SceneClient(Protocol):
    def observe(self, geometry: BaseGeometry, start: date, end: date) -> SatelliteObservation:
        ...


class TimeSeriesSceneClient(Protocol):
    def observe_many(self, geometry: BaseGeometry, start: date, end: date) -> Sequence[SatelliteAcquisition]:
        ...


class SpatialDifferenceClient(Protocol):
    def compare_scenes(
        self,
        geometry: BaseGeometry,
        earlier_scene_id: str,
        later_scene_id: str,
        generate_overlay: bool,
    ) -> SatelliteSpatialDifference:
        ...


def validate_polygon(geojson: Mapping[str, Any] | BaseGeometry) -> BaseGeometry:
    """Validate a GeoJSON Polygon/MultiPolygon and return a Shapely geometry."""
    try:
        geometry = geojson if isinstance(geojson, BaseGeometry) else shape(geojson.get("geometry", geojson))
    except (AttributeError, TypeError, ValueError) as exc:
        raise InvalidGeoJSON("invalid_geojson") from exc
    if geometry.geom_type not in {"Polygon", "MultiPolygon"} or geometry.is_empty or not geometry.is_valid:
        raise InvalidGeoJSON("geojson_must_be_a_valid_polygon")
    minx, miny, maxx, maxy = geometry.bounds
    if not (-180 <= minx <= 180 and -180 <= maxx <= 180 and -90 <= miny <= 90 and -90 <= maxy <= 90):
        raise InvalidGeoJSON("polygon_coordinates_out_of_range")
    return geometry


def compute_indices(
    red: float | None,
    nir: float | None,
    swir: float | None,
) -> tuple[float | None, float | None]:
    """Compute NDVI and Gao NDWI/NDMI from scaled or unscaled SR values.

    The second returned value remains the contract's ``ndwi`` field for
    compatibility, but its formula is Gao NDWI (also commonly called NDMI):
    ``(B08-B11)/(B08+B11)``. McFeeters NDWI is a different B03/B08 index.
    """
    if red is None or nir is None or swir is None:
        return None, None
    values = (red / 10000.0, nir / 10000.0, swir / 10000.0) if max(abs(red), abs(nir), abs(swir)) > 2 else (red, nir, swir)
    red_r, nir_r, swir_r = values
    return _normalized_difference(nir_r, red_r), _normalized_difference(nir_r, swir_r)


def valid_pixel_percentage(valid_pixels: int, total_pixels: int) -> float | None:
    if total_pixels <= 0 or valid_pixels < 0 or valid_pixels > total_pixels:
        return None
    return round(valid_pixels * 100.0 / total_pixels, 2)


def is_valid_scl(class_value: int) -> bool:
    """Return whether an SCL class is usable for the optical indices."""
    return class_value not in SCL_INVALID_CLASSES


def missing_required_bands(
    available_bands: Sequence[str],
    required_bands: Sequence[str] = (*REQUIRED_OPTICAL_BANDS, "SCL"),
) -> tuple[str, ...]:
    """Return required Sentinel-2 bands absent from a scene."""
    available = set(available_bands)
    return tuple(band for band in required_bands if band not in available)


def combined_valid_pixel_mask(
    scl_values: Sequence[int | None],
    band_valid_masks: Mapping[str, Sequence[bool]],
) -> list[bool]:
    """Combine SCL validity with masks for every required index band.

    This pure helper mirrors the Earth Engine mask operation and makes the
    pixel-quality rule deterministic to test without a live provider.
    """
    missing = missing_required_bands(tuple(band_valid_masks), REQUIRED_OPTICAL_BANDS)
    if missing:
        raise SatelliteServiceError(f"missing_required_bands:{','.join(missing)}")
    lengths = {len(scl_values), *(len(band_valid_masks[band]) for band in REQUIRED_OPTICAL_BANDS)}
    if len(lengths) != 1:
        raise SatelliteServiceError("inconsistent_pixel_mask_lengths")
    return [
        scl is not None
        and is_valid_scl(int(scl))
        and all(band_valid_masks[band][index] for band in REQUIRED_OPTICAL_BANDS)
        for index, scl in enumerate(scl_values)
    ]


async def fetch_indices(
    bbox: list[float] | None = None,
    *,
    geojson: Mapping[str, Any] | BaseGeometry | None = None,
    analysis_date: date | str | None = None,
    start_date: date | str | None = None,
    end_date: date | str | None = None,
    offline_dir: str | Path | None = None,
    client: SceneClient | None = None,
    radar_client: SceneClient | None = None,
    generate_overlay: bool = True,
    plot_id: str | None = None,
) -> SatelliteObservation:
    """Fetch the best optical observation, with radar/offline fallbacks."""
    try:
        geometry = _geometry_from_inputs(geojson, bbox)
    except InvalidGeoJSON as exc:
        return missing_optical(str(exc))

    end = _as_date(end_date or analysis_date or date.today())
    start = _as_date(start_date) if start_date else end - timedelta(days=DEFAULT_LOOKBACK_DAYS)
    if start > end:
        return missing_optical("invalid_date_window")

    if offline_dir:
        offline = _read_offline_scene(Path(offline_dir), geometry, reference_date=end)
        if offline is not None:
            return offline

    if client is not None:
        try:
            optical = await asyncio.to_thread(client.observe, geometry, start, end)
        except Exception as exc:
            logger.warning("satellite client failed: %s", type(exc).__name__)
            optical = missing_optical("satellite_api_unavailable")
    else:
        try:
            # Use the same parcel-level SCL, band-mask, coverage and index
            # reductions as Satellite Workspace. Scene cloud metadata is not
            # a measure of quality over this parcel.
            acquisitions = await asyncio.to_thread(
                _observe_earth_engine_series, geometry, start, end, None, ()
            )
            eligible = [item for item in acquisitions.acquisitions if _acquisition_is_eligible(item, end)]
            if eligible:
                selected = max(eligible, key=lambda item: (item.observed_at or "", item.scene_id or ""))
                optical = await asyncio.to_thread(
                    _observe_earth_engine, geometry, start, end, generate_overlay,
                    plot_id or _plot_identifier(geojson), selected.scene_id,
                )
                optical.quality_details = {
                    **selected.quality_details,
                    **optical.quality_details,
                    "scene_id": selected.scene_id,
                    "selection_policy": "most_recent_eligible_parcel_observation",
                }
            else:
                rejected = max(
                    acquisitions.acquisitions,
                    key=lambda item: (item.observed_at or "", item.scene_id or ""),
                    default=None,
                )
                details = {
                    "acquisition_count": len(acquisitions.acquisitions),
                    "selection_policy": "most_recent_eligible_parcel_observation",
                    "scene_id": rejected.scene_id if rejected else None,
                    **(rejected.quality_details if rejected else {}),
                }
                # Retain useful null-valued parcel diagnostics when no scene
                # passes the optical gate. No overlay is generated for it.
                optical = SatelliteObservation(
                    None, None, rejected.observed_at if rejected else None,
                    rejected.valid_pixel_pct if rejected else None,
                    "sentinel-2" if rejected else None,
                    rejected.quality if rejected else "missing",
                    reason=("optical_low_valid_pixels" if rejected and rejected.valid_pixel_pct is not None
                            and rejected.valid_pixel_pct < MIN_VALID_PIXEL_PCT
                            else "no_eligible_optical_observation"),
                    bounds=tuple(float(value) for value in geometry.bounds),
                    quality_details=details,
                )
        except SatelliteServiceError as exc:
            logger.warning("Earth Engine unavailable: %s", exc)
            optical = missing_optical(str(exc))
        except Exception as exc:
            logger.warning("Earth Engine request failed: %s", type(exc).__name__)
            optical = missing_optical("satellite_api_unavailable")

    optical = _validate_optical_freshness(optical, reference_date=end)

    if _optical_is_usable(optical):
        return optical

    optical_rejection_reason = _optical_rejection_reason(optical)

    if radar_client is not None:
        try:
            radar = await asyncio.to_thread(radar_client.observe, geometry, start, end)
        except Exception as exc:
            logger.warning("injected Sentinel-1 client failed: %s", type(exc).__name__)
            radar = None
    elif client is not None:
        # An injected optical client is a complete offline seam. Do not
        # silently escape to a live Earth Engine call during unit tests.
        radar = None
    else:
        radar = _observe_sentinel1(geometry, start, end)
    if radar is not None:
        radar.reason = optical_rejection_reason
        radar.radar_fallback = True
        radar.quality = "radar_fallback"
        radar.quality_details = {
            **optical.quality_details,
            **radar.quality_details,
            "optical_rejection_reason": optical_rejection_reason,
            "optical_valid_pixel_pct": optical.valid_pixel_pct,
            "optical_quality": optical.quality,
        }
        return radar
    if optical.valid_pixel_pct is not None and optical.valid_pixel_pct < MIN_VALID_PIXEL_PCT:
        return SatelliteObservation(
            ndvi=None,
            ndwi=None,
            ndvi_observed_at=optical.ndvi_observed_at,
            valid_pixel_pct=optical.valid_pixel_pct,
            satellite_source=optical.satellite_source,
            quality="low_valid_pixels",
            reason="no_sentinel1_scene",
            vigor_map_path=optical.vigor_map_path,
            ndmi_map_path=optical.ndmi_map_path,
            bounds=optical.bounds,
            quality_details={
                **optical.quality_details,
                "optical_valid_pixel_pct": optical.valid_pixel_pct,
            },
        )
    if optical.reason is None:
        optical.reason = "no_sentinel1_scene" if optical_rejection_reason != "no_sentinel2_scene" else optical_rejection_reason
    if not optical.quality:
        optical.quality = "incomplete_optical"
    return optical


async def fetch_acquisitions(
    *,
    geojson: Mapping[str, Any] | BaseGeometry,
    start_date: date | str,
    end_date: date | str,
    client: TimeSeriesSceneClient | None = None,
    max_acquisitions: int | None = None,
    required_scene_ids: Sequence[str] | None = None,
) -> list[SatelliteAcquisition]:
    """Retrieve sorted, de-duplicated Sentinel-2 acquisitions for a parcel.

    This is an optical-only time-series path. It deliberately does not invoke
    Sentinel-1 fallback because radar cannot provide NDVI or NDMI. A supplied
    cap selects recent scenes first and returns the selection chronologically;
    required IDs are preserved if they resolve inside the filtered collection.
    """
    batch = await _fetch_acquisition_batch(
        geojson=geojson,
        start_date=start_date,
        end_date=end_date,
        client=client,
        max_acquisitions=max_acquisitions,
        required_scene_ids=required_scene_ids,
    )
    return batch.acquisitions


async def _fetch_acquisition_batch(
    *,
    geojson: Mapping[str, Any] | BaseGeometry,
    start_date: date | str,
    end_date: date | str,
    client: TimeSeriesSceneClient | None,
    max_acquisitions: int | None,
    required_scene_ids: Sequence[str] | None = None,
) -> AcquisitionBatch:
    geometry = validate_polygon(geojson)
    start = _as_date(start_date)
    end = _as_date(end_date)
    if start > end:
        raise SatelliteServiceError("invalid_date_window")
    if max_acquisitions is not None and max_acquisitions <= 0:
        raise SatelliteServiceError("invalid_max_acquisitions")
    requested = list(dict.fromkeys(str(value) for value in (required_scene_ids or ()) if value))

    if client is not None:
        raw = await asyncio.to_thread(client.observe_many, geometry, start, end)
        normalized = _normalize_acquisitions(raw, geometry, start, end)
        return _bound_acquisitions(normalized, max_acquisitions, requested)

    observed = await asyncio.to_thread(
        _observe_earth_engine_series,
        geometry,
        start,
        end,
        max_acquisitions,
        requested,
    )
    if isinstance(observed, AcquisitionBatch):
        return observed
    # Retain compatibility with injected/legacy adapters that return a list.
    normalized = _normalize_acquisitions(observed, geometry, start, end)
    return _bound_acquisitions(normalized, max_acquisitions, requested)


async def build_satellite_analysis_report(
    *,
    geojson: Mapping[str, Any] | BaseGeometry,
    start_date: date | str,
    end_date: date | str,
    earlier_scene_id: str | None = None,
    later_scene_id: str | None = None,
    include_spatial_difference: bool = False,
    generate_overlays: bool = False,
    client: TimeSeriesSceneClient | None = None,
    spatial_client: SpatialDifferenceClient | None = None,
    max_acquisitions: int | None = DEFAULT_ANALYSIS_MAX_ACQUISITIONS,
    plot_id: str | None = None,
) -> dict[str, Any]:
    """Build a JSON-serializable Satellite analysis for one parcel.

    Acquisitions are fetched once and reused for temporal comparison. If no
    scene IDs are supplied, the earliest and latest returned acquisitions from
    the recent-first capped set are selected. Spatial processing is opt-in
    because it creates additional provider requests and overlays.
    """
    geometry = validate_polygon(geojson)
    start = _as_date(start_date)
    end = _as_date(end_date)
    if start > end:
        raise SatelliteServiceError("invalid_date_window")
    if (end - start).days > MAX_ANALYSIS_RANGE_DAYS:
        raise SatelliteServiceError("analysis_date_window_too_wide")

    bounds = [float(value) for value in geometry.bounds]
    report: dict[str, Any] = {
        "schema_version": "satellite-analysis-v1",
        "status": "partial",
        "plot": {"bounds": bounds},
        "date_range": {"start": start.isoformat(), "end": end.isoformat()},
        "index_definitions": {
            "ndvi": OVERLAY_FORMULAS["ndvi"],
            "ndmi": OVERLAY_FORMULAS["ndmi"],
        },
        "quality_details": _scientific_quality_details(processing="earth_engine_server_side_reduction"),
        "acquisition_selection": {
            "total_available_count": None,
            "returned_count": 0,
            "truncated": False,
            "selection_policy": _selection_policy(max_acquisitions, (earlier_scene_id, later_scene_id)),
            "max_acquisitions": max_acquisitions,
            "explicitly_requested_scene_ids": [value for value in (earlier_scene_id, later_scene_id) if value],
        },
        "available_acquisitions": [],
        "temporal_comparison": None,
        "spatial_difference": None,
        "missing_data_reasons": [],
        "limitations": [
            "NDVI and Gao NDWI/NDMI are spectral indicators, not direct crop-disease or water-stress diagnoses."
        ],
    }
    try:
        batch = await _fetch_acquisition_batch(
            geojson=geometry,
            start_date=start,
            end_date=end,
            client=client,
            max_acquisitions=max_acquisitions,
            required_scene_ids=[value for value in (earlier_scene_id, later_scene_id) if value],
        )
    except SatelliteServiceError as exc:
        report["status"] = "unavailable"
        report["missing_data_reasons"].append(str(exc))
        return report

    acquisitions = batch.acquisitions
    report["acquisition_selection"] = batch.to_dict()
    report["quality_details"]["processing"] = (
        "earth_engine_server_side_reduction" if client is None else "injected_scene_client"
    )
    report["available_acquisitions"] = [_acquisition_to_dict(item) for item in acquisitions]
    if not acquisitions:
        report["status"] = "no_data"
        report["missing_data_reasons"].append("no_valid_sentinel2_acquisitions")
        return report

    selected_earlier, selected_later, selection_reasons = _select_report_acquisitions(
        acquisitions, earlier_scene_id, later_scene_id
    )
    report["missing_data_reasons"].extend(selection_reasons)
    if (earlier_scene_id and selected_earlier is None) or (later_scene_id and selected_later is None):
        report["missing_data_reasons"].append("requested_scene_not_found_in_geometry_and_date_window")
    if selected_earlier is not None and selected_later is not None:
        try:
            comparison = compare_acquisitions(selected_earlier, selected_later)
            report["temporal_comparison"] = _comparison_to_dict(comparison)
        except IncompatibleSatelliteObservations as exc:
            report["missing_data_reasons"].append(str(exc))
    elif earlier_scene_id or later_scene_id:
        report["missing_data_reasons"].append("two_selected_scenes_required")

    if include_spatial_difference:
        if selected_earlier is None or selected_later is None:
            report["missing_data_reasons"].append("spatial_scene_selection_unavailable")
        elif report["temporal_comparison"] is None:
            report["missing_data_reasons"].append("spatial_comparison_requires_compatible_scenes")
        else:
            try:
                spatial = await compare_scene_maps(
                    geojson=geometry,
                    earlier_scene_id=selected_earlier.scene_id or "",
                    later_scene_id=selected_later.scene_id or "",
                    generate_overlay=generate_overlays,
                    client=spatial_client,
                    plot_id=plot_id or _plot_identifier(geojson),
                )
                report["spatial_difference"] = _spatial_difference_to_dict(spatial)
                if generate_overlays:
                    overlay_paths = report["spatial_difference"].get("overlay_paths") or {}
                    if not all(overlay_paths.get(key) for key in ("ndvi_delta", "ndmi_delta")):
                        report["missing_data_reasons"].append("spatial_overlay_generation_incomplete")
            except SatelliteServiceError as exc:
                report["missing_data_reasons"].append(str(exc))

    if batch.truncated:
        report["missing_data_reasons"].append("acquisition_list_truncated")
    report["status"] = "complete" if not report["missing_data_reasons"] else "partial"
    return report


def _selection_policy(max_acquisitions: int | None, scene_ids: Sequence[str | None]) -> str:
    if max_acquisitions is None:
        return "all_available_chronological"
    if any(scene_ids):
        return "recent_first_with_explicit_scene_preservation"
    return "recent_first_chronological"


def _bound_acquisitions(
    acquisitions: Sequence[SatelliteAcquisition],
    max_acquisitions: int | None,
    required_scene_ids: Sequence[str],
) -> AcquisitionBatch:
    ordered = list(acquisitions)
    total = len(ordered)
    if max_acquisitions is None or total <= max_acquisitions:
        chosen = ordered
    else:
        selected = {item.scene_id: item for item in ordered[-max_acquisitions:]}
        for item in ordered:
            if item.scene_id in required_scene_ids:
                selected[item.scene_id] = item
        chosen = sorted(selected.values(), key=lambda item: (item.observed_at or "", item.scene_id or ""))
    return AcquisitionBatch(
        acquisitions=chosen,
        total_available_count=total,
        truncated=len(chosen) < total,
        selection_policy=_selection_policy(max_acquisitions, required_scene_ids),
        max_acquisitions=max_acquisitions,
        explicitly_requested_scene_ids=list(required_scene_ids),
    )


def _select_report_acquisitions(
    acquisitions: Sequence[SatelliteAcquisition],
    earlier_scene_id: str | None,
    later_scene_id: str | None,
) -> tuple[SatelliteAcquisition | None, SatelliteAcquisition | None, list[str]]:
    if not earlier_scene_id and not later_scene_id:
        if len(acquisitions) < 2:
            return None, None, ["fewer_than_two_acquisitions_for_comparison"]
        return acquisitions[0], acquisitions[-1], []
    earlier = next((item for item in acquisitions if item.scene_id == earlier_scene_id), None)
    later = next((item for item in acquisitions if item.scene_id == later_scene_id), None)
    reasons = []
    if earlier is None:
        reasons.append("earlier_scene_not_available")
    if later is None:
        reasons.append("later_scene_not_available")
    return earlier, later, reasons


def _acquisition_to_dict(acquisition: SatelliteAcquisition) -> dict[str, Any]:
    return {
        "scene_id": acquisition.scene_id,
        "observed_at": acquisition.observed_at,
        "ndvi": acquisition.ndvi,
        "ndmi": acquisition.ndmi,
        "valid_pixel_pct": acquisition.valid_pixel_pct,
        "quality": acquisition.quality,
        "satellite_source": acquisition.satellite_source,
        "bounds": list(acquisition.bounds) if acquisition.bounds is not None else None,
        "quality_details": {
            key: value
            for key, value in acquisition.quality_details.items()
            if key in SAFE_ACQUISITION_QUALITY_FIELDS
        },
    }


def _comparison_to_dict(comparison: SatelliteComparison) -> dict[str, Any]:
    return {
        "earlier_scene_id": comparison.earlier_scene_id,
        "later_scene_id": comparison.later_scene_id,
        "earlier_observed_at": comparison.earlier_observed_at,
        "later_observed_at": comparison.later_observed_at,
        "ndvi_change": comparison.ndvi_change,
        "ndmi_change": comparison.ndmi_change,
        "valid_pixel_pct": comparison.valid_pixel_pct,
        "quality": comparison.quality,
        "bounds": list(comparison.bounds) if comparison.bounds is not None else None,
    }


def _spatial_difference_to_dict(difference: SatelliteSpatialDifference) -> dict[str, Any]:
    return {
        "earlier_scene_id": difference.earlier_scene_id,
        "later_scene_id": difference.later_scene_id,
        "earlier_observed_at": difference.earlier_observed_at,
        "later_observed_at": difference.later_observed_at,
        "shared_valid_pixel_pct": difference.shared_valid_pixel_pct,
        "earlier_valid_pixel_pct": difference.earlier_valid_pixel_pct,
        "later_valid_pixel_pct": difference.later_valid_pixel_pct,
        "quality": difference.quality,
        "bounds": list(difference.bounds),
        "overlay_paths": {
            "ndvi_delta": difference.delta_ndvi_map_path,
            "ndmi_delta": difference.delta_ndmi_map_path,
        },
        "metadata": dict(difference.quality_details),
    }


def compare_acquisitions(
    earlier: SatelliteAcquisition,
    later: SatelliteAcquisition,
) -> SatelliteComparison:
    """Compare two compatible, high-quality optical acquisitions.

    No agronomic threshold is applied. Changes are raw index differences and
    must be interpreted by Backend/Agronomy with other observations.
    """
    if earlier.satellite_source != "sentinel-2" or later.satellite_source != "sentinel-2":
        raise IncompatibleSatelliteObservations("optical_sentinel2_only")
    if not earlier.observed_at or not later.observed_at:
        raise IncompatibleSatelliteObservations("missing_observation_date")
    if not earlier.scene_id or not later.scene_id:
        raise IncompatibleSatelliteObservations("missing_scene_id")
    if earlier.scene_id == later.scene_id:
        raise IncompatibleSatelliteObservations("same_scene")
    if earlier.observed_at >= later.observed_at:
        raise IncompatibleSatelliteObservations("dates_not_chronological")
    if earlier.bounds != later.bounds:
        raise IncompatibleSatelliteObservations("geometry_mismatch")
    for observation in (earlier, later):
        if observation.quality != "good":
            raise IncompatibleSatelliteObservations("observation_quality_not_good")
        if observation.valid_pixel_pct is None or observation.valid_pixel_pct < MIN_VALID_PIXEL_PCT:
            raise IncompatibleSatelliteObservations("observation_coverage_below_threshold")
        if observation.ndvi is None or observation.ndmi is None:
            raise IncompatibleSatelliteObservations("observation_indices_missing")

    return SatelliteComparison(
        earlier_scene_id=earlier.scene_id,
        later_scene_id=later.scene_id,
        earlier_observed_at=earlier.observed_at,
        later_observed_at=later.observed_at,
        ndvi_change=round(later.ndvi - earlier.ndvi, 6),
        ndmi_change=round(later.ndmi - earlier.ndmi, 6),
        valid_pixel_pct=min(earlier.valid_pixel_pct, later.valid_pixel_pct),
        quality="compatible",
        bounds=earlier.bounds,
    )


async def compare_scene_maps(
    *,
    geojson: Mapping[str, Any] | BaseGeometry,
    earlier_scene_id: str,
    later_scene_id: str,
    generate_overlay: bool = True,
    client: SpatialDifferenceClient | None = None,
    plot_id: str | None = None,
) -> SatelliteSpatialDifference:
    """Create clipped pixel-wise NDVI/NDMI deltas for two scene IDs.

    The two IDs are resolved against the Sentinel-2 collection itself; no
    caller-provided raster values are accepted. Sentinel-1 is never used.
    """
    geometry = validate_polygon(geojson)
    effective_plot_id = plot_id or _plot_identifier(geojson)
    if not earlier_scene_id or not later_scene_id or earlier_scene_id == later_scene_id:
        raise IncompatibleSatelliteObservations("distinct_scene_ids_required")
    if client is not None:
        result = await asyncio.to_thread(
            client.compare_scenes,
            geometry,
            earlier_scene_id,
            later_scene_id,
            generate_overlay,
        )
        return _validate_spatial_difference(result)
    return await asyncio.to_thread(
        _observe_earth_engine_spatial_difference,
        geometry,
        earlier_scene_id,
        later_scene_id,
        generate_overlay,
        effective_plot_id,
    )


def compute_spatial_difference(
    earlier_ndvi: Sequence[float | None],
    later_ndvi: Sequence[float | None],
    earlier_ndmi: Sequence[float | None],
    later_ndmi: Sequence[float | None],
    earlier_valid: Sequence[bool],
    later_valid: Sequence[bool],
) -> tuple[list[float | None], list[float | None], float | None]:
    """Compute aligned-array deltas using the intersection of both masks."""
    lengths = {
        len(earlier_ndvi),
        len(later_ndvi),
        len(earlier_ndmi),
        len(later_ndmi),
        len(earlier_valid),
        len(later_valid),
    }
    if len(lengths) != 1:
        raise IncompatibleSatelliteObservations("spatial_grid_shape_mismatch")
    total = len(earlier_ndvi)
    if total == 0:
        return [], [], None
    delta_ndvi: list[float | None] = []
    delta_ndmi: list[float | None] = []
    shared_count = 0
    for index in range(total):
        valid = earlier_valid[index] and later_valid[index]
        if valid:
            shared_count += 1
        delta_ndvi.append(
            round(later_ndvi[index] - earlier_ndvi[index], 6)
            if valid and earlier_ndvi[index] is not None and later_ndvi[index] is not None
            else None
        )
        delta_ndmi.append(
            round(later_ndmi[index] - earlier_ndmi[index], 6)
            if valid and earlier_ndmi[index] is not None and later_ndmi[index] is not None
            else None
        )
    return delta_ndvi, delta_ndmi, round(shared_count * 100.0 / total, 2)


def _validate_spatial_difference(result: SatelliteSpatialDifference) -> SatelliteSpatialDifference:
    if result.quality != "good":
        raise IncompatibleSatelliteObservations("observation_quality_not_good")
    if min(
        result.shared_valid_pixel_pct,
        result.earlier_valid_pixel_pct,
        result.later_valid_pixel_pct,
    ) < MIN_VALID_PIXEL_PCT:
        raise IncompatibleSatelliteObservations("shared_valid_coverage_below_threshold")
    return result


def _normalize_acquisitions(
    acquisitions: Sequence[SatelliteAcquisition],
    geometry: BaseGeometry,
    start: date,
    end: date,
) -> list[SatelliteAcquisition]:
    normalized: list[SatelliteAcquisition] = []
    seen: set[tuple[str | None, str]] = set()
    bounds = tuple(float(value) for value in geometry.bounds)
    for acquisition in acquisitions:
        if acquisition.satellite_source != "sentinel-2" or not acquisition.observed_at:
            continue
        try:
            observed = date.fromisoformat(acquisition.observed_at[:10])
        except (TypeError, ValueError):
            continue
        if observed < start or observed > end:
            continue
        key = (acquisition.scene_id, acquisition.observed_at[:10])
        if key in seen:
            continue
        seen.add(key)
        normalized.append(
            SatelliteAcquisition(
                scene_id=acquisition.scene_id,
                observed_at=acquisition.observed_at,
                ndvi=acquisition.ndvi,
                ndmi=acquisition.ndmi,
                valid_pixel_pct=acquisition.valid_pixel_pct,
                quality=acquisition.quality,
                satellite_source="sentinel-2",
                bounds=acquisition.bounds or bounds,
                quality_details=dict(acquisition.quality_details),
            )
        )
    return sorted(normalized, key=lambda item: (item.observed_at or "", item.scene_id or ""))


def sample_optical() -> SatelliteObservation:
    """Explicit test/demo fixture; never used as a live fallback."""
    return SatelliteObservation(0.68, 0.21, "2026-10-11", 86.0, "sentinel-2", "sample")


def missing_optical(
    reason: str = "no_scene",
    *,
    quality_details: dict[str, Any] | None = None,
) -> SatelliteObservation:
    return SatelliteObservation(
        None,
        None,
        None,
        None,
        None,
        "missing",
        reason=reason,
        quality_details=quality_details or {},
    )


def _observation_freshness(observed_at: str, reference_date: date) -> str:
    """Classify an observation date relative to the requested analysis date."""
    try:
        observed = date.fromisoformat(str(observed_at)[:10])
    except (TypeError, ValueError):
        return "invalid"
    age_days = (reference_date - observed).days
    if age_days < 0:
        return "invalid"
    return "fresh" if age_days <= MAX_OBSERVATION_AGE_DAYS else "stale"


def _acquisition_is_eligible(acquisition: SatelliteAcquisition, reference_date: date) -> bool:
    """Apply the recommendation optical gate to a time-series summary."""
    if acquisition.satellite_source != "sentinel-2" or not acquisition.observed_at:
        return False
    if _observation_freshness(acquisition.observed_at, reference_date) != "fresh":
        return False
    values = (acquisition.ndvi, acquisition.ndmi, acquisition.valid_pixel_pct)
    if any(value is None or not math.isfinite(value) for value in values):
        return False
    return acquisition.valid_pixel_pct >= MIN_VALID_PIXEL_PCT


def _validate_optical_freshness(
    observation: SatelliteObservation,
    *,
    reference_date: date,
) -> SatelliteObservation:
    """Reject stale/invalid optical observations without returning their values."""
    if observation.satellite_source not in {"sentinel-2", "offline"}:
        return observation
    if observation.ndvi_observed_at is None:
        return observation
    freshness = _observation_freshness(observation.ndvi_observed_at, reference_date)
    if freshness == "fresh":
        observation.quality_details = {**observation.quality_details, "freshness": freshness}
        return observation
    reason = "stale_observation" if freshness == "stale" else "invalid_observation_date"
    return missing_optical(
        reason,
        quality_details={
            **observation.quality_details,
            "observed_at": observation.ndvi_observed_at,
            "reference_date": reference_date.isoformat(),
            "freshness": freshness,
        },
    )


def _optical_is_usable(observation: SatelliteObservation) -> bool:
    """Return whether optical data is complete enough to skip radar fallback."""
    if observation.satellite_source not in {"sentinel-2", "offline"}:
        return False
    if observation.valid_pixel_pct is None or observation.valid_pixel_pct < MIN_VALID_PIXEL_PCT:
        return False
    if observation.ndvi is None or observation.ndwi is None:
        return False
    return observation.quality not in {None, "", "missing", "low_valid_pixels", "incomplete_optical"}


def _optical_rejection_reason(observation: SatelliteObservation) -> str:
    if observation.reason:
        return observation.reason
    if observation.satellite_source not in {"sentinel-2", "offline"} or observation.ndvi_observed_at is None:
        return "no_sentinel2_scene"
    if observation.valid_pixel_pct is None:
        return "optical_valid_pixel_pct_missing"
    if observation.valid_pixel_pct < MIN_VALID_PIXEL_PCT:
        return "optical_low_valid_pixels"
    if observation.ndvi is None or observation.ndwi is None:
        return "optical_indices_incomplete"
    if not observation.quality or observation.quality == "missing":
        return "optical_quality_missing"
    return "optical_unusable"


def maybe_sentinel1_fallback(optical: SatelliteObservation, radar: SatelliteObservation | None = None) -> SatelliteObservation:
    """Compatibility helper: never labels an absent radar scene as success."""
    if optical.satellite_source == "sentinel-1" or _optical_is_usable(optical):
        return optical
    if radar is not None and radar.satellite_source == "sentinel-1" and radar.ndvi is None:
        radar.radar_fallback = True
        radar.quality = "radar_fallback"
        radar.reason = _optical_rejection_reason(optical)
        radar.quality_details = {
            **optical.quality_details,
            **radar.quality_details,
            "optical_rejection_reason": radar.reason,
            "optical_valid_pixel_pct": optical.valid_pixel_pct,
            "optical_quality": optical.quality,
        }
        return radar
    return optical


def _observe_earth_engine(
    geometry: BaseGeometry,
    start: date,
    end: date,
    generate_overlay: bool,
    plot_id: str | None = None,
    scene_id: str | None = None,
) -> SatelliteObservation:
    try:
        import ee  # type: ignore
    except ImportError as exc:
        raise EarthEngineUnavailable("earthengine_not_installed") from exc
    from app.core.config import settings

    if not settings.gee_project_id:
        raise EarthEngineUnavailable("gee_project_id_missing")
    try:
        _initialize_ee(ee, settings.gee_project_id, settings.gee_credentials_path)
        region = ee.Geometry(geometry.__geo_interface__)
        collection = (
            ee.ImageCollection(OPTICAL_COLLECTION).filterBounds(region)
            .filterDate(start.isoformat(), (end + timedelta(days=1)).isoformat())
            .sort("system:time_start", False)
        )
        if scene_id:
            collection = collection.filter(ee.Filter.eq("system:index", scene_id))
        if not collection.size().getInfo():
            return missing_optical("no_sentinel2_scene")

        def mask_scl(image: Any) -> Any:
            scl = image.select("SCL")
            # 0 no data; 1 saturated/defective; 2 dark/shadow; 3 shadow;
            # 8/9/10 cloud/cirrus; 11 snow/ice.
            mask = scl.neq(0).And(scl.neq(1)).And(scl.neq(2)).And(scl.neq(3)).And(scl.neq(8)).And(scl.neq(9)).And(scl.neq(10)).And(scl.neq(11))
            return image.updateMask(mask)

        image = ee.Image(collection.map(mask_scl).first())
        available_bands = tuple(str(value) for value in image.bandNames().getInfo())
        missing_bands = missing_required_bands(available_bands)
        if missing_bands:
            return SatelliteObservation(
                None,
                None,
                None,
                None,
                "sentinel-2",
                "missing_bands",
                reason="missing_required_bands",
                quality_details={
                    "collection": OPTICAL_COLLECTION,
                    "available_bands": available_bands,
                    "missing_bands": missing_bands,
                },
            )
        # Harmonized L2A SR is scaled by 10,000; convert before calculating ratios.
        reflectance = image.select(list(REQUIRED_OPTICAL_BANDS)).divide(10000)
        ndvi = reflectance.normalizedDifference(["B8", "B4"]).rename("NDVI")
        ndwi = reflectance.normalizedDifference(["B8", "B11"]).rename("NDWI_GAO")
        # The SCL mask is already applied to the image. Reducing the masks of
        # all required bands prevents a missing SWIR pixel from being counted
        # as valid merely because B04/B08 were usable.
        valid = image.select(list(REQUIRED_OPTICAL_BANDS)).mask().reduce(ee.Reducer.min()).rename("valid")
        stats = valid.reduceRegion(ee.Reducer.mean(), region, 10, maxPixels=1_000_000, bestEffort=True).getInfo()
        valid_pct = round(float(stats.get("valid", 0.0)) * 100.0, 2) if stats.get("valid") is not None else None
        props = image.getInfo().get("properties", {})
        observed = _timestamp_to_date(props.get("system:time_start"))
        scene_id = _scene_identifier(props)
        observation = SatelliteObservation(
            ndvi=_region_mean(ndvi, region, ee), ndwi=_region_mean(ndwi, region, ee),
            ndvi_observed_at=observed, valid_pixel_pct=valid_pct,
            satellite_source="sentinel-2", quality="good" if valid_pct is not None and valid_pct >= MIN_VALID_PIXEL_PCT else "low_valid_pixels",
            bounds=tuple(float(v) for v in geometry.bounds),
            quality_details={
                "collection": OPTICAL_COLLECTION,
                "cloud_mask": "SCL",
                "required_bands": REQUIRED_OPTICAL_BANDS,
                "ndvi_formula": OVERLAY_FORMULAS["ndvi"],
                "ndwi_formula": OVERLAY_FORMULAS["ndmi"],
            },
        )
        observation.quality_details["overlay_metadata"] = {
            index_type: _overlay_metadata(index_type, observed, observation.bounds, None)
            for index_type in ("ndvi", "ndmi")
        }
        if generate_overlay and observed:
            geometry_digest = _geometry_digest(geometry)
            observation.vigor_map_path = _render_overlay(
                ndvi,
                region,
                observed,
                ee,
                index_type="ndvi",
                plot_id=plot_id,
                scene_id=scene_id,
                geometry_digest=geometry_digest,
            )
            observation.ndmi_map_path = _render_overlay(
                ndwi,
                region,
                observed,
                ee,
                index_type="ndmi",
                plot_id=plot_id,
                scene_id=scene_id,
                geometry_digest=geometry_digest,
            )
            observation.quality_details["overlay_metadata"] = {
                index_type: _overlay_metadata(
                    index_type,
                    observed,
                    observation.bounds,
                    path,
                )
                for index_type, path in (
                    ("ndvi", observation.vigor_map_path),
                    ("ndmi", observation.ndmi_map_path),
                )
            }
        return observation
    except EarthEngineUnavailable:
        raise
    except Exception as exc:
        raise SatelliteServiceError("earth_engine_request_failed") from exc


def _observe_earth_engine_series(
    geometry: BaseGeometry,
    start: date,
    end: date,
    max_acquisitions: int | None = None,
    required_scene_ids: Sequence[str] = (),
) -> AcquisitionBatch:
    """Reduce the recent Sentinel-2 set plus explicit scenes in one batch."""
    try:
        import ee  # type: ignore
    except ImportError as exc:
        raise EarthEngineUnavailable("earthengine_not_installed") from exc
    from app.core.config import settings

    if not settings.gee_project_id:
        raise EarthEngineUnavailable("gee_project_id_missing")
    try:
        _initialize_ee(ee, settings.gee_project_id, settings.gee_credentials_path)
        region = ee.Geometry(geometry.__geo_interface__)
        collection = (
            ee.ImageCollection(OPTICAL_COLLECTION)
            .filterBounds(region)
            .filterDate(start.isoformat(), (end + timedelta(days=1)).isoformat())
            .sort("system:time_start")
        )
        total_available_count = int(collection.size().getInfo())
        requested = list(dict.fromkeys(str(value) for value in required_scene_ids if value))

        def preserve_scene_identifier(image: Any) -> Any:
            image = ee.Image(image)
            return image.set("qatra_scene_id", image.get("system:index"))

        if max_acquisitions is not None:
            if max_acquisitions <= 0:
                raise SatelliteServiceError("invalid_max_acquisitions")
            recent = collection.sort("system:time_start", False).limit(max_acquisitions).map(preserve_scene_identifier)
            if requested:
                explicit = collection.filter(ee.Filter.inList("system:index", requested)).map(preserve_scene_identifier)
                recent_without_explicit = recent.filter(
                    ee.Filter.Not(ee.Filter.inList("system:index", requested))
                )
                # Collection.distinct() returns a FeatureCollection in the
                # Earth Engine Python client, which would break the image map
                # below. Remove requested IDs from the recent subset, then
                # merge their image collection back exactly once.
                collection = recent_without_explicit.merge(explicit).sort("system:time_start")
            else:
                collection = recent.sort("system:time_start")
        else:
            collection = collection.map(preserve_scene_identifier)
        count = int(collection.size().getInfo())
        if count == 0:
            return AcquisitionBatch(
                [], total_available_count, False,
                _selection_policy(max_acquisitions, requested), max_acquisitions, requested,
            )

        # Sentinel-2 SR scenes in one collection share the required band
        # schema. Check it once instead of issuing band/property requests per
        # image. Missing-band output remains explicit and null-valued.
        first_bands = tuple(str(value) for value in ee.Image(collection.first()).bandNames().getInfo())
        missing_bands = missing_required_bands(first_bands)

        if missing_bands:
            features = collection.map(
                lambda image: ee.Feature(
                    None,
                    {
                        "scene_id": image.get("qatra_scene_id"),
                        "observed_ms": image.get("system:time_start"),
                    },
                )
            ).getInfo().get("features", [])
            parsed = _parse_batched_features(
                features,
                geometry,
                start,
                end,
                quality="missing_bands",
                quality_details={"available_bands": first_bands, "missing_bands": missing_bands},
            )
            return AcquisitionBatch(
                parsed,
                total_available_count,
                len(parsed) < total_available_count,
                _selection_policy(max_acquisitions, requested),
                max_acquisitions,
                requested,
            )

        def summarize(image: Any) -> Any:
            scl = image.select("SCL")
            mask = (
                scl.neq(0)
                .And(scl.neq(1))
                .And(scl.neq(2))
                .And(scl.neq(3))
                .And(scl.neq(8))
                .And(scl.neq(9))
                .And(scl.neq(10))
                .And(scl.neq(11))
            )
            masked = image.updateMask(mask)
            reflectance = masked.select(list(REQUIRED_OPTICAL_BANDS)).divide(10000)
            ndvi = reflectance.normalizedDifference(["B8", "B4"]).rename("NDVI")
            ndmi = reflectance.normalizedDifference(["B8", "B11"]).rename("NDMI_GAO")
            valid = masked.select(list(REQUIRED_OPTICAL_BANDS)).mask().reduce(ee.Reducer.min()).rename("valid")
            summary = ee.Image.cat([ndvi, ndmi, valid]).reduceRegion(
                ee.Reducer.mean(),
                region,
                10,
                maxPixels=1_000_000,
                bestEffort=True,
            )
            return ee.Feature(
                None,
                {
                    "scene_id": image.get("qatra_scene_id"),
                    "observed_ms": image.get("system:time_start"),
                    "ndvi": summary.get("NDVI"),
                    "ndmi": summary.get("NDMI_GAO"),
                    "valid_fraction": summary.get("valid"),
                },
            )

        features = collection.map(summarize).getInfo().get("features", [])
        parsed = _parse_batched_features(features, geometry, start, end)
        return AcquisitionBatch(
            parsed,
            total_available_count,
            len(parsed) < total_available_count,
            _selection_policy(max_acquisitions, requested),
            max_acquisitions,
            requested,
        )
    except EarthEngineUnavailable:
        raise
    except Exception as exc:
        raise SatelliteServiceError("earth_engine_request_failed") from exc


def _observe_earth_engine_spatial_difference(
    geometry: BaseGeometry,
    earlier_scene_id: str,
    later_scene_id: str,
    generate_overlay: bool,
    plot_id: str | None = None,
) -> SatelliteSpatialDifference:
    """Resolve two scenes and compute masked deltas on the later B8 grid."""
    try:
        import ee  # type: ignore
    except ImportError as exc:
        raise EarthEngineUnavailable("earthengine_not_installed") from exc
    from app.core.config import settings

    if not settings.gee_project_id:
        raise EarthEngineUnavailable("gee_project_id_missing")
    try:
        _initialize_ee(ee, settings.gee_project_id, settings.gee_credentials_path)
        region = ee.Geometry(geometry.__geo_interface__)
        scene_filter = _spatial_scene_filter(ee, (earlier_scene_id, later_scene_id))
        selected = ee.ImageCollection(OPTICAL_COLLECTION).filter(scene_filter).sort("system:time_start")
        metadata_features = selected.map(
            lambda image: ee.Feature(
                None,
                {
                    "scene_id": image.get("system:index"),
                    "product_id": image.get("PRODUCT_ID"),
                    "observed_ms": image.get("system:time_start"),
                    "band_names": image.bandNames(),
                },
            )
        ).getInfo().get("features", [])
        if len(metadata_features) != 2:
            raise IncompatibleSatelliteObservations("scene_not_found")
        metadata = _parse_spatial_scene_metadata(metadata_features)
        if earlier_scene_id not in metadata or later_scene_id not in metadata:
            raise IncompatibleSatelliteObservations("scene_not_found")
        earlier_observed = _timestamp_to_date(metadata[earlier_scene_id].get("observed_ms"))
        later_observed = _timestamp_to_date(metadata[later_scene_id].get("observed_ms"))
        if not earlier_observed or not later_observed or earlier_observed >= later_observed:
            raise IncompatibleSatelliteObservations("dates_not_chronological")

        earlier_system_id = metadata[earlier_scene_id].get("scene_id")
        later_system_id = metadata[later_scene_id].get("scene_id")
        if not earlier_system_id or not later_system_id:
            raise IncompatibleSatelliteObservations("scene_not_found")
        resolved = ee.ImageCollection(OPTICAL_COLLECTION).filter(
            ee.Filter.inList("system:index", [earlier_system_id, later_system_id])
        )
        earlier_image = ee.Image(
            resolved.filter(ee.Filter.eq("system:index", earlier_system_id)).first()
        )
        later_image = ee.Image(
            resolved.filter(ee.Filter.eq("system:index", later_system_id)).first()
        )
        earlier_bands = tuple(str(value) for value in metadata[earlier_scene_id].get("band_names", ()))
        later_bands = tuple(str(value) for value in metadata[later_scene_id].get("band_names", ()))
        missing_earlier = missing_required_bands(earlier_bands)
        missing_later = missing_required_bands(later_bands)
        if missing_earlier or missing_later:
            raise IncompatibleSatelliteObservations("missing_required_bands")

        earlier_ndvi, earlier_ndmi, earlier_valid = _masked_scene_indices(earlier_image, ee)
        later_ndvi, later_ndmi, later_valid = _masked_scene_indices(later_image, ee)
        target_projection = later_image.select("B8").projection()
        # Keep alignment lazy. ``reproject`` forces an expensive computation
        # during every downstream reduction/thumbnail request; setting the
        # default projection preserves the later B08 10 m grid without
        # eagerly resampling either scene.
        earlier_ndvi = earlier_ndvi.setDefaultProjection(target_projection)
        earlier_ndmi = earlier_ndmi.setDefaultProjection(target_projection)
        earlier_valid = earlier_valid.setDefaultProjection(target_projection)
        later_ndvi = later_ndvi.setDefaultProjection(target_projection)
        later_ndmi = later_ndmi.setDefaultProjection(target_projection)
        later_valid = later_valid.setDefaultProjection(target_projection)
        earlier_valid = earlier_valid.rename("earlier_valid")
        later_valid = later_valid.rename("later_valid")
        shared_valid = earlier_valid.And(later_valid).rename("shared_valid")
        delta_ndvi = later_ndvi.subtract(earlier_ndvi).updateMask(shared_valid).rename("delta_NDVI")
        delta_ndmi = later_ndmi.subtract(earlier_ndmi).updateMask(shared_valid).rename("delta_NDMI")
        stats = ee.Image.cat([earlier_valid, later_valid, shared_valid]).reduceRegion(
            ee.Reducer.mean(),
            region,
            10,
            crs=target_projection,
            maxPixels=1_000_000,
            bestEffort=True,
        ).getInfo()
        earlier_pct = _fraction_to_pct(stats.get("earlier_valid"))
        later_pct = _fraction_to_pct(stats.get("later_valid"))
        shared_pct = _fraction_to_pct(stats.get("shared_valid"))
        # Earth Engine renames the duplicate valid bands deterministically;
        # fail closed if any coverage statistic is absent.
        values = [value for value in (earlier_pct, later_pct, shared_pct) if value is not None]
        if len(values) != 3 or min(values) < MIN_VALID_PIXEL_PCT:
            raise IncompatibleSatelliteObservations("shared_valid_coverage_below_threshold")

        bounds = tuple(float(value) for value in geometry.bounds)
        difference = SatelliteSpatialDifference(
            earlier_scene_id=earlier_scene_id,
            later_scene_id=later_scene_id,
            earlier_observed_at=earlier_observed,
            later_observed_at=later_observed,
            delta_ndvi_map_path=None,
            delta_ndmi_map_path=None,
            shared_valid_pixel_pct=shared_pct,
            earlier_valid_pixel_pct=earlier_pct,
            later_valid_pixel_pct=later_pct,
            quality="good",
            bounds=bounds,
            quality_details={
                "collection": OPTICAL_COLLECTION,
                **_scientific_quality_details(processing="aligned_spatial_difference"),
                "required_bands": REQUIRED_OPTICAL_BANDS,
                "grid_alignment": "later_scene_B8_projection",
                "ndvi_formula": OVERLAY_FORMULAS["ndvi"],
                "ndmi_formula": OVERLAY_FORMULAS["ndmi"],
                "delta_ndvi_formula": OVERLAY_FORMULAS["ndvi_delta"],
                "delta_ndmi_formula": OVERLAY_FORMULAS["ndmi_delta"],
            },
        )
        if generate_overlay:
            geometry_digest = _geometry_digest(geometry)
            pair_id = f"{earlier_scene_id}__{later_scene_id}"
            difference.delta_ndvi_map_path = _render_overlay(
                delta_ndvi,
                region,
                later_observed,
                ee,
                index_type="ndvi_delta",
                plot_id=plot_id,
                scene_id=pair_id,
                geometry_digest=geometry_digest,
            )
            difference.delta_ndmi_map_path = _render_overlay(
                delta_ndmi,
                region,
                later_observed,
                ee,
                index_type="ndmi_delta",
                plot_id=plot_id,
                scene_id=pair_id,
                geometry_digest=geometry_digest,
            )
            difference.quality_details["overlay_metadata"] = {
                "ndvi_delta": _overlay_metadata(
                    "ndvi_delta", later_observed, bounds, difference.delta_ndvi_map_path
                ),
                "ndmi_delta": _overlay_metadata(
                    "ndmi_delta", later_observed, bounds, difference.delta_ndmi_map_path
                ),
            }
        return difference
    except (EarthEngineUnavailable, IncompatibleSatelliteObservations):
        raise
    except Exception as exc:
        raise SatelliteServiceError("earth_engine_spatial_difference_failed") from exc


async def generate_scene_overlays(
    *, geojson: Mapping[str, Any], plot_id: str, scene_id: str, observed: str,
) -> dict[str, str | None]:
    """Render indices for the exact acquisition selected in the plot analysis."""
    geometry = validate_polygon(geojson)

    def render() -> dict[str, str | None]:
        import ee
        from app.core.config import settings

        try:
            _initialize_ee(ee, settings.gee_project_id, settings.gee_credentials_path)
            region = ee.Geometry(geometry.__geo_interface__)
            image = ee.Image(ee.ImageCollection(OPTICAL_COLLECTION).filter(
                ee.Filter.eq("system:index", scene_id)
            ).filterBounds(region).first())
            ndvi, ndmi, _ = _masked_scene_indices(image, ee)
            return {
                key: _render_overlay(
                    index, region, observed, ee, index_type=key, plot_id=plot_id,
                    scene_id=scene_id, geometry_digest=_geometry_digest(geometry),
                )
                for key, index in (("ndvi", ndvi), ("ndmi", ndmi))
            }
        except SatelliteServiceError:
            raise
        except Exception as exc:
            raise SatelliteServiceError("earth_engine_index_overlay_failed") from exc

    return await asyncio.to_thread(render)


def _masked_scene_indices(image: Any, ee: Any) -> tuple[Any, Any, Any]:
    scl = image.select("SCL")
    mask = (
        scl.neq(0)
        .And(scl.neq(1))
        .And(scl.neq(2))
        .And(scl.neq(3))
        .And(scl.neq(8))
        .And(scl.neq(9))
        .And(scl.neq(10))
        .And(scl.neq(11))
    )
    masked = image.updateMask(mask)
    reflectance = masked.select(list(REQUIRED_OPTICAL_BANDS)).divide(10000)
    ndvi = reflectance.normalizedDifference(["B8", "B4"]).rename("NDVI")
    ndmi = reflectance.normalizedDifference(["B8", "B11"]).rename("NDMI_GAO")
    valid = masked.select(list(REQUIRED_OPTICAL_BANDS)).mask().reduce(ee.Reducer.min()).rename("valid")
    return ndvi, ndmi, valid


def _fraction_to_pct(*values: Any) -> float | None:
    for value in values:
        if value is not None:
            try:
                return round(float(value) * 100.0, 2)
            except (TypeError, ValueError):
                return None
    return None


def _parse_batched_features(
    features: Sequence[Mapping[str, Any]],
    geometry: BaseGeometry,
    start: date,
    end: date,
    *,
    quality: str | None = None,
    quality_details: Mapping[str, Any] | None = None,
) -> list[SatelliteAcquisition]:
    """Convert one server-side FeatureCollection response into acquisitions."""
    details = {
        "collection": OPTICAL_COLLECTION,
        **_scientific_quality_details(processing="server_side_batched"),
        **(quality_details or {}),
    }
    acquisitions: list[SatelliteAcquisition] = []
    for feature in features:
        properties = feature.get("properties", feature)
        observed = _timestamp_to_date(properties.get("observed_ms"))
        ndvi = _optional_float(properties.get("ndvi"))
        ndmi = _optional_float(properties.get("ndmi"))
        valid_fraction = _optional_float(properties.get("valid_fraction"))
        valid_pct = round(valid_fraction * 100.0, 2) if valid_fraction is not None else None
        item_quality = quality or ("good" if valid_pct is not None and valid_pct >= MIN_VALID_PIXEL_PCT else "low_valid_pixels")
        acquisitions.append(
            SatelliteAcquisition(
                scene_id=str(properties["scene_id"]) if properties.get("scene_id") else None,
                observed_at=observed,
                ndvi=None if quality else ndvi,
                ndmi=None if quality else ndmi,
                valid_pixel_pct=None if quality else valid_pct,
                quality=item_quality,
                bounds=tuple(float(value) for value in geometry.bounds),
                quality_details=dict(details),
            )
        )
    return _normalize_acquisitions(acquisitions, geometry, start, end)


def _observe_sentinel1(geometry: BaseGeometry, start: date, end: date) -> SatelliteObservation | None:
    try:
        import ee  # type: ignore
        from app.core.config import settings
        if not settings.gee_project_id:
            return None
        _initialize_ee(ee, settings.gee_project_id, settings.gee_credentials_path)
        region = ee.Geometry(geometry.__geo_interface__)
        collection = ee.ImageCollection(RADAR_COLLECTION).filterBounds(region).filterDate(start.isoformat(), (end + timedelta(days=1)).isoformat()).sort("system:time_start", False)
        if not collection.size().getInfo():
            return None
        image = ee.Image(collection.first()).getInfo()
        return SatelliteObservation(None, None, _timestamp_to_date(image.get("properties", {}).get("system:time_start")), None, "sentinel-1", "radar_fallback", bounds=tuple(float(v) for v in geometry.bounds), quality_details={"collection": RADAR_COLLECTION})
    except Exception as exc:
        logger.warning("Sentinel-1 fallback unavailable: %s", type(exc).__name__)
        return None


def _read_offline_scene(
    directory: Path,
    geometry: BaseGeometry,
    *,
    reference_date: date,
) -> SatelliteObservation | None:
    if not directory.is_dir():
        return None
    stale_observations: list[str] = []
    for manifest in sorted(directory.glob("*.json")):
        try:
            data = json.loads(manifest.read_text(encoding="utf-8"))
            if data.get("type") not in {"qatra-satellite-scene", "sentinel-2-scene"}:
                continue
            scene_bounds = data.get("bounds")
            if scene_bounds:
                scene = shape({
                    "type": "Polygon",
                    "coordinates": [[
                        [scene_bounds[0], scene_bounds[1]],
                        [scene_bounds[2], scene_bounds[1]],
                        [scene_bounds[2], scene_bounds[3]],
                        [scene_bounds[0], scene_bounds[3]],
                        [scene_bounds[0], scene_bounds[1]],
                    ]],
                })
                if not geometry.intersects(scene):
                    continue
            if not data.get("observed_at") or data.get("ndvi") is None or data.get("valid_pixel_pct") is None:
                continue
            observed_at = str(data["observed_at"])
            freshness = _observation_freshness(observed_at, reference_date)
            if freshness != "fresh":
                if freshness == "stale":
                    stale_observations.append(observed_at[:10])
                continue
            return SatelliteObservation(float(data["ndvi"]), _optional_float(data.get("ndwi")), observed_at[:10], float(data["valid_pixel_pct"]), "sentinel-2", "offline", vigor_map_path=data.get("vigor_map_path"), bounds=tuple(scene_bounds) if scene_bounds else tuple(float(v) for v in geometry.bounds), quality_details={"manifest": str(manifest), "freshness": "fresh"})
        except (OSError, ValueError, TypeError, KeyError, json.JSONDecodeError):
            logger.warning("Ignoring invalid offline satellite manifest: %s", manifest.name)
    if stale_observations:
        return missing_optical(
            "stale_offline_scene",
            quality_details={"stale_observed_at": sorted(stale_observations)},
        )
    return None


def _initialize_ee(ee: Any, project: str, credentials_path: str) -> None:
    try:
        if credentials_path:
            # Scope the configured key for Earth Engine without changing the
            # process-wide credentials used by other Google integrations.
            credentials = ee.ServiceAccountCredentials(key_file=credentials_path)
            ee.Initialize(credentials=credentials, project=project)
        else:
            # Preserve interactive Earth Engine sign-ins and application defaults.
            ee.Initialize(project=project)
    except Exception as exc:
        # The SDK wraps project setup failures in EEException. Expose only
        # stable reason codes, never the provider's project or account details.
        message = str(exc).lower()
        if "not registered to use earth engine" in message:
            reason = "earth_engine_project_not_registered"
        elif "earthengine.googleapis.com" in message and ("disabled" in message or "not been used" in message):
            reason = "earth_engine_api_disabled"
        elif "serviceusage.services.use" in message or "permission denied" in message or "required permission" in message:
            reason = "earth_engine_permission_denied"
        else:
            reason = "earth_engine_authentication_failed"
        raise EarthEngineUnavailable(reason) from exc


def _render_overlay(
    index_image: Any,
    region: Any,
    observed: str,
    ee: Any,
    *,
    index_type: str = "ndvi",
    plot_id: str | None = None,
    scene_id: str | None = None,
    geometry_digest: str | None = None,
) -> str | None:
    from app.core.config import settings

    index_type, palette, _ = _overlay_spec(index_type)
    output_dir = Path(settings.satellite_overlay_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    output = output_dir / f"{_overlay_filename(observed, index_type=index_type, plot_id=plot_id, scene_id=scene_id, geometry_digest=geometry_digest)}.png"
    temporary_path: Path | None = None
    try:
        # clip() is important: region controls the thumbnail viewport, but does
        # not by itself mask pixels outside the parcel. Existing cloud/no-data
        # masks are preserved by clip() and therefore remain transparent in PNG.
        clipped_image = index_image.clip(region)
        url = clipped_image.visualize(
            min=-1,
            max=1,
            palette=list(palette),
            forceRgbOutput=True,
        ).getThumbURL({"region": region, "dimensions": 1024, "format": "png"})
        # A UUID staging name avoids collisions between workers. The final
        # replace is atomic on the same filesystem.
        temporary_path = output_dir / f".overlay-{uuid.uuid4().hex}.tmp"
        urllib.request.urlretrieve(url, str(temporary_path))
        os.replace(temporary_path, output)
        temporary_path = None
        return str(output)
    except Exception as exc:
        logger.warning("%s overlay generation failed: %s", index_type.upper(), type(exc).__name__)
        return None
    finally:
        if temporary_path:
            try:
                os.unlink(temporary_path)
            except OSError:
                pass


def _plot_identifier(geojson: Mapping[str, Any] | BaseGeometry | None) -> str | None:
    if not isinstance(geojson, Mapping):
        return None
    properties = geojson.get("properties")
    if isinstance(properties, Mapping):
        value = properties.get("plot_id") or properties.get("public_id") or properties.get("id")
        return str(value) if value is not None else None
    return None


def _scene_identifier(properties: Mapping[str, Any]) -> str | None:
    for key in ("PRODUCT_ID", "system:index", "system:id"):
        value = properties.get(key)
        if value:
            return str(value)
    return None


def _parse_spatial_scene_metadata(
    features: Sequence[Mapping[str, Any]],
) -> dict[str, Mapping[str, Any]]:
    """Index one bounded Earth Engine metadata response by both scene IDs."""
    metadata: dict[str, Mapping[str, Any]] = {}
    for feature in features:
        properties = feature.get("properties", {})
        if not isinstance(properties, Mapping):
            continue
        for key in ("scene_id", "product_id"):
            value = properties.get(key)
            if value:
                metadata[str(value)] = properties
    return metadata


def _spatial_scene_filter(ee: Any, scene_ids: Sequence[str]) -> Any:
    """Build the cheapest lookup filter while retaining mixed-ID support."""
    product_ids = [scene_id for scene_id in scene_ids if "_MSIL2A_" in scene_id]
    system_ids = [scene_id for scene_id in scene_ids if scene_id not in product_ids]
    filters = []
    if product_ids:
        filters.append(ee.Filter.inList("PRODUCT_ID", product_ids))
    if system_ids:
        filters.append(ee.Filter.inList("system:index", system_ids))
    if len(filters) == 1:
        return filters[0]
    return ee.Filter.Or(*filters)


def _safe_filename_token(value: str | None, fallback: str) -> str:
    token = re.sub(r"[^A-Za-z0-9._-]+", "-", value or "").strip("-._")
    return token or fallback


def _plot_filename_token(plot_id: str | None) -> str:
    """Plot token used by previously saved overlays."""
    if not plot_id:
        return "plot-no-id"
    original = str(plot_id)
    slug = _safe_filename_token(original, "plot")[:32]
    identity = hashlib.sha256(original.encode("utf-8")).hexdigest()
    return f"{slug}_{identity}"


def _overlay_digest(value: str) -> str:
    # Preserve all SHA-256 bits in a compact, case-insensitive filename.
    digest = hashlib.sha256(value.encode("utf-8")).digest()
    return base64.b32encode(digest).decode("ascii").rstrip("=")


def _overlay_prefix(index_type: str, plot_id: str | None, geometry_digest: str | None, date_token: str) -> str:
    # Hash the plot and geometry together to leave room for the parent path
    # on Windows. The human-readable slug is never used as the identity.
    slug = _safe_filename_token(plot_id, "plot")[:12]
    identity = _overlay_digest(json.dumps([plot_id, geometry_digest], separators=(",", ":")))
    return f"{index_type}_{slug}_{identity}_{date_token}_"


def _overlay_filename(
    observed: str,
    *,
    index_type: str = "ndvi",
    plot_id: str | None = None,
    scene_id: str | None = None,
    geometry_digest: str | None = None,
) -> str:
    """Return a safe deterministic filename scoped to plot, geometry, and scene."""
    index_type, _, _ = _overlay_spec(index_type)
    date_token = _safe_filename_token(observed, "unknown-date")
    prefix = _overlay_prefix(index_type, plot_id, geometry_digest, date_token)
    return prefix + _overlay_digest(scene_id or "unknown-scene")


def _overlay_spec(index_type: str) -> tuple[str, tuple[str, ...], str]:
    """Return the canonical overlay key, palette, and formula."""
    aliases = {
        "ndvi": "ndvi",
        "ndmi": "ndmi",
        "ndwi": "ndmi",
        "gao_ndwi": "ndmi",
        "ndvi_delta": "ndvi_delta",
        "ndmi_delta": "ndmi_delta",
    }
    canonical = aliases.get(index_type.lower())
    if canonical is None:
        raise SatelliteServiceError(f"unsupported_overlay_index:{index_type}")
    return canonical, OVERLAY_PALETTES[canonical], OVERLAY_FORMULAS[canonical]


def _overlay_metadata(
    index_type: str,
    observed: str,
    bounds: tuple[float, float, float, float] | None,
    path: str | None,
) -> dict[str, Any]:
    canonical, palette, formula = _overlay_spec(index_type)
    return {
        "index_type": canonical,
        "formula": formula,
        "observed_at": observed,
        "bounds": list(bounds) if bounds is not None else None,
        "palette": list(palette),
        "path": path,
    }


def _geometry_digest(geometry: BaseGeometry) -> str:
    payload = json.dumps(geometry.__geo_interface__, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def find_overlay_path(
    *,
    plot_id: str,
    geometry: BaseGeometry,
    observed: str,
    directory: str | Path,
    index_type: str = "ndvi",
    scene_id: str | None = None,
) -> Path | None:
    """Resolve an overlay only from trusted plot metadata and a fixed directory."""
    index_type, _, _ = _overlay_spec(index_type)
    root = Path(directory).resolve()
    if not root.is_dir():
        return None
    date_token = _safe_filename_token(observed, "unknown-date")
    geometry_digest = _geometry_digest(geometry)
    prefix = _overlay_prefix(index_type, plot_id, geometry_digest, date_token)
    previous_prefix = f"{index_type}_{_plot_filename_token(plot_id)}_{geometry_digest}_{date_token}_"
    if scene_id is not None:
        scene = scene_id or "unknown-scene"
        for name in (prefix + _overlay_digest(scene), previous_prefix + hashlib.sha256(scene.encode()).hexdigest()):
            candidate = root / f"{name}.png"
            try:
                if candidate.is_file() and candidate.resolve().parent == root:
                    return candidate
            except OSError:
                continue
        return None

    # Legacy callers that do not know a scene identifier retain date-scoped
    # lookup compatibility. New authenticated delivery should always pass the
    # trusted scene ID (or earlier__later pair) for exact artifact selection.
    legacy_prefix = (
        f"{index_type}_{_safe_filename_token(plot_id, 'plot')}_"
        f"{geometry_digest[:12]}_{date_token}_"
    )
    for pattern in (prefix, previous_prefix, legacy_prefix):
        try:
            candidates = sorted(root.glob(f"{pattern}*.png"), key=lambda item: item.stat().st_mtime, reverse=True)
        except OSError:
            continue
        for candidate in candidates:
            try:
                if candidate.is_file() and candidate.resolve().parent == root:
                    return candidate
            except OSError:
                continue
    return None


def _region_mean(image: Any, region: Any, ee: Any) -> float | None:
    value = image.reduceRegion(ee.Reducer.mean(), region, 10, maxPixels=1_000_000, bestEffort=True).getInfo()
    raw = value.get(image.bandNames().get(0).getInfo())
    return round(float(raw), 6) if raw is not None else None


def _geometry_from_inputs(geojson: Mapping[str, Any] | BaseGeometry | None, bbox: list[float] | None) -> BaseGeometry:
    if geojson is not None:
        return validate_polygon(geojson)
    if bbox is None or len(bbox) != 4:
        raise InvalidGeoJSON("parcel_polygon_required")
    minx, miny, maxx, maxy = map(float, bbox)
    return validate_polygon({"type": "Polygon", "coordinates": [[[minx, miny], [maxx, miny], [maxx, maxy], [minx, maxy], [minx, miny]]]})


def _as_date(value: date | str) -> date:
    return value if isinstance(value, date) else date.fromisoformat(str(value)[:10])


def _timestamp_to_date(value: Any) -> str | None:
    return None if value is None else datetime.fromtimestamp(float(value) / 1000, tz=timezone.utc).date().isoformat()


def _normalized_difference(first: float, second: float) -> float | None:
    denominator = first + second
    return round((first - second) / denominator, 6) if denominator else None


def _optional_float(value: Any) -> float | None:
    return None if value is None else float(value)
