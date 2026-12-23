from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.api import deps
from app.api.v1 import prithvi
from app.core.database import Base, get_db
from app.services.prithvi_persistence import PrithviPlotNotAccessible


def test_explanation_cache_fallback_retry_and_analysis_authorization(monkeypatch, tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'explanations.db'}")
    Base.metadata.create_all(engine)
    factory = sessionmaker(engine, expire_on_commit=False)

    def database():
        with factory() as db:
            yield db

    user_id = {"value": 1}
    analysis_id = uuid4()
    remote_id = uuid4()
    analysis = SimpleNamespace(
        submission_status="accepted",
        remote_analysis_id=remote_id,
        technical_status="completed",
        scientific_status="available",
        report_generated=True,
        geometry_snapshot={},
    )
    report = {
        "status": "complete",
        "requested_start_date": "2026-01-01",
        "requested_end_date": "2026-03-01",
        "acquisition_dates": ["2026-02-01"],
        "anomaly_detection": {"anomalous_patches": 1, "valid_patch_pct": 80},
        "missing_data_reasons": [],
    }

    class FakePrithviClient:
        async def report(self, _remote_id):
            return SimpleNamespace(model_dump=lambda **_kwargs: report)

    async def current_user():
        return SimpleNamespace(id=user_id["value"])

    def view(_plot_id, requester_id, requested_analysis_id):
        if requester_id != 1 or requested_analysis_id != analysis_id:
            raise PrithviPlotNotAccessible()
        return SimpleNamespace(analysis=analysis)

    fallback = {
        "observed": "Some unusual changes were noticed.",
        "flag_reason": "The marked areas need an on-site check.",
        "actions": ["Check the plants and soil on site."],
        "limitations": "Images alone cannot confirm the cause.",
        "mode": "template",
        "retryable": True,
    }
    generated = {
        **fallback,
        "mode": "gemini",
        "retryable": False,
    }
    generate = AsyncMock(side_effect=[fallback, generated])
    monkeypatch.setattr(prithvi, "_view", view)
    monkeypatch.setattr(prithvi, "generate_explanation", generate)
    monkeypatch.setattr(prithvi.settings, "prithvi_enabled", True)

    app = FastAPI()
    app.include_router(prithvi.router, prefix="/api/v1/plots")
    app.state.prithvi_client = FakePrithviClient()
    app.dependency_overrides[get_db] = database
    app.dependency_overrides[deps.get_current_farmer] = current_user
    path = f"/api/v1/plots/plot-a/prithvi-analyses/{analysis_id}/explanation"

    try:
        with TestClient(app) as client:
            first = client.post(path, json={"language": "en"})
            assert first.status_code == 200
            assert first.json()["content"]["mode"] == "template"
            assert first.json()["cached"] is False

            second = client.post(path, json={"language": "en"})
            assert second.status_code == 200
            assert second.json()["content"]["mode"] == "gemini"
            assert second.json()["cached"] is False

            third = client.post(path, json={"language": "en"})
            assert third.status_code == 200
            assert third.json()["content"]["mode"] == "gemini"
            assert third.json()["cached"] is True
            assert generate.await_count == 2

            user_id["value"] = 2
            denied = client.post(path, json={"language": "en"})
            assert denied.status_code == 404
            assert generate.await_count == 2
    finally:
        app.dependency_overrides.clear()
        engine.dispose()
