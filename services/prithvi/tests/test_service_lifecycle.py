import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from app import main as service
from app.main import ServiceSettings, create_app
from app.schemas import AnalysisRequest, HealthResponse, ModelInfoResponse, ReadyResponse


def config_files(tmp_path):
    model_cfg = tmp_path / "prithvi_config.json"
    model_cfg.write_text(json.dumps({"pretrained_cfg": {"img_size": 224, "patch_size": [1, 16, 16], "in_chans": 6, "embed_dim": 192}}))
    analysis_cfg = tmp_path / "analysis_config.json"
    analysis_cfg.write_text(json.dumps({"min_parcel_valid_pct": 90, "min_context_valid_pct": 90, "max_acquisitions": 20, "min_reference_acquisitions": 8, "anomaly_threshold": 3.5, "resolution": 30}))
    return model_cfg, analysis_cfg


def settings_for(tmp_path):
    model_cfg, analysis_cfg = config_files(tmp_path)
    return ServiceSettings(tmp_path / "data", model_cfg, analysis_cfg, "cpu", 2)


class FakeModel:
    def __init__(self):
        self.preprocessor = SimpleNamespace(config={"img_size": 224}, patch_size=16)
        self.device = "cpu"
        self.embedding_dim = 192


def endpoints(app):
    return {route.path: route.endpoint for route in app.routes if hasattr(route, "endpoint")}


def test_startup_initializes_model_once_and_exposes_readiness_and_metadata(tmp_path):
    settings = settings_for(tmp_path)
    calls = []
    app = create_app(settings=settings, model_loader=lambda cfg: calls.append(cfg) or FakeModel())
    routes = endpoints(app)

    async def exercise():
        async with app.router.lifespan_context(app):
            assert app.state.runtime.lifecycle == "ready"
            assert len(calls) == 1
            assert isinstance(routes["/health"](), HealthResponse)
            ready = routes["/ready"](SimpleNamespace(app=app))
            assert isinstance(ready, ReadyResponse) and ready.ready
            info = routes["/v1/model/info"](SimpleNamespace(app=app))
            assert isinstance(info, ModelInfoResponse)
            assert info.model_name == "Prithvi-EO-2.0-tiny-TL"
            assert info.pretrained and info.device == "cpu"
            assert info.expected_spectral_bands == ["B2", "B3", "B4", "B8A", "B11", "B12"]
            assert (info.input_dimensions, info.source_resolution_m, info.patch_size_pixels) == ((224, 224), 30, 16)
            assert (info.patch_resolution_m, info.embedding_dimension) == (480, 192)
            assert info.scientific_maturity == "experimental" and info.analysis_scope == "surrounding_context"
        assert app.state.runtime.lifecycle == "stopping"
        assert app.state.runtime.model is None

    asyncio.run(exercise())
    assert len(calls) == 1


def test_liveness_is_independent_of_model_startup():
    calls = []
    app = create_app(model_loader=lambda _: calls.append(True) or FakeModel())
    health = endpoints(app)["/health"]()
    assert health.model_dump() == {"status": "ok", "service": "prithvi", "experimental": True}
    not_ready = endpoints(app)["/ready"](SimpleNamespace(app=app))
    assert not_ready.status_code == 503
    assert not_ready.body == b'{"status":"initializing","ready":false}'
    assert calls == []


def test_existing_analysis_route_injects_the_process_model(tmp_path, monkeypatch):
    settings = settings_for(tmp_path)
    model = FakeModel()
    app = create_app(settings=settings, model_loader=lambda _: model)
    called = {}
    monkeypatch.setattr(service, "acquire", lambda *args, **kwargs: None)
    def run_analysis(*args, **kwargs):
        called["model"] = kwargs.get("model")
        return {"placeholder": True}
    monkeypatch.setattr(service, "run_analysis", run_analysis)
    request = AnalysisRequest(plot_id="P1", geometry={"type": "Polygon", "coordinates": []}, start_date="2026-01-01", end_date="2026-01-02")

    async def exercise():
        async with app.router.lifespan_context(app):
            endpoints(app)["/internal/v1/analysis"](request, SimpleNamespace(app=app))
            assert called["model"] is model

    asyncio.run(exercise())


def test_initialization_failure_stays_safe_and_reports_not_ready(tmp_path):
    app = create_app(settings=settings_for(tmp_path), model_loader=lambda _: (_ for _ in ()).throw(RuntimeError("secret path and token")))
    route = endpoints(app)["/ready"]

    async def exercise():
        async with app.router.lifespan_context(app):
            assert app.state.runtime.lifecycle == "failed"
            assert app.state.runtime.failure_type == "RuntimeError"
            response = route(SimpleNamespace(app=app))
            assert response.status_code == 503
            body = response.body.decode()
            assert "secret" not in body and "token" not in body and str(tmp_path) not in body

    asyncio.run(exercise())


@pytest.mark.parametrize("env", [
    {"PRITHVI_CPU_THREADS": "0"},
    {"PRITHVI_CPU_THREADS": "65"},
    {"PRITHVI_CPU_THREADS": "many"},
    {"PRITHVI_DEVICE": "tpu"},
    {"PRITHVI_DATA_ROOT": ""},
])
def test_environment_configuration_rejects_invalid_values(env):
    with pytest.raises(ValueError, match="invalid_service_configuration"):
        ServiceSettings.from_env(env)


def test_environment_configuration_defaults_and_legacy_model_path(tmp_path):
    settings = ServiceSettings.from_env({"PRITHVI_DATA_ROOT": str(tmp_path), "PRITHVI_CONFIG": str(tmp_path / "legacy.json"), "PRITHVI_CPU_THREADS": "3"})
    assert settings.data_root == tmp_path.resolve()
    assert settings.model_config_path == (tmp_path / "legacy.json").resolve()
    assert settings.device == "cpu" and settings.cpu_threads == 3

