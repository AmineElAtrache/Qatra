# Qatra Backend Prithvi Client Integration

**Scope:** Phase 2.2 internal HTTP client and its independent validation. This document describes the current backend client only. It does not describe a public Qatra Prithvi API.

## Architecture

Qatra and Prithvi remain independently deployable services. When the optional Compose service is running, the backend reaches it over the internal Docker network at the configured origin, normally `http://prithvi:8090`. Prithvi is not a backend startup dependency and is not contacted during application startup.

```mermaid
flowchart LR
    User[Existing Qatra clients] --> API[Qatra FastAPI application]
    API --> Existing[Existing Qatra routes and services]
    API --> Life[FastAPI lifespan]
    Life -->|PRITHVI_ENABLED=true| Client[Pooled PrithviClient]
    Life -->|disabled: no client| Disabled[PrithviFeatureDisabled dependency outcome]
    Client -->|fixed internal origin, async HTTP| Service[Prithvi FastAPI service]
    Service --> Jobs[Bounded analysis job manager]
    Client -->|bounded JSON and streamed allowlisted artifacts| Service
```

`PRITHVI_ENABLED` defaults to `false`. With the feature disabled, lifespan creates no Prithvi HTTP client; `get_prithvi_client()` raises `PrithviFeatureDisabled`. With it enabled, `manage_prithvi_client()` creates one `httpx.AsyncClient` for that application lifespan, stores the `PrithviClient` on `app.state.prithvi_client`, and closes it on normal or exceptional shutdown. It does not probe health or readiness during startup. An unreachable service therefore does not prevent Qatra from starting; a client operation raises a safe availability error when attempted.

The client validates a fixed HTTP(S) origin: valid host and port, no credentials, non-root path, query, or fragment. It disables redirects and does not inherit proxy variables from the process environment (`trust_env=False`). All request paths are constructed by the client. Returned status and retrieval routes are validated against the service’s expected local routes and are not followed.

Backend-side Pydantic DTOs mirror the independent service contract; the backend does not import the scientific service package. Technical execution status (`queued`, `running`, `completed`, `failed`, `interrupted`), processing stage, and scientific report status (`complete`, `partial`, `unavailable`) remain distinct. A technically completed job can have a partial or unavailable scientific result. Report aliases, required scientific sections, extra scientific fields, dates, response identities, finite numbers, catalog metadata, and manifest paths are validated.

Non-report JSON responses are read with a 2 MiB rolling limit. Reports have an independent configured cap, defaulting to 32 MiB. Both check `Content-Length` when present and enforce a rolling decoded-byte limit. Error bodies are closed without being downloaded. Artifacts are streamed without buffering the raster, with declared and rolling byte limits, a fixed 12-ID allowlist, and artifact-specific MIME checks. Upstream headers are not forwarded wholesale.

Analysis identifiers are parsed and normalized as UUIDs before constructing a request path. Invalid UUIDs and unsafe artifact IDs fail locally before transport use. The client has no automatic POST retry: remote acceptance may have happened before a response was lost.

## Internal client methods

All methods below are backend-internal Python methods. They do not register or imply public Qatra routes.

```python
PrithviClient.from_settings(cls, settings: Settings) -> PrithviClient
await client.health() -> PrithviHealth
await client.readiness() -> PrithviReadiness
await client.model_info() -> PrithviModelInfo
await client.submit_analysis(request: PrithviAnalysisRequest) -> PrithviAnalysisAccepted
await client.get_analysis(analysis_id: UUID | str) -> PrithviJobStatus
await client.report(analysis_id: UUID | str) -> PrithviReport
await client.get_artifacts(analysis_id: UUID | str) -> PrithviArtifactCatalog
async with client.open_artifact(analysis_id: UUID | str, artifact_id: str) as stream: ...
await client.prepare_artifact_stream(
    analysis_id: UUID | str, artifact_id: str
) -> PreparedArtifactStream
await client.aclose() -> None
```

The health/readiness/model methods use `GET /health`, `/ready`, and `/v1/model/info`. Submission uses `POST /internal/v1/analyses`; status, report, catalog, and artifact methods use their corresponding `/internal/v1/analyses/{analysis_id}` routes. `submit_analysis()` serializes the request DTO, including the service’s actual `geometry` field. `open_artifact()` returns a context-managed `BoundedArtifactStream` whose `iter_bytes()` yields validated chunks.

`get_prithvi_client(request) -> PrithviClient` is the future FastAPI dependency accessor. It raises `PrithviFeatureDisabled` if no client is attached to application state. `manage_prithvi_client(application, settings: Settings)` is the async context manager used by the application lifespan to initialize, share, and close the optional client.

### Error and submission semantics

For submission, the client accepts only HTTP 202. HTTP 422 and 429 are definite rejections under the current service contract: request validation is performed before job admission, and queue-full is rejected before admission. Other statuses, including 5xx and unexpected successful statuses, are treated as potentially accepted. An invalid/malformed accepted response is also ambiguous.

Connect errors, connect timeouts, and pool timeouts are classified as `PrithviSubmissionNotSent`: they occur before the request is transmitted. Write/read failures or interruption after transmission raise `PrithviAmbiguousSubmission`. Cancellation propagates as `asyncio.CancelledError`; it is not converted or suppressed. Callers must not automatically retry any uncertain submission. There is no exactly-once guarantee, persistent idempotency key, or remote reconciliation mechanism yet.

| Internal outcome | Meaning |
|---|---|
| `PrithviSubmissionNotSent` | Connection setup failed before transmission. |
| `PrithviRequestRejected` | Service returned the documented request-validation rejection (422). |
| `PrithviQueueFull` | Service rejected admission because its pending queue is full (429). |
| `PrithviAmbiguousSubmission` | Job may have been accepted, but the backend cannot establish the outcome. |
| `PrithviUnavailable` / `PrithviTimeout` | Non-submission operation could not complete. |
| `PrithviNotReady` / `PrithviReportNotAvailable` | Model or result is not ready. |
| `PrithviNotFound` / `PrithviArtifactNotFound` | Remote job or allowlisted artifact does not exist. |
| `PrithviInvalidResponse` / `PrithviSizeLimitExceeded` | Upstream contract or configured size limit failed. |

These are internal client exceptions. Public HTTP mapping and authorization belong to a later integration phase.

```mermaid
sequenceDiagram
    participant Q as Qatra backend
    participant P as Prithvi service
    Q->>P: POST /internal/v1/analyses
    P->>P: Persist and queue job
    P--xQ: HTTP 202 response lost or server error
    Q->>Q: Raise PrithviAmbiguousSubmission
    Note over Q,P: No automatic retry; remote job ID may be unknown
    Note over Q,P: Persistent idempotency and reconciliation are future work
```

## Configuration

The settings are defined in `backend/app/core/config.py` and shown in the root `.env.example`. Timeouts are seconds; byte limits are integer bytes.

| Environment variable | Default | Allowed operational bound |
|---|---:|---:|
| `PRITHVI_ENABLED` | `false` | Boolean feature gate |
| `PRITHVI_BASE_URL` | `http://prithvi:8090` | HTTP(S) origin only; no credentials, non-root path, query, or fragment |
| `PRITHVI_CONNECT_TIMEOUT_SECONDS` | `3` | Greater than 0 through 60 seconds, finite |
| `PRITHVI_READ_TIMEOUT_SECONDS` | `15` | Greater than 0 through 120 seconds, finite |
| `PRITHVI_WRITE_TIMEOUT_SECONDS` | `10` | Greater than 0 through 120 seconds, finite |
| `PRITHVI_POOL_TIMEOUT_SECONDS` | `3` | Greater than 0 through 60 seconds, finite |
| `PRITHVI_ARTIFACT_READ_TIMEOUT_SECONDS` | `30` | Greater than 0 through 300 seconds, finite |
| `PRITHVI_MAX_REPORT_BYTES` | `33554432` | 1 through `33554432` bytes |
| `PRITHVI_MAX_ARTIFACT_BYTES` | `67108864` | 1 through `134217728` bytes |

These are provisional operational safeguards, not measured performance guarantees. The report cap aligns with the service’s 32 MiB limit. The artifact default remains 64 MiB; configuration permits up to 128 MiB.

## Artifact streaming usage

The route does not yet exist. For a future authenticated route, call `prepare_artifact_stream()` before constructing/sending public response headers. This validates the upstream status, MIME type, and declared length first. Then let `prepared.body()` own iteration and attach the `aclose()` background task as a cleanup fallback:

```python
from starlette.background import BackgroundTask
from starlette.responses import StreamingResponse

prepared = await prithvi_client.prepare_artifact_stream(remote_analysis_id, artifact_id)
try:
    return StreamingResponse(
        prepared.body(),
        media_type=prepared.media_type,
        headers={"X-Content-Type-Options": "nosniff", "Cache-Control": "no-store"},
        background=BackgroundTask(prepared.aclose),
    )
except BaseException:
    await prepared.aclose()
    raise
```

The upstream response remains open for the complete body iteration. Completion, early consumer exit, cancellation, transport failure, and rolling-limit failure all close it. Header validation can still produce an HTTP error before the public response starts. If a size or transport failure is discovered after body streaming begins, the backend can terminate the stream, but cannot replace the already-sent HTTP status.

## Independent validation results

The measurements in this section were supplied from manual validation in the existing Docker environment. They were not independently rerun while writing this document.

### Runtime and tests

| Component/result | Measured value |
|---|---:|
| Python | 3.12.16 |
| FastAPI | 0.165.0 |
| httpx | 0.29.0 |
| Pydantic | 2.14.4 |
| pydantic-settings | 2.16.3 |
| SQLAlchemy | 2.1.9 |
| pytest | 9.2.0 |
| pytest-asyncio | Not installed |
| `pip check` | No broken requirements |

The initial Phase 2.2 focused suite passed 40 tests. The independent review found 0 critical, 3 high, 5 medium, and 1 low findings; all nine were addressed. The final independent Docker focused suite passed **167 tests**, with 0 failures, in **9.32 seconds** (exit code 0).

For backend regression, 490 tests were collected. The PostgreSQL integration test was deliberately excluded; **489 passed** in **23.02 seconds**, with exit code 0. An existing Starlette deprecation warning was non-blocking. The 167 focused tests are included in the 489; do not add those counts.

### Real HTTP contract validation

The existing running service returned health, readiness, and model metadata successfully. The backend also retrieved two job statuses, two reports, and two artifact catalogs.

| Model metadata | Validated value |
|---|---|
| Model | Prithvi-EO-2.0-tiny-TL |
| Device | CPU |
| Spectral bands | Six |
| Input | 224 × 224 pixels |
| Source resolution | 30 m |
| Patch resolution | 480 m |
| Embedding dimension | 192 |
| Maturity and scope | Experimental; surrounding context |

| Analysis | Technical status | Scientific status | Acquisitions | Historical references | Artifacts |
|---|---|---|---:|---:|---:|
| MA-001 (`4b9d5b55-d150-4277-9aed-ac24e99349bd`) | completed | complete | 10 | 9 | 12 |
| AGRI-001 (`998b8ca4-19eb-4332-a141-9bd72e9ede20`) | completed | partial | 20 | 19 | 12 |

AGRI-001 was partial because acquisition selection was truncated. No new satellite analysis was submitted during the validation described here.

### Artifact integrity

All **24/24** existing artifacts were validated against the independent Phase 1C persistence snapshot: 2 PNGs, 20 GeoTIFFs, and 2 JSON explanation files. Sizes, SHA-256 hashes, and MIME types all matched. Total transferred was **1,494,330 bytes** in **2.311 seconds**. Seven forbidden artifact IDs were rejected with `PrithviArtifactNotFound`, and the client remained operational afterward.

### Feature flag and lifespan

| Scenario | Supplied measured result |
|---|---|
| Disabled (`PRITHVI_ENABLED=false`) | No client initialized; root and `/api/v1/health` returned 200; dependency access raised `PrithviFeatureDisabled`; exit code 0. |
| Enabled and available | One client initialized and reused; root and backend health returned 200; remote health, readiness, and model metadata succeeded in 28 ms, 19 ms, and 18 ms; client closed after lifespan; exit code 0. |
| Enabled but unavailable | Temporary origin `http://127.0.0.1:65534`; startup took 0.086 s; failed request took 0.018 s and raised `PrithviUnavailable`; root and backend health remained 200; client closed; exit code 0. |

These are single-run measurements. The unavailable scenario simulated local connection refusal, not a full network timeout. The permanent feature flag remained disabled. No container was stopped or recreated for these scenarios.

## Current limitations and remaining risks

- There is no PostgreSQL Prithvi analysis model or migration.
- There are no public Prithvi endpoints, user-facing authorization rules, or frontend integration.
- Ask AI is not integrated with Prithvi.
- Persistent submission idempotency and ambiguous-submission reconciliation are not implemented.
- There is no production interservice authentication; the internal service is unauthenticated and must remain network-internal.
- The PostgreSQL integration test was excluded from the supplied regression run.
- The existing Qatra worker remains stopped with exit code 1.
- Clean backend image reconstruction remains unresolved.
- Clean Prithvi PATH B model-image build remains unverified.
- No agronomic ground-truth validation exists. Prithvi remains experimental.

## Planned next phases

1. **Phase 2.3:** PostgreSQL analysis persistence.
2. **Phase 2.3B:** Persistent service-side idempotency and reconciliation.
3. **Phase 2.4:** Authenticated submission and analysis history.
4. **Phase 2.5:** Status synchronization.
5. **Phase 2.6:** Scientific report access.
6. **Phase 2.7:** Authorized artifact streaming.
7. **Phase 2.8:** Security validation.
8. **Phase 2.9:** Backend regression.
9. **Phase 2.10:** Real end-to-end backend validation.
10. **Phase 3:** Frontend integration.
11. **Phase 4:** XAI and Ask AI integration.
12. **Phase 5:** Scientific and agronomic validation.

Prithvi remains experimental and outside the team release scope. Do not merge without Amine’s approval.
