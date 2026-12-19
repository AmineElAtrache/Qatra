import asyncio
import io
import json
import logging
from types import SimpleNamespace

import httpx
import pytest

from app.main import ServiceSettings, _configure_application_logging, create_app


def settings_for(tmp_path, *, docs=False, level="INFO"):
    return ServiceSettings(
        data_root=tmp_path / "data",
        model_config_path=tmp_path / "prithvi_config.json",
        analysis_config_path=tmp_path / "analysis_config.json",
        enable_docs=docs,
        log_level=level,
    )


class FakeModel:
    preprocessor = SimpleNamespace(config={"img_size": 224}, patch_size=16)
    device = "cpu"
    embedding_dim = 192


def test_docs_disabled_by_default_and_all_docs_routes_return_404(tmp_path):
    settings = ServiceSettings.from_env({"PRITHVI_DATA_ROOT": str(tmp_path)})
    assert settings.enable_docs is False
    app = create_app(settings=settings, model_loader=lambda _: FakeModel())

    async def check():
        async with app.router.lifespan_context(app):
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
                for path in ("/docs", "/redoc", "/openapi.json"):
                    assert (await client.get(path)).status_code == 404

    asyncio.run(check())


def test_docs_can_be_enabled_and_swagger_redoc_openapi_are_available(tmp_path):
    settings = ServiceSettings.from_env({"PRITHVI_DATA_ROOT": str(tmp_path), "PRITHVI_ENABLE_DOCS": "true"})
    assert settings.enable_docs is True
    app = create_app(settings=settings, model_loader=lambda _: FakeModel())

    async def check():
        async with app.router.lifespan_context(app):
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
                swagger = await client.get("/docs")
                redoc = await client.get("/redoc")
                schema = await client.get("/openapi.json")
                assert swagger.status_code == 200 and "swagger-ui" in swagger.text
                assert redoc.status_code == 200 and "redoc" in redoc.text.lower()
                assert schema.status_code == 200 and "/health" in schema.json()["paths"]

    asyncio.run(check())


@pytest.mark.parametrize("key,value", [
    ("PRITHVI_ENABLE_DOCS", "sometimes"),
    ("PRITHVI_ENABLE_DOCS", "1"),
    ("PRITHVI_LOG_LEVEL", "TRACE"),
    ("PRITHVI_LOG_LEVEL", ""),
])
def test_invalid_docs_and_log_environment_values_are_rejected(key, value):
    with pytest.raises(ValueError, match="invalid_service_configuration"):
        ServiceSettings.from_env({key: value})


def test_invalid_environment_keeps_app_live_but_startup_failed(monkeypatch):
    monkeypatch.setenv("PRITHVI_ENABLE_DOCS", "not-a-bool")
    app = create_app(model_loader=lambda _: pytest.fail("model loader must not run"))
    assert app.docs_url is None and app.redoc_url is None and app.openapi_url is None

    async def check():
        async with app.router.lifespan_context(app):
            assert app.state.runtime.lifecycle == "failed"
            assert app.state.runtime.failure_type == "ValueError"

    asyncio.run(check())


def test_application_logs_are_structured_visible_and_do_not_duplicate_handlers(tmp_path):
    configured = _configure_application_logging("INFO")
    owned = [handler for handler in configured.handlers if getattr(handler, "_qatra_prithvi_handler", False)]
    assert len(owned) == 1
    original_stream = owned[0].stream
    captured = io.StringIO()
    owned[0].setStream(captured)
    try:
        before = len(owned)
        app1 = create_app(settings=settings_for(tmp_path), model_loader=lambda _: FakeModel())
        app2 = create_app(settings=settings_for(tmp_path), model_loader=lambda _: FakeModel())
        assert app1 is not app2
        assert len([h for h in configured.handlers if getattr(h, "_qatra_prithvi_handler", False)]) == before

        async def check():
            async with app1.router.lifespan_context(app1):
                assert app1.state.runtime.lifecycle == "ready"

        asyncio.run(check())
        records = [json.loads(line) for line in captured.getvalue().splitlines() if line]
        events = {record["event"]: record for record in records}
        assert {"service_starting", "model_loading_started", "service_ready", "service_stopping"} <= events.keys()
        for event in ("service_starting", "model_loading_started", "service_ready", "service_stopping"):
            assert sum(record["event"] == event for record in records) == 1
        ready = events["service_ready"]
        assert ready["model_name"] == "Prithvi-EO-2.0-tiny-TL"
        assert ready["device"] == "cpu"
        assert isinstance(ready["model_load_seconds"], float)
        assert ready["lifecycle"] == "ready"
    finally:
        owned[0].setStream(original_stream)


def test_initialization_failure_log_contains_only_safe_failure_type(tmp_path):
    configured = _configure_application_logging("INFO")
    handler = next(h for h in configured.handlers if getattr(h, "_qatra_prithvi_handler", False))
    original_stream = handler.stream
    captured = io.StringIO()
    handler.setStream(captured)
    app = create_app(settings=settings_for(tmp_path), model_loader=lambda _: (_ for _ in ()).throw(RuntimeError("credential at C:/private/token")))

    async def check():
        async with app.router.lifespan_context(app):
            assert app.state.runtime.lifecycle == "failed"

    try:
        asyncio.run(check())
        records = [json.loads(line) for line in captured.getvalue().splitlines() if line]
        failure = next(record for record in records if record["event"] == "service_initialization_failed")
        assert failure["failure_type"] == "RuntimeError"
        assert "credential" not in captured.getvalue() and "private" not in captured.getvalue()
    finally:
        handler.setStream(original_stream)


def test_logging_level_setting_is_applied_only_to_application_namespace(tmp_path):
    root = logging.getLogger()
    prior_root_level = root.level
    app = create_app(settings=settings_for(tmp_path, level="DEBUG"), model_loader=lambda _: FakeModel())
    namespace = logging.getLogger("qatra.prithvi")
    assert namespace.level == logging.DEBUG
    assert root.level == prior_root_level
    assert app.docs_url is None
