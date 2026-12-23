"""Public authenticated Prithvi route tests with local SQLite and mocked HTTP."""
import json
from contextlib import asynccontextmanager
from types import SimpleNamespace
from datetime import datetime, timezone
from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from uuid import UUID, uuid4

from app.api import deps
from app.api.v1 import prithvi
from app.core.database import Base
from app.domain.models import Farmer, Plot, PrithviAnalysis
from app.services import prithvi_submission
from app.services.prithvi_client import PrithviAnalysisAccepted, PrithviJobStatus


def _feature():
    return {"type": "Polygon", "coordinates": [[[-7, 33], [-6, 33], [-6, 34], [-7, 34], [-7, 33]]]}


def test_production_cors_exposes_authenticated_raster_preview_headers():
    from app.main import app
    cors = next(item for item in app.user_middleware if item.cls.__name__ == "CORSMiddleware")
    exposed = set(cors.kwargs["expose_headers"])
    assert {"X-Qatra-Raster-Bounds", "X-Qatra-Raster-CRS", "X-Qatra-Observed-At"} <= exposed


def test_public_create_history_auth_and_stored_geometry(monkeypatch, tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'public-api.db'}", connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    # Match the production SessionLocal lifecycle. The submit orchestration
    # owns short-lived sessions and returns an expired, detached ORM instance.
    factory = sessionmaker(engine, expire_on_commit=True, autoflush=False)
    with factory() as db:
        owner = Farmer(email="public-owner@example.test", password_hash="unused", role="farmer")
        other = Farmer(email="public-other@example.test", password_hash="unused", role="farmer")
        advisor = Farmer(email="public-advisor@example.test", password_hash="unused", role="advisor")
        db.add_all([owner, other, advisor])
        db.flush()
        plot = Plot(public_id="MA-004", owner_id=owner.id, advisor_id=advisor.id,
                    geom=json.dumps(_feature()))
        db.add(plot)
        db.commit()
        owner_id, other_id, advisor_id = owner.id, other.id, advisor.id

    monkeypatch.setattr(prithvi, "SessionLocal", factory)
    monkeypatch.setattr(prithvi, "assess_plot_suitability", lambda _geometry: {"status": "compatible"})
    # Public routes must explicitly carry their isolated factory into the
    # orchestration. A captured/default production factory must never be used.
    def unexpected_default_factory():
        raise AssertionError("submission escaped the isolated API session factory")

    monkeypatch.setattr(prithvi_submission, "SessionLocal", unexpected_default_factory)
    monkeypatch.setattr(prithvi.settings, "prithvi_enabled", True)
    current = {"id": owner_id, "role": "farmer"}

    def authorized_user():
        with factory() as db:
            return db.get(Farmer, current["id"])

    class FakeClient:
        def __init__(self):
            self.calls = []

        async def submit_analysis(self, request, idempotency_key):
            self.calls.append((request, idempotency_key))
            remote_id = uuid4()
            return PrithviAnalysisAccepted(
                analysis_id=remote_id, technical_status="queued",
                status_url=f"/internal/v1/analyses/{remote_id}",
            )

        async def get_analysis(self, analysis_id):
            plot_id = self.calls[0][0].plot_id
            if getattr(self, "completed", False):
                return PrithviJobStatus(
                    analysis_id=analysis_id, plot_id=plot_id,
                    technical_status="completed", current_stage="completed",
                    created_at=datetime.now(timezone.utc),
                    started_at=datetime.now(timezone.utc),
                    finished_at=datetime.now(timezone.utc),
                    execution_duration_seconds=83.996837,
                    scientific_report_status="complete", report_generated=True,
                )
            return PrithviJobStatus(
                analysis_id=analysis_id, plot_id=plot_id, technical_status="queued",
                current_stage="queued", created_at=datetime.now(timezone.utc),
            )

        async def report(self, analysis_id):
            return SimpleNamespace(model_dump=lambda **_kwargs: {
                "analysis_id": str(analysis_id), "plot_id": "MA-004",
                "model": "Prithvi-EO-2.0-tiny-TL", "model_version": "pretrained",
                "execution_status": "partial", "status": "partial",
                "scientific_maturity": "experimental", "acquisition_dates": ["2026-12-03"],
                "anomaly_detection": {"status": "partial", "total_patches": 4,
                    "valid_patches": 3, "anomalous_patches": 1},
                "spectral_xai": {"status": "unavailable"}, "anomaly_evidence": [],
            })

        async def get_artifacts(self, _analysis_id):
            return SimpleNamespace(artifacts=[SimpleNamespace(artifact_id="advanced_satellite_analysis")])

        @asynccontextmanager
        async def open_artifact(self, _analysis_id, _artifact_id):
            class Artifact:
                async def iter_bytes(self):
                    yield b"\x89PNG\r\n\x1a\nactual-saved-image"
            yield Artifact()

        async def raster_preview(self, _analysis_id, _artifact_id):
            return SimpleNamespace(content=b"\x89PNG\r\n\x1a\nreal-preview", bounds=getattr(self, "bounds", (-7.5, 33.0, -6.0, 34.0)), observed_at="2026-12-03")

    app = FastAPI()
    app.include_router(prithvi.router, prefix="/api/v1/plots")
    app.dependency_overrides[deps.get_current_farmer] = authorized_user
    client = FakeClient()
    app.state.prithvi_client = client

    with TestClient(app) as http:
        created = http.post("/api/v1/plots/MA-004/prithvi-analyses", json={
            "start_date": "2026-01-01", "end_date": "2026-12-31",
            "geometry": {"type": "Polygon", "coordinates": []}, "requester_id": 999,
        })
        assert created.status_code == 422  # extra fields rejected before persistence
        created = http.post("/api/v1/plots/MA-004/prithvi-analyses", json={
            "start_date": "2026-01-01", "end_date": "2026-12-31",
        })
        assert created.status_code == 202
        body = created.json()
        assert body["submission_status"] == "accepted"
        assert body["technical_status"] == "queued"
        assert body["analysis_id"] == str(client.calls[0][1])
        assert body["start_date"] == "2026-01-01" and body["end_date"] == "2026-12-31"
        assert client.calls[0][0].geometry["type"] == "Polygon"
        history = http.get("/api/v1/plots/MA-004/prithvi-analyses?page=1&page_size=1")
        assert history.status_code == 200 and history.json()["total"] == 1
        assert http.get(f"/api/v1/plots/MA-004/prithvi-analyses/{body['analysis_id']}").status_code == 200

        # A page reload/status poll must recover an already completed remote
        # job into local history. It must never issue another POST.
        with factory() as db:
            row = db.get(PrithviAnalysis, UUID(body["analysis_id"]))
            row.submission_status = "accepted"
            row.remote_analysis_id = UUID(str(client.calls[0][1]))
            row.technical_status = "queued"
            row.current_stage = "queued"
            row.scientific_status = None
            row.report_generated = False
            row.sync_revision += 1
            db.commit()
        client.completed = True
        recovered = http.get(f"/api/v1/plots/MA-004/prithvi-analyses/{body['analysis_id']}")
        assert recovered.status_code == 200
        assert recovered.json()["technical_status"] == "completed"
        assert recovered.json()["scientific_status"] == "complete"
        assert recovered.json()["execution_duration_seconds"] == 83.996837
        raster = http.get(f"/api/v1/plots/MA-004/prithvi-analyses/{body['analysis_id']}/map-layers/prithvi_anomaly_mask")
        assert raster.status_code == 200 and raster.headers["content-type"] == "image/png"
        assert raster.headers["x-qatra-raster-crs"] == "EPSG:4326"
        assert raster.headers["x-qatra-raster-bounds"] == "[-7.5,33.0,-6.0,34.0]"
        saved_report = http.get(f"/api/v1/plots/MA-004/prithvi-analyses/{body['analysis_id']}/report")
        assert saved_report.status_code == 200
        assert saved_report.json()["anomaly_location_summary"] == {
            "total_anomalies": 1, "intersecting_parcel": 0,
            "surrounding_context": 0, "geographically_unresolved": 1,
            "accounting_complete": True,
        }
        client.bounds = (100.0, 30.0, 101.0, 31.0)
        assert http.get(f"/api/v1/plots/MA-004/prithvi-analyses/{body['analysis_id']}/map-layers/prithvi_anomaly_mask").status_code == 502
        client.bounds = (-7.5, 33.0, -6.0, 34.0)
        assert len(client.calls) == 1
        pdf_inputs = {}
        monkeypatch.setattr(prithvi, "generate_farmer_prithvi_pdf", lambda **kwargs: (pdf_inputs.update(kwargs) or b"%PDF-1.4\nmock"))
        pdf = http.get(f"/api/v1/plots/MA-004/prithvi-analyses/{body['analysis_id']}/report/pdf")
        assert pdf.status_code == 200 and pdf.headers["content-type"] == "application/pdf"
        assert pdf.content.startswith(b"%PDF-") and pdf.content.endswith(b"mock")
        assert pdf_inputs["advanced_png"] == b"\x89PNG\r\n\x1a\nactual-saved-image"
        current["id"] = other_id
        assert http.get(f"/api/v1/plots/MA-004/prithvi-analyses/{body['analysis_id']}/report/pdf").status_code == 404
        current["id"] = owner_id
        assert len(client.calls) == 1
        client.completed = False

        # A definite pre-transmission failure can be explicitly retried with
        # the same local key; no second local row is created.
        with factory() as db:
            row = db.get(PrithviAnalysis, UUID(body["analysis_id"]))
            row.submission_status = "not_transmitted"
            row.submission_error_code = "connection_not_transmitted"
            row.remote_analysis_id = None
            row.technical_status = row.current_stage = row.scientific_status = None
            row.submitted_at = row.started_at = row.finished_at = row.last_synced_at = None
            row.safe_error_code = row.missing_data_reasons = None
            row.provider_search_truncated = row.acquisition_selection_truncated = row.report_generated = None
            row.sync_revision += 1
            db.commit()
        reconciled = http.post(f"/api/v1/plots/MA-004/prithvi-analyses/{body['analysis_id']}/reconcile")
        assert reconciled.status_code == 200
        assert reconciled.json()["analysis_id"] == body["analysis_id"]
        assert len(client.calls) == 2

        current["id"] = other_id
        assert http.get(f"/api/v1/plots/MA-004/prithvi-analyses/{body['analysis_id']}").status_code == 404
        current["id"] = advisor_id
        assert http.get(f"/api/v1/plots/MA-004/prithvi-analyses/{body['analysis_id']}").status_code == 200

    with factory() as db:
        row = db.scalar(select(PrithviAnalysis))
        assert row is not None and row.requester_id == owner_id
        assert row.geometry_snapshot["type"] == "Polygon"
    engine.dispose()
