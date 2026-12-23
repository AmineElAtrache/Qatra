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
- At the Phase 2.2 validation point, persistent submission idempotency and ambiguous-submission reconciliation were not implemented; Block 2 adds them as described below.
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

## Local persistence layer (Phase 2.3)

The following synchronous functions use the caller’s SQLAlchemy `Session`; they do not commit, close the session, create their own session, or make HTTP requests. Callers must commit successful changes and roll back after database exceptions. Do not hold these transactions open during Prithvi HTTP calls.

```python
create_prithvi_analysis(
    db: Session, *, plot_public_id: str, requester_id: int,
    start_date: date | str, end_date: date | str,
    min_parcel_valid_pct: int | float = 90,
    min_context_valid_pct: int | float = 90,
    max_acquisitions: int = 20,
) -> PrithviAnalysis

get_prithvi_analysis(
    db: Session, *, plot_public_id: str, requester_id: int,
    analysis_id: UUID | str,
) -> PrithviAnalysisView

list_prithvi_analyses(
    db: Session, *, plot_public_id: str, requester_id: int,
    page: int = 1, page_size: int = 20,
) -> PrithviAnalysisPage

claim_prithvi_submission(db: Session, analysis_id: UUID | str, *, now: datetime | None = None) -> bool
mark_prithvi_submission_not_transmitted(db: Session, analysis_id: UUID | str, *, error_code: str, now: datetime | None = None) -> PrithviAnalysis
mark_prithvi_submission_rejected(db: Session, analysis_id: UUID | str, *, error_code: str, now: datetime | None = None) -> PrithviAnalysis
mark_prithvi_submission_unknown(db: Session, analysis_id: UUID | str, *, error_code: str, now: datetime | None = None) -> PrithviAnalysis
accept_prithvi_submission(db: Session, analysis_id: UUID | str, accepted: PrithviAnalysisAccepted, *, now: datetime | None = None) -> PrithviAnalysis
synchronize_prithvi_analysis(db: Session, analysis_id: UUID | str, status: PrithviJobStatus, *, expected_sync_revision: int, now: datetime | None = None) -> PrithviAnalysis
```

`PrithviAnalysisView` pairs the ORM record with a derived `GeometryStaleness` value (`matches`, `differs`, `missing`, or `invalid`). History is ordered by `created_at DESC, id DESC`; page size is 1–100, default 20. The DTOs do not include reports or artifacts.

### Authorization and ownership changes

Creation checks current persisted requester role and plot access: farmers must own the plot and advisors must currently be assigned. Analysis reads repeat current role and access checks and do not use the historical requester as authorization by itself. Former advisors lose access on reassignment. To avoid silently transferring a farmer’s historical analysis access, farmer reads currently require both current ownership and that the farmer is the original requester. A new owner therefore does not inherit older records, and an old owner loses access. Whether owners should later see advisor-submitted analyses or transferred plot history remains a product/security decision. Unauthorized and unknown individual records use the same safe inaccessible error.

Creation obtains current geometry from the plot row. Pending changes to the target plot’s geometry, ownership, advisor assignment, public ID, or identity, and to the requester’s role or identity, fail with `pending_input_conflict`. Unrelated pending caller work may be flushed with the analysis. Already-flushed changes in the caller transaction are read as current transaction values. PostgreSQL `FOR UPDATE` protects the requester and plot rows through the caller transaction; SQLite does not validate this lock behavior. Changes made after creation returns are outside this operation’s protection.

### Local submission transitions

| Current | Operation/result | Next | Behavior |
|---|---|---|---|
| `pending` | Atomic claim succeeds | `submitting` | One conditional update claims the row. |
| `not_transmitted` | Atomic claim succeeds | `submitting` | Safe to attempt again because the prior request did not reach the service. |
| `submitting` | Confirmed HTTP 202 with valid accepted DTO | `accepted` | Stores remote UUID and initial technical `queued`; stage and remote timestamps remain unknown. |
| `submitting` | Definite 422 rejection | `rejected` | Stores a safe local code; no remote UUID. |
| `submitting` | Definite pre-transmission connection failure | `not_transmitted` | Stores a safe local code; may be claimed again. |
| `submitting` | Ambiguous timeout, interruption, malformed accepted response, or uncertain server result | `unknown` | Never automatically claim or resubmit; explicit key lookup reconciliation is available as described below. |
| `accepted`, `rejected`, `unknown` | Any new submission outcome | unchanged/conflict | Terminal submission outcomes are not overwritten. An identical acceptance may be repeated idempotently. |

Local claims are atomic conditional updates. The caller must commit the `submitting` claim before starting HTTP, so its row lock is not held over network I/O. `sync_revision` advances on successful local state writes. Remote UUID uniqueness is enforced by both a precheck and the database unique constraint. These safeguards do not provide exactly-once remote execution or durable reconciliation.

### Remote synchronization and concurrency

`synchronize_prithvi_analysis()` accepts the existing validated `PrithviJobStatus` DTO, checks remote UUID and `plot_id`, validates stage/status combinations, timezone-aware timestamps, duration, safe codes, missing-data reason codes, and report availability. Technical and scientific statuses remain separate. Scientific status is accepted only for technical completion; complete/partial reports require `report_generated=true`, while unavailable may legitimately have no report.

Technical progress is monotonic: `queued` may advance to `running` or a terminal state; `running` may remain running or become terminal. `running -> queued` and terminal changes are rejected. An identical terminal snapshot can be applied again; contradictory terminal snapshots fail closed.

The caller reads `sync_revision`, performs remote HTTP outside a transaction, then applies the result in a short caller-owned transaction with that expected revision. The write compares the revision again and increments it only after a successful update. A failed poll does not change the revision. Stale results raise `state_conflict` and may be locally retried only after fetching current status again. Do not retry uncertain submission POSTs. SQLAlchemy row locks plus the conditional revision update protect writes; concurrency behavior still requires isolated PostgreSQL validation.

## Durable submission idempotency and reconciliation (Block 2)

The internal `POST /internal/v1/analyses` accepts an optional `Idempotency-Key` header containing a UUID. Keys are normalized to canonical UUID text. The effective request fingerprint is SHA-256 over the validated request JSON, serialized with sorted keys, compact separators, UTF-8, and non-finite numbers prohibited. It covers plot identity, geometry, dates, quality thresholds, and acquisition limit. A repeated key with the same fingerprint returns the existing remote analysis UUID without consuming queue capacity; the same key with a different fingerprint returns `409 idempotency_key_conflict`. Requests without a key retain their existing independent-submission behavior.

The durable source of truth is the existing per-job `job.json`: the service writes the key and fingerprint atomically with the job record before acknowledging `202`. There is no separately written index that could diverge. Startup reconstructs in-memory lookup maps from persisted job records, including completed and interrupted jobs; legacy records without idempotency fields remain readable. Inconsistent key/fingerprint metadata or duplicate durable keys fail closed during recovery. Existing malformed job records are still skipped under the pre-existing recovery behavior, so storage corruption is a remaining operational risk. Keys are retained for as long as their job records remain in persistent storage; deleting/retaining those records has not been given a separate policy.

`GET /internal/v1/analyses/by-idempotency-key/{key}` returns `{idempotency_key, request_fingerprint, job}` for a known key, `404` for an unknown valid key, and `422` for a malformed key. It only looks up an existing record; it never submits work. The fingerprint is exposed only through this internal service endpoint. These internal routes have no production interservice authentication yet and must not be exposed publicly.

Backend orchestration is implemented by:

```python
async def submit_prithvi_analysis(
    client: PrithviClient,
    analysis_id: UUID | str,
    *,
    session_factory: Callable[[], Session] | None = None,
) -> PrithviAnalysis: ...

async def reconcile_prithvi_submission(
    client: PrithviClient,
    analysis_id: UUID | str,
    *,
    session_factory: Callable[[], Session] | None = None,
    now: datetime | None = None,
    stale_after_seconds: int = PRITHVI_SUBMISSION_STALE_AFTER_SECONDS,
) -> PrithviAnalysis: ...
```

When omitted, the orchestration resolves `SessionLocal` at call time rather than capturing it in a function default. Public API handlers pass their active `SessionLocal` factory explicitly so test-isolated and deployment-specific factories are preserved through submission and reconciliation.

The local analysis UUID is the remote key. Submission first commits the local `submitting` claim and loads only the persisted geometry snapshot, plot public ID snapshot, date range, thresholds, and acquisition limit. It then releases the database transaction before the HTTP POST. Confirmed admission becomes `accepted`; definite request/queue rejection becomes `rejected`; a known pre-transmission connection failure becomes `not_transmitted`; uncertain transport/status/response outcomes become `unknown`. The client does not retry POSTs. A lost response followed by a local persistence failure leaves a durable key for explicit reconciliation.

Reconciliation is explicit and has no background scheduler. It considers only `unknown` or abandoned `submitting` rows at least 300 seconds old, and it excludes submissions active in the current backend process. A lookup `404` is inconclusive and leaves the local state unchanged; it never authorizes resubmission. A found record must match the local key, fingerprint, and saved submitted plot identity before the local transition to `accepted` and remote status synchronization are committed. Existing input snapshots are preserved. The 300-second threshold and process-local active set are conservative within one process only: they are not a distributed lease and do not prevent another backend process from reconciling a live submission. The deployment must retain the current single-worker assumption until distributed coordination is designed.

The model/migration includes `plot_public_id_snapshot` because correlation must use the exact identity sent at initial admission even if the plot is later renamed. Migration `0007_prithvi_analyses` is already applied in the local development database. Never edit it retrospectively; add a later migration if a schema change is needed.

Block 2 tests use mocked HTTP and isolated storage/databases. Docker was unavailable in the implementation environment, and local service test collection is blocked by missing `rasterio`; PostgreSQL concurrency and migration execution therefore remain unvalidated here. The service’s in-process admission lock is not multi-replica coordination. There is no exactly-once guarantee, durable distributed backend lease, automatic reconciliation scheduler, public API, or interservice authentication.

### Validation status and limitations

SQLite persistence tests exercise local state and transaction behavior, not PostgreSQL row locks, concurrent claims, or concurrent compare-and-swap. The current Docker daemon was unavailable during this implementation block (`docker` could not connect to the Docker Desktop Linux engine), so no disposable PostgreSQL migration, locking, downgrade, or re-upgrade validation was performed. No migration was executed against the existing Qatra database.

## Authenticated Qatra public API (Block 3)

All routes below require `Authorization: Bearer <Qatra JWT>`. The local UUID in the route is the only analysis identifier exposed by Qatra. Current plot authorization is rechecked for every route: a farmer must own the plot and have submitted that analysis; an advisor must currently be assigned to the plot. A former advisor, a new plot owner requesting another farmer's history, and mismatched plot/analysis pairs receive the same `404 analysis_not_found` response. Geometry, requester identity, plot ownership, and remote identifiers are never accepted from the request body.

### Routes

* `POST /api/v1/plots/{public_id}/prithvi-analyses` creates a durable local row, commits it, then submits the saved geometry snapshot. `202` means durable local acceptance with processing pending, accepted, or unresolved; inspect `submission_status` rather than assuming remote admission.
* `GET /api/v1/plots/{public_id}/prithvi-analyses?page=1&page_size=20` returns deterministic newest-first history (`page_size` is 1–100).
* `GET /api/v1/plots/{public_id}/prithvi-analyses/{analysis_id}` synchronizes accepted remote work, then returns the local projection. A temporary upstream failure returns the last persisted projection.
* `POST /api/v1/plots/{public_id}/prithvi-analyses/{analysis_id}/reconcile` explicitly recovers stale unknown submissions or safely retries a definitely-not-transmitted request with its same local UUID key.
* `GET /api/v1/plots/{public_id}/prithvi-analyses/{analysis_id}/report` returns the validated scientific report only after technical completion and when a report exists.
* `GET /api/v1/plots/{public_id}/prithvi-analyses/{analysis_id}/artifacts` returns an allowlisted artifact catalog.
* `GET /api/v1/plots/{public_id}/prithvi-analyses/{analysis_id}/artifacts/{artifact_id}` streams one artifact through Qatra after authorization. Catalog URLs point only to these authenticated routes.

### Create contract

Request fields (unknown fields are rejected):

```json
{
  "start_date": "2026-05-01",
  "end_date": "2026-06-30",
  "min_parcel_valid_pct": 90,
  "min_context_valid_pct": 90,
  "max_acquisitions": 20
}
```

The date window is ordered and at most 365 inclusive days. Thresholds must be finite and in `(0, 100]`; acquisitions are 2–40. Geometry is read from the authorized stored plot and canonicalized into an immutable snapshot.

Example `202` response:

```json
{
  "analysis_id": "9ce74690-4981-4b7c-838e-fc4058102c21",
  "submission_status": "accepted",
  "submission_error_code": null,
  "technical_status": "queued",
  "scientific_status": null,
  "current_stage": null,
  "safe_error_code": null,
  "created_at": "2026-06-30T12:00:00Z",
  "updated_at": "2026-06-30T12:00:01Z",
  "submission_started_at": "2026-06-30T12:00:00Z",
  "submitted_at": "2026-06-30T12:00:01Z",
  "started_at": null,
  "finished_at": null,
  "last_synced_at": null,
  "execution_duration_seconds": null,
  "missing_data_reasons": [],
  "provider_search_truncated": null,
  "acquisition_selection_truncated": null,
  "geometry_staleness": "matches",
  "plot_id": "MA-001"
}
```

History returns `{ "items": [<analysis response>], "page": 1, "page_size": 20, "total": 1, "total_pages": 1 }`. Status values are deliberately separate: `submission_status` is `pending | submitting | not_transmitted | accepted | rejected | unknown`; `technical_status` is null or `queued | running | completed | failed | interrupted`; `scientific_status` is null or `complete | partial | unavailable`. Geometry staleness is `matches | differs | missing | invalid`.

### State and polling

`pending -> submitting -> accepted -> queued -> running -> completed|failed|interrupted` is the normal path. Submission can instead become `rejected`, `not_transmitted`, or `unknown`. Never display `unknown` as accepted. Poll the status endpoint every 3–5 seconds with jitter while submission is pending/submitting or technical status is queued/running, then stop on a terminal technical status. The endpoint performs a remote status read outside the DB transaction and applies it with `sync_revision` compare-and-swap; concurrent stale polls cannot regress a newer terminal projection. Remote failures preserve the last local values.

Reconcile is an explicit action for `unknown` or stale abandoned `submitting` rows (minimum age 300 seconds). A remote key lookup `404` returns `409 submission_unresolved` and does not change state or trigger POST. A found key is checked against the saved request fingerprint and original plot identity before attaching. For `not_transmitted`, reconcile can safely submit once more using the existing local UUID as `Idempotency-Key`; it does not create another local row. Outcomes are `202` with the current status, `409 submission_unresolved`, `409 submission_not_reconcilable`, `409 analysis_state_conflict`, or `503 prithvi_unavailable`.

### Reports and artifacts for frontend/XAI

Report JSON preserves validated scientific fields: acquisition dates, target/reference dates, acquisition metadata and quality; `change_detection`; `anomaly_detection`, anomaly evidence and location/quality indicators; `ndvi_ndmi_comparison`; spatial grid and visualization data; `scientific_maturity: experimental`; and missing-data and scientific limitation fields. The public `analysis_id` and `plot_id` are local/public values. Internal pipeline IDs, artifact manifest paths, provider errors, service URLs, and filesystem paths are removed. `artifact_urls` maps available allowlisted artifact IDs to Qatra URLs.

Artifact catalog entries have `{artifact_id, display_name, artifact_type, media_type, size_bytes, retrieval_url}`. IDs are service allowlisted: `advanced_satellite_analysis` (`image/png`), `anomaly_explanation` (`application/json`), and the scientific raster IDs (`image/tiff`). The service client validates MIME type and configured byte cap, streams chunks, and closes the upstream response on normal completion, cancellation, disconnect, or error. Public filenames are generated by Qatra and include `X-Content-Type-Options: nosniff`.

Interpretation must remain conservative: Prithvi is experimental, native patch resolution is 480 m, and results describe surrounding spatial context rather than necessarily an individual parcel. An anomaly does not establish water stress, disease, or an irrigation need. NDVI/NDMI comparisons are complementary evidence, not ground-truth validation.

### Error contract and UI behavior

* `503 prithvi_disabled`: feature flag is off; hide/disable Prithvi actions.
* `422` FastAPI validation response: invalid dates, thresholds, acquisition count, or extra fields; show field-level input feedback.
* `404 analysis_not_found`: unknown ID, unauthorized user, former advisor, ownership mismatch, or wrong plot; do not reveal which condition.
* `429 queue_full`: remote queue rejection; offer later retry by creating a new request only after making the rejection clear.
* `503 prithvi_unavailable`: upstream service failure; retain displayed last-known state and allow polling again.
* `202` with `not_transmitted`: submission definitely did not reach Prithvi; offer explicit reconcile/retry.
* `202` with `unknown`: outcome is ambiguous; offer explicit reconciliation and never automatically repeat POST.
* `409 report_not_ready` / `result_not_ready`: continue status polling; `404 scientific_result_unavailable` means technical completion produced no report.
* `404 artifact_not_found`: hide or disable that artifact; `502 upstream_invalid_response`: report a safe service error without exposing upstream details.

The integration intentionally adds no interservice authentication, distributed lease, exactly-once guarantee, automatic reconciliation scheduler, or multi-replica coordination. Keep the internal Prithvi service network-private and the current single-worker deployment assumption until those production controls are designed. Do not treat frontend claims or submitted data as authorization.

## Scientific evaluation and spectral sensitivity (Block 4)

The frozen Prithvi-EO-2.0-tiny-TL pipeline now publishes optional `spectral_xai` in the scientific report. Older reports without this field remain valid. When at least one detected valid anomaly exists, it contains:

```json
{
  "schema_version": "1.0",
  "status": "experimental",
  "method": "single-band historical pixel-median ablation",
  "calibration": "fixed leave-one-out historical embedding median/MAD; unchanged for all ablations",
  "anomaly_threshold": 3.5,
  "selected_patch_count": 1,
  "band_influence": [
    {"band": "Blue", "channel_index": 0, "mean_signed_influence": 0.12,
     "patches": [{"row": 5, "column": 5, "original_zscore": 4.1,
                  "ablated_zscore": 3.98, "signed_influence": 0.12}]}
  ],
  "interpretation": "Post-hoc model sensitivity only; not causal or agronomic explanation.",
  "limitations": ["Correlated bands and nonlinear interactions are not isolated.",
                  "Replacing one band can create out-of-distribution inputs."],
  "runtime_seconds": 1.0
}
```

The example values only illustrate shape; they are not benchmark results. Six bands are evaluated in HLS order: Blue, Green, Red, Narrow NIR, SWIR1 and SWIR2. Each target band is replaced, only on the fixed common valid pixel mask, by its historical per-pixel median. Frozen model embeddings are recomputed; historical references, leave-one-out robust calibration and the configured anomaly threshold stay fixed. Signed influence is original z-score minus ablated z-score. Negative influence must remain visible. Empty anomaly sets, insufficient references and invalid masks produce explicit unavailable reasons and no synthetic attribution.

The service artifact catalog optionally exposes `prithvi_spectral_influence` (`application/json`) and `prithvi_spectral_influence_plot` (`image/png`). They use the existing secure artifact manifest/catalog path. Backend allowlists and response validation include both IDs. Public artifact URLs remain authenticated Qatra routes. The public report forwards optional `spectral_xai` while removing internal model configuration and remote pipeline identifiers.

Controlled evaluation stays outside per-analysis live inference. Run the reproducible CLI from the Prithvi service root:

```powershell
python -m app.scientific_evaluation --data <real-hls-data-directory> --analysis <existing-real-pipeline-output> --output <versioned-output-directory> --config <analysis-config.json> --seed 20261222
```

The versioned `evaluation.json` records `schema_version`, `status`, `evaluation_type`, `label_interpretation`, `plot_id`, `target_date`, acquisition/valid-patch counts, `threshold`, `threshold_policy`, `seed`, `spatial_partition`, and `configuration`. Both `proxy_agreement` and `synthetic_injection.aggregate_test_metrics` use `sample_count`, `class_counts`, `prevalence`, `confusion_matrix` (`[[TN, FP], [FN, TP]]`), `accuracy`, `precision`, `recall`, `f1`, `specificity`, `balanced_accuracy`, `roc_auc`, and `average_precision`. `unperturbed_control` contains metrics and natural anomaly count. Each injection scenario records type, intensity, injected row/column, injected score, inference duration, spatial partition, and the same metrics. The file also records plot name when available, model identity, frozen-weight flag, runtime, and limitations. `evaluation_curves.png` is emitted only when both classes exist and plots ROC/PR curves for pooled synthetic test patch predictions. Proxy agreement uses continuous Prithvi z-scores and NDVI/NDMI anomaly masks on common valid patches; those index masks are agreement proxies, not ground truth. Synthetic evaluation includes an unperturbed control plus NIR, SWIR1, SWIR2 and multiband target-patch perturbations at configured intensities. Each perturbed target is actually passed through the frozen model and scored against unchanged historical calibration. Evaluation labels mark injected locations; other natural anomalies can count as false positives. Odd row+column parity is the held-out spatial test subset; the fixed configured threshold is never tuned on it. Undefined metrics are JSON `null`.

Recommended existing local datasets/outputs are `../model/data_agri_001_dynamic_20261219_173340` with `../model/results_agri_001_dynamic_20261219_173750`, and `../model/data_dynamic_MA001_20261219_171901` with `../model/results_dynamic_MA001_20261219_172326`, relative to the Qatra repository root. These dataset, raster-output and temporal-embedding paths exist and correspond to AGRI-001 (20 scenes) and MA-001 (9 scenes). From `services/prithvi`, the correct config is `config/analysis_config.json`; `../model/analysis_config.json` is a different legacy config and does not contain the anomaly threshold required by the evaluation CLI. These are sibling working data locations, not repository-managed artifacts. Outputs should be assigned a new versioned directory and preserved with the seed/config used. No evaluation result should be quoted as passed until that command has completed against the real model.

Exact PowerShell commands to reproduce into new output directories from the existing local pretrained-model environment (run from the Qatra repository root):

```powershell
$repo = (Get-Location).Path
$model = (Resolve-Path ..\model).Path
$python = Join-Path $model '.venv-prithvi\Scripts\python.exe'
Push-Location services\prithvi
$env:PYTHONPATH = (Get-Location).Path
& $python -m app.scientific_evaluation --data (Join-Path $model 'data_agri_001_dynamic_20261219_173340') --analysis (Join-Path $model 'results_agri_001_dynamic_20261219_173750') --output (Join-Path $repo 'services\prithvi\evaluation\v1\agri001_v1_reproduced') --config (Join-Path $repo 'services\prithvi\config\analysis_config.json') --seed 20261222
& $python -m app.scientific_evaluation --data (Join-Path $model 'data_dynamic_MA001_20261219_171901') --analysis (Join-Path $model 'results_dynamic_MA001_20261219_172326') --output (Join-Path $repo 'services\prithvi\evaluation\v1\ma001_v1_reproduced') --config (Join-Path $repo 'services\prithvi\config\analysis_config.json') --seed 20261222
Pop-Location
```

The existing published source-of-truth outputs are `services/prithvi/evaluation/v1/agri001_v1_retry/evaluation.json` and `.../evaluation_curves.png`, and the corresponding `ma001_v1` files. These commands do not overwrite those published artifacts.

XAI is post-hoc sensitivity, not a causal or agronomic explanation. Native resolution remains 480 m and the patch represents surrounding context. Neither XAI nor an anomaly establishes water stress, disease, irrigation needs, or field truth.

## Farmer interface, maps, and research outputs

The farmer-facing satellite workspace keeps Sentinel-2 NDVI/NDMI and offers
Prithvi as an advanced agricultural monitoring tool. Fixed benchmark metrics,
raw evaluation JSON, confusion matrices, and ROC/precision-recall plots are not
published in that workspace. The versioned results remain in
`services/prithvi/evaluation/v1` and are documented in the separate
[`SCIENTIFIC_EVALUATION_REPORT.md`](SCIENTIFIC_EVALUATION_REPORT.md). No
benchmark endpoint is registered in the farmer API.

Per-analysis raster artifacts are published only through authenticated local
analysis routes. The map preview allowlist includes the change map, Prithvi
anomaly score and mask, selected quality layers, and NDVI/NDMI comparison
rasters. The service reprojects source rasters using their CRS and affine
transform to EPSG:4326 and returns actual geographic bounds. The nine-panel
`advanced_satellite_analysis` image remains a technical report artifact and
must not be treated as a georeferenced overlay. Context layers have native
patch resolution of about 480 m; the plot boundary stays visible and context
signals are not clipped to suggest parcel-level precision.

Ask Qatra can retrieve the latest completed analysis only where its plot and
requester match the authenticated farmer. It passes compact acquisition,
change, anomaly, comparison, optional spectral XAI and limitation fields; it
never passes remote IDs, embeddings, image files, filesystem paths or
credentials. It describes model sensitivity as evidence, not a causal or
agronomic explanation. If the flag is off, the service is unavailable, or no
completed report exists, existing Ask behavior continues.

Local deployment preparation (run only after explicitly approving service recreation; these commands do not delete volumes or rebuild the heavy model image):

```powershell
$env:PRITHVI_ENABLED = "true"
$env:PRITHVI_DEVICE = "cpu"
docker image inspect qatra-prithvi-model:latest
docker compose -f docker-compose.yml -f docker-compose.prithvi.yml --profile prithvi build prithvi
docker compose -f docker-compose.yml -f docker-compose.prithvi.yml --profile prithvi up -d --no-deps api prithvi web
docker compose ps api prithvi web
Invoke-RestMethod http://localhost:8090/ready
Invoke-RestMethod http://localhost:8000/api/v1/health
```

The Prithvi Dockerfile is based on the cached `qatra-prithvi-model:latest`, so this rebuilds only the lightweight API layer and current source. The Compose API bind mount exposes live backend source and the read-only benchmark mount. The API startup command runs Alembic `upgrade head`; verify migration 0007 is already current before recreating it. Do not recreate the database service or remove either `qatra-prithvi-data` or `qatra-prithvi-cache`. After readiness, sign in through the frontend, select an authorized plotted boundary, submit a real analysis from the Prithvi panel, poll its local history record, open the completed report, and confirm the authenticated `prithvi_spectral_influence` JSON and `prithvi_spectral_influence_plot` PNG appear in the report artifact URLs. In Ask Qatra, select the same owned plot and ask about the completed anomaly, spectral influence or fixed evaluation; confirm the answer is grounded in stored evidence and retains the experimental limitations.
