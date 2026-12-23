import json
import math
from datetime import date

import pytest

from app.services.prithvi_inputs import (
    PRITHVI_MAX_ANALYSIS_WINDOW_DAYS,
    PRITHVI_MAX_JSON_DEPTH,
    AnalysisParameters,
    GeometryStaleness,
    PrithviInputValidationError,
    canonicalize_geometry,
    compare_geometry_hash,
    hash_geometry,
    prepare_analysis_input,
    prepare_geometry_snapshot,
    validate_analysis_parameters,
)


def ring(west=-7.0, south=33.0, east=-6.0, north=34.0):
    return [[west, south], [east, south], [east, north], [west, north], [west, south]]


def polygon_geometry(coords=None):
    return {"type": "Polygon", "coordinates": coords if coords is not None else [ring()]}


def multipolygon_geometry():
    return {
        "type": "MultiPolygon",
        "coordinates": [[ring()], [[[10, 10], [11, 10], [11, 11], [10, 11], [10, 10]]]],
    }


def feature(geometry=None, properties=None):
    return {"type": "Feature", "properties": properties or {}, "geometry": geometry or polygon_geometry()}


def raw_feature_with_property_depth(target_depth, kind="object"):
    """Build JSON whose maximum nesting includes the outer Feature at depth 1."""
    nested = {} if kind == "object" else []
    for index in range(target_depth - 2):
        if kind == "object":
            nested = {"nested": nested}
        elif kind == "array":
            nested = [nested]
        else:
            nested = {"nested": nested} if index % 2 == 0 else [nested]
    return json.dumps({"type": "Feature", "properties": nested, "geometry": polygon_geometry()})


def test_valid_polygon_and_multipolygon_preserve_geometry_structure():
    polygon = prepare_geometry_snapshot(feature())
    multi = prepare_geometry_snapshot(multipolygon_geometry())
    assert polygon.geometry["type"] == "Polygon"
    assert multi.geometry["type"] == "MultiPolygon"
    assert len(multi.geometry["coordinates"]) == 2
    assert polygon.sha256 == hash_geometry(polygon.geometry)


def test_polygon_holes_are_preserved():
    outer = ring()
    hole = [[-6.8, 33.2], [-6.4, 33.2], [-6.4, 33.6], [-6.8, 33.6], [-6.8, 33.2]]
    snapshot = prepare_geometry_snapshot(polygon_geometry([outer, hole]))
    assert snapshot.geometry["coordinates"] == [outer, hole]


@pytest.mark.parametrize(
    "stored",
    [
        feature(),
        polygon_geometry(),
        json.dumps(feature()),
        "SRID=4326;POLYGON((-7 33, -6 33, -6 34, -7 34, -7 33))",
        "POLYGON((-7 33, -6 33, -6 34, -7 34, -7 33))",
    ],
)
def test_supported_stored_geometry_formats(stored):
    snapshot = prepare_geometry_snapshot(stored)
    assert snapshot.geometry["type"] == "Polygon"
    assert len(snapshot.sha256) == 64


def test_explicit_wgs84_geojson_crs_is_accepted_and_unsupported_crs_is_rejected():
    value = feature()
    value["crs"] = {"type": "name", "properties": {"name": "EPSG:4326"}}
    assert prepare_geometry_snapshot(value).geometry["type"] == "Polygon"
    with pytest.raises(PrithviInputValidationError) as error:
        prepare_geometry_snapshot("SRID=3857;POLYGON((-7 33, -6 33, -6 34, -7 34, -7 33))")
    assert error.value.code == "geometry_crs_unsupported"
    value["crs"] = {"type": "name", "properties": {"name": "EPSG:3857"}}
    with pytest.raises(PrithviInputValidationError) as error:
        prepare_geometry_snapshot(value)
    assert error.value.code == "geometry_crs_unsupported"


@pytest.mark.parametrize(
    "srid,code",
    [
        ("4326", None),
        ("3857", "geometry_crs_unsupported"),
        ("2154", "geometry_crs_unsupported"),
        ("9" * 10000, "geometry_crs_unsupported"),
        ("٤٣٢٦", "geometry_crs_unsupported"),
        ("", "geometry_invalid"),
        ("43x6", "geometry_crs_unsupported"),
    ],
)
def test_ewkt_srid_syntax_is_bounded_ascii_and_safe(srid, code):
    value = f"SRID={srid};POLYGON((-7 33, -6 33, -6 34, -7 34, -7 33))"
    if code is None:
        assert prepare_geometry_snapshot(value).geometry["type"] == "Polygon"
        return
    with pytest.raises(PrithviInputValidationError) as error:
        prepare_geometry_snapshot(value)
    assert error.value.code == code


@pytest.mark.parametrize(
    "raw",
    [
        '{"type":"Polygon","type":"MultiPolygon","coordinates":[]}',
        '{"type":"Feature","geometry":{"type":"Polygon","coordinates":[]},"geometry":null}',
        '{"type":"Polygon","coordinates":[],"coordinates":[[]]}',
        '{"type":"Feature","crs":{"type":"name","properties":{"name":"EPSG:4326"}},'
        '"crs":{"type":"name","properties":{"name":"EPSG:3857"}},'
        '"geometry":{"type":"Polygon","coordinates":[]}}',
    ],
)
def test_raw_json_duplicate_keys_are_rejected(raw):
    with pytest.raises(PrithviInputValidationError) as error:
        prepare_geometry_snapshot(raw)
    assert error.value.code == "geometry_invalid"


def test_excessively_nested_raw_json_is_converted_to_safe_validation_error():
    nested = "{" + '"x":{' * 5000 + '"type":"Polygon"' + "}" * 5000 + "}"
    raw = '{"type":"Feature","properties":' + nested + ',"geometry":' + json.dumps(polygon_geometry()) + "}"
    with pytest.raises(PrithviInputValidationError) as error:
        prepare_geometry_snapshot(raw)
    assert error.value.code == "geometry_invalid"


@pytest.mark.parametrize("kind", ["object", "array", "mixed"])
def test_raw_json_at_exact_maximum_depth_is_accepted(kind):
    raw = raw_feature_with_property_depth(PRITHVI_MAX_JSON_DEPTH, kind)
    assert prepare_geometry_snapshot(raw).geometry["type"] == "Polygon"


@pytest.mark.parametrize("kind", ["object", "array", "mixed"])
def test_raw_json_above_maximum_depth_is_rejected_deterministically(kind):
    raw = raw_feature_with_property_depth(PRITHVI_MAX_JSON_DEPTH + 1, kind)
    with pytest.raises(PrithviInputValidationError) as error:
        prepare_geometry_snapshot(raw)
    assert error.value.code == "geometry_invalid"


def test_depth_scanner_ignores_brackets_escaped_quotes_and_consecutive_backslashes():
    properties = {"text": 'braces {}[]; quoted "text"; backslashes \\\\ remain'}
    raw = json.dumps({"type": "Feature", "properties": properties, "geometry": polygon_geometry()})
    assert prepare_geometry_snapshot(raw).geometry["type"] == "Polygon"


def test_already_decoded_mapping_does_not_recursively_apply_raw_json_depth_policy():
    properties = {}
    for _ in range(PRITHVI_MAX_JSON_DEPTH + 100):
        properties = {"nested": properties}
    assert prepare_geometry_snapshot(feature(properties=properties)).geometry["type"] == "Polygon"


@pytest.mark.parametrize(
    "stored,code",
    [
        (None, "geometry_missing"),
        ("  ", "geometry_missing"),
        ("{broken", "geometry_invalid"),
        ({"type": "Feature", "geometry": None}, "geometry_missing"),
        ({"type": "Point", "coordinates": [0, 0]}, "geometry_type_unsupported"),
        ({"type": "FeatureCollection", "features": []}, "geometry_type_unsupported"),
        ({"type": ["Polygon"], "coordinates": []}, "geometry_type_unsupported"),
        ({"type": "Feature", "geometry": {"type": ["Polygon"], "coordinates": []}}, "geometry_type_unsupported"),
        ({"type": "Polygon", "coordinates": []}, "geometry_invalid"),
        ({"type": "MultiPolygon", "coordinates": []}, "geometry_invalid"),
        ("MULTIPOLYGON(((-7 33,-6 33,-6 34,-7 34,-7 33)))", "geometry_type_unsupported"),
        ("SRID=not-a-number;POLYGON((-7 33,-6 33,-6 34,-7 34,-7 33))", "geometry_crs_unsupported"),
    ],
)
def test_missing_malformed_and_unsupported_geometry(stored, code):
    with pytest.raises(PrithviInputValidationError) as error:
        prepare_geometry_snapshot(stored)
    assert error.value.code == code


@pytest.mark.parametrize(
    "coords",
    [
        [[[False, 33], [-6, 33], [-6, 34], [-7, 33]]],
        [[[-7, 33, 0], [-6, 33, 0], [-6, 34, 0], [-7, 33, 0]]],
        [[[-7, 33], [-6, 33], [-6, 34], [-7]]],
        [[[-7, 33], [-6, 33], [-6, 34]]],
        [[[-7, 33], [-6, 33], [-6, 34], [-7, 34]]],  # open ring
        [[[-181, 33], [-6, 33], [-6, 34], [-181, 33]]],
        [[[-7, 91], [-6, 33], [-6, 34], [-7, 91]]],
        [[[-7, 33], [float("nan"), 33], [-6, 34], [-7, 33]]],
        [[[-7, 33], [float("inf"), 33], [-6, 34], [-7, 33]]],
        [[[-7, 33], [1e999, 33], [-6, 34], [-7, 33]]],
    ],
)
def test_invalid_coordinate_values_nesting_and_bounds_are_rejected(coords):
    with pytest.raises(PrithviInputValidationError):
        prepare_geometry_snapshot(polygon_geometry(coords))


@pytest.mark.parametrize(
    "coords",
    [
        [[[-7, 33], [-6, 34], [-7, 34], [-6, 33], [-7, 33]]],  # bow-tie shell
        [[[-7, 33], [-6, 33], [-5, 33], [-7, 33]]],  # zero-area shell
        [ring(), [[-8, 33], [-7.8, 33], [-7.8, 33.2], [-8, 33.2], [-8, 33]]],  # outside hole
    ],
)
def test_invalid_topology_is_not_repaired(coords):
    with pytest.raises(PrithviInputValidationError) as error:
        prepare_geometry_snapshot(polygon_geometry(coords))
    assert error.value.code == "geometry_invalid"


def test_invalid_multipolygon_overlap_is_rejected():
    overlapping = {"type": "MultiPolygon", "coordinates": [[ring()], [ring(-6.5, 33.2, -5.5, 34.2)]]}
    with pytest.raises(PrithviInputValidationError) as error:
        prepare_geometry_snapshot(overlapping)
    assert error.value.code == "geometry_invalid"


@pytest.mark.parametrize(
    "coords,code",
    [
        ([[[179, 10], [-179, 10], [-179, 11], [179, 11], [179, 10]]], "geometry_antimeridian_unsupported"),
        ([[[-7, 84], [-6, 84], [-6, 85], [-7, 84]]], "geometry_polar_unsupported"),
        ([[[-7, -80], [-6, -80], [-6, -79], [-7, -80]]], "geometry_polar_unsupported"),
    ],
)
def test_antimeridian_and_polar_limits_match_service_guards(coords, code):
    with pytest.raises(PrithviInputValidationError) as error:
        prepare_geometry_snapshot(polygon_geometry(coords))
    assert error.value.code == code


def test_hash_is_deterministic_key_order_independent_and_lowercase_sha256():
    a = {"coordinates": [ring()], "type": "Polygon"}
    b = {"type": "Polygon", "coordinates": [ring()]}
    first = hash_geometry(a)
    second = hash_geometry(b)
    assert first == second
    assert re_full_sha256(first)
    assert first == first.lower()


@pytest.mark.parametrize(
    "function,value",
    [
        (canonicalize_geometry, None),
        (canonicalize_geometry, []),
        (hash_geometry, None),
        (hash_geometry, "not geometry"),
        (prepare_geometry_snapshot, 123),
    ],
)
def test_public_geometry_functions_reject_invalid_runtime_types_safely(function, value):
    with pytest.raises(PrithviInputValidationError) as error:
        function(value)
    assert error.value.code in {"geometry_invalid", "geometry_missing", "geometry_type_unsupported"}


def test_compare_invalid_runtime_geometry_returns_invalid():
    assert compare_geometry_hash("a" * 64, 123) == GeometryStaleness.INVALID


def re_full_sha256(value):
    return len(value) == 64 and all(char in "0123456789abcdef" for char in value)


def test_feature_properties_do_not_affect_hash_and_coordinate_order_does():
    base = feature(properties={"owner": "A"})
    other_properties = feature(properties={"owner": "B", "label": "private metadata"})
    assert hash_geometry(base) == hash_geometry(other_properties)

    reversed_ring = list(reversed(ring()))
    assert hash_geometry(polygon_geometry()) != hash_geometry(polygon_geometry([reversed_ring]))


def test_numeric_representation_is_preserved_without_rounding_or_normalization():
    integer_coordinates = polygon_geometry([[[0, 0], [1, 0], [1, 1], [0, 0]]])
    float_coordinates = polygon_geometry([[[0.0, 0.0], [1.0, 0.0], [1.0, 1.0], [0.0, 0.0]]])
    integer_snapshot = prepare_geometry_snapshot(integer_coordinates)
    float_snapshot = prepare_geometry_snapshot(float_coordinates)
    assert integer_snapshot.geometry["coordinates"][0][0] == [0, 0]
    assert float_snapshot.geometry["coordinates"][0][0] == [0.0, 0.0]
    assert integer_snapshot.sha256 != float_snapshot.sha256


def test_snapshot_and_exported_geometry_are_independent_of_mutable_inputs():
    original = feature()
    snapshot = prepare_geometry_snapshot(original)
    expected_hash = snapshot.sha256
    original["geometry"]["coordinates"][0][0][0] = 99
    exported = snapshot.geometry
    exported["coordinates"][0][0][0] = 88
    assert snapshot.sha256 == expected_hash
    assert snapshot.geometry["coordinates"][0][0] == [-7.0, 33.0]

    prepared = prepare_analysis_input(feature(), "2026-01-01", "2026-01-01")
    exported_input_geometry = prepared.geometry_snapshot
    exported_input_geometry["coordinates"][0][0][0] = 77
    assert prepared.geometry_snapshot["coordinates"][0][0] == [-7.0, 33.0]


def test_canonical_bytes_are_utf8_compact_and_finite_json_only():
    encoded = canonicalize_geometry(polygon_geometry())
    assert isinstance(encoded, bytes)
    assert b" " not in encoded
    assert json.loads(encoded)["type"] == "Polygon"
    assert math.isfinite(json.loads(encoded)["coordinates"][0][0][0])


def test_parameter_defaults_and_valid_boundary_values():
    defaults = validate_analysis_parameters("2026-01-01", "2026-01-01")
    assert defaults == AnalysisParameters(date(2026, 1, 1), date(2026, 1, 1), 90.0, 90.0, 20)
    boundary = validate_analysis_parameters(
        date(2026, 1, 1), date(2026, 12, 31), 100, 0.000001, 40
    )
    assert (boundary.end_date - boundary.start_date).days + 1 == PRITHVI_MAX_ANALYSIS_WINDOW_DAYS
    assert boundary.min_parcel_valid_pct == 100
    assert boundary.min_context_valid_pct == 0.000001
    assert boundary.max_acquisitions == 40
    minimum = validate_analysis_parameters("2026-01-01", "2026-01-01", 0.1, 0.1, 2)
    assert minimum.max_acquisitions == 2


def test_future_dates_are_not_rejected_by_an_undocumented_policy():
    result = validate_analysis_parameters("2099-01-01", "2099-01-01")
    assert result.start_date == date(2099, 1, 1)


@pytest.mark.parametrize(
    "start,end,code",
    [
        ("2026-01-02", "2026-01-01", "invalid_date_range"),
        ("not-a-date", "2026-01-01", "invalid_date_range"),
        (date(2026, 1, 1), date(2026, 12, 31), ""),
        (date(2026, 1, 1), date(2027, 1, 1), "date_range_too_large"),
        (True, "2026-01-01", "invalid_date_range"),
        ("2026-W01-1", "2026-01-02", "invalid_date_range"),
        ("2026-1-01", "2026-01-02", "invalid_date_range"),
    ],
)
def test_invalid_date_ranges_and_inclusive_window_limit(start, end, code):
    if code == "":
        # This range is exactly 365 inclusive days, so it is valid.
        result = validate_analysis_parameters(start, end)
        assert (result.end_date - result.start_date).days + 1 == 365
        return
    with pytest.raises(PrithviInputValidationError) as error:
        validate_analysis_parameters(start, end)
    assert error.value.code == code


def test_datetime_values_are_rejected_instead_of_truncated_to_dates():
    from datetime import datetime, timezone

    with pytest.raises(PrithviInputValidationError) as error:
        validate_analysis_parameters(datetime(2026, 1, 1, tzinfo=timezone.utc), date(2026, 1, 2))
    assert error.value.code == "invalid_date_range"


def test_date_window_over_365_inclusive_days_is_rejected():
    with pytest.raises(PrithviInputValidationError) as error:
        validate_analysis_parameters("2026-01-01", "2027-01-01")
    assert error.value.code == "date_range_too_large"


@pytest.mark.parametrize("threshold", [0, -1, 100.0001, float("nan"), float("inf"), float("-inf"), True, "90"])
def test_invalid_quality_thresholds_are_rejected_without_coercion(threshold):
    with pytest.raises(PrithviInputValidationError) as error:
        validate_analysis_parameters("2026-01-01", "2026-01-01", min_parcel_valid_pct=threshold)
    assert error.value.code == "invalid_quality_threshold"


@pytest.mark.parametrize(
    "threshold",
    [float("nan"), float("inf"), False, 101, "90", 10**10000],
    ids=["nan", "infinity", "boolean", "out-of-range", "string", "huge-integer"],
)
def test_invalid_context_thresholds_and_large_integer_are_rejected(threshold):
    with pytest.raises(PrithviInputValidationError) as error:
        validate_analysis_parameters("2026-01-01", "2026-01-01", min_context_valid_pct=threshold)
    assert error.value.code == "invalid_quality_threshold"


def test_extremely_large_integer_coordinate_is_rejected_safely():
    geometry = polygon_geometry([[[10**10000, 33], [-6, 33], [-6, 34], [10**10000, 33]]])
    with pytest.raises(PrithviInputValidationError) as error:
        prepare_geometry_snapshot(geometry)
    assert error.value.code == "geometry_invalid"


@pytest.mark.parametrize("count", [True, False, 2.0, 2.5, 1, 41, "20"])
def test_invalid_acquisition_counts_are_rejected_without_coercion(count):
    with pytest.raises(PrithviInputValidationError) as error:
        validate_analysis_parameters("2026-01-01", "2026-01-01", max_acquisitions=count)
    assert error.value.code == "invalid_max_acquisitions"


@pytest.mark.parametrize(
    "current,expected",
    [
        (feature(), GeometryStaleness.MATCHES),
        (feature(polygon_geometry([ring(east=-5.9)])), GeometryStaleness.DIFFERS),
        (None, GeometryStaleness.MISSING),
        ("{invalid", GeometryStaleness.INVALID),
    ],
)
def test_staleness_comparison_distinguishes_all_geometry_states(current, expected):
    digest = prepare_geometry_snapshot(feature()).sha256
    assert compare_geometry_hash(digest, current) == expected


def test_staleness_invalid_stored_hash_is_not_unchanged():
    assert compare_geometry_hash("invalid", feature()) == GeometryStaleness.INVALID


def test_staleness_excessive_raw_json_depth_is_invalid():
    raw = raw_feature_with_property_depth(PRITHVI_MAX_JSON_DEPTH + 1)
    digest = prepare_geometry_snapshot(feature()).sha256
    assert compare_geometry_hash(digest, raw) == GeometryStaleness.INVALID

