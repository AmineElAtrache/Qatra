"""Geographic classification of reported Prithvi anomaly cells.

This is presentation metadata derived from the saved analysis grid and the
immutable plot geometry snapshot. It does not alter scientific predictions.
"""
from __future__ import annotations

from copy import deepcopy
from math import cos, isfinite, radians, sin, sqrt, tan
import re
from typing import Any


ANOMALY_EVIDENCE_CATEGORIES = frozenset({"Prithvi only", "Both approaches"})


def _utm_forward(lon: float, lat: float, zone: int, southern: bool) -> tuple[float, float]:
    """WGS84 forward UTM transform used when pyproj is not installed."""
    if not isfinite(lon) or not isfinite(lat) or not (-180 <= lon <= 180 and -80 <= lat <= 84):
        raise ValueError("invalid geographic coordinate")
    semi_major = 6378137.0
    flattening = 1 / 298.257223563
    eccentricity_sq = flattening * (2 - flattening)
    second_eccentricity_sq = eccentricity_sq / (1 - eccentricity_sq)
    scale = 0.9996
    phi, lam = radians(lat), radians(lon)
    central_meridian = radians((zone - 1) * 6 - 180 + 3)
    n = semi_major / sqrt(1 - eccentricity_sq * sin(phi) ** 2)
    t = tan(phi) ** 2
    c = second_eccentricity_sq * cos(phi) ** 2
    a = cos(phi) * (lam - central_meridian)
    e2, e4, e6 = eccentricity_sq, eccentricity_sq**2, eccentricity_sq**3
    m = semi_major * (
        (1 - e2 / 4 - 3 * e4 / 64 - 5 * e6 / 256) * phi
        - (3 * e2 / 8 + 3 * e4 / 32 + 45 * e6 / 1024) * sin(2 * phi)
        + (15 * e4 / 256 + 45 * e6 / 1024) * sin(4 * phi)
        - (35 * e6 / 3072) * sin(6 * phi)
    )
    east = scale * n * (a + (1 - t + c) * a**3 / 6 + (5 - 18 * t + t**2 + 72 * c - 58 * second_eccentricity_sq) * a**5 / 120) + 500000
    north = scale * (m + n * tan(phi) * (a**2 / 2 + (5 - t + 9 * c + 4 * c**2) * a**4 / 24 + (61 - 58 * t + t**2 + 600 * c - 330 * second_eccentricity_sq) * a**6 / 720))
    if southern:
        north += 10000000
    return east, north


def _plot_in_report_crs(plot, crs_value: Any):
    try:
        from pyproj import CRS, Transformer
        from shapely.ops import transform as transform_geometry

        crs = CRS.from_user_input(crs_value)
        transformer = Transformer.from_crs(CRS.from_epsg(4326), crs, always_xy=True)
        return transform_geometry(transformer.transform, plot)
    except ImportError:
        if str(crs_value).upper() in {"EPSG:4326", "OGC:CRS84"}:
            return plot
        match = re.fullmatch(r"EPSG:(326|327)(\d{2})", str(crs_value).upper())
        if match is None:
            raise ValueError("unsupported report CRS without pyproj")
        prefix, zone_value = match.groups()
        zone = int(zone_value)
        if not 1 <= zone <= 60:
            raise ValueError("invalid UTM zone")
        from shapely.geometry import mapping, shape

        def project_coordinates(value):
            if isinstance(value, (list, tuple)) and len(value) >= 2 and all(isinstance(item, (int, float)) for item in value[:2]):
                east, north = _utm_forward(value[0], value[1], zone, prefix == "327")
                return [east, north, *value[2:]]
            if not isinstance(value, (list, tuple)):
                raise ValueError("invalid plot coordinates")
            return [project_coordinates(item) for item in value]

        return shape({"type": plot.geom_type, "coordinates": project_coordinates(mapping(plot)["coordinates"])})


def classify_anomaly_locations(
    report: dict[str, Any], geometry_snapshot: dict[str, Any],
) -> tuple[dict[str, Any], list[Any]]:
    """Annotate anomaly evidence and account for every reported anomaly.

    The service report stores the native affine at source-pixel resolution and
    anomaly rows/columns at model-patch resolution. Patch size is derived from
    the report's source and map resolutions. Anything that cannot be mapped is
    explicitly unresolved, never counted as outside or as zero anomalies.
    """
    anomaly = report.get("anomaly_detection") if isinstance(report.get("anomaly_detection"), dict) else {}
    total = anomaly.get("anomalous_patches")
    total = total if isinstance(total, int) and not isinstance(total, bool) and total >= 0 else None
    evidence = report.get("anomaly_evidence")
    evidence = deepcopy(evidence) if isinstance(evidence, list) else []
    spatial = report.get("spatial") if isinstance(report.get("spatial"), dict) else {}

    intersecting = surrounding = unresolved = 0
    seen: set[tuple[int, int]] = set()
    try:
        from shapely.geometry import Polygon, shape

        raw_geometry = geometry_snapshot.get("geometry", geometry_snapshot) if isinstance(geometry_snapshot, dict) else None
        plot = shape(raw_geometry)
        if not plot.is_valid or plot.is_empty:
            raise ValueError("invalid spatial input")
        plot_native = _plot_in_report_crs(plot, spatial.get("crs"))
        if not plot_native.is_valid or plot_native.is_empty:
            raise ValueError("invalid projected plot")

        affine = spatial.get("transform")
        if not isinstance(affine, list) or len(affine) != 6 or not all(isinstance(v, (int, float)) and isfinite(v) for v in affine):
            raise ValueError("invalid affine")
        source_resolution = anomaly.get("source_resolution_m")
        map_resolution = anomaly.get("map_resolution_m")
        if not isinstance(source_resolution, (int, float)) or not isinstance(map_resolution, (int, float)) or source_resolution <= 0 or map_resolution <= 0:
            raise ValueError("invalid patch resolution")
        patch_size = round(map_resolution / source_resolution)
        if patch_size < 1 or abs(patch_size * source_resolution - map_resolution) > max(1.0, source_resolution * 0.05):
            raise ValueError("inconsistent patch resolution")
        raster_width, raster_height = spatial.get("width"), spatial.get("height")
        a, b, c, d, e, f = affine

        def xy(col: float, row: float) -> tuple[float, float]:
            return a * col + b * row + c, d * col + e * row + f

        for item in evidence:
            if not isinstance(item, dict) or item.get("category") not in ANOMALY_EVIDENCE_CATEGORIES:
                continue
            row, col = item.get("row"), item.get("column")
            cell = (row, col) if isinstance(row, int) and not isinstance(row, bool) and isinstance(col, int) and not isinstance(col, bool) else None
            if (cell is None or cell in seen or not isinstance(raster_width, int)
                    or not isinstance(raster_height, int) or row < 0 or col < 0
                    or (row + 1) * patch_size > raster_height
                    or (col + 1) * patch_size > raster_width):
                item["patch_intersects_plot"] = None
                item["location_status"] = "unresolved"
                continue
            seen.add(cell)
            x0, y0 = xy(col * patch_size, row * patch_size)
            x1, y1 = xy((col + 1) * patch_size, row * patch_size)
            x2, y2 = xy((col + 1) * patch_size, (row + 1) * patch_size)
            x3, y3 = xy(col * patch_size, (row + 1) * patch_size)
            patch = Polygon([(x0, y0), (x1, y1), (x2, y2), (x3, y3)])
            if not patch.is_valid or patch.is_empty:
                raise ValueError("invalid affine patch")
            intersects = bool(patch.intersects(plot_native))
            item["patch_intersects_plot"] = intersects
            item["location_status"] = "intersects_plot" if intersects else "surrounding_context"
            if intersects:
                intersecting += 1
            else:
                surrounding += 1
    except Exception:
        # Preserve evidence but make every location unavailable.
        intersecting = surrounding = 0
        for item in evidence:
            if isinstance(item, dict) and item.get("category") in ANOMALY_EVIDENCE_CATEGORIES:
                item["patch_intersects_plot"] = None
                item["location_status"] = "unresolved"

    mapped = intersecting + surrounding
    unresolved = max(0, (total if total is not None else mapped) - mapped)
    # Incomplete/missing evidence must not make the report's total disappear.
    if total is None:
        unresolved = sum(1 for item in evidence if isinstance(item, dict) and item.get("category") in ANOMALY_EVIDENCE_CATEGORIES and item.get("location_status") == "unresolved")
    return {
        "total_anomalies": total,
        "intersecting_parcel": intersecting,
        "surrounding_context": surrounding,
        "geographically_unresolved": unresolved,
        "accounting_complete": total is not None and intersecting + surrounding + unresolved == total,
    }, evidence


def enrich_report_anomaly_locations(report: dict[str, Any], geometry_snapshot: dict[str, Any]) -> dict[str, Any]:
    result = dict(report)
    summary, evidence = classify_anomaly_locations(report, geometry_snapshot)
    result["anomaly_location_summary"] = summary
    result["anomaly_evidence"] = evidence
    return result
