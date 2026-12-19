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

from app import main as service
from app.job_manager import AnalysisJobManager, JobQueueFull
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
    return acquired_metadata(args[1])


def simple_runner(*args, **kwargs):
    assert kwargs["model"] is MODEL
    return {"execution_status": "complete", "status": "complete"}


MODEL = FakeModel()


def test_submit_returns_202_and_status_reaches_completed_with_reused_model(tmp_path):
    runner_models = []
    finished = threading.Event()

    def runner(*args, **kwargs):
        runner_models.append(kwargs["model"])
        finished.set()
        return {"execution_status": "complete", "status": "complete"}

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
        with active_lock:
            active -= 1
        return result

    def runner(*args, **kwargs):
        model_seen.append(kwargs["model"])
        return {"execution_status": "partial", "status": "partial"}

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
        analysis_runner=lambda *a, **k: {"execution_status": report_status, "status": report_status},
    )

    async def exercise():
        async with app.router.lifespan_context(app):
            record = await app.state.job_manager.submit(request())
            await app.state.job_manager._queue.join()
            result = app.state.job_manager.get(str(record.analysis_id))
            assert result.technical_status == "completed"
            assert result.scientific_report_status == report_status

    asyncio.run(exercise())


def test_empty_discovery_completes_technically_as_scientifically_unavailable(tmp_path):
    app = create_app(
        settings=settings_for(tmp_path), model_loader=lambda _: MODEL,
        job_acquirer=lambda *a, **k: {"status": "unavailable", "target_date": None, "scenes": []},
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
    app = create_app(
        settings=settings_for(tmp_path), model_loader=lambda _: MODEL,
        job_acquirer=lambda *a, **k: {"metadata": {**acquired_metadata(a[1]), "status": "partial", "provider_search_truncated": True}},
        analysis_runner=lambda *a, **k: {"execution_status": "complete"},
    )

    async def exercise():
        async with app.router.lifespan_context(app):
            record = await app.state.job_manager.submit(request())
            await app.state.job_manager._queue.join()
            result = app.state.job_manager.get(str(record.analysis_id))
            assert result.technical_status == "completed"
            assert result.scientific_report_status == "partial"
            assert result.provider_search_truncated is True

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
        report = {"execution_status": "complete", "status": "complete", "missing_data_reasons": []}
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
        completion = asyncio.create_task(manager._finish_completed(record, report_status="complete"))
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
