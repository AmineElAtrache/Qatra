import json
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from app.api.deps import get_current_farmer
from app.api.v1.prithvi_evaluations import router
from app.api.v1.prithvi_evaluations import _check, _path, _read, _DATASETS
from app.core.config import settings


def test_benchmark_catalog_data_and_paths_are_allowlisted(monkeypatch, tmp_path):
    root = tmp_path / "evaluation"
    item = root / "agri001_v1_retry"
    item.mkdir(parents=True)
    (item / "evaluation.json").write_text(json.dumps({
        "schema_version": "1.0", "status": "experimental", "plot_id": "AGRI-001",
        "proxy_agreement": {"accuracy": 0.5}, "synthetic_injection": {"scenario_count": 2},
    }), encoding="utf-8")
    (item / "evaluation_curves.png").write_bytes(b"\x89PNG\r\n\x1a\n" + b"x" * 16)
    monkeypatch.setattr(settings, "prithvi_enabled", True)
    monkeypatch.setattr(settings, "prithvi_evaluation_dir", str(root))
    assert _read("agri001_v1_retry")["proxy_agreement"]["accuracy"] == 0.5
    assert _path("agri001_v1_retry", "evaluation_curves.png").read_bytes().startswith(b"\x89PNG\r\n\x1a\n")
    with pytest.raises(HTTPException):
        _path("../../secrets", "evaluation.json")


def test_benchmark_feature_flag_and_missing_files(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "prithvi_evaluation_dir", str(tmp_path))
    monkeypatch.setattr(settings, "prithvi_enabled", False)
    with pytest.raises(HTTPException) as error:
        _check(SimpleNamespace())
    assert error.value.status_code == 503
    monkeypatch.setattr(settings, "prithvi_enabled", True)
    assert all(_DATASETS[key][0] for key in _DATASETS)
    for key in _DATASETS:
        with pytest.raises(HTTPException) as missing:
            _read(key)
        assert missing.value.status_code == 404


def test_benchmark_endpoints_require_existing_farmer_dependency():
    assert router.routes
    assert all(any(dependency.call is get_current_farmer for dependency in route.dependant.dependencies)
               for route in router.routes)
