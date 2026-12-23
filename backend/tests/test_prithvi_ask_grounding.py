from app.services.grounding import satellite_text


def test_satellite_answer_uses_real_prithvi_and_benchmark_evidence():
    result = satellite_text({
        "satellite_analysis": {"status": "complete", "temporal_comparison": None},
        "prithvi_analysis": {
            "anomaly_detection": {"anomalous_patches": 2, "valid_patches": 10, "max_robust_zscore": 4.2},
            "change_detection": {"status": "experimental", "earlier_date": "2026-10-01", "later_date": "2026-12-01"},
            "ndvi_ndmi_comparison": {"status": "experimental", "common_anomalies": 1, "classical_anomalies": 3},
            "spectral_xai": {"status": "complete", "band_influence": [
                {"band": "Blue", "mean_signed_influence": -0.25},
                {"band": "SWIR1", "mean_signed_influence": 0.75},
            ]},
            "scientific_limitations": ["experimental"],
        },
    }, "en")
    assert "unusual signal" in result
    assert "shortwave-infrared" in result and "blue visible" in result
    assert "2026-10-01 → 2026-12-01" in result
    assert "4.2" not in result and "0.750" not in result
