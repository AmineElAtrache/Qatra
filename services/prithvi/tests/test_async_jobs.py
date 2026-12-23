import asyncio
import io
import json
import logging
import threading
import uuid
from datetime import datetime, timezone
from types import SimpleNamespace

import httpx
import pytest
import numpy as np
import rasterio
from rasterio.transform import from_origin
from PIL import Image

from app import main as service
from app.job_manager import AnalysisJobManager, IdempotencyConflict, JobPersistenceError, JobQueueFull
from app.main import ServiceSettings, _configure_application_logging, create_app
from app.schemas import AnalysisJobRecord, AnalysisRequest


POLYGON = {"type": "Polygon", "coordinates": [[[-5.98, 34.27], [-5.975, 34.27], [-5.975, 34.275], [-5.98, 34.275], [-5.98, 34.27]]]}


class FakeModel:
    device = "cpu"


def request(plot_id="MA-001"):
    return AnalysisRequest(plot_id=plot_id, geometry=POLYGON, start_date="2026-10-01", end_date="2026-12-19")


def settings_for(tmp_path, *, max_pending=3, shutdown=1.0):
    model_cfg = tmp_path / "prithvi_config.json"
    model_cfg.write_text(json.dumps({"pretrained_cfg": {"img_size": 224, "patch_size": [1, 16, 16], "in_chans": 6, "embed_dim": 192}}))
    analysis_cfg = tmp_path / "analysis_config.json"
    analysis_cfg.write_text(json.dumps({"min_parcel_valid_pct": 90, "min_context_valid_pct": 90, "max_acquisitions": 20, "min_reference_acquisitions": 8, "anomaly_threshold": 3.5, "resolution": 30}))
    return ServiceSettings(tmp_path / "data", model_cfg, analysis_cfg, "cpu", 2, max_pending_jobs=max_pending, job_shutdown_timeout_seconds=shutdown)


def acquired_metadata(plot_id, target="2026-12-19", *, downloaded=True, scenes=True):
    return {
        "plot_id": plot_id,
        "status": "complete" if downloaded else "partial",
        "requested_target_date": target,
        "target_downloaded": downloaded,
        "analysis_authorized": downloaded,
        "scenes": [{"date": target, "filename": "hls_target.tif"}] if scenes and target else [],
        "missing_data_reasons": [],
    }


def simple_acquirer(*args, **kwargs):
    result = acquired_metadata(args[1])
    input_dir = args[4]
    input_dir.mkdir(parents=True, exist_ok=True)
    (input_dir / "metadata.json").write_text(json.dumps(result), encoding="utf-8")
    return result


def persist_test_report(input_dir, output_dir, status="complete"):
    input_dir = input_dir if hasattr(input_dir, "__truediv__") else None
    metadata_path = input_dir / "metadata.json" if input_dir is not None else None
    metadata = json.loads(metadata_path.read_text(encoding="utf-8")) if metadata_path and metadata_path.is_file() else {}
    payload = report_payload(uuid.uuid4(), plot_id=metadata.get("plot_id", "MA-001"), status=status)
    output_dir.mkdir(parents=True, exist_ok=True)
    (output_dir / "report.json").write_text(json.dumps(payload), encoding="utf-8")
    return payload


def simple_runner(*args, **kwargs):
    assert kwargs["model"] is MODEL
    return persist_test_report(args[0], args[1])


MODEL = FakeModel()


def report_payload(analysis_id, plot_id="MA-001", status="complete", manifest=None):
    return {
        "analysis_id": str(analysis_id), "plot_id": plot_id, "model": "Prithvi-EO-2.0-tiny-TL",
        "model_version": "pretrained", "execution_status": status, "status": status,
        "scientific_maturity": "experimental", "acquisition_dates": ["2026-12-01", "2026-12-19"],
        "target_date": "2026-12-19", "historical_reference_dates": ["2026-12-01"],
        "acquisition_metadata": [{"date": "2026-12-19", "scene_id": "HLS_TEST"}], "quality": [],
        "spatial": {"crs": "EPSG:32630", "resolution": 480},
        "model_config": {"img_size": 224, "embed_dim": 192},
        "change_detection": {"status": "experimental"},
        "anomaly_detection": {"status": "experimental"},
        "ndvi_ndmi_comparison": {"status": "experimental"},
        "visualization": "advanced_satellite_analysis.png", "anomaly_evidence": [],
        "artifact_manifest": manifest or [], "missing_data_reasons": [],
        "scientific_limitations": ["Experimental complementary analysis."],
        "provider_search_truncated": False, "acquisition_selection_truncated": False,
    }


def write_valid_artifacts(output_dir):
    output_dir.mkdir(parents=True, exist_ok=True)
    change = output_dir / "change" / "prithvi_change_map.tif"
    change.parent.mkdir(parents=True, exist_ok=True)
    with rasterio.open(change, "w", driver="GTiff", width=2, height=2, count=1,
                       dtype="float32", crs="EPSG:32630", transform=from_origin(0, 960, 480, 480)) as ds:
        ds.write(np.ones((2, 2), dtype="float32"), 1)
    png = output_dir / "advanced_satellite_analysis.png"
    Image.new("RGB", (2, 2), color="green").save(png)
    internal = output_dir / "temporal_embeddings.npy"
    np.save(internal, np.zeros((1,), dtype=np.float32))
    manifest = []
    for path in (change, png, internal):
        manifest.append({"artifact_id": path.relative_to(output_dir).as_posix(), "size_bytes": path.stat().st_size})
    return manifest, {"change": change.read_bytes(), "png": png.read_bytes()}


def report_runner(status="complete"):
    def run(_input_dir, output_dir, *_args, **_kwargs):
        manifest, _ = write_valid_artifacts(output_dir)
        payload = report_payload(uuid.uuid4(), status=status, manifest=manifest)
        (output_dir / "report.json").write_text(json.dumps(payload), encoding="utf-8")
        return payload
    return run


def test_submit_returns_202_and_status_reaches_completed_with_reused_model(tmp_path):
    runner_models = []
    finished = threading.Event()

    def runner(*args, **kwargs):
        runner_models.append(kwargs["model"])
        finished.set()
        return persist_test_report(args[0], args[1])

    app = create_app(settings=settings_for(tmp_path), model_loader=lambda _: MODEL, job_acquirer=simple_acquirer, analysis_runner=runner)

    async def exercise():
        async with app.router.lifespan_context(app):
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
                response = await client.post("/internal/v1/analyses", json=request().model_dump(mode="json"))
                assert response.status_code == 202
                accepted = response.json()
                assert accepted["technical_status"] == "queued"
                assert accepted["status_url"] == f"/internal/v1/analyses/{accepted['analysis_id']}"
                await app.state.job_manager._queue.join()
                status = await client.get(accepted["status_url"])
                assert status.status_code == 200
                body = status.json()
                assert body["analysis_id"] == accepted["analysis_id"]
                assert body["technical_status"] == "completed"
                assert body["scientific_report_status"] == "complete"
                assert body["started_at"] and body["finished_at"]
                assert body["execution_duration_seconds"] >= 0
                assert datetime.fromisoformat(body["created_at"].replace("Z", "+00:00")).tzinfo == timezone.utc

    asyncio.run(exercise())
    assert finished.is_set() and runner_models == [MODEL]


def test_invalid_input_is_rejected_before_enqueue(tmp_path):
    app = create_app(settings=settings_for(tmp_path), model_loader=lambda _: MODEL, job_acquirer=simple_acquirer, analysis_runner=simple_runner)

    async def exercise():
        async with app.router.lifespan_context(app):
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
                payload = request().model_dump(mode="json")
                payload["geometry"] = {"type": "Polygon", "coordinates": []}
                response = await client.post("/internal/v1/analyses", json=payload)
                assert response.status_code == 422
                assert app.state.job_manager._queue.empty()

    asyncio.run(exercise())


def test_unknown_and_malformed_job_ids_return_404(tmp_path):
    app = create_app(settings=settings_for(tmp_path), model_loader=lambda _: MODEL)

    async def exercise():
        async with app.router.lifespan_context(app):
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
                for value in ("not-a-uuid", str(uuid.uuid4())):
                    response = await client.get(f"/internal/v1/analyses/{value}")
                    assert response.status_code == 404

    asyncio.run(exercise())


def test_concurrent_submissions_are_bounded_and_single_worker_executes(tmp_path):
    entered = threading.Event()
    release = threading.Event()
    active_lock = threading.Lock()
    active = 0
    maximum_active = 0
    model_seen = []

    def acquirer(*args, **kwargs):
        nonlocal active, maximum_active
        with active_lock:
            active += 1
            maximum_active = max(maximum_active, active)
        entered.set()
        release.wait(3)
        result = acquired_metadata(args[1])
        args[4].mkdir(parents=True, exist_ok=True)
        (args[4] / "metadata.json").write_text(json.dumps(result), encoding="utf-8")
        with active_lock:
            active -= 1
        return result

    def runner(*args, **kwargs):
        model_seen.append(kwargs["model"])
        return persist_test_report(args[0], args[1], "partial")

    app = create_app(settings=settings_for(tmp_path, max_pending=1), model_loader=lambda _: MODEL, job_acquirer=acquirer, analysis_runner=runner)

    async def exercise():
        async with app.router.lifespan_context(app):
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
                first = await client.post("/internal/v1/analyses", json=request("P1").model_dump(mode="json"))
                assert first.status_code == 202
                assert await asyncio.to_thread(entered.wait, 2)
                assert (await client.get("/health")).status_code == 200
                assert (await client.get("/ready")).status_code == 200
                running = await client.get(first.json()["status_url"])
                assert running.status_code == 200 and running.json()["technical_status"] == "running"
                assert running.json()["current_stage"] == "acquiring"
                burst = await asyncio.gather(*[
                    client.post("/internal/v1/analyses", json=request(f"P{i}").model_dump(mode="json"))
                    for i in range(2, 10)
                ])
                assert sum(response.status_code == 202 for response in burst) == 1
                assert sum(response.status_code == 429 for response in burst) == 7
                release.set()
                await app.state.job_manager._queue.join()

    try:
        asyncio.run(exercise())
    finally:
        release.set()
    assert maximum_active == 1
    assert model_seen == [MODEL, MODEL]


@pytest.mark.parametrize("report_status", ["partial", "unavailable"])
def test_scientific_partial_or_unavailable_is_technical_success(tmp_path, report_status):
    app = create_app(
        settings=settings_for(tmp_path),
        model_loader=lambda _: MODEL,
        job_acquirer=simple_acquirer,
        analysis_runner=lambda *a, **k: persist_test_report(a[0], a[1], report_status),
    )

    async def exercise():
        async with app.router.lifespan_context(app):
            record = await app.state.job_manager.submit(request())
            await app.state.job_manager._queue.join()
            result = app.state.job_manager.get(str(record.analysis_id))
            assert result.technical_status == "completed"
            assert result.scientific_report_status == report_status

    asyncio.run(exercise())


@pytest.mark.parametrize("report_status", ["complete", "partial", "unavailable"])
def test_missing_scientific_report_prevents_technical_completion(tmp_path, report_status):
    app = create_app(
        settings=settings_for(tmp_path), model_loader=lambda _: MODEL,
        job_acquirer=simple_acquirer,
        analysis_runner=lambda *args, **kwargs: {"execution_status": report_status, "status": report_status},
    )

    async def exercise():
        async with app.router.lifespan_context(app):
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
                accepted = await client.post("/internal/v1/analyses", json=request().model_dump(mode="json"))
                job_id = accepted.json()["analysis_id"]
                await app.state.job_manager._queue.join()
                result = app.state.job_manager.get(job_id)
                assert result.technical_status == "failed"
                assert result.safe_error_code == "analysis_failed"
                assert result.scientific_report_status is None
                assert result.report_generated is False
                assert (await client.get(f"/internal/v1/analyses/{job_id}/report")).status_code == 409

    asyncio.run(exercise())


def test_real_pipeline_report_is_published_and_retrievable(tmp_path):
    import rasterio
    import torch
    from rasterio.transform import from_origin
    from app.pipeline import run_analysis
    from app.preprocessing import HLSPreprocessor

    settings = settings_for(tmp_path)
    model_config = json.loads(settings.model_config_path.read_text(encoding="utf-8"))
    model_config["pretrained_cfg"].update({
        "mean": [1087.0, 1342.0, 1433.0, 2734.0, 1958.0, 1363.0],
        "std": [2248.0, 2179.0, 2178.0, 1850.0, 1242.0, 1049.0],
    })
    settings.model_config_path.write_text(json.dumps(model_config), encoding="utf-8")

    class DeterministicExtractor:
        def __init__(self):
            self.preprocessor = HLSPreprocessor(str(settings.model_config_path))
            self.grid_size = self.preprocessor.grid_size

        def extract(self, image, valid_mask):
            return torch.ones((14, 14, 192), dtype=torch.float32), 0.001

        def extract_history(self, images, dates, shared_mask):
            return torch.ones((len(images), 14, 14, 192), dtype=torch.float32)

    def synthetic_acquirer(geometry, plot_id, start_date, end_date, input_dir, **kwargs):
        input_dir.mkdir(parents=True, exist_ok=True)
        transform = from_origin(500000, 3800000, 30, 30)
        scenes = []
        for day, filename in (("2026-10-01", "hls_old.tif"), ("2026-12-19", "hls_target.tif")):
            path = input_dir / filename
            profile = {
                "driver": "GTiff", "width": 224, "height": 224, "count": 7,
                "dtype": "float32", "crs": "EPSG:32630", "transform": transform,
                "nodata": -9999.0, "photometric": "MINISBLACK",
            }
            with rasterio.open(path, "w", **profile) as dataset:
                for band in range(1, 7):
                    dataset.write(np.full((224, 224), 0.2 + band * 0.01, dtype=np.float32), band)
                dataset.write(np.ones((224, 224), dtype=np.float32), 7)
                for band, name in enumerate(("B2", "B3", "B4", "B8A", "B11", "B12", "valid"), 1):
                    dataset.set_band_description(band, name)
            scenes.append({"date": day, "filename": filename, "scene_id": f"HLS_{day}",
                           "context_valid_pixel_pct": 100.0, "parcel_valid_pixel_pct": 100.0})
        metadata = {
            "plot_id": plot_id, "source": "NASA/HLS/HLSS30/v002", "geometry": geometry,
            "geometry_id": "synthetic-geometry", "grid_id": "synthetic-grid", "crs": "EPSG:32630",
            "transform": list(transform), "bounds": [500000, 3793280, 506720, 3800000],
            "width": 224, "height": 224, "resolution": 30,
            "bands": ["B2", "B3", "B4", "B8A", "B11", "B12", "valid"],
            "scenes": scenes, "quality_report": [], "status": "complete",
            "target_date": "2026-12-19", "requested_target_date": "2026-12-19",
            "target_downloaded": True, "analysis_authorized": True,
            "missing_data_reasons": [], "provider_search_truncated": False,
            "acquisition_selection_truncated": False,
        }
        (input_dir / "metadata.json").write_text(json.dumps(metadata), encoding="utf-8")
        return metadata

    app = create_app(
        settings=settings,
        model_loader=lambda _: DeterministicExtractor(),
        job_acquirer=synthetic_acquirer,
        analysis_runner=run_analysis,
    )

    async def exercise():
        async with app.router.lifespan_context(app):
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
                accepted = await client.post("/internal/v1/analyses", json=request().model_dump(mode="json"))
                assert accepted.status_code == 202
                job_id = accepted.json()["analysis_id"]
                await app.state.job_manager._queue.join()
                job = app.state.job_manager.get(job_id)
                assert job.technical_status == "completed"
                assert job.report_generated is True
                report_response = await client.get(f"/internal/v1/analyses/{job_id}/report")
                assert report_response.status_code == 200, report_response.text
                report = report_response.json()
                assert report["analysis_id"] == job_id
                assert report["pipeline_analysis_id"]
                assert report["status"] == report["execution_status"] == "partial"
                assert report["acquisition_dates"] == ["2026-10-01", "2026-12-19"]
                catalog_response = await client.get(f"/internal/v1/analyses/{job_id}/artifacts")
                assert catalog_response.status_code == 200, catalog_response.text
                catalog = catalog_response.json()["artifacts"]
                change_map = next(item for item in catalog if item["artifact_id"] == "change_map")
                artifact_response = await client.get(change_map["retrieval_url"])
                assert artifact_response.status_code == 200
                assert artifact_response.headers["content-type"].startswith("image/tiff")
                assert artifact_response.headers["x-content-type-options"] == "nosniff"
                assert artifact_response.content[:4] == b"II*\x00"

    asyncio.run(exercise())


def test_empty_discovery_completes_technically_as_scientifically_unavailable(tmp_path):
    app = create_app(
        settings=settings_for(tmp_path), model_loader=lambda _: MODEL,
        job_acquirer=lambda *a, **k: {
            "status": "unavailable", "target_date": None, "requested_target_date": None,
            "target_downloaded": False, "scenes": [], "missing_data_reasons": ["no_scenes_found"],
        },
        analysis_runner=lambda *a, **k: pytest.fail("inference must not run for empty discovery"),
    )

    async def exercise():
        async with app.router.lifespan_context(app):
            record = await app.state.job_manager.submit(request())
            await app.state.job_manager._queue.join()
            result = app.state.job_manager.get(str(record.analysis_id))
            assert result.technical_status == "completed"
            assert result.scientific_report_status == "unavailable"

    asyncio.run(exercise())


def test_partial_acquisition_cannot_be_reported_as_scientifically_complete(tmp_path):
    def report_runner_with_measurements(_input, output, *_args, **_kwargs):
        manifest, _ = write_valid_artifacts(output)
        payload = report_payload(uuid.uuid4(), status="complete", manifest=manifest)
        payload["change_detection"] = {"status": "experimental", "change_score": 0.1234}
        payload["ndvi_ndmi_comparison"] = {
            "status": "experimental", "ndvi_anomalies": 2, "ndmi_anomalies": 1,
        }
        (output / "report.json").write_text(json.dumps(payload), encoding="utf-8")
        return payload

    app = create_app(
        settings=settings_for(tmp_path), model_loader=lambda _: MODEL,
        job_acquirer=lambda *a, **k: {"metadata": {**acquired_metadata(a[1]), "status": "partial", "provider_search_truncated": True}},
        analysis_runner=report_runner_with_measurements,
    )

    async def exercise():
        async with app.router.lifespan_context(app):
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
                response = await client.post("/internal/v1/analyses", json=request().model_dump(mode="json"))
                job_id = response.json()["analysis_id"]
                await app.state.job_manager._queue.join()
                result = app.state.job_manager.get(job_id)
                assert result.technical_status == "completed"
                assert result.scientific_report_status == "partial"
                assert result.provider_search_truncated is True
                report_path = tmp_path / "data" / "analyses" / job_id / "output" / "report.json"
                persisted = json.loads(report_path.read_text(encoding="utf-8"))
                assert persisted["analysis_id"] == job_id
                assert persisted["status"] == persisted["execution_status"] == "partial"
                assert persisted["provider_search_truncated"] is True
                assert persisted["change_detection"]["change_score"] == pytest.approx(0.1234)
                assert persisted["ndvi_ndmi_comparison"]["ndvi_anomalies"] == 2
                assert persisted["ndvi_ndmi_comparison"]["ndmi_anomalies"] == 1
                report_response = await client.get(f"/internal/v1/analyses/{job_id}/report")
                assert report_response.status_code == 200
                exposed = report_response.json()
                assert exposed["status"] == "partial"
                assert exposed["provider_search_truncated"] is True
                assert exposed["change_detection"]["change_score"] == pytest.approx(0.1234)
                assert exposed["ndvi_ndmi_comparison"]["ndvi_anomalies"] == 2

    asyncio.run(exercise())


def test_production_adapter_uses_analysis_config_and_real_prepare_contract(tmp_path, monkeypatch):
    settings = settings_for(tmp_path)
    observed = {}
    expected = {"discovery": {"execution_status": "partial"}, "download": {"status": "partial"}, "metadata": {"status": "partial"}}

    def fake_prepare(plot_id, geometry, start_date, end_date, config, output_dir):
        observed.update(plot_id=plot_id, geometry=geometry, start=start_date, end=end_date, config=config, output=output_dir)
        return expected

    monkeypatch.setattr(service, "prepare_hls_dataset", fake_prepare)
    adapter = service._production_acquirer(settings.analysis_config_path)
    result = adapter(POLYGON, "MA-001", request().start_date, request().end_date, tmp_path / "dataset",
                    min_parcel_valid_pct=91, min_context_valid_pct=92, max_acquisitions=17)
    assert result is expected
    assert observed["config"]["min_reference_acquisitions"] == 8
    assert observed["config"]["anomaly_threshold"] == 3.5
    assert observed["config"]["min_parcel_valid_pct"] == 91
    assert observed["config"]["min_context_valid_pct"] == 92
    assert observed["config"]["max_acquisitions"] == 17


def test_realistic_nested_acquisition_report_propagates_truncation_to_job_and_report(tmp_path):
    def realistic_acquirer(*args, **kwargs):
        return {
            "discovery": {
                "execution_status": "partial", "provider_search_truncated": True,
                "acquisition_selection_truncated": False,
                "missing_data_reasons": ["provider_search_truncated"],
                "target_date": "2026-12-19", "historical_reference_dates": ["2026-12-01"],
            },
            "download": {
                "status": "partial", "requested_target_date": "2026-12-19", "target_downloaded": True,
                "historical_reference_dates": ["2026-12-01"], "change_detection_usable": True,
                "temporal_anomaly_usable": False, "downloaded_scenes": [{"date": "2026-12-01"}, {"date": "2026-12-19"}],
                "failures": [], "missing_data_reasons": ["provider_search_truncated"],
            },
            "metadata": {
                "status": "partial", "requested_target_date": "2026-12-19", "target_downloaded": True,
                "analysis_authorized": True, "scenes": [{"date": "2026-12-01"}, {"date": "2026-12-19"}],
                "provider_search_truncated": True, "acquisition_selection_truncated": False,
                "missing_data_reasons": ["provider_search_truncated"],
            },
        }

    def runner(_input, output, *_args, **_kwargs):
        output.mkdir(parents=True, exist_ok=True)
        report = report_payload(uuid.uuid4(), status="complete", manifest=[])
        (output / "report.json").write_text(json.dumps(report), encoding="utf-8")
        return report

    app = create_app(settings=settings_for(tmp_path), model_loader=lambda _: MODEL,
                     job_acquirer=realistic_acquirer, analysis_runner=runner)

    async def exercise():
        async with app.router.lifespan_context(app):
            accepted = await app.state.job_manager.submit(request())
            await app.state.job_manager._queue.join()
            result = app.state.job_manager.get(str(accepted.analysis_id))
            assert result.technical_status == "completed"
            assert result.scientific_report_status == "partial"
            assert result.provider_search_truncated is True
            report = json.loads((tmp_path / "data" / "analyses" / str(accepted.analysis_id) / "output" / "report.json").read_text())
            assert report["execution_status"] == report["status"] == "partial"
            assert report["provider_search_truncated"] is True
            assert "provider_search_truncated" in report["missing_data_reasons"]

    asyncio.run(exercise())


def test_target_download_failure_is_failed_and_never_runs_analysis(tmp_path):
    app = create_app(
        settings=settings_for(tmp_path), model_loader=lambda _: MODEL,
        job_acquirer=lambda *a, **k: {
            "discovery": {
                "execution_status": "complete", "target_date": "2026-12-19",
                "historical_reference_dates": ["2026-12-01"], "missing_data_reasons": [],
            },
            "download": {
                "status": "partial", "requested_target_date": "2026-12-19", "target_downloaded": False,
                "historical_reference_dates": ["2026-12-01"], "change_detection_usable": False,
                "temporal_anomaly_usable": False, "failures": [{"date": "2026-12-19", "reason": "http_status_503"}],
                "missing_data_reasons": ["target_acquisition_download_failed"],
            },
            "metadata": {**acquired_metadata(a[1], downloaded=False), "analysis_authorized": False},
        },
        analysis_runner=lambda *a, **k: pytest.fail("must not use an earlier target"),
    )

    async def exercise():
        async with app.router.lifespan_context(app):
            record = await app.state.job_manager.submit(request())
            await app.state.job_manager._queue.join()
            result = app.state.job_manager.get(str(record.analysis_id))
            assert result.technical_status == "failed"
            assert result.safe_error_code == "target_acquisition_failed"
            assert result.scientific_report_status == "unavailable"

    asyncio.run(exercise())


def test_provider_failure_is_technical_failure_not_empty_scientific_result(tmp_path):
    app = create_app(
        settings=settings_for(tmp_path), model_loader=lambda _: MODEL,
        job_acquirer=lambda *a, **k: {"discovery": {"execution_status": "provider_error"}, "download": {"status": "provider_error"}},
        analysis_runner=lambda *a, **k: pytest.fail("analysis must not run after provider failure"),
    )

    async def exercise():
        async with app.router.lifespan_context(app):
            record = await app.state.job_manager.submit(request())
            await app.state.job_manager._queue.join()
            result = app.state.job_manager.get(str(record.analysis_id))
            assert result.technical_status == "failed"
            assert result.safe_error_code == "hls_provider_failure"
            assert result.scientific_report_status == "unavailable"

    asyncio.run(exercise())


def test_submission_returns_503_when_model_initialization_failed(tmp_path):
    app = create_app(settings=settings_for(tmp_path), model_loader=lambda _: (_ for _ in ()).throw(RuntimeError("no weights")))

    async def exercise():
        async with app.router.lifespan_context(app):
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
                response = await client.post("/internal/v1/analyses", json=request().model_dump(mode="json"))
                assert response.status_code == 503

    asyncio.run(exercise())


def test_submission_returns_503_when_service_is_stopping(tmp_path):
    app = create_app(settings=settings_for(tmp_path), model_loader=lambda _: MODEL)

    async def exercise():
        async with app.router.lifespan_context(app):
            app.state.runtime.lifecycle = "stopping"
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
                response = await client.post("/internal/v1/analyses", json=request().model_dump(mode="json"))
                assert response.status_code == 503

    asyncio.run(exercise())


def test_safe_technical_failure_does_not_persist_exception_details(tmp_path):
    app = create_app(
        settings=settings_for(tmp_path), model_loader=lambda _: MODEL,
        job_acquirer=lambda *a, **k: (_ for _ in ()).throw(RuntimeError("token signed-url C:/private/path")),
    )

    async def exercise():
        async with app.router.lifespan_context(app):
            record = await app.state.job_manager.submit(request())
            await app.state.job_manager._queue.join()
            result = app.state.job_manager.get(str(record.analysis_id))
            persisted = (tmp_path / "data" / "analyses" / str(record.analysis_id) / "job.json").read_text()
            assert result.technical_status == "failed" and result.safe_error_code == "acquisition_failed"
            assert "token" not in persisted and "private" not in persisted and "signed-url" not in persisted

    asyncio.run(exercise())


def test_restart_marks_queued_and_running_interrupted_but_preserves_completed(tmp_path):
    async def exercise():
        manager = AnalysisJobManager(
            tmp_path / "data", max_pending=3, acquirer=simple_acquirer,
            analysis_runner=simple_runner, analysis_config_path=tmp_path / "analysis.json",
        )
        now = datetime.now(timezone.utc)
        original_ids = {}
        for state in ("queued", "running", "completed"):
            job_id = uuid.uuid4()
            record = AnalysisJobRecord(
                analysis_id=job_id, plot_id="P", technical_status=state,
                current_stage=state if state in {"queued", "completed"} else "analyzing",
                created_at=now, started_at=now if state != "queued" else None,
                finished_at=now if state == "completed" else None,
                scientific_report_status="complete" if state == "completed" else None,
            )
            await manager._persist(record)
            original_ids[state] = str(job_id)
        recovered = AnalysisJobManager(
            tmp_path / "data", max_pending=3, acquirer=simple_acquirer,
            analysis_runner=simple_runner, analysis_config_path=tmp_path / "analysis.json",
        )
        await recovered.recover()
        values = {record.technical_status for record in recovered._jobs.values()}
        assert values == {"interrupted", "completed"}
        assert sum(r.technical_status == "interrupted" for r in recovered._jobs.values()) == 2
        assert all(r.safe_error_code == "service_restarted" for r in recovered._jobs.values() if r.technical_status == "interrupted")
        assert recovered.get(original_ids["completed"]).technical_status == "completed"
        assert recovered.get(original_ids["queued"]).technical_status == "interrupted"

    asyncio.run(exercise())


def test_idempotency_key_replay_conflict_lookup_and_restart_recovery(tmp_path):
    key = uuid.uuid4()
    app = create_app(settings=settings_for(tmp_path, max_pending=1), model_loader=lambda _: MODEL)

    async def exercise():
        async with app.router.lifespan_context(app):
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
                payload = request().model_dump(mode="json")
                first = await client.post("/internal/v1/analyses", json=payload, headers={"Idempotency-Key": str(key)})
                replay = await client.post("/internal/v1/analyses", json=payload, headers={"Idempotency-Key": str(key)})
                assert first.status_code == replay.status_code == 202
                assert first.json()["analysis_id"] == replay.json()["analysis_id"]
                assert len(app.state.job_manager._jobs) == 1
                changed = request("DIFFERENT-PLOT").model_dump(mode="json")
                conflict = await client.post("/internal/v1/analyses", json=changed, headers={"Idempotency-Key": str(key)})
                assert conflict.status_code == 409
                found = await client.get(f"/internal/v1/analyses/by-idempotency-key/{key}")
                assert found.status_code == 200
                assert found.json()["idempotency_key"] == str(key)
                assert found.json()["job"]["analysis_id"] == first.json()["analysis_id"]
                assert len(found.json()["request_fingerprint"]) == 64
                assert (await client.get(f"/internal/v1/analyses/by-idempotency-key/{uuid.uuid4()}")).status_code == 404
                assert (await client.get("/internal/v1/analyses/by-idempotency-key/not-a-uuid")).status_code == 422

        recovered_app = create_app(settings=settings_for(tmp_path, max_pending=1), model_loader=lambda _: MODEL)
        async with recovered_app.router.lifespan_context(recovered_app):
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=recovered_app), base_url="http://test") as client:
                replay = await client.post(
                    "/internal/v1/analyses", json=payload, headers={"Idempotency-Key": str(key)}
                )
                assert replay.status_code == 202
                assert replay.json()["analysis_id"] == first.json()["analysis_id"]
                assert len(recovered_app.state.job_manager._jobs) == 1

    asyncio.run(exercise())


def test_concurrent_identical_keyed_submissions_enqueue_one_job(tmp_path):
    app = create_app(settings=settings_for(tmp_path, max_pending=3), model_loader=lambda _: MODEL)
    key = str(uuid.uuid4())

    async def exercise():
        async with app.router.lifespan_context(app):
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
                responses = await asyncio.gather(*[
                    client.post("/internal/v1/analyses", json=request().model_dump(mode="json"),
                                headers={"Idempotency-Key": key})
                    for _ in range(8)
                ])
                assert all(response.status_code == 202 for response in responses)
                assert len({response.json()["analysis_id"] for response in responses}) == 1
                assert len(app.state.job_manager._jobs) == 1

    asyncio.run(exercise())


def test_unkeyed_submissions_remain_independent(tmp_path):
    app = create_app(settings=settings_for(tmp_path, max_pending=3), model_loader=lambda _: MODEL)

    async def exercise():
        async with app.router.lifespan_context(app):
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
                first = await client.post("/internal/v1/analyses", json=request().model_dump(mode="json"))
                second = await client.post("/internal/v1/analyses", json=request().model_dump(mode="json"))
                assert first.status_code == second.status_code == 202
                assert first.json()["analysis_id"] != second.json()["analysis_id"]

    asyncio.run(exercise())


def test_duplicate_key_is_returned_even_when_queue_is_full(tmp_path):
    entered = threading.Event()
    release = threading.Event()

    def blocking_acquirer(*args, **kwargs):
        entered.set()
        release.wait(3)
        return simple_acquirer(*args, **kwargs)

    app = create_app(
        settings=settings_for(tmp_path, max_pending=1), model_loader=lambda _: MODEL,
        job_acquirer=blocking_acquirer,
    )
    key = str(uuid.uuid4())

    async def exercise():
        async with app.router.lifespan_context(app):
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
                payload = request().model_dump(mode="json")
                first = await client.post("/internal/v1/analyses", json=payload, headers={"Idempotency-Key": key})
                assert first.status_code == 202
                assert await asyncio.to_thread(entered.wait, 2)

                # max_pending excludes the active worker. With capacity one,
                # accept one additional distinct job before checking rejection.
                pending = await client.post("/internal/v1/analyses", json=request("PENDING").model_dump(mode="json"))
                assert pending.status_code == 202
                manager = app.state.job_manager
                assert manager._queue.qsize() == 1
                assert len(manager._jobs) == 2

                other = await client.post("/internal/v1/analyses", json=request("OTHER").model_dump(mode="json"))
                assert other.status_code == 429
                assert len(manager._jobs) == 2
                assert manager._queue.qsize() == 1

                duplicate = await client.post("/internal/v1/analyses", json=payload, headers={"Idempotency-Key": key})
                assert duplicate.status_code == 202
                assert duplicate.json()["analysis_id"] == first.json()["analysis_id"]
                assert manager._queue.qsize() == 1
                assert len(manager._jobs) == 2
                durable_jobs = list(manager.jobs_root.glob("*/job.json"))
                assert len(durable_jobs) == 2

    try:
        asyncio.run(exercise())
    finally:
        release.set()


def test_persistence_failure_never_registers_or_acknowledges_keyed_job(tmp_path, monkeypatch):
    app = create_app(settings=settings_for(tmp_path), model_loader=lambda _: MODEL)
    key = str(uuid.uuid4())

    async def exercise():
        async with app.router.lifespan_context(app):
            manager = app.state.job_manager

            async def fail(_record):
                raise JobPersistenceError()

            monkeypatch.setattr(manager, "_persist", fail)
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
                response = await client.post(
                    "/internal/v1/analyses", json=request().model_dump(mode="json"),
                    headers={"Idempotency-Key": key},
                )
                assert response.status_code == 503
                assert manager.lookup_by_idempotency_key(key) is None
                assert manager._queue.qsize() == 0

    asyncio.run(exercise())


def test_recovery_fails_closed_for_conflicting_durable_keys(tmp_path):
    async def exercise():
        original = AnalysisJobManager(
            tmp_path / "data", max_pending=3, acquirer=simple_acquirer,
            analysis_runner=simple_runner, analysis_config_path=tmp_path / "analysis.json",
        )
        key = str(uuid.uuid4())
        fingerprint = "a" * 64
        for _ in range(2):
            record = AnalysisJobRecord(
                analysis_id=uuid.uuid4(), plot_id="P", technical_status="completed",
                current_stage="completed", created_at=datetime.now(timezone.utc),
            )
            job_id = str(record.analysis_id)
            original._job_idempotency[job_id] = (key, fingerprint)
            await original._persist(record)
        recovered = AnalysisJobManager(
            tmp_path / "data", max_pending=3, acquirer=simple_acquirer,
            analysis_runner=simple_runner, analysis_config_path=tmp_path / "analysis.json",
        )
        with pytest.raises(JobPersistenceError):
            await recovered.recover()

    asyncio.run(exercise())


def test_graceful_shutdown_marks_active_thread_interrupted_without_cancelling_it(tmp_path):
    entered = threading.Event()
    release = threading.Event()

    def blocking_acquire(*args, **kwargs):
        entered.set()
        release.wait(3)
        return acquired_metadata(args[1])

    async def exercise():
        manager = AnalysisJobManager(
            tmp_path / "data", max_pending=1, shutdown_timeout_seconds=0.1,
            acquirer=blocking_acquire, analysis_runner=simple_runner,
            analysis_config_path=tmp_path / "analysis.json",
        )
        await manager.start(MODEL)
        job = await manager.submit(request())
        assert await asyncio.to_thread(entered.wait, 2)
        pending = await manager.submit(request("PENDING"))
        await manager.stop()
        state = manager.get(str(job.analysis_id))
        pending_state = manager.get(str(pending.analysis_id))
        assert state.technical_status == "interrupted"
        assert state.safe_error_code == "shutdown_grace_period_expired"
        assert pending_state.technical_status == "interrupted"
        assert pending_state.safe_error_code == "service_shutdown"
        saved = json.loads((tmp_path / "data" / "analyses" / str(job.analysis_id) / "job.json").read_text())
        assert saved["technical_status"] == "interrupted"
        release.set()
        await manager._worker_task
        assert manager.get(str(job.analysis_id)).technical_status == "interrupted"
        saved = json.loads((tmp_path / "data" / "analyses" / str(job.analysis_id) / "job.json").read_text())
        assert saved["technical_status"] == "interrupted"
        assert not (tmp_path / "data" / "analyses" / str(job.analysis_id) / "output").exists()

    try:
        asyncio.run(exercise())
    finally:
        release.set()


def test_graceful_shutdown_during_inference_discards_late_report(tmp_path):
    entered = threading.Event()
    release = threading.Event()

    def slow_runner(_input_dir, output_dir, *_args, **_kwargs):
        entered.set()
        release.wait(3)
        output_dir.mkdir(parents=True, exist_ok=True)
        (output_dir / "report.json").write_text('{"status":"complete"}', encoding="utf-8")
        return {"status": "complete", "execution_status": "complete"}

    async def exercise():
        manager = AnalysisJobManager(
            tmp_path / "data", max_pending=1, shutdown_timeout_seconds=0.1,
            acquirer=simple_acquirer, analysis_runner=slow_runner,
            analysis_config_path=tmp_path / "analysis.json",
        )
        await manager.start(MODEL)
        job = await manager.submit(request())
        assert await asyncio.to_thread(entered.wait, 2)
        await manager.stop()
        persisted = tmp_path / "data" / "analyses" / str(job.analysis_id) / "job.json"
        assert manager.get(str(job.analysis_id)).technical_status == "interrupted"
        assert json.loads(persisted.read_text())["technical_status"] == "interrupted"
        release.set()
        await manager._worker_task
        assert manager.get(str(job.analysis_id)).technical_status == "interrupted"
        assert json.loads(persisted.read_text())["technical_status"] == "interrupted"
        assert not (persisted.parent / "output").exists()

    try:
        asyncio.run(exercise())
    finally:
        release.set()


def test_legacy_synchronous_route_is_retired_and_cannot_bypass_queue(tmp_path):
    calls = []
    def acquisition_spy(*args, **kwargs):
        calls.append("acquire")
        return acquired_metadata(args[1])

    def inference_spy(*args, **kwargs):
        calls.append("run")
        return {"execution_status": "complete", "status": "complete"}

    app = create_app(
        settings=settings_for(tmp_path), model_loader=lambda _: MODEL,
        job_acquirer=acquisition_spy, analysis_runner=inference_spy,
    )

    async def exercise():
        async with app.router.lifespan_context(app):
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
                response = await client.post("/internal/v1/analysis", json=request().model_dump(mode="json"))
                assert response.status_code == 410
                assert response.json()["detail"] == "use_internal_v1_analyses"
                manager = app.state.job_manager
                assert manager._queue.empty()
                assert manager._jobs == {}

    asyncio.run(exercise())
    assert calls == []


def test_job_logs_include_safe_ids_stages_and_duration(tmp_path):
    namespace = _configure_application_logging("INFO")
    handler = next(h for h in namespace.handlers if getattr(h, "_qatra_prithvi_handler", False))
    original_stream = handler.stream
    captured = io.StringIO()
    handler.setStream(captured)
    app = create_app(settings=settings_for(tmp_path), model_loader=lambda _: MODEL, job_acquirer=simple_acquirer, analysis_runner=simple_runner)

    async def exercise():
        async with app.router.lifespan_context(app):
            await app.state.job_manager.submit(request())
            await app.state.job_manager._queue.join()

    try:
        asyncio.run(exercise())
        records = [json.loads(line) for line in captured.getvalue().splitlines() if line]
        events = [entry for entry in records if entry["event"].startswith("job_")]
        by_event = {entry["event"]: entry for entry in events}
        assert {"job_accepted", "job_started", "job_stage_changed", "job_completed"} <= by_event.keys()
        assert by_event["job_completed"]["analysis_id"]
        assert isinstance(by_event["job_completed"]["duration_seconds"], float)
        assert by_event["job_stage_changed"]["stage"] == "analyzing"
    finally:
        handler.setStream(original_stream)


def test_job_ids_and_job_directories_are_server_generated_and_confined(tmp_path):
    manager = AnalysisJobManager(tmp_path / "data", max_pending=1, acquirer=simple_acquirer, analysis_runner=simple_runner, analysis_config_path=tmp_path / "analysis.json")
    assert manager.get("../../etc/passwd") is None
    generated = uuid.uuid4()
    directory = manager._job_directory(generated)
    assert directory.parent == manager.jobs_root
    assert manager.get("../escape") is None


def test_transient_state_write_failure_retries_and_completes_durably(tmp_path, monkeypatch):
    import app.job_manager as job_module

    original = job_module._atomic_write_json
    writes = 0

    def fail_once(path, payload):
        nonlocal writes
        writes += 1
        if writes == 1:
            raise OSError("temporary disk fault")
        return original(path, payload)

    monkeypatch.setattr(job_module, "_atomic_write_json", fail_once)
    app = create_app(settings=settings_for(tmp_path), model_loader=lambda _: MODEL,
                     job_acquirer=simple_acquirer, analysis_runner=simple_runner)

    async def exercise():
        async with app.router.lifespan_context(app):
            accepted = await app.state.job_manager.submit(request())
            await app.state.job_manager._queue.join()
            record = app.state.job_manager.get(str(accepted.analysis_id))
            persisted = json.loads((tmp_path / "data" / "analyses" / str(accepted.analysis_id) / "job.json").read_text())
            assert record.technical_status == persisted["technical_status"] == "completed"
            assert writes >= 2

    asyncio.run(exercise())


def test_persistent_submission_storage_failure_returns_503_and_readiness_fails(tmp_path, monkeypatch):
    import app.job_manager as job_module

    monkeypatch.setattr(job_module, "_atomic_write_json", lambda *_: (_ for _ in ()).throw(OSError("private disk detail")))
    app = create_app(settings=settings_for(tmp_path), model_loader=lambda _: MODEL)

    async def exercise():
        async with app.router.lifespan_context(app):
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
                response = await client.post("/internal/v1/analyses", json=request().model_dump(mode="json"))
                assert response.status_code == 503
                assert "private disk detail" not in response.text
                ready = await client.get("/ready")
                assert ready.status_code == 503 and ready.json()["ready"] is False

    asyncio.run(exercise())


def test_worker_failure_during_submission_does_not_return_202_or_enqueue(tmp_path, monkeypatch):
    import app.job_manager as job_module

    original = job_module._atomic_write_json
    manager_holder = {}

    def fail_worker_after_submission_write(path, payload):
        original(path, payload)
        manager_holder["manager"]._worker_available = False

    monkeypatch.setattr(job_module, "_atomic_write_json", fail_worker_after_submission_write)
    app = create_app(settings=settings_for(tmp_path), model_loader=lambda _: MODEL)

    async def exercise():
        async with app.router.lifespan_context(app):
            manager_holder["manager"] = app.state.job_manager
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
                response = await client.post("/internal/v1/analyses", json=request().model_dump(mode="json"))
                assert response.status_code == 503
                manager = app.state.job_manager
                assert manager._queue.empty()
                assert len(manager._jobs) == 1
                assert next(iter(manager._jobs.values())).technical_status == "interrupted"

    asyncio.run(exercise())


def test_persistent_worker_transition_failure_stops_admission_and_readiness(tmp_path, monkeypatch):
    import app.job_manager as job_module

    entered = threading.Event()
    release = threading.Event()

    def blocked_acquirer(*args, **kwargs):
        entered.set()
        release.wait(3)
        return acquired_metadata(args[1])

    app = create_app(settings=settings_for(tmp_path), model_loader=lambda _: MODEL,
                     job_acquirer=blocked_acquirer, analysis_runner=simple_runner)

    async def exercise():
        async with app.router.lifespan_context(app):
            manager = app.state.job_manager
            accepted = await manager.submit(request())
            assert await asyncio.to_thread(entered.wait, 2)
            # Fail metadata persistence after acquisition has entered the worker.
            original = job_module._atomic_write_json

            def fail_after_first(path, payload):
                raise OSError("persistent disk fault")

            monkeypatch.setattr(job_module, "_atomic_write_json", fail_after_first)
            release.set()
            await manager._queue.join()
            assert manager._worker_task.done()
            assert manager.accepting is False
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
                assert (await client.get("/ready")).status_code == 503
                response = await client.post("/internal/v1/analyses", json=request("NEXT").model_dump(mode="json"))
                assert response.status_code == 503
            assert manager.get(str(accepted.analysis_id)).technical_status != "completed"

    try:
        asyncio.run(exercise())
    finally:
        release.set()


def test_terminal_state_is_durable_before_visible_and_cannot_be_replaced(tmp_path, monkeypatch):
    import app.job_manager as job_module

    manager = AnalysisJobManager(tmp_path / "data", max_pending=1, acquirer=simple_acquirer,
                                 analysis_runner=simple_runner, analysis_config_path=tmp_path / "analysis.json")
    entered = threading.Event()
    release = threading.Event()
    original = job_module._atomic_write_json

    def hold_completed(path, payload):
        if payload.get("technical_status") == "completed":
            entered.set()
            release.wait(3)
        original(path, payload)

    monkeypatch.setattr(job_module, "_atomic_write_json", hold_completed)

    async def exercise():
        now = datetime.now(timezone.utc)
        job_id = uuid.uuid4()
        record = AnalysisJobRecord(analysis_id=job_id, plot_id="P", technical_status="running",
                                   current_stage="analyzing", created_at=now, started_at=now)
        manager._jobs[str(job_id)] = record
        await manager._persist(record)
        output = manager._job_directory(job_id) / "output"
        output.mkdir(parents=True)
        (output / "report.json").write_text(json.dumps({
            "analysis_id": str(job_id), "plot_id": "P",
            "status": "complete", "execution_status": "complete",
        }), encoding="utf-8")
        completion = asyncio.create_task(manager._finish_completed(record, report_status="complete", report_generated=True))
        assert await asyncio.to_thread(entered.wait, 2)
        assert manager.get(str(job_id)).technical_status == "running"
        release.set()
        await completion
        await manager._finish_interrupted(record, "late_shutdown")
        assert manager.get(str(job_id)).technical_status == "completed"
        disk = json.loads((tmp_path / "data" / "analyses" / str(job_id) / "job.json").read_text())
        assert disk["technical_status"] == "completed"

    try:
        asyncio.run(exercise())
    finally:
        release.set()


@pytest.mark.parametrize("status", ["complete", "partial"])
def test_scientific_report_retrieval_uses_job_uuid_and_preserves_status(tmp_path, status):
    app = create_app(settings=settings_for(tmp_path), model_loader=lambda _: MODEL,
                     job_acquirer=simple_acquirer, analysis_runner=report_runner(status))

    async def exercise():
        async with app.router.lifespan_context(app):
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
                accepted = await client.post("/internal/v1/analyses", json=request().model_dump(mode="json"))
                job_id = accepted.json()["analysis_id"]
                await app.state.job_manager._queue.join()
                response = await client.get(f"/internal/v1/analyses/{job_id}/report")
                assert response.status_code == 200
                body = response.json()
                assert body["analysis_id"] == job_id
                assert body["pipeline_analysis_id"] != job_id
                assert body["status"] == body["execution_status"] == status
                assert body["target_date"] == "2026-12-19"
                assert body["scientific_limitations"]
                # Internal embedding arrays are not part of the published report manifest.
                assert all(not x["artifact_id"].endswith(".npy") for x in body["artifact_manifest"])
                for malformed in ("not-a-uuid", "../../etc/passwd"):
                    assert (await client.get(f"/internal/v1/analyses/{malformed}/report")).status_code == 404
                    assert (await client.get(f"/internal/v1/analyses/{malformed}/artifacts")).status_code == 404

    asyncio.run(exercise())


def test_completed_report_remains_retrievable_after_restart(tmp_path):
    data_root = tmp_path / "data"
    manager = AnalysisJobManager(data_root, max_pending=1, acquirer=simple_acquirer,
                                 analysis_runner=simple_runner, analysis_config_path=tmp_path / "analysis.json")
    now = datetime.now(timezone.utc)
    analysis_id = uuid.uuid4()
    record = AnalysisJobRecord(
        analysis_id=analysis_id, plot_id="MA-001", technical_status="completed", current_stage="completed",
        created_at=now, started_at=now, finished_at=now, execution_duration_seconds=1.0,
        scientific_report_status="complete", report_generated=True,
    )
    payload = report_payload(analysis_id)
    job_root = manager._job_directory(analysis_id)
    output = job_root / "output"
    output.mkdir(parents=True)
    (output / "report.json").write_text(json.dumps(payload), encoding="utf-8")
    async def persist():
        await manager._persist(record)
    asyncio.run(persist())
    app = create_app(settings=settings_for(tmp_path), model_loader=lambda _: MODEL)

    async def exercise():
        async with app.router.lifespan_context(app):
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
                response = await client.get(f"/internal/v1/analyses/{analysis_id}/report")
                assert response.status_code == 200
                assert response.json()["analysis_id"] == str(analysis_id)

    asyncio.run(exercise())


def test_completed_report_remains_responsive_while_another_job_runs(tmp_path):
    acquire_count = 0
    second_entered = threading.Event()
    release = threading.Event()

    def acquirer(*args, **kwargs):
        nonlocal acquire_count
        acquire_count += 1
        if acquire_count == 2:
            second_entered.set()
            release.wait(3)
        return acquired_metadata(args[1])

    app = create_app(settings=settings_for(tmp_path), model_loader=lambda _: MODEL,
                     job_acquirer=acquirer, analysis_runner=report_runner())

    async def exercise():
        async with app.router.lifespan_context(app):
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
                first = await client.post("/internal/v1/analyses", json=request().model_dump(mode="json"))
                first_id = first.json()["analysis_id"]
                await app.state.job_manager._queue.join()
                second = await client.post("/internal/v1/analyses", json=request().model_dump(mode="json"))
                second_id = second.json()["analysis_id"]
                assert await asyncio.to_thread(second_entered.wait, 2)
                retrieved = await client.get(f"/internal/v1/analyses/{first_id}/report")
                blocked = await client.get(f"/internal/v1/analyses/{second_id}/report")
                assert retrieved.status_code == 200
                assert blocked.status_code == 409
                release.set()
                await app.state.job_manager._queue.join()

    try:
        asyncio.run(exercise())
    finally:
        release.set()


@pytest.mark.parametrize("mutation", ["empty", "directory", "corrupt", "symlink_file", "symlink_parent"])
def test_artifact_catalog_rejects_missing_empty_corrupt_and_symlinked_files(tmp_path, mutation):
    app = create_app(settings=settings_for(tmp_path), model_loader=lambda _: MODEL,
                     job_acquirer=simple_acquirer, analysis_runner=report_runner())

    async def exercise():
        async with app.router.lifespan_context(app):
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
                accepted = await client.post("/internal/v1/analyses", json=request().model_dump(mode="json"))
                job_id = accepted.json()["analysis_id"]
                await app.state.job_manager._queue.join()
                output = tmp_path / "data" / "analyses" / job_id / "output"
                artifact = output / "change" / "prithvi_change_map.tif"
                if mutation == "empty":
                    artifact.write_bytes(b"")
                elif mutation == "directory":
                    artifact.unlink()
                    artifact.mkdir()
                elif mutation == "corrupt":
                    artifact.write_bytes(b"x" * artifact.stat().st_size)
                elif mutation == "symlink_file":
                    external = tmp_path / "external.tif"
                    external.write_bytes(artifact.read_bytes())
                    artifact.unlink()
                    artifact.symlink_to(external)
                else:
                    external_dir = tmp_path / "external_change"
                    external_dir.mkdir()
                    (external_dir / artifact.name).write_bytes(artifact.read_bytes())
                    import shutil
                    shutil.rmtree(artifact.parent)
                    artifact.parent.symlink_to(external_dir, target_is_directory=True)
                response = await client.get(f"/internal/v1/analyses/{job_id}/artifacts")
                assert response.status_code == 500
                assert str(tmp_path) not in response.text

    asyncio.run(exercise())


def test_artifact_catalog_and_streamed_retrieval_are_manifest_limited(tmp_path):
    app = create_app(settings=settings_for(tmp_path), model_loader=lambda _: MODEL,
                     job_acquirer=simple_acquirer, analysis_runner=report_runner())

    async def exercise():
        async with app.router.lifespan_context(app):
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
                accepted = await client.post("/internal/v1/analyses", json=request().model_dump(mode="json"))
                job_id = accepted.json()["analysis_id"]
                await app.state.job_manager._queue.join()
                catalog = await client.get(f"/internal/v1/analyses/{job_id}/artifacts")
                assert catalog.status_code == 200
                rows = catalog.json()["artifacts"]
                by_id = {x["artifact_id"]: x for x in rows}
                assert set(by_id) == {"change_map", "advanced_satellite_analysis"}
                assert by_id["change_map"]["artifact_type"] == "change_map"
                tiff = await client.get(by_id["change_map"]["retrieval_url"])
                png = await client.get(by_id["advanced_satellite_analysis"]["retrieval_url"])
                assert tiff.status_code == png.status_code == 200
                assert tiff.headers["content-type"].startswith("image/tiff")
                assert png.headers["content-type"].startswith("image/png")
                for response in (tiff, png):
                    assert response.headers["x-content-type-options"] == "nosniff"
                    assert "attachment; filename=" in response.headers["content-disposition"]
                    assert response.headers["content-length"]
                unknown = await client.get(f"/internal/v1/analyses/{job_id}/artifacts/temporal_embeddings")
                assert unknown.status_code == 404

    asyncio.run(exercise())


@pytest.mark.parametrize("malicious_path", [
    "..",
    "%2e%2e%2fchange_map",
    "%252e%252e%252fchange_map",
    "C%3A%5Csecret",
    "%2Fetc%2Fpasswd",
])
def test_malicious_artifact_paths_never_return_an_artifact(tmp_path, malicious_path):
    app = create_app(settings=settings_for(tmp_path), model_loader=lambda _: MODEL,
                     job_acquirer=simple_acquirer, analysis_runner=report_runner())
    observed_scopes = []

    class ScopeCapture:
        def __init__(self, inner):
            self.inner = inner

        async def __call__(self, scope, receive, send):
            await self.inner(scope, receive, send)
            if scope["type"] == "http":
                route = scope.get("route")
                observed_scopes.append({
                    "path": scope.get("path"),
                    "raw_path": scope.get("raw_path", b"").decode("ascii", errors="replace"),
                    "route": getattr(route, "path", None),
                })

    async def exercise():
        async with app.router.lifespan_context(app):
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=ScopeCapture(app)), base_url="http://test") as client:
                accepted = await client.post("/internal/v1/analyses", json=request().model_dump(mode="json"))
                job_id = accepted.json()["analysis_id"]
                await app.state.job_manager._queue.join()
                supplied = f"/internal/v1/analyses/{job_id}/artifacts/{malicious_path}"
                normalized = httpx.URL("http://test" + supplied)
                response = await client.get(normalized)
                scope = observed_scopes[-1]
                assert "content-disposition" not in response.headers, f"input={malicious_path!r}, url={normalized!s}, scope={scope!r}"
                if malicious_path == "..":
                    # HTTPX removes the literal dot segment before ASGI. This
                    # reaches the legitimate job-status endpoint, never artifacts.
                    expected = f"/internal/v1/analyses/{job_id}"
                    assert normalized.path == expected
                    assert response.status_code == 200
                    assert scope["path"] == expected and scope["route"] == "/internal/v1/analyses/{analysis_id}"
                    assert response.headers["content-type"].startswith("application/json")
                    assert response.json()["analysis_id"] == job_id
                    assert "technical_status" in response.json()
                else:
                    assert response.status_code == 404, f"input={malicious_path!r}, url={normalized!s}, scope={scope!r}, body={response.text!r}"
                    assert "image/tiff" not in response.headers.get("content-type", "")
                    if malicious_path in {"C%3A%5Csecret", "%252e%252e%252fchange_map"}:
                        assert scope["route"] == "/internal/v1/analyses/{analysis_id}/artifacts/{artifact_id}"
                        assert response.json() == {"detail": "artifact_not_found"}
                    else:
                        assert scope["route"] is None
                # The raw request path is captured independently from HTTPX's URL object.
                assert scope["raw_path"].startswith(f"/internal/v1/analyses/{job_id}".encode().decode())

    asyncio.run(exercise())


def test_artifacts_are_confined_to_the_requested_analysis(tmp_path):
    run_number = 0

    def runner(_input, output, *_args, **_kwargs):
        nonlocal run_number
        run_number += 1
        manifest, _ = write_valid_artifacts(output)
        path = output / "change" / "prithvi_change_map.tif"
        with rasterio.open(path, "r+") as dataset:
            dataset.write(np.full((2, 2), run_number, dtype=np.float32), 1)
        manifest[0]["size_bytes"] = path.stat().st_size
        payload = report_payload(uuid.uuid4(), manifest=manifest)
        (output / "report.json").write_text(json.dumps(payload), encoding="utf-8")
        return payload

    app = create_app(settings=settings_for(tmp_path), model_loader=lambda _: MODEL,
                     job_acquirer=simple_acquirer, analysis_runner=runner)

    async def exercise():
        async with app.router.lifespan_context(app):
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
                ids = []
                for _ in range(2):
                    accepted = await client.post("/internal/v1/analyses", json=request().model_dump(mode="json"))
                    ids.append(accepted.json()["analysis_id"])
                    await app.state.job_manager._queue.join()
                responses = [await client.get(f"/internal/v1/analyses/{job_id}/artifacts/change_map") for job_id in ids]
                assert all(response.status_code == 200 for response in responses)
                assert responses[0].content != responses[1].content

    asyncio.run(exercise())


def test_symlink_cannot_retrieve_another_analysis_artifact(tmp_path):
    app = create_app(settings=settings_for(tmp_path), model_loader=lambda _: MODEL,
                     job_acquirer=simple_acquirer, analysis_runner=report_runner())

    async def exercise():
        async with app.router.lifespan_context(app):
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
                ids = []
                for _ in range(2):
                    response = await client.post("/internal/v1/analyses", json=request().model_dump(mode="json"))
                    ids.append(response.json()["analysis_id"])
                    await app.state.job_manager._queue.join()
                first = tmp_path / "data" / "analyses" / ids[0] / "output" / "change" / "prithvi_change_map.tif"
                second = tmp_path / "data" / "analyses" / ids[1] / "output" / "change" / "prithvi_change_map.tif"
                first.unlink()
                first.symlink_to(second)
                response = await client.get(f"/internal/v1/analyses/{ids[0]}/artifacts")
                assert response.status_code == 500
                assert str(ids[1]) not in response.text

    asyncio.run(exercise())


def test_legitimate_unavailable_job_returns_typed_report_and_empty_catalog(tmp_path):
    acquirer = lambda *a, **k: {
        "discovery": {"execution_status": "unavailable", "missing_data_reasons": ["no_eligible_scenes"]},
        "download": {"status": "unavailable", "missing_data_reasons": ["no_eligible_scenes"]},
        "metadata": {"status": "unavailable", "target_date": None, "requested_target_date": None,
                     "target_downloaded": False, "scenes": [], "missing_data_reasons": ["no_eligible_scenes"]},
    }
    app = create_app(settings=settings_for(tmp_path), model_loader=lambda _: MODEL,
                     job_acquirer=acquirer, analysis_runner=lambda *a, **k: pytest.fail("no inference expected"))

    async def exercise():
        async with app.router.lifespan_context(app):
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
                accepted = await client.post("/internal/v1/analyses", json=request().model_dump(mode="json"))
                job_id = accepted.json()["analysis_id"]
                await app.state.job_manager._queue.join()
                report = await client.get(f"/internal/v1/analyses/{job_id}/report")
                assert report.status_code == 200
                body = report.json()
                assert body["analysis_id"] == job_id and body["status"] == "unavailable"
                assert body["missing_data_reasons"] == ["no_eligible_scenes"]
                assert body["acquisition_dates"] == [] and body["target_date"] is None
                assert body["change_detection"]["status"] == "unavailable"
                catalog = await client.get(f"/internal/v1/analyses/{job_id}/artifacts")
                assert catalog.status_code == 200 and catalog.json()["artifacts"] == []

    asyncio.run(exercise())


def test_expected_missing_corrupt_mismatched_or_sensitive_reports_return_safe_500(tmp_path):
    app = create_app(settings=settings_for(tmp_path), model_loader=lambda _: MODEL,
                     job_acquirer=simple_acquirer, analysis_runner=simple_runner)

    async def exercise():
        async with app.router.lifespan_context(app):
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
                accepted = await client.post("/internal/v1/analyses", json=request().model_dump(mode="json"))
                job_id = accepted.json()["analysis_id"]
                await app.state.job_manager._queue.join()
                base = tmp_path / "data" / "analyses" / job_id / "output"
                base.mkdir(parents=True, exist_ok=True)
                (base / "report.json").unlink()
                missing = await client.get(f"/internal/v1/analyses/{job_id}/report")
                assert missing.status_code == 500 and missing.json()["detail"] == "scientific_report_missing"
                payload = report_payload(job_id)
                payload["status"] = "partial"  # mismatch against durable completed job
                (base / "report.json").write_text(json.dumps(payload), encoding="utf-8")
                mismatch = await client.get(f"/internal/v1/analyses/{job_id}/report")
                assert mismatch.status_code == 500 and "completed" not in mismatch.text
                payload["status"] = payload["execution_status"] = "complete"
                payload["local_path"] = "C:\\private\\weights.bin"
                (base / "report.json").write_text(json.dumps(payload), encoding="utf-8")
                sensitive = await client.get(f"/internal/v1/analyses/{job_id}/report")
                assert sensitive.status_code == 500 and "private" not in sensitive.text
                payload.pop("local_path")
                payload["signed_url"] = "https://provider.private/signed?token=secret"
                (base / "report.json").write_text(json.dumps(payload), encoding="utf-8")
                secret = await client.get(f"/internal/v1/analyses/{job_id}/report")
                assert secret.status_code == 500 and "provider.private" not in secret.text and "secret" not in secret.text
                payload.pop("signed_url")
                payload["artifact_manifest"] = [{"artifact_id": "../input/metadata.json", "size_bytes": 10}]
                (base / "report.json").write_text(json.dumps(payload), encoding="utf-8")
                traversal = await client.get(f"/internal/v1/analyses/{job_id}/report")
                assert traversal.status_code == 500 and str(tmp_path) not in traversal.text
                (base / "report.json").write_text("{broken", encoding="utf-8")
                corrupt = await client.get(f"/internal/v1/analyses/{job_id}/report")
                assert corrupt.status_code == 500 and "broken" not in corrupt.text

    asyncio.run(exercise())


def test_uncompleted_and_interrupted_jobs_never_publish_leftover_files(tmp_path):
    entered = threading.Event()
    release = threading.Event()

    def slow_runner(_input, output, *_args, **_kwargs):
        output.mkdir(parents=True, exist_ok=True)
        (output / "report.json").write_text("{}", encoding="utf-8")
        entered.set()
        release.wait(3)
        return {"status": "complete", "execution_status": "complete"}

    app = create_app(settings=settings_for(tmp_path, shutdown=0.1), model_loader=lambda _: MODEL,
                     job_acquirer=simple_acquirer, analysis_runner=slow_runner)

    async def exercise():
        async with app.router.lifespan_context(app):
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
                accepted = await client.post("/internal/v1/analyses", json=request().model_dump(mode="json"))
                job_id = accepted.json()["analysis_id"]
                queued = await client.post("/internal/v1/analyses", json=request().model_dump(mode="json"))
                queued_id = queued.json()["analysis_id"]
                assert await asyncio.to_thread(entered.wait, 2)
                assert (await client.get(f"/internal/v1/analyses/{job_id}/report")).status_code == 409
                assert (await client.get(f"/internal/v1/analyses/{job_id}/artifacts")).status_code == 409
                assert (await client.get(f"/internal/v1/analyses/{queued_id}/report")).status_code == 409
            manager = app.state.job_manager
            await manager.stop()
            assert manager.get(job_id).technical_status == "interrupted"
            assert manager.get(queued_id).technical_status == "interrupted"
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
                assert (await client.get(f"/internal/v1/analyses/{job_id}/report")).status_code == 409
                assert (await client.get(f"/internal/v1/analyses/{job_id}/artifacts")).status_code == 409
                assert (await client.get(f"/internal/v1/analyses/{queued_id}/artifacts")).status_code == 409
            release.set()
            await manager._worker_task
            persisted = tmp_path / "data" / "analyses" / job_id / "job.json"
            assert json.loads(persisted.read_text())["technical_status"] == "interrupted"
            assert not (persisted.parent / "output").exists()

    try:
        asyncio.run(exercise())
    finally:
        release.set()


def test_failed_job_cannot_publish_leftover_report_or_artifacts(tmp_path):
    def failing_runner(_input, output, *_args, **_kwargs):
        output.mkdir(parents=True, exist_ok=True)
        (output / "report.json").write_text('{"status":"complete"}', encoding="utf-8")
        return {"status": "failed", "execution_status": "failed"}

    app = create_app(settings=settings_for(tmp_path), model_loader=lambda _: MODEL,
                     job_acquirer=simple_acquirer, analysis_runner=failing_runner)

    async def exercise():
        async with app.router.lifespan_context(app):
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
                accepted = await client.post("/internal/v1/analyses", json=request().model_dump(mode="json"))
                job_id = accepted.json()["analysis_id"]
                await app.state.job_manager._queue.join()
                assert app.state.job_manager.get(job_id).technical_status == "failed"
                assert (await client.get(f"/internal/v1/analyses/{job_id}/report")).status_code == 409
                assert (await client.get(f"/internal/v1/analyses/{job_id}/artifacts")).status_code == 409

    asyncio.run(exercise())
