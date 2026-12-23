"""Pure validation and snapshot preparation for Prithvi analysis inputs."""

from __future__ import annotations

import hashlib
import json
import math
import re
from dataclasses import dataclass
from datetime import date, datetime
from enum import Enum
from typing import Any, Mapping

from shapely import from_wkt
from shapely.geometry import mapping, shape


PRITHVI_MAX_ANALYSIS_WINDOW_DAYS = 365
PRITHVI_MAX_JSON_DEPTH = 64
_EWKT_SRID_RE = re.compile(r"^\s*SRID\s*=\s*([^;]+)\s*;\s*(.*)$", re.IGNORECASE | re.DOTALL)
_WKT_POLYGON_RE = re.compile(r"^\s*POLYGON\b", re.IGNORECASE)
# Explicit legacy GeoJSON CRS names retained by the initial validator; all
# identify EPSG:4326. Coordinates are interpreted as longitude, latitude (x, y).
_SUPPORTED_GEOJSON_CRS = frozenset(
    {
        "epsg:4326",
        "urn:ogc:def:crs:epsg::4326",
        "urn:ogc:def:crs:epsg:6.6:4326",
        "http://www.opengis.net/def/crs/epsg/0/4326",
    }
)
_ASCII_SRID_RE = re.compile(r"[0-9]{1,5}\Z")


class _DuplicateJSONKey(ValueError):
    pass


def _unique_json_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    """Reject duplicate keys at every JSON object depth, including CRS fields."""
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise _DuplicateJSONKey
        result[key] = value
    return result


def _validate_json_nesting_depth(raw: str) -> None:
    """Iteratively bound object/array nesting in raw JSON text before parsing.

    The root container has depth 1. Braces and brackets inside quoted strings
    are ignored, including correctly escaped quotes and backslashes. This
    applies only to raw stored JSON text; already-decoded Mapping inputs are
    not recursively walked, and only their fixed-depth geometry coordinates
    are inspected. Feature properties on Mapping inputs are discarded.
    """
    depth = 0
    in_string = False
    escaped = False
    for character in raw:
        if in_string:
            if escaped:
                escaped = False
            elif character == "\\":
                escaped = True
            elif character == '"':
                in_string = False
            continue
        if character == '"':
            in_string = True
        elif character in "[{":
            depth += 1
            if depth > PRITHVI_MAX_JSON_DEPTH:
                raise PrithviInputValidationError("geometry_invalid")
        elif character in "]}":
            depth -= 1
            if depth < 0:
                raise PrithviInputValidationError("geometry_invalid")


class PrithviInputValidationError(ValueError):
    """Safe validation failure with a stable machine-readable code."""

    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


class GeometryStaleness(str, Enum):
    MATCHES = "matches"
    DIFFERS = "differs"
    MISSING = "missing"
    INVALID = "invalid"


@dataclass(frozen=True)
class GeometrySnapshot:
    """Canonical geometry bytes; each property access returns a fresh object.

    This is a value container, not a validation boundary. Use
    ``prepare_geometry_snapshot`` for untrusted input. Persistence code must not
    trust manually constructed instances without revalidating their contents.
    """

    canonical_json: bytes
    sha256: str

    @property
    def geometry(self) -> dict[str, Any]:
        return json.loads(self.canonical_json)


@dataclass(frozen=True)
class AnalysisParameters:
    """Validated values returned by ``validate_analysis_parameters``.

    Direct construction does not validate fields; persistence code must use the
    factory or independently validate manually constructed instances.
    """

    start_date: date
    end_date: date
    min_parcel_valid_pct: float = 90.0
    min_context_valid_pct: float = 90.0
    max_acquisitions: int = 20


@dataclass(frozen=True)
class PreparedPrithviAnalysisInput:
    """Prepared values returned by ``prepare_analysis_input``.

    The frozen wrapper does not prove that its components were factory-created.
    Persistence code must not trust arbitrary direct construction.
    """

    geometry: GeometrySnapshot
    parameters: AnalysisParameters

    @property
    def geometry_snapshot(self) -> dict[str, Any]:
        """Return a detached JSON-compatible copy, not an internally shared dict."""
        return self.geometry.geometry

    @property
    def geometry_hash(self) -> str:
        return self.geometry.sha256


def _parse_date(value: date | str) -> date:
    if isinstance(value, datetime) or isinstance(value, bool):
        raise PrithviInputValidationError("invalid_date_range")
    if isinstance(value, date):
        return value
    if isinstance(value, str):
        try:
            parsed = date.fromisoformat(value)
        except ValueError:
            raise PrithviInputValidationError("invalid_date_range") from None
        if parsed.isoformat() != value:
            raise PrithviInputValidationError("invalid_date_range")
        return parsed
    raise PrithviInputValidationError("invalid_date_range")


def _quality_threshold(value: int | float) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise PrithviInputValidationError("invalid_quality_threshold")
    try:
        result = float(value)
    except (OverflowError, ValueError):
        raise PrithviInputValidationError("invalid_quality_threshold") from None
    if not math.isfinite(result) or not 0 < result <= 100:
        raise PrithviInputValidationError("invalid_quality_threshold")
    return result


def validate_analysis_parameters(
    start_date: date | str,
    end_date: date | str,
    min_parcel_valid_pct: int | float = 90,
    min_context_valid_pct: int | float = 90,
    max_acquisitions: int = 20,
) -> AnalysisParameters:
    """Validate request parameters without coercing booleans or fractional counts."""
    start = _parse_date(start_date)
    end = _parse_date(end_date)
    if start > end:
        raise PrithviInputValidationError("invalid_date_range")
    inclusive_days = (end - start).days + 1
    if inclusive_days > PRITHVI_MAX_ANALYSIS_WINDOW_DAYS:
        raise PrithviInputValidationError("date_range_too_large")
    parcel = _quality_threshold(min_parcel_valid_pct)
    context = _quality_threshold(min_context_valid_pct)
    if isinstance(max_acquisitions, bool) or not isinstance(max_acquisitions, int) or not 2 <= max_acquisitions <= 40:
        raise PrithviInputValidationError("invalid_max_acquisitions")
    return AnalysisParameters(start, end, parcel, context, max_acquisitions)


def _finite_position(position: Any) -> tuple[int | float, int | float]:
    if not isinstance(position, (list, tuple)) or len(position) != 2:
        raise PrithviInputValidationError("geometry_invalid")
    lon, lat = position
    if (
        isinstance(lon, bool) or isinstance(lat, bool)
        or not isinstance(lon, (int, float)) or not isinstance(lat, (int, float))
    ):
        raise PrithviInputValidationError("geometry_invalid")
    try:
        finite = math.isfinite(lon) and math.isfinite(lat)
    except (OverflowError, TypeError):
        finite = False
    if not finite:
        raise PrithviInputValidationError("geometry_invalid")
    if not -180 <= lon <= 180 or not -90 <= lat <= 90:
        raise PrithviInputValidationError("geometry_out_of_bounds")
    return lon, lat


def _validate_ring(ring: Any) -> list[tuple[int | float, int | float]]:
    if not isinstance(ring, (list, tuple)) or len(ring) < 4:
        raise PrithviInputValidationError("geometry_invalid")
    points = [_finite_position(position) for position in ring]
    if points[0] != points[-1]:
        raise PrithviInputValidationError("geometry_invalid")
    return points


def _validate_coordinates(geometry_type: str, coordinates: Any) -> list[Any]:
    if not isinstance(coordinates, (list, tuple)) or not coordinates:
        raise PrithviInputValidationError("geometry_invalid")
    polygons = [coordinates] if geometry_type == "Polygon" else coordinates
    if geometry_type == "MultiPolygon" and not polygons:
        raise PrithviInputValidationError("geometry_invalid")
    normalized: list[Any] = []
    all_points: list[tuple[int | float, int | float]] = []
    for polygon in polygons:
        if not isinstance(polygon, (list, tuple)) or not polygon:
            raise PrithviInputValidationError("geometry_invalid")
        rings = []
        for ring in polygon:
            points = _validate_ring(ring)
            all_points.extend(points)
            rings.append([[lon, lat] for lon, lat in points])
        normalized.append(rings)

    if geometry_type == "Polygon":
        normalized_coordinates = normalized[0]
    else:
        normalized_coordinates = normalized

    longitudes = [point[0] for point in all_points]
    latitudes = [point[1] for point in all_points]
    if max(longitudes) - min(longitudes) > 180:
        raise PrithviInputValidationError("geometry_antimeridian_unsupported")
    for polygon in polygons:
        for ring in polygon:
            points = [_finite_position(position) for position in ring]
            if any(abs(left[0] - right[0]) > 180 for left, right in zip(points, points[1:])):
                raise PrithviInputValidationError("geometry_antimeridian_unsupported")
    if max(latitudes) >= 84 or min(latitudes) <= -80:
        raise PrithviInputValidationError("geometry_polar_unsupported")
    return normalized_coordinates


def _validate_geojson_crs(value: Any) -> None:
    if value is None:
        return
    if not isinstance(value, Mapping):
        raise PrithviInputValidationError("geometry_crs_unsupported")
    name = value.get("properties", {}).get("name") if isinstance(value.get("properties"), Mapping) else None
    if value.get("type") != "name" or not isinstance(name, str) or name.casefold() not in _SUPPORTED_GEOJSON_CRS:
        raise PrithviInputValidationError("geometry_crs_unsupported")


def _extract_geojson(value: Mapping[str, Any]) -> dict[str, Any]:
    """Extract geometry-only GeoJSON whose coordinate order is longitude, latitude."""
    if not isinstance(value, Mapping):
        raise PrithviInputValidationError("geometry_invalid")
    feature_type = value.get("type")
    if feature_type == "Feature":
        _validate_geojson_crs(value.get("crs"))
        geometry = value.get("geometry")
        if not isinstance(geometry, Mapping):
            raise PrithviInputValidationError("geometry_missing")
    elif isinstance(feature_type, str) and feature_type in {"Polygon", "MultiPolygon"}:
        geometry = value
    else:
        raise PrithviInputValidationError("geometry_type_unsupported")
    _validate_geojson_crs(geometry.get("crs"))
    geometry_type = geometry.get("type")
    if not isinstance(geometry_type, str) or geometry_type not in {"Polygon", "MultiPolygon"}:
        raise PrithviInputValidationError("geometry_type_unsupported")
    coordinates = _validate_coordinates(geometry_type, geometry.get("coordinates"))
    normalized = {"type": geometry_type, "coordinates": coordinates}
    try:
        topology = shape(normalized)
    except Exception:
        raise PrithviInputValidationError("geometry_invalid") from None
    if topology.is_empty or not topology.is_valid or topology.area <= 0:
        raise PrithviInputValidationError("geometry_invalid")
    return normalized


def _parse_ewkt(raw: str) -> dict[str, Any]:
    """Parse EWKT with optional ASCII ``SRID=<1-5 digits>;`` prefix.

    Only SRID 4326 is supported. No-SRID WKT retains the existing backend
    assumption that coordinates are longitude/latitude in WGS84 order.
    """
    source = raw
    srid_match = _EWKT_SRID_RE.match(source)
    if srid_match:
        srid_text, source = srid_match.groups()
        srid_text = srid_text.strip()
        if not _ASCII_SRID_RE.fullmatch(srid_text):
            raise PrithviInputValidationError("geometry_crs_unsupported")
        if srid_text != "4326":
            raise PrithviInputValidationError("geometry_crs_unsupported")
    elif re.match(r"^\s*SRID\s*=", source, re.IGNORECASE):
        raise PrithviInputValidationError("geometry_invalid")
    if not _WKT_POLYGON_RE.match(source):
        raise PrithviInputValidationError("geometry_type_unsupported")
    try:
        parsed = from_wkt(source)
    except Exception:
        raise PrithviInputValidationError("geometry_invalid") from None
    if parsed.geom_type != "Polygon" or parsed.is_empty or parsed.interiors:
        raise PrithviInputValidationError("geometry_type_unsupported")
    # Existing backend EWKT support is a single-ring Polygon only.
    geojson = mapping(parsed)
    return _extract_geojson(geojson)


def _parse_stored_geometry(plot_geom: str | Mapping[str, Any] | None) -> dict[str, Any]:
    if plot_geom is None or (isinstance(plot_geom, str) and not plot_geom.strip()):
        raise PrithviInputValidationError("geometry_missing")
    value: Any = plot_geom
    if isinstance(plot_geom, str):
        stripped = plot_geom.strip()
        if stripped.startswith("{"):
            try:
                # This includes Feature properties, even though those values
                # are discarded after parsing. It does not depend on parser
                # recursion behavior or process recursion-limit settings.
                _validate_json_nesting_depth(stripped)
                value = json.loads(stripped, object_pairs_hook=_unique_json_object)
            except (json.JSONDecodeError, _DuplicateJSONKey, RecursionError, ValueError):
                raise PrithviInputValidationError("geometry_invalid") from None
        else:
            return _parse_ewkt(stripped)
    if not isinstance(value, Mapping):
        raise PrithviInputValidationError("geometry_invalid")
    return _extract_geojson(value)


def canonicalize_geometry(geometry: Mapping[str, Any]) -> bytes:
    """Validate a Polygon/MultiPolygon and serialize geometry alone to UTF-8 JSON."""
    if not isinstance(geometry, Mapping):
        raise PrithviInputValidationError("geometry_invalid")
    normalized = _extract_geojson(geometry)
    try:
        return json.dumps(
            normalized,
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
            allow_nan=False,
        ).encode("utf-8")
    except (TypeError, ValueError, UnicodeError):
        raise PrithviInputValidationError("geometry_invalid") from None


def prepare_geometry_snapshot(plot_geom: str | Mapping[str, Any] | None) -> GeometrySnapshot:
    """Validate stored geometry and return an independent canonical snapshot."""
    normalized = _parse_stored_geometry(plot_geom)
    encoded = canonicalize_geometry(normalized)
    return GeometrySnapshot(encoded, hashlib.sha256(encoded).hexdigest())


def hash_geometry(geometry: Mapping[str, Any]) -> str:
    """Return the SHA-256 hex digest of canonical validated geometry bytes."""
    return hashlib.sha256(canonicalize_geometry(geometry)).hexdigest()


def compare_geometry_hash(
    stored_hash: str,
    current_plot_geom: str | Mapping[str, Any] | None,
) -> GeometryStaleness:
    """Compare an analysis hash to current plot geometry without hiding invalidity."""
    if current_plot_geom is None or (isinstance(current_plot_geom, str) and not current_plot_geom.strip()):
        return GeometryStaleness.MISSING
    if not isinstance(stored_hash, str) or not re.fullmatch(r"[0-9a-f]{64}", stored_hash):
        return GeometryStaleness.INVALID
    try:
        current = prepare_geometry_snapshot(current_plot_geom)
    except PrithviInputValidationError:
        return GeometryStaleness.INVALID
    return GeometryStaleness.MATCHES if current.sha256 == stored_hash else GeometryStaleness.DIFFERS


def prepare_analysis_input(
    plot_geom: str | Mapping[str, Any] | None,
    start_date: date | str,
    end_date: date | str,
    min_parcel_valid_pct: int | float = 90,
    min_context_valid_pct: int | float = 90,
    max_acquisitions: int = 20,
) -> PreparedPrithviAnalysisInput:
    """Prepare validated independent geometry and parameter values for a request."""
    geometry = prepare_geometry_snapshot(plot_geom)
    parameters = validate_analysis_parameters(
        start_date,
        end_date,
        min_parcel_valid_pct=min_parcel_valid_pct,
        min_context_valid_pct=min_context_valid_pct,
        max_acquisitions=max_acquisitions,
    )
    return PreparedPrithviAnalysisInput(geometry, parameters)
