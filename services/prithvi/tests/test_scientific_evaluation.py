import numpy as np
import pytest
from uuid import uuid4

from app.scientific_evaluation import _perturb, _plot_curves, binary_metrics, evaluate_dataset
from app.spectral_xai import calibrate_cube_without_target, signed_band_influence
from app.main import _ARTIFACTS
from app.schemas import ScientificReportResponse


def test_metrics_calculate_confusion_and_continuous_curves():
    result = binary_metrics([0, 0, 1, 1], [0.1, 0.8, 0.7, 0.9], threshold=0.75)
    assert result["confusion_matrix"] == [[1, 1], [1, 1]]
    assert result["accuracy"] == result["precision"] == result["recall"] == 0.5
    assert result["f1"] == result["specificity"] == result["balanced_accuracy"] == 0.5
    assert result["roc_auc"] == 0.75
    assert result["average_precision"] == pytest.approx(5 / 6)


def test_metrics_filter_nonfinite_and_handle_undefined_classes():
    result = binary_metrics([1, 0, 1], [2.0, np.nan, 3.0], threshold=2.5)
    assert result["sample_count"] == 2
    assert result["class_counts"] == {"negative": 0, "positive": 2}
    assert result["specificity"] is None
    assert result["roc_auc"] is None and result["average_precision"] is None


def test_plot_curves_accepts_python_lists(tmp_path):
    target = tmp_path / "curves.png"
    assert _plot_curves([0, 0, 1, 1], [0.1, 0.8, 0.7, 0.9], target)
    assert target.is_file() and target.stat().st_size > 100


def test_signed_influence_preserves_negative_contributions():
    assert signed_band_influence(2.0, 2.7) == pytest.approx(-0.7)
    assert signed_band_influence(3.2, 2.1) > 0


def test_synthetic_injection_is_reproducible_and_only_changes_selected_valid_patch():
    image = np.ones((6, 4, 4), dtype=np.float32)
    valid = np.ones((4, 4), dtype=bool)
    first = _perturb(image, valid, 0, 1, 2, "nir", 0.2)
    second = _perturb(image, valid, 0, 1, 2, "nir", 0.2)
    assert np.array_equal(first, second)
    assert np.allclose(first[3, :2, 2:], 1.2)
    assert np.all(first[3, :2, :2] == 1.0)
    assert np.array_equal(first[[0, 1, 2, 4, 5]], image[[0, 1, 2, 4, 5]])


def test_historical_calibration_does_not_read_target_embedding():
    import torch
    cube_a = torch.tensor(np.arange(5 * 2 * 2 * 3, dtype=np.float32).reshape(5, 2, 2, 3))
    cube_b = cube_a.clone()
    cube_b[-1].fill_(9999.0)
    first, scale_first = calibrate_cube_without_target(cube_a)
    second, scale_second = calibrate_cube_without_target(cube_b)
    assert np.array_equal(first, second)
    assert np.array_equal(scale_first, scale_second)


def test_missing_real_outputs_return_unavailable_without_fabricated_metrics(tmp_path):
    data = tmp_path / "data"; data.mkdir()
    (data / "metadata.json").write_text('{"plot_id":"TEST","scenes":[]}', encoding="utf-8")
    output = evaluate_dataset(data, tmp_path / "missing_results", tmp_path / "evaluation",
                              tmp_path / "analysis_config.json")
    assert output["status"] == "unavailable"
    assert output["reason"] == "required_real_pipeline_outputs_missing"


def test_spectral_artifacts_are_allowlisted_and_historical_report_is_compatible():
    assert _ARTIFACTS["prithvi_spectral_influence"][0] == "explanation/spectral_xai.json"
    assert _ARTIFACTS["prithvi_spectral_influence_plot"][0] == "explanation/spectral_xai.png"
    report = ScientificReportResponse.model_validate({
        "analysis_id": str(uuid4()), "plot_id": "P1", "model": "Prithvi-EO-2.0-tiny-TL",
        "model_version": "pretrained", "execution_status": "unavailable", "status": "unavailable",
        "scientific_maturity": "experimental", "acquisition_dates": [], "target_date": None,
        "historical_reference_dates": [], "acquisition_metadata": [], "quality": [], "spatial": {},
        "model_config": {}, "change_detection": {}, "anomaly_detection": {},
        "ndvi_ndmi_comparison": {}, "visualization": {}, "anomaly_evidence": [],
        "artifact_manifest": [], "missing_data_reasons": [], "scientific_limitations": [],
    })
    assert report.spectral_xai is None
