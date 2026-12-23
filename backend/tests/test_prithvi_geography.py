from app.services.prithvi_geography import classify_anomaly_locations, enrich_report_anomaly_locations


def test_anomaly_locations_use_native_affine_and_account_for_missing_evidence():
    # EPSG:32630; 30 m source pixels; 16x16 source pixels per 480 m model cell.
    report = {
        "spatial": {"crs": "EPSG:32630", "transform": [30, 0, 500000, 0, -30, 4000000], "width": 48, "height": 16},
        "anomaly_detection": {"anomalous_patches": 3, "source_resolution_m": 30, "map_resolution_m": 480},
        "anomaly_evidence": [
            {"row": 0, "column": 0, "category": "Prithvi only"},
            {"row": 0, "column": 2, "category": "Both approaches"},
            {"row": 0, "column": 1, "category": "Classical only"},
        ],
    }
    # A tight WGS84 parcel polygon around the center of cell (0,0).
    lon, lat = -2.9973323, 36.1425543
    geometry = {"type": "Polygon", "coordinates": [[
        [lon - .0002, lat - .0002], [lon + .0002, lat - .0002],
        [lon + .0002, lat + .0002], [lon - .0002, lat + .0002],
        [lon - .0002, lat - .0002],
    ]]}

    summary, evidence = classify_anomaly_locations(report, geometry)
    assert summary == {
        "total_anomalies": 3,
        "intersecting_parcel": 1,
        "surrounding_context": 1,
        "geographically_unresolved": 1,
        "accounting_complete": True,
    }
    assert evidence[0]["location_status"] == "intersects_plot"
    assert evidence[1]["location_status"] == "surrounding_context"
    assert evidence[2].get("location_status") is None


def test_unavailable_spatial_metadata_is_unresolved_not_zero_anomalies():
    report = {
        "anomaly_detection": {"anomalous_patches": 2},
        "anomaly_evidence": [{"category": "Prithvi only", "row": 0, "column": 0}],
    }
    enriched = enrich_report_anomaly_locations(report, {"type": "Polygon", "coordinates": []})
    assert enriched["anomaly_location_summary"] == {
        "total_anomalies": 2,
        "intersecting_parcel": 0,
        "surrounding_context": 0,
        "geographically_unresolved": 2,
        "accounting_complete": True,
    }
    assert enriched["anomaly_evidence"][0]["patch_intersects_plot"] is None
