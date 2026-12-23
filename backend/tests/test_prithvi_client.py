import asyncio
import gzip
import json
from uuid import UUID, uuid4

import httpx
import pytest
from fastapi import FastAPI
from pydantic import ValidationError
from starlette.background import BackgroundTask
from starlette.responses import StreamingResponse

from app.services.prithvi_client import (
    ARTIFACT_MEDIA_TYPES,
    ARTIFACT_IDS,
    PrithviAnalysisRequest,
    PrithviAmbiguousSubmission,
    PrithviArtifactNotFound,
    PrithviArtifactManifestItem,
    PrithviClient,
    PrithviInvalidRequest,
    PrithviInvalidResponse,
    PrithviInvalidIdentifier,
    PrithviIdempotencyConflict,
    PrithviNotFound,
    PrithviNotReady,
    PrithviQueueFull,
    PrithviReportNotAvailable,
    PrithviRequestRejected,
    PrithviSizeLimitExceeded,
    PrithviSubmissionNotSent,
    PrithviUnexpectedStatus,
    PrithviUnavailable,
)

JOB_ID = UUID("4b9d5b55-d150-4277-9aed-ac24e99349bd")
JOB = {
    "analysis_id": str(JOB_ID), "plot_id": "plot_1", "technical_status": "completed",
    "current_stage": "completed", "created_at": "2026-12-16T10:00:00Z",
    "scientific_report_status": "partial", "report_generated": True,
}
REPORT = {
    "analysis_id": str(JOB_ID), "plot_id": "plot_1", "model": "Prithvi-EO-2.0-tiny-TL",
    "model_version": "2.0", "execution_status": "unavailable", "status": "unavailable",
    "scientific_maturity": "experimental", "acquisition_dates": [], "target_date": None,
    "historical_reference_dates": [], "acquisition_metadata": [], "quality": [], "spatial": {},
    "model_config": {}, "change_detection": {}, "anomaly_detection": {},
    "ndvi_ndmi_comparison": {}, "visualization": {}, "anomaly_evidence": [],
    "artifact_manifest": [], "missing_data_reasons": ["no_data"], "scientific_limitations": [],
}


def run(coro):
    return asyncio.run(coro)


def client_for(handler, **kwargs):
    return PrithviClient("http://prithvi:8090/", transport=httpx.MockTransport(handler), **kwargs)


class ChunkedBody(httpx.AsyncByteStream):
    def __init__(self, chunks, *, block_after_first=False, failure=None):
        self.chunks = chunks
        self.block_after_first = block_after_first
        self.failure = failure
        self.closed = False
        self.chunks_read = 0
        self.waiting = asyncio.Event()
        self.release = asyncio.Event()

    async def __aiter__(self):
        for index, chunk in enumerate(self.chunks):
            if self.block_after_first and index == 1:
                self.waiting.set()
                await self.release.wait()
            if self.closed:
                raise AssertionError("upstream closed before body iteration")
            self.chunks_read += 1
            yield chunk
        if self.failure is not None:
            raise self.failure

    async def aclose(self):
        self.closed = True


def streamed_client(stream, *, media_type="image/tiff", headers=None, max_artifact_bytes=100):
    requests = []

    def handler(request):
        requests.append(request)
        return httpx.Response(
            200, stream=stream,
            headers={"content-type": media_type, **(headers or {})},
        )

    return client_for(handler, max_artifact_bytes=max_artifact_bytes), requests


def test_health_readiness_and_model_info_contracts():
    payloads = {
        "/health": {"status": "ok", "service": "prithvi", "experimental": True},
        "/ready": {"status": "ready", "ready": True},
        "/v1/model/info": {
            "model_name": "Prithvi-EO-2.0-tiny-TL", "model_version": "2.0", "pretrained": True,
            "device": "cpu", "expected_spectral_bands": ["B2", "B3"],
            "input_dimensions": [224, 224], "source_resolution_m": 30, "patch_size_pixels": 16,
            "patch_resolution_m": 480, "embedding_dimension": 192,
            "scientific_maturity": "experimental", "analysis_scope": "surrounding_context",
        },
    }
    client = client_for(lambda req: httpx.Response(200, json=payloads[req.url.path]))

    async def check():
        assert (await client.health()).service == "prithvi"
        assert (await client.readiness()).ready
        assert (await client.model_info()).device == "cpu"
        await client.aclose()

    run(check())


def test_submission_and_job_status_preserve_technical_and_scientific_statuses():
    calls = []

    def handle(req):
        calls.append(req)
        if req.method == "POST":
            return httpx.Response(202, json={
                "analysis_id": str(JOB_ID), "technical_status": "queued",
                "status_url": f"/internal/v1/analyses/{JOB_ID}",
            })
        return httpx.Response(200, json=JOB)

    client = client_for(handle)
    request = PrithviAnalysisRequest(
        plot_id="plot_1", geometry={"type": "Polygon", "coordinates": [[[0, 0], [1, 0], [1, 1], [0, 0]]]},
        start_date="2026-01-01", end_date="2026-12-01",
    )

    async def check():
        accepted = await client.submit_analysis(request)
        status = await client.get_analysis(JOB_ID)
        assert accepted.analysis_id == JOB_ID
        assert calls[0].url == httpx.URL("http://prithvi:8090/internal/v1/analyses")
        submitted = json.loads(calls[0].content)
        assert submitted["geometry"] == request.geometry
        assert "geometry_snapshot" not in submitted
        assert status.technical_status == "completed"
        assert status.scientific_report_status == "partial"
        assert len(calls) == 2  # status_url was not followed
        await client.aclose()

    run(check())


@pytest.mark.parametrize("status", ["complete", "partial", "unavailable"])
def test_scientific_report_status_values_are_accepted(status):
    body = {**REPORT, "status": status, "execution_status": status}
    client = client_for(lambda req: httpx.Response(200, json=body))

    async def check():
        result = await client.report(JOB_ID)
        assert result.status == status
        await client.aclose()

    run(check())


def test_completed_unavailable_catalog_may_be_empty():
    client = client_for(lambda req: httpx.Response(200, json={"analysis_id": str(JOB_ID), "artifacts": []}))

    async def check():
        catalog = await client.get_artifacts(JOB_ID)
        assert catalog.artifacts == []
        await client.aclose()

    run(check())


@pytest.mark.parametrize("status,error", [
    (404, PrithviNotFound), (409, PrithviNotReady), (429, PrithviQueueFull),
    (503, PrithviUnavailable), (301, PrithviUnexpectedStatus),
])
def test_http_errors_are_classified(status, error):
    client = client_for(lambda req: httpx.Response(status, headers={"location": "http://evil.invalid"}))

    async def check():
        with pytest.raises(error):
            await client.get_analysis(JOB_ID)
        await client.aclose()

    run(check())


def test_malformed_and_mismatched_responses_are_rejected():
    responses = iter([
        httpx.Response(200, content=b"not-json"),
        httpx.Response(200, json={**JOB, "analysis_id": "998b8ca4-19eb-4332-a141-9bd72e9ede20"}),
    ])
    client = client_for(lambda req: next(responses))

    async def check():
        with pytest.raises(PrithviInvalidResponse):
            await client.get_analysis(JOB_ID)
        with pytest.raises(PrithviInvalidResponse):
            await client.get_analysis(JOB_ID)
        await client.aclose()

    run(check())


@pytest.mark.parametrize("bad_id", [
    "not-a-uuid", "../health", "https://evil.invalid/", "abc/../../health", 42, None,
])
def test_malformed_analysis_ids_are_rejected_before_transport(bad_id):
    calls = []
    client = client_for(lambda request: (calls.append(request), httpx.Response(500))[1])

    async def check():
        for operation in (
            lambda: client.get_analysis(bad_id),
            lambda: client.report(bad_id),
            lambda: client.get_artifacts(bad_id),
            lambda: client.open_artifact(bad_id, "change_map").__aenter__(),
        ):
            with pytest.raises(PrithviInvalidIdentifier):
                await operation()
        assert calls == []
        await client.aclose()

    run(check())


def test_valid_uuid_string_is_normalized_for_paths_and_identity():
    seen = []

    def handle(request):
        seen.append(request.url.path)
        return httpx.Response(200, json=JOB)

    client = client_for(handle)

    async def check():
        result = await client.get_analysis(str(JOB_ID).upper())
        assert result.analysis_id == JOB_ID
        assert seen == [f"/internal/v1/analyses/{JOB_ID}"]
        await client.aclose()

    run(check())


def test_client_disables_environment_proxies_and_redirects_with_injected_transport(monkeypatch):
    monkeypatch.setenv("HTTP_PROXY", "http://user:secret@proxy.invalid:8080")
    monkeypatch.setenv("HTTPS_PROXY", "http://proxy.invalid:8080")
    requests = []
    client = client_for(lambda request: (requests.append(request), httpx.Response(
        200, json={"status": "ok", "service": "prithvi", "experimental": True},
    ))[1])

    async def check():
        assert client._client._trust_env is False
        assert client._client.follow_redirects is False
        assert client._client.base_url == httpx.URL("http://prithvi:8090")
        await client.health()
        assert len(requests) == 1
        assert requests[0].url.host == "prithvi"
        await client.aclose()

    run(check())


def test_submit_revalidates_mutated_nonfinite_quality_threshold_before_transport():
    calls = []
    client = client_for(lambda request: (calls.append(request), httpx.Response(202))[1])
    request = PrithviAnalysisRequest(
        plot_id="plot_1", geometry={}, start_date="2026-01-01", end_date="2026-01-02",
    )
    request.min_parcel_valid_pct = float("inf")

    async def check():
        with pytest.raises(PrithviInvalidRequest):
            await client.submit_analysis(request)
        assert calls == []
        await client.aclose()

    run(check())


@pytest.mark.parametrize("value", [float("nan"), float("inf"), float("-inf")])
@pytest.mark.parametrize("field", ["min_parcel_valid_pct", "min_context_valid_pct"])
def test_nonfinite_request_quality_thresholds_are_rejected_locally(field, value):
    with pytest.raises(ValidationError):
        PrithviAnalysisRequest(
            plot_id="plot_1", geometry={}, start_date="2026-01-01", end_date="2026-01-02",
            **{field: value},
        )


def test_submission_cancellation_propagates_after_transport_saw_post_once():
    transmitted = asyncio.Event()
    calls = []

    class BlockingTransport(httpx.AsyncBaseTransport):
        async def handle_async_request(self, request):
            calls.append(request)
            transmitted.set()
            await asyncio.Future()

    client = PrithviClient("http://prithvi:8090", transport=BlockingTransport())
    request = PrithviAnalysisRequest(
        plot_id="plot_1", geometry={}, start_date="2026-01-01", end_date="2026-01-02",
    )

    async def check():
        task = asyncio.create_task(client.submit_analysis(request))
        await transmitted.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert len(calls) == 1
        assert calls[0].method == "POST"
        await client.aclose()

    run(check())


def test_report_size_cap_and_report_identity_are_enforced():
    oversized = client_for(lambda req: httpx.Response(200, content=b" " * 100), max_report_bytes=20)
    mismatched = client_for(lambda req: httpx.Response(200, json={**REPORT, "analysis_id": "998b8ca4-19eb-4332-a141-9bd72e9ede20"}))

    async def check():
        with pytest.raises(PrithviSizeLimitExceeded):
            await oversized.report(JOB_ID)
        with pytest.raises(PrithviInvalidResponse):
            await mismatched.report(JOB_ID)
        await oversized.aclose()
        await mismatched.aclose()

    run(check())


@pytest.mark.parametrize("body", [
    b'{"status":"ok","service":"prithvi","experimental":NaN}',
    b'{"status":"ok","service":"prithvi","experimental":1e999}',
])
def test_json_nonfinite_constants_and_numeric_overflow_are_rejected(body):
    client = client_for(lambda request: httpx.Response(200, content=body))

    async def check():
        with pytest.raises(PrithviInvalidResponse):
            await client.health()
        await client.aclose()

    run(check())


def test_nonfinite_model_info_and_job_metrics_are_rejected():
    model_info = {
        "model_name": "Prithvi-EO-2.0-tiny-TL", "model_version": "2.0", "pretrained": True,
        "device": "cpu", "expected_spectral_bands": ["B2"], "input_dimensions": [224, 224],
        "source_resolution_m": 1e999, "patch_size_pixels": 16, "patch_resolution_m": 480,
        "embedding_dimension": 192, "scientific_maturity": "experimental",
        "analysis_scope": "surrounding_context",
    }
    responses = iter([
        httpx.Response(200, content=json.dumps(model_info).encode()),
        httpx.Response(200, content=(json.dumps({**JOB, "execution_duration_seconds": 1e999})).encode()),
    ])
    client = client_for(lambda request: next(responses))

    async def check():
        with pytest.raises(PrithviInvalidResponse):
            await client.model_info()
        with pytest.raises(PrithviInvalidResponse):
            await client.get_analysis(JOB_ID)
        await client.aclose()

    run(check())


def test_nested_and_extra_report_nonfinite_values_are_rejected_and_null_is_preserved():
    for path, value in [
        (("spatial", "nested"), float("inf")),
        (("new_scientific_extension", "scores", 0), float("nan")),
    ]:
        body = json.loads(json.dumps(REPORT))
        target = body
        for part in path[:-1]:
            if isinstance(part, int):
                target = target[part]
            else:
                target = target.setdefault(part, []) if isinstance(path[path.index(part) + 1], int) else target.setdefault(part, {})
        last = path[-1]
        if isinstance(last, int):
            target.append(value)
        else:
            target[last] = value
        client = client_for(lambda request, payload=body: httpx.Response(
            200, content=json.dumps(payload, allow_nan=True).encode(),
        ))

        async def check_invalid():
            with pytest.raises(PrithviInvalidResponse):
                await client.report(JOB_ID)
            await client.aclose()

        run(check_invalid())

    client = client_for(lambda request: httpx.Response(200, json=REPORT))

    async def check_valid_null():
        result = await client.report(JOB_ID)
        assert result.pipeline_analysis_id is None
        assert result.target_date is None
        await client.aclose()

    run(check_valid_null())


@pytest.mark.parametrize("field,value", [
    ("target_date", ""), ("pipeline_analysis_id", "not-a-uuid"),
])
def test_report_rejects_invalid_optional_date_and_pipeline_identity(field, value):
    client = client_for(lambda request: httpx.Response(200, json={**REPORT, field: value}))

    async def check():
        with pytest.raises(PrithviInvalidResponse):
            await client.report(JOB_ID)
        await client.aclose()

    run(check())


@pytest.mark.parametrize("path", [
    "change/prithvi_change_map.tif", "anomaly/anomaly_zscore.tif",
    "advanced_satellite_analysis.png", "explanation/anomaly_explanation.json",
    "explanation/spectral_xai.json", "explanation/spectral_xai.png",
])
def test_service_style_manifest_paths_are_accepted(path):
    assert PrithviArtifactManifestItem(artifact_id=path, size_bytes=10).artifact_id == path


@pytest.mark.parametrize("path", [
    "/etc/passwd", "C:/temp/model.tif", "change\\map.tif", "change//map.tif",
    "change/./map.tif", "change/../secret.tif", "../secret.tif", "https://host/file.tif",
    "change/map\nfile.tif", "",
])
def test_unsafe_manifest_paths_are_rejected(path):
    with pytest.raises(ValueError):
        PrithviArtifactManifestItem(artifact_id=path, size_bytes=10)


def test_submission_timeout_is_ambiguous_and_is_not_retried():
    count = 0

    def timeout(req):
        nonlocal count
        count += 1
        raise httpx.ReadTimeout("hidden details", request=req)

    client = client_for(timeout)
    request = PrithviAnalysisRequest(
        plot_id="plot_1", geometry={}, start_date="2026-01-01", end_date="2026-01-02",
    )

    async def check():
        with pytest.raises(PrithviAmbiguousSubmission):
            await client.submit_analysis(request)
        assert count == 1
        await client.aclose()

    run(check())


def test_keyed_submission_sends_normalized_idempotency_header():
    calls = []

    def handle(request):
        calls.append(request)
        return httpx.Response(202, json={
            "analysis_id": str(JOB_ID), "technical_status": "queued",
            "status_url": f"/internal/v1/analyses/{JOB_ID}",
        })

    client = client_for(handle)
    request = PrithviAnalysisRequest(
        plot_id="plot_1", geometry={}, start_date="2026-01-01", end_date="2026-01-02",
    )

    async def check():
        await client.submit_analysis(request, idempotency_key=JOB_ID.hex.upper())
        assert calls[0].headers["Idempotency-Key"] == str(JOB_ID)
        await client.aclose()

    run(check())


def test_submission_409_has_distinct_idempotency_conflict():
    calls = []
    client = client_for(lambda request: (calls.append(request), httpx.Response(409))[1])
    request = PrithviAnalysisRequest(
        plot_id="plot_1", geometry={}, start_date="2026-01-01", end_date="2026-01-02",
    )

    async def check():
        with pytest.raises(PrithviIdempotencyConflict):
            await client.submit_analysis(request, idempotency_key=JOB_ID)
        assert len(calls) == 1
        await client.aclose()

    run(check())


def test_idempotency_lookup_validates_key_fingerprint_and_job():
    payload = {
        "idempotency_key": str(JOB_ID), "request_fingerprint": "a" * 64, "job": JOB,
    }
    requests = []
    client = client_for(lambda request: (requests.append(request), httpx.Response(200, json=payload))[1])

    async def check():
        result = await client.get_analysis_by_idempotency_key(JOB_ID)
        assert result.idempotency_key == JOB_ID
        assert result.job.analysis_id == JOB_ID
        assert requests[0].url.path == f"/internal/v1/analyses/by-idempotency-key/{JOB_ID}"
        await client.aclose()

    run(check())


def test_idempotency_lookup_rejects_mismatched_key_and_invalid_uuid_locally():
    requests = []
    payload = {
        "idempotency_key": str(uuid4()), "request_fingerprint": "a" * 64, "job": JOB,
    }
    client = client_for(lambda request: (requests.append(request), httpx.Response(200, json=payload))[1])
    invalid = client_for(lambda request: pytest.fail("invalid key must fail locally"))

    async def check():
        with pytest.raises(PrithviInvalidResponse):
            await client.get_analysis_by_idempotency_key(JOB_ID)
        assert len(requests) == 1
        with pytest.raises(PrithviInvalidIdentifier):
            await invalid.get_analysis_by_idempotency_key("../../escape")
        await client.aclose()
        await invalid.aclose()

    run(check())


@pytest.mark.parametrize("response", [
    httpx.Response(202, content=b"not-json"),
    httpx.Response(202, json={"analysis_id": "not-a-uuid", "technical_status": "queued", "status_url": "/ignored"}),
    httpx.Response(202, json={"technical_status": "queued", "status_url": "/ignored"}),
    httpx.Response(202, json={"analysis_id": str(JOB_ID), "technical_status": "running", "status_url": "/ignored"}),
    httpx.Response(202, json={"analysis_id": str(JOB_ID), "technical_status": "queued", "status_url": "https://evil.invalid"}),
    httpx.Response(200, json={"analysis_id": str(JOB_ID), "technical_status": "queued", "status_url": "/ignored"}),
    httpx.Response(201, json={"analysis_id": str(JOB_ID), "technical_status": "queued", "status_url": "/ignored"}),
    httpx.Response(500), httpx.Response(502), httpx.Response(503),
])
def test_uncertain_submission_responses_are_ambiguous_and_sent_once(response):
    requests = []
    client = client_for(lambda request: (requests.append(request), response)[1])
    request = PrithviAnalysisRequest(
        plot_id="plot_1", geometry={}, start_date="2026-01-01", end_date="2026-01-02",
    )

    async def check():
        with pytest.raises(PrithviAmbiguousSubmission):
            await client.submit_analysis(request)
        assert len(requests) == 1
        assert requests[0].method == "POST"
        await client.aclose()

    run(check())


@pytest.mark.parametrize("status,error", [(422, PrithviRequestRejected), (429, PrithviQueueFull)])
def test_definite_submission_rejections_are_not_retried(status, error):
    calls = []
    client = client_for(lambda request: (calls.append(request), httpx.Response(status))[1])
    request = PrithviAnalysisRequest(
        plot_id="plot_1", geometry={}, start_date="2026-01-01", end_date="2026-01-02",
    )

    async def check():
        with pytest.raises(error):
            await client.submit_analysis(request)
        assert len(calls) == 1
        await client.aclose()

    run(check())


@pytest.mark.parametrize("exception", [
    httpx.WriteTimeout("write"), httpx.ReadTimeout("read"), httpx.WriteError("write interrupted"),
    httpx.ReadError("read interrupted"),
])
def test_post_transmission_transport_failures_are_ambiguous_once(exception):
    calls = []

    def fail(request):
        calls.append(request)
        raise exception

    client = client_for(fail)
    request = PrithviAnalysisRequest(
        plot_id="plot_1", geometry={}, start_date="2026-01-01", end_date="2026-01-02",
    )

    async def check():
        with pytest.raises(PrithviAmbiguousSubmission):
            await client.submit_analysis(request)
        assert len(calls) == 1
        await client.aclose()

    run(check())


@pytest.mark.parametrize("exception", [httpx.ConnectError("connect"), httpx.ConnectTimeout("connect")])
def test_connection_setup_failure_is_distinguished_as_not_transmitted(exception):
    class FailBeforeTransmission(httpx.AsyncBaseTransport):
        attempts = 0
        transmitted = 0

        async def handle_async_request(self, request):
            self.attempts += 1
            raise exception

    transport = FailBeforeTransmission()
    client = PrithviClient("http://prithvi:8090", transport=transport)
    request = PrithviAnalysisRequest(
        plot_id="plot_1", geometry={}, start_date="2026-01-01", end_date="2026-01-02",
    )

    async def check():
        with pytest.raises(PrithviSubmissionNotSent):
            await client.submit_analysis(request)
        assert transport.attempts == 1
        assert transport.transmitted == 0
        await client.aclose()

    run(check())


def test_artifact_allowlist_stream_and_rolling_limit():
    assert "change_map" in ARTIFACT_IDS
    client = client_for(lambda req: httpx.Response(200, content=b"raster", headers={"content-type": "image/tiff"}), max_artifact_bytes=10)
    invalid = client_for(lambda req: pytest.fail("unknown artifact must not make a request"))
    oversized = client_for(lambda req: httpx.Response(200, content=b"123456", headers={"content-type": "image/tiff"}), max_artifact_bytes=5)

    async def check():
        with pytest.raises(PrithviArtifactNotFound):
            async with invalid.open_artifact(JOB_ID, "../secret"):
                pass
        async with client.open_artifact(JOB_ID, "change_map") as stream:
            assert b"".join([chunk async for chunk in stream.iter_bytes()]) == b"raster"
            assert stream.media_type == "image/tiff"
        with pytest.raises(PrithviSizeLimitExceeded):
            async with oversized.open_artifact(JOB_ID, "change_map") as stream:
                _ = [chunk async for chunk in stream.iter_bytes()]
        await client.aclose()
        await invalid.aclose()
        await oversized.aclose()

    run(check())


def test_artifact_content_length_and_missing_length_rolling_caps():
    declared = client_for(lambda req: httpx.Response(
        200, content=b"123456", headers={"content-type": "image/tiff", "content-length": "6"},
    ), max_artifact_bytes=5)
    rolling = client_for(lambda req: httpx.Response(
        200, content=b"123456", headers={"content-type": "image/tiff"},
    ), max_artifact_bytes=5)

    async def check():
        with pytest.raises(PrithviSizeLimitExceeded):
            async with declared.open_artifact(JOB_ID, "change_map"):
                pass
        with pytest.raises(PrithviSizeLimitExceeded):
            async with rolling.open_artifact(JOB_ID, "change_map") as stream:
                _ = [part async for part in stream.iter_bytes()]
        await declared.aclose()
        await rolling.aclose()

    run(check())


def test_artifact_content_type_and_response_cleanup_on_early_consumer_exit():
    responses = []

    def handle(_request):
        response = httpx.Response(200, content=b"image", headers={"content-type": "text/html"})
        responses.append(response)
        return response

    client = client_for(handle)

    async def check():
        with pytest.raises(PrithviInvalidResponse):
            async with client.open_artifact(JOB_ID, "change_map"):
                pass
        assert responses[0].is_closed
        await client.aclose()

    run(check())


def test_artifact_response_closes_when_consumer_stops_early():
    responses = []

    def handle(_request):
        response = httpx.Response(200, content=b"image", headers={"content-type": "image/tiff"})
        responses.append(response)
        return response

    client = client_for(handle)

    async def check():
        async with client.open_artifact(JOB_ID, "change_map") as stream:
            first_chunk = await anext(stream.iter_bytes())
            assert first_chunk == b"image"
        assert responses[0].is_closed
        await client.aclose()

    run(check())


@pytest.mark.parametrize("artifact_id,media_type", list(ARTIFACT_MEDIA_TYPES.items()))
def test_artifact_id_has_exact_service_media_type(artifact_id, media_type):
    from app.services.prithvi_client import PrithviArtifact

    item = {
        "artifact_id": artifact_id, "display_name": artifact_id, "artifact_type": {
            "advanced_satellite_analysis": "visualization",
            "anomaly_explanation": "anomaly_evidence",
        }.get(artifact_id, "change_map" if artifact_id == "change_map" else "quality_map"),
        "media_type": media_type, "size_bytes": 1, "retrieval_url": "http://untrusted.invalid/ignored",
    }
    # Raster metadata types differ by artifact family; only the exact artifact ID
    # and MIME mapping are under test here, so use a valid declared enum.
    if artifact_id in {"prithvi_anomaly_zscore", "prithvi_anomaly_mask"}:
        item["artifact_type"] = "anomaly_map"
    elif artifact_id in {"ndmi_anomaly_zscore", "ndvi_anomaly_zscore", "anomaly_comparison"}:
        item["artifact_type"] = "comparison_map"
    assert PrithviArtifact.model_validate(item).media_type == media_type
    item["media_type"] = next(value for value in {"image/png", "image/tiff", "application/json"} if value != media_type)
    with pytest.raises(ValueError):
        PrithviArtifact.model_validate(item)


@pytest.mark.parametrize("artifact_id,expected", list(ARTIFACT_MEDIA_TYPES.items()))
def test_artifact_stream_rejects_other_supported_media_type(artifact_id, expected):
    wrong = next(value for value in {"image/png", "image/tiff", "application/json"} if value != expected)
    responses = []

    def handler(_request):
        response = httpx.Response(200, content=b"x", headers={"content-type": wrong})
        responses.append(response)
        return response

    client = client_for(handler)

    async def check():
        with pytest.raises(PrithviInvalidResponse):
            async with client.open_artifact(JOB_ID, artifact_id):
                pass
        assert responses[0].is_closed
        await client.aclose()

    run(check())


def test_catalog_metadata_checks_media_type_and_never_uses_retrieval_url():
    item = {
        "artifact_id": "advanced_satellite_analysis", "display_name": "map",
        "artifact_type": "visualization", "media_type": "image/png", "size_bytes": 10,
        "retrieval_url": f"/internal/v1/analyses/{JOB_ID}/artifacts/advanced_satellite_analysis",
    }
    calls = []
    catalog_client = client_for(lambda request: httpx.Response(200, json={
        "analysis_id": str(JOB_ID), "artifacts": [item],
    }))
    artifact_client = client_for(lambda request: (
        calls.append(request), httpx.Response(200, content=b"png", headers={"content-type": "image/png"}),
    )[1])

    async def check():
        catalog = await catalog_client.get_artifacts(str(JOB_ID))
        assert catalog.artifacts[0].retrieval_url == item["retrieval_url"]
        async with artifact_client.open_artifact(str(JOB_ID), catalog.artifacts[0].artifact_id) as stream:
            assert b"".join([chunk async for chunk in stream.iter_bytes()]) == b"png"
        assert calls[0].url == httpx.URL(
            f"http://prithvi:8090/internal/v1/analyses/{JOB_ID}/artifacts/advanced_satellite_analysis",
        )
        await catalog_client.aclose()
        await artifact_client.aclose()

    run(check())


def test_catalog_rejects_mismatched_supported_media_type():
    wrong_item = {
        "artifact_id": "change_map", "display_name": "map", "artifact_type": "change_map",
        "media_type": "image/png", "size_bytes": 10,
        "retrieval_url": f"/internal/v1/analyses/{JOB_ID}/artifacts/change_map",
    }
    client = client_for(lambda request: httpx.Response(200, json={
        "analysis_id": str(JOB_ID), "artifacts": [wrong_item],
    }))

    async def check():
        with pytest.raises(PrithviInvalidResponse):
            await client.get_artifacts(JOB_ID)
        await client.aclose()

    run(check())


def test_catalog_rejects_external_retrieval_url():
    item = {
        "artifact_id": "advanced_satellite_analysis", "display_name": "map",
        "artifact_type": "visualization", "media_type": "image/png", "size_bytes": 1,
        "retrieval_url": "https://evil.invalid/redirect",
    }
    client = client_for(lambda request: httpx.Response(200, json={
        "analysis_id": str(JOB_ID), "artifacts": [item],
    }))

    async def check():
        with pytest.raises(PrithviInvalidResponse):
            await client.get_artifacts(JOB_ID)
        await client.aclose()

    run(check())


def test_prepared_streaming_response_keeps_upstream_open_until_body_finishes():
    upstream = ChunkedBody([b"tile-1", b"tile-2"])
    client, _ = streamed_client(upstream)
    app = FastAPI()

    @app.get("/test-artifact")
    async def test_artifact():
        prepared = await client.prepare_artifact_stream(JOB_ID, "change_map")
        return StreamingResponse(
            prepared.body(), media_type=prepared.media_type,
            background=BackgroundTask(prepared.aclose),
        )

    async def check():
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as consumer:
            response = await consumer.get("/test-artifact")
        assert response.status_code == 200
        assert response.content == b"tile-1tile-2"
        assert response.headers["content-type"] == "image/tiff"
        assert upstream.closed
        await client.aclose()

    run(check())


def test_prepared_stream_closes_after_early_exit_cancellation_transport_error_and_size_limit():
    async def early_exit():
        stream = ChunkedBody([b"first", b"second"])
        client, _ = streamed_client(stream)
        prepared = await client.prepare_artifact_stream(JOB_ID, "change_map")
        body = prepared.body()
        assert await anext(body) == b"first"
        assert not stream.closed
        await body.aclose()
        assert stream.closed
        await client.aclose()

    async def cancelled():
        stream = ChunkedBody([b"first", b"second"], block_after_first=True)
        client, _ = streamed_client(stream)
        prepared = await client.prepare_artifact_stream(JOB_ID, "change_map")
        body = prepared.body()
        assert await anext(body) == b"first"
        pending = asyncio.create_task(anext(body))
        await stream.waiting.wait()
        pending.cancel()
        with pytest.raises(asyncio.CancelledError):
            await pending
        assert stream.closed
        await client.aclose()

    async def interrupted():
        stream = ChunkedBody([b"first"], failure=httpx.ReadError("disconnect"))
        client, _ = streamed_client(stream)
        prepared = await client.prepare_artifact_stream(JOB_ID, "change_map")
        with pytest.raises(PrithviUnavailable):
            _ = [chunk async for chunk in prepared.body()]
        assert stream.closed
        await client.aclose()

    async def over_limit():
        stream = ChunkedBody([b"12", b"34"])
        client, _ = streamed_client(stream, max_artifact_bytes=3)
        prepared = await client.prepare_artifact_stream(JOB_ID, "change_map")
        with pytest.raises(PrithviSizeLimitExceeded):
            _ = [chunk async for chunk in prepared.body()]
        assert stream.closed
        await client.aclose()

    async def check():
        await early_exit()
        await cancelled()
        await interrupted()
        await over_limit()

    run(check())


def test_large_error_body_is_closed_without_being_read_or_logged(caplog):
    upstream = ChunkedBody([b"secret-error-body"])

    def handler(_request):
        return httpx.Response(503, stream=upstream, headers={"content-type": "application/json"})

    client = client_for(handler)

    async def check():
        with pytest.raises(PrithviUnavailable) as raised:
            await client.get_analysis(JOB_ID)
        assert upstream.chunks_read == 0
        assert upstream.closed
        assert "secret-error-body" not in str(raised.value)
        assert "secret-error-body" not in caplog.text
        await client.aclose()

    run(check())


def test_malformed_report_content_length_is_rejected_and_closed():
    upstream = ChunkedBody([REPORT.__repr__().encode()])

    def handler(_request):
        return httpx.Response(200, stream=upstream, headers={
            "content-type": "application/json", "content-length": "not-an-integer",
        })

    client = client_for(handler)

    async def check():
        with pytest.raises(PrithviInvalidResponse):
            await client.report(JOB_ID)
        assert upstream.chunks_read == 0
        assert upstream.closed
        await client.aclose()

    run(check())


def test_report_without_content_length_uses_rolling_limit():
    upstream = ChunkedBody([b"x" * 40])

    def handler(_request):
        return httpx.Response(200, stream=upstream, headers={"content-type": "application/json"})

    client = client_for(handler, max_report_bytes=20)

    async def check():
        with pytest.raises(PrithviSizeLimitExceeded):
            await client.report(JOB_ID)
        assert upstream.closed
        await client.aclose()

    run(check())


def test_compressed_json_is_limited_after_decompression(monkeypatch):
    import app.services.prithvi_client as client_module

    body = json.dumps({
        "status": "ok", "service": "prithvi", "experimental": True,
        "padding": "x" * 500,
    }).encode()
    encoded = gzip.compress(body)
    assert len(encoded) < 100 < len(body)
    monkeypatch.setattr(client_module, "_JSON_RESPONSE_LIMIT", 100)
    client = client_for(lambda request: httpx.Response(200, content=encoded, headers={
        "content-type": "application/json", "content-encoding": "gzip",
        "content-length": str(len(encoded)),
    }))

    async def check():
        with pytest.raises(PrithviSizeLimitExceeded):
            await client.health()
        await client.aclose()

    run(check())


def test_completed_failed_and_interrupted_job_contracts():
    records = [
        {**JOB, "technical_status": status, "current_stage": stage,
         "scientific_report_status": scientific, "report_generated": generated}
        for status, stage, scientific, generated in [
            ("completed", "completed", "unavailable", False),
            ("failed", "failed", None, False),
            ("interrupted", "interrupted", None, False),
        ]
    ]
    payloads = iter(records)
    client = client_for(lambda req: httpx.Response(200, json=next(payloads)))

    async def check():
        results = [await client.get_analysis(JOB_ID) for _ in records]
        assert [item.technical_status for item in results] == ["completed", "failed", "interrupted"]
        assert results[0].scientific_report_status == "unavailable"
        assert results[1].scientific_report_status is None
        await client.aclose()

    run(check())


def test_report_unavailable_and_redirect_are_not_followed():
    redirect = client_for(lambda req: httpx.Response(302, headers={"location": "http://evil.invalid"}))
    not_ready = client_for(lambda req: httpx.Response(409, json={"detail": "analysis_results_not_ready"}))

    async def check():
        with pytest.raises(PrithviUnexpectedStatus):
            await redirect.health()
        with pytest.raises(PrithviReportNotAvailable):
            await not_ready.report(JOB_ID)
        await redirect.aclose()
        await not_ready.aclose()

    run(check())


def test_raster_preview_preserves_valid_geographic_bounds_and_rejects_bad_bounds():
    png = b"\x89PNG\r\n\x1a\npreview"
    client = client_for(lambda req: httpx.Response(200, content=png, headers={
        "content-type": "image/png", "X-Qatra-Raster-Bounds": "[-7.5,31.0,-7.0,31.5]",
        "X-Qatra-Observed-At": "2026-12-01",
    }))
    invalid = client_for(lambda req: httpx.Response(200, content=png, headers={
        "content-type": "image/png", "X-Qatra-Raster-Bounds": "[-7.5,31.5,-7.0,31.0]",
    }))

    async def check():
        preview = await client.raster_preview(JOB_ID, "change_map")
        assert preview.bounds == (-7.5, 31.0, -7.0, 31.5)
        assert preview.observed_at == "2026-12-01"
        with pytest.raises(PrithviInvalidResponse):
            await invalid.raster_preview(JOB_ID, "change_map")
        await client.aclose()
        await invalid.aclose()

    run(check())


def test_feature_disabled_dependency_is_explicit():
    from types import SimpleNamespace
    from app.services.prithvi_client import PrithviFeatureDisabled, get_prithvi_client

    with pytest.raises(PrithviFeatureDisabled):
        get_prithvi_client(SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(prithvi_client=None))))


def test_lifespan_disabled_does_not_construct_transport(monkeypatch):
    from types import SimpleNamespace
    from app.core.config import Settings
    from app.services.prithvi_client import manage_prithvi_client

    called = False

    def construct(_settings):
        nonlocal called
        called = True
        raise AssertionError("disabled integration must not construct an HTTP client")

    monkeypatch.setattr("app.services.prithvi_client.PrithviClient.from_settings", construct)

    async def check():
        async with manage_prithvi_client(SimpleNamespace(state=SimpleNamespace()),
                                         Settings(_env_file=None, prithvi_enabled=False)) as client:
            assert client is None
            pass

    run(check())
    assert called is False


def test_lifespan_reuses_and_closes_enabled_client_without_readiness_probe(monkeypatch):
    from types import SimpleNamespace
    from app.core.config import Settings
    from app.services.prithvi_client import manage_prithvi_client

    class StubClient:
        closed = False

        async def aclose(self):
            self.closed = True

    stub = StubClient()
    monkeypatch.setattr("app.services.prithvi_client.PrithviClient.from_settings", lambda _settings: stub)

    async def check():
        application = SimpleNamespace(state=SimpleNamespace())
        config = Settings(_env_file=None, prithvi_enabled=True)
        async with manage_prithvi_client(application, config):
            assert application.state.prithvi_client is stub
            assert stub.closed is False
        assert stub.closed is True

    run(check())


def test_lifespan_closes_client_when_application_exit_is_exceptional(monkeypatch):
    from types import SimpleNamespace
    from app.core.config import Settings
    from app.services.prithvi_client import manage_prithvi_client

    class StubClient:
        closed = False

        async def aclose(self):
            self.closed = True

    stub = StubClient()
    monkeypatch.setattr("app.services.prithvi_client.PrithviClient.from_settings", lambda _settings: stub)

    async def check():
        application = SimpleNamespace(state=SimpleNamespace())
        with pytest.raises(RuntimeError, match="shutdown test"):
            async with manage_prithvi_client(
                application, Settings(_env_file=None, prithvi_enabled=True),
            ):
                raise RuntimeError("shutdown test")
        assert stub.closed

    run(check())


def test_actual_backend_application_lifespan_preserves_routes_and_optional_client(monkeypatch):
    pytest.importorskip("prometheus_fastapi_instrumentator")
    import app.main as main

    class StubClient:
        def __init__(self):
            self.closed = False
            self.readiness_calls = 0

        async def aclose(self):
            self.closed = True

    constructed = []

    def make_client(_settings):
        client = StubClient()
        constructed.append(client)
        return client

    monkeypatch.setattr("app.services.prithvi_client.PrithviClient.from_settings", make_client)
    monkeypatch.setattr(main.settings, "prithvi_enabled", False)
    async def exercise_application():
        main.settings.prithvi_enabled = False
        async with main.app.router.lifespan_context(main.app):
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=main.app), base_url="http://test",
            ) as disabled:
                assert (await disabled.get("/")).status_code == 200
                assert (await disabled.get("/api/v1/health")).json() == {
                    "status": "ok", "service": "qatra-api",
                }
            assert main.app.state.prithvi_client is None
        assert constructed == []

        main.settings.prithvi_enabled = True
        async with main.app.router.lifespan_context(main.app):
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=main.app), base_url="http://test",
            ) as enabled:
                assert (await enabled.get("/")).status_code == 200
                assert (await enabled.get("/api/v1/health")).status_code == 200
            assert len(constructed) == 1
            assert main.app.state.prithvi_client is constructed[0]
            assert constructed[0].readiness_calls == 0
            assert not constructed[0].closed
        assert constructed[0].closed

    run(exercise_application())
