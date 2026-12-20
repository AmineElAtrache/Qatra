# Experimental Prithvi analysis pipeline

This isolated service runs pretrained Prithvi-EO-2.0 Tiny-TL over HLS S30. It is experimental and is not part of Qatra irrigation calculations.

## Offline pipeline

`app.pipeline.run_analysis(data_dir, output_dir, config_path, ...)` consumes an acquired history directory containing `metadata.json` and aligned GeoTIFF scenes. It validates config, date selection, band order and spatial grids, calculates two-date cosine change, historical leave-one-out median/MAD anomaly scores, 3×3 neighborhood quality, classical NDVI/NDMI robust scores, anomaly evidence, and visualizations. The model can be passed into later calls; it must be associated with a compatible preprocessing config/grid.

`config/prithvi_config.json` contains official pretrained normalization and architecture metadata. `config/analysis_config.json` contains the 90% patch gate, 8 reference minimum and 3.5 anomaly threshold. The regression data remains external to Git.

Artifacts are reported as run-relative IDs in `artifact_manifest`; paths outside the output root and non-files are excluded. Status values are execution outcomes (`complete`, `partial`, `unavailable`, `failed`); scientific maturity is separately labeled `experimental`.

## Scientific limits

Each spatial patch is 16×16 source pixels at 30 m (480×480 m, 23.04 ha), representing context around rather than the parcel itself. Inference is single-frame; temporal and location coordinates are not supplied to the TL model. Historical median/MAD calibration is limited, neighborhood quality is not calibrated confidence, and evidence is spectral/temporal association rather than formal causal attribution. An anomaly is not proof of stress, drought, disease, or irrigation need.

## Phase 1B.1 spatial acquisition contract

The pure spatial helpers in `app.acquisition` do not initialize Earth Engine or access the network:

```python
from app.acquisition import build_spatial_grid, validate_date_range, validate_plot_id

plot_id = validate_plot_id("MA-004")
start, end = validate_date_range("2026-12-01", "2026-12-19")
grid = build_spatial_grid({"type": "Polygon", "coordinates": [[[-5.92, 35.75], [-5.91, 35.75], [-5.91, 35.76], [-5.92, 35.76], [-5.92, 35.75]]]})
print(grid.crs, grid.ee_crs_transform, grid.grid_id)
```

`validate_geometry` accepts valid WGS84 GeoJSON Polygon/MultiPolygon and preserves holes. It rejects empty, non-finite, out-of-range, topologically invalid, antimeridian and polar geometries without repair. `validate_date_range(start_date, end_date)` and `validate_plot_id(plot_id)` independently validate the other request inputs. `select_utm_crs(longitude, latitude)` returns a northern EPSG:326xx or southern EPSG:327xx UTM code using explicit longitude/latitude axis order.

`build_spatial_grid(geojson, resolution_m=30, width=224, height=224, patch_size=16)` returns a deterministic `SpatialGrid`: projected CRS, Rasterio affine and Earth Engine `crsTransform`, projected bounds, WGS84 context polygon, dimensions, resolution, projected/geographic centroid, projected plot and context areas, patch dimensions/resolution, and deterministic geometry/grid hashes. It follows the prototype convention: context centered on the geographic plot centroid projected to UTM, with a north-up 224×224 grid, 30 m pixels and 6720 m square extent. The helper rejects a plot that does not fit. Acquisitions can reuse the returned grid across all dates. Dynamic HLS search/download is not part of Phase 1B.1.

Shapely and pyproj are declared API dependencies and were included in the validated API/scientific dependency checks. No Earth Engine authentication or model weights are needed by the pure spatial tests.

## Phase 1B.2 HLS discovery (metadata and quality only)

Public entry point:

```python
discover_hls(plot_id, geojson, start_date, end_date, config, ee_client=None) -> dict
initialize_earth_engine(client=None, *, project_id=None)
```

Pass the analysis config keys `min_parcel_valid_pct`, `min_context_valid_pct`, `max_acquisitions`, and `min_reference_acquisitions`. The function validates plot/date/geometry inputs, builds one shared spatial grid, then searches `NASA/HLS/HLSS30/v002`. The end date is inclusive. By default the SDK initializes from `GEE_PROJECT_ID` without interactive authentication; tests can inject a provider implementing `discover(context_geometry, grid, start_date, end_date, source, bands, limit)`. Provider rows contain scene ID, UTC date/timestamp, band names, parcel valid percent and context valid percent. This phase does not download imagery or run the model.

Quality uses `Fmask.bitwiseAnd(31).eq(0)` and the intersection of all six band masks. The bit meanings are: 0 reserved, 1 cloud, 2 adjacent to cloud/shadow, 3 cloud shadow, 4 snow/ice, 5 water, and 6–7 aerosol level. Thus water bit 5 alone remains usable, and aerosol bits are not explicitly filtered by this mask. Pixels outside a scene footprint are unmasked to zero before unweighted fixed-grid reductions, so parcel/context percentages use pixel-center coverage. Parcel and context coverage thresholds are independent; patch shared coverage remains a pipeline analysis parameter. A null parcel reduction means there were no parcel grid pixel centers and is rejected as unavailable quality, not assigned fabricated coverage.

Discovery orders scenes recent-first with scene ID as a deterministic tie-break before applying the provider `search_limit` (default 500). `provider_search_truncated` and `discovery_exhaustive` describe provider-side truncation; `acquisition_selection_truncated` describes the max acquisition limit. Discovery selects at most one quality-eligible scene per UTC date and returns selected acquisitions chronologically. Same-day candidates are ranked by context coverage, parcel coverage, then lexicographically greatest scene ID. A superseded eligible scene remains `quality_eligible=true` and has a separate selection rejection reason. Thus the latest selected eligible date is the target and all earlier selected dates are historical references. This recent-first sample is not seasonally representative by design.

The older `acquire(...)` function remains the Phase 1A offline/download path and still contains its previous independent grid/quality logic. Phase 1B.3 must replace that duplication by reusing `discover_hls()` and its `SpatialGrid`; this phase intentionally does not change or download through the legacy function. The current internal service still calls the legacy path, so callers must not assume it is the new metadata-only discovery contract.

Example response shape:

```json
{"plot_id":"MA-004","requested_date_range":{"start":"2026-12-01","end":"2026-12-19","end_inclusive":true},"collection":"NASA/HLS/HLSS30/v002","available_scene_count":12,"evaluated_scene_count":12,"eligible_scene_count":9,"selected_scene_count":9,"target_date":"2026-12-18","historical_reference_dates":["2026-12-01","2026-12-03"],"execution_status":"partial","missing_data_reasons":["insufficient_historical_references"]}
```

Run offline tests from the service directory with `python -m pytest -q --basetemp=/tmp/prithvi-pytest tests`; mocked discovery does not require credentials or network access.

## Phase 1B.3 selected-scene download

Public functions:

```python
download_selected_scenes(discovery_report, output_dir, ee_client=None, http_client=None, *, max_bytes=67108864, quality_tolerance_pct=2.0) -> dict
prepare_hls_dataset(plot_id, geojson, start_date, end_date, config, output_dir, ee_client=None, http_client=None) -> dict
acquire(geometry, plot_id, start_date, end_date, output_dir, *, min_parcel_valid_pct=90, min_context_valid_pct=90, max_acquisitions=20, image_size=224, resolution=30) -> dict
```

`prepare_hls_dataset` discovers once and downloads only the returned `selected_scenes`. `download_selected_scenes` uses the exact report grid and never performs a second scene selection. Output must be a new/empty directory. Dataset files are named `hls_YYYY-MM-DD.tif`; `metadata.json` is written atomically and is directly consumable by the existing preprocessing loader. A scene is listed in `metadata.json` only after validation.

Raster bands are exactly `B2, B3, B4, B8A, B11, B12, valid`. The validated prototype datasets store physical reflectance values (typically near 0–1, with legitimate negative or above-one samples retained); this downloader makes no scaling conversion and does not clip. The original prototype also exported the Earth Engine bands without an explicit scale conversion. The exact values returned by the live Earth Engine HLS endpoint have not yet been independently verified in this environment; perform a live sample comparison against the provider documentation and an exported scene before enabling any conversion. The downstream preprocessor expects physical values and applies its existing pretrained mean/std normalization divided by 10000. `valid` is binary and follows Fmask bits 0–4 plus all six spectral data masks, with `unmask(0, False)` so outside-footprint cells are invalid. TIFFs are normalized to explicit seven-band MINISBLACK metadata without altering pixel values. The validator checks count/order, CRS, transform/bounds, dimensions, finite valid spectral values, binary mask, and nodata (`-9999` in all six spectral bands where valid is zero); it computes actual context and parcel coverage and checks both against discovery estimates and the configured minimum thresholds. Quality checks run before atomic publication (2 percentage-point comparison tolerance by default).

Downloads use connect/read timeouts, bounded HTTP retries for transient failures and interrupted streams, do not retry permanent client errors, enforce a 64 MiB default response limit, use short atomic staging filenames, close internally-created HTTP sessions and clean staging files on failure. Output directories must be empty. Reports contain stable error codes and never return signed URLs, credentials or absolute paths. Failed target downloads remain failures; an earlier scene is not substituted and the existing analysis entry point rejects metadata that authorizes no target. Dataset execution status is `complete` only when all selected acquisitions download, the requested target is present, reference requirements are met, and discovery was not truncated; otherwise successful partial data are retained with `partial` status. Scientific usability for change detection and temporal anomaly analysis is reported separately.

Before any provider initialization, the downloader validates the stored geometry and reconstructs the expected `SpatialGrid`. It compares CRS semantically, identifiers and discrete grid dimensions exactly, resolution within `1e-9 m`, affine coefficients within `1e-7 m`, and projected bounds within `1e-6 m`; it rejects mismatches instead of repairing the report.

The legacy `acquire` signature is retained but now delegates through shared discovery and download logic. This replaces the former duplicate grid, selection, quality and download path. Tests can inject an EE-like object and HTTP client; `python -m pytest -q --basetemp=/tmp/prithvi-pytest tests` runs without network or credentials.

## AGRI-001 regression

Run the offline regression using the existing `qatra-prithvi:latest` image, bind mounting this service and the external `model/data_agri_001` dataset. The expected reference is 20 dates ending 2026-12-13, 19 historical references, 99.308434% shared valid coverage, 194 valid patches, embedding cube `(20,14,14,192)`, one Prithvi anomaly, zero NDVI anomalies, one NDMI anomaly, zero overlap, Prithvi max z-score 5.259023. Compare raster pixel arrays, geotransform, CRS and NoData masks with `results_agri_001_full`; do not tune thresholds to match.

### Confirmed validation

Manual Docker validation completed with all 11 pytest tests passing. AGRI-001 completed with `status=complete`, maturity `experimental`, target 2026-12-13, 20 acquisitions and 19 historical references. Shared valid coverage was 99.30843431122449%; 194/196 patches were valid and the embedding cube was `(20,14,14,192)`. The change score was 0.08138033747673035 and maximum Prithvi robust z-score was 5.2590227127075195. Prithvi/NDVI/NDMI/common anomaly counts were 1/0/1/0. Evidence identified patches (5,5) and (6,8). The automatic comparator passed: all four inspected rasters matched values, CRS, affine transform, dimensions and masks; all eight compared numerical metrics, dates and Prithvi coordinates matched.

PowerShell test command (from repository root):

```powershell
$service = (Resolve-Path .\services\prithvi).Path
@'
import pytest
raise SystemExit(pytest.main(["-q", "--basetemp=/tmp/prithvi-pytest", "/app/tests"]))
'@ | docker run --rm --network none -i -v "${service}:/app:ro" -v "qatra-prithvi-cache:/root/.cache/huggingface:ro" -e HF_HUB_OFFLINE=1 --entrypoint python qatra-prithvi-api-test:latest -
```

The comparator can be run against mounted reference and current output directories:

```powershell
$reference = 'C:\Users\siham\ENIAD\s9\qatra\model\results_agri_001_full'
$current = 'C:\Users\siham\ENIAD\s9\qatra\model\results_integration_regression'
docker run --rm --network none -i -v "${service}:/app:ro" -v "qatra-prithvi-cache:/root/.cache/huggingface:ro" -v "${reference}:/reference:ro" -v "${current}:/current:ro" -e HF_HUB_OFFLINE=1 --entrypoint python qatra-prithvi-api-test:latest /app/tests/compare_regression.py /reference /current
```

### Limitations and follow-up

- This is experimental analysis, not a validated agronomic diagnosis; there is no ground-truth validation.
- 480 m patch resolution describes surrounding context, not parcel-level conditions.
- Temporal and location embeddings are not currently supplied to the model.
- Anomaly evidence must not directly trigger irrigation recommendations.
- GeoTIFF warnings about Photometric interpretation and ExtraSamples remain for Phase 1B metadata cleanup; they were not suppressed and did not affect the confirmed grid/value/mask comparisons.

## Phase 1C.1 service foundation

The FastAPI process uses a lifespan manager to load one pretrained `Prithvi-EO-2.0-tiny-TL` feature extractor during startup. The asynchronous job worker reuses that extractor; it does not construct another neural model per request. Startup failure leaves the process live for health checks while readiness reports `failed` and analysis/model-info routes remain unavailable. Shutdown moves the service to `stopping` and releases its model reference. The `qatra.prithvi` namespace emits JSON structured lifecycle events, model name, device, load duration and safe failure type directly to stderr; it does not reconfigure root or Uvicorn loggers.

Endpoints:

```text
GET /health          -> {"status":"ok","service":"prithvi","experimental":true}
GET /ready           -> {"status":"ready","ready":true} (503 with ready=false otherwise)
GET /v1/model/info   -> model metadata (503 until ready)
```

Example model information:

```json
{
  "model_name": "Prithvi-EO-2.0-tiny-TL",
  "model_version": "Tiny-TL pretrained",
  "pretrained": true,
  "device": "cpu",
  "expected_spectral_bands": ["B2", "B3", "B4", "B8A", "B11", "B12"],
  "input_dimensions": [224, 224],
  "source_resolution_m": 30.0,
  "patch_size_pixels": 16,
  "patch_resolution_m": 480.0,
  "embedding_dimension": 192,
  "scientific_maturity": "experimental",
  "analysis_scope": "surrounding_context"
}
```

Environment configuration is validated before app routes are registered: `PRITHVI_DATA_ROOT` (default `/data`), `PRITHVI_MODEL_CONFIG` (default service config; legacy `PRITHVI_CONFIG` remains supported), `PRITHVI_ANALYSIS_CONFIG` (default service config), `PRITHVI_DEVICE` (default `cpu`; `cuda`/`cuda:N` are accepted), `PRITHVI_CPU_THREADS` (default `2`, range 1–64), `PRITHVI_ENABLE_DOCS` (default `false`, accepts only `true` or `false`), `PRITHVI_LOG_LEVEL` (default `INFO`; `DEBUG`, `INFO`, `WARNING`, `ERROR` and `CRITICAL` are accepted), `PRITHVI_MAX_PENDING_JOBS` (default `3`, range 1–100) and `PRITHVI_JOB_SHUTDOWN_TIMEOUT_SECONDS` (default `5`, range 0.1–60). Invalid settings keep the app importable with docs disabled and cause startup readiness to report failure. The analysis config and scientific parameters are loaded without altering thresholds. No package was added to production requirements; HTTPX and pytest are isolated in `requirements-test.txt`.

Historical local Python validation command (not the current container validation path):

```powershell
python -m pytest -q --basetemp=/tmp/prithvi-pytest tests
```

Historical image validation used `qatra-prithvi-api:latest`; the current test workflow uses `qatra-prithvi-api-test:latest`. Verified runtime versions are listed in the Phase 1C.4 section below. The historical build commands were:

```powershell
$service = (Resolve-Path .\services\prithvi).Path
Push-Location $service
docker build -t qatra-prithvi-api:latest -f Dockerfile .
docker build -t qatra-prithvi-api-test:latest -f Dockerfile.test .
Pop-Location
```

Historical offline test invocation in the API image (superseded by the dedicated test-image command below):

```powershell
$service = (Resolve-Path .\services\prithvi).Path
docker run --rm -i -v "${service}:/app:ro" -v "qatra-prithvi-cache:/root/.cache/huggingface" --entrypoint python qatra-prithvi-api:latest -m pytest -q -p no:cacheprovider --basetemp=/tmp/prithvi-pytest /app/tests
```

For a real API smoke test, use the pre-existing model cache and `HF_HUB_OFFLINE=1` so startup fails rather than fetching weights if the cache is incomplete. Swagger and application logs can be enabled with `PRITHVI_ENABLE_DOCS=true` and `PRITHVI_LOG_LEVEL=INFO`:

```powershell
$service = (Resolve-Path .\services\prithvi).Path
docker run --rm -p 127.0.0.1:8090:8090 -v "${service}:/app:ro" -v "qatra-prithvi-cache:/root/.cache/huggingface" -v "qatra-prithvi-data:/data" -e HF_HUB_OFFLINE=1 -e PRITHVI_DATA_ROOT=/data -e PRITHVI_ENABLE_DOCS=true -e PRITHVI_LOG_LEVEL=INFO --entrypoint uvicorn qatra-prithvi-api:latest app.main:app --host 0.0.0.0 --port 8090 --workers 1
```

Then query `/health`, `/ready`, `/v1/model/info`, `/docs`, `/redoc` and `/openapi.json` on `http://127.0.0.1:8090`. With documentation disabled, the last three paths return 404.

Model metadata describes an experimental context analysis. A 480 m patch summarizes surrounding landscape, not a parcel diagnosis; it is not a validated indicator of irrigation demand, water stress, or causal crop condition.

## Phase 1C.2 asynchronous analysis jobs

`POST /internal/v1/analyses` accepts the existing `AnalysisRequest` fields and validates the plot ID, WGS84 geometry, date order, coverage thresholds and acquisition limit before queue admission. It returns `202 Accepted`; `GET /internal/v1/analyses/{analysis_id}` returns the technical job state. No progress percentage is reported. The supported stages reflect actual boundaries: `queued`, `acquiring`, `analyzing`, then a terminal stage. Technical `completed` is separate from the scientific report status (`complete`, `partial` or `unavailable`).

Example submission body:

```json
{
  "plot_id": "MA-001",
  "geometry": {"type": "Polygon", "coordinates": [[[-5.98, 34.27], [-5.975, 34.27], [-5.975, 34.275], [-5.98, 34.275], [-5.98, 34.27]]]},
  "start_date": "2026-10-01",
  "end_date": "2026-12-19",
  "min_parcel_valid_pct": 90,
  "min_context_valid_pct": 90,
  "max_acquisitions": 20
}
```

Submission response:

```json
{
  "analysis_id": "59ad5e2f-313d-46a8-a686-785521ff6ac0",
  "technical_status": "queued",
  "status_url": "/internal/v1/analyses/59ad5e2f-313d-46a8-a686-785521ff6ac0"
}
```

Status response (abbreviated):

```json
{
  "analysis_id": "59ad5e2f-313d-46a8-a686-785521ff6ac0",
  "plot_id": "MA-001",
  "technical_status": "completed",
  "current_stage": "completed",
  "created_at": "2026-12-19T10:00:00Z",
  "started_at": "2026-12-19T10:00:01Z",
  "finished_at": "2026-12-19T10:00:05Z",
  "execution_duration_seconds": 4.0,
  "safe_error_code": null,
  "scientific_report_status": "partial",
  "missing_data_reasons": [],
  "provider_search_truncated": false,
  "acquisition_selection_truncated": false
}
```

One in-process worker executes acquisition and analysis serially, reusing the lifespan-loaded model. Blocking Earth Engine, raster and PyTorch functions run in a worker thread, leaving the ASGI event loop available for health and status requests. The pending queue is bounded by `PRITHVI_MAX_PENDING_JOBS` (default `3`, allowed 1–100); active work is not counted as pending. A full pending queue returns HTTP 429. Invalid requests return 422; unknown/malformed IDs return 404; submissions while model/service is unavailable or stopping return 503.

Jobs are stored under `PRITHVI_DATA_ROOT/analyses/<server-generated-UUID>/` with atomic `job.json` state and isolated `input/` and `output/` folders. Clients cannot supply filesystem paths. On restart, persisted queued or running jobs are marked `interrupted` with `service_restarted`; completed and failed records remain readable, and interrupted jobs are never automatically rerun. `PRITHVI_JOB_SHUTDOWN_TIMEOUT_SECONDS` defaults to 5 seconds (validated range 0.1–60). Shutdown stops admission, marks pending jobs interrupted and waits up to that interval. Python cannot forcibly terminate a blocked Earth Engine or PyTorch thread; an active operation may continue in its thread after being marked interrupted until the operation returns. Phase 1C.3 provides report and allowlisted artifact retrieval for completed jobs.

The legacy `POST /internal/v1/analysis` route is retired and returns HTTP 410; current jobs use the asynchronous submit-and-poll endpoint.

Job lifecycle tests use injected fake acquisition and pipeline functions and do not access Earth Engine or pretrained weights. From the service directory, run:

```powershell
python -m pytest -q -p no:cacheprovider --basetemp="$env:TEMP\prithvi-pytest" tests
```

For the dedicated test image, from the repository root (mount only tests; application code is from the image):

```powershell
$tests = (Resolve-Path .\services\prithvi\tests).Path
docker run --rm --network none -i -v "${tests}:/app/tests:ro" -v "qatra-prithvi-cache:/root/.cache/huggingface:ro" -e HF_HUB_OFFLINE=1 -e PYTHONPATH=/app --entrypoint python qatra-prithvi-api-test:latest -m pytest -q -p no:cacheprovider --basetemp=/tmp/prithvi-pytest /app/tests
```

### Phase 1C.2 reliability guarantees

Job-state changes are serialized per analysis ID. A candidate state is atomically written before it becomes visible to status requests; terminal states (`completed`, `failed`, `interrupted`) cannot be replaced. State writes retry transient failures up to three attempts. Persistent storage failure disables queue admission and makes readiness return HTTP 503. The worker also disables readiness if it exits unexpectedly. Exception details are not returned or logged.

Shutdown persists interruption before allowing late acquisition or inference results to be considered. After a thread returns, output from an interrupted job is removed from its UUID-scoped output directory. Python threads cannot be forcibly cancelled: a blocked provider or inference call can continue consuming resources after the graceful wait expires, although its result is not published as successful. A process crash during an atomic write may leave the last durable nonterminal state; startup recovery marks queued/running records interrupted and never reruns them.

The production job adapter loads the configured analysis JSON and passes that configuration, with validated request-level parcel/context coverage and acquisition-count overrides, to `prepare_hls_dataset()`. `run_analysis()` receives the same configured analysis file. The legacy `acquire()` entry point remains available to existing callers. Provider-search or acquisition-selection truncation is copied into job status and, if the analysis runner reports complete, the generated report is updated to `partial` with the corresponding reasons before the job is marked completed.

## Phase 1C.3 report and artifact retrieval

Result retrieval is available only after a job's technical status is `completed`. The canonical API identifier is the server-generated job UUID. The scientific pipeline still generates its own identifier for standalone callers; job execution preserves it as `pipeline_analysis_id` and writes the job UUID as report `analysis_id`. The job UUID, report UUID and artifact URLs therefore refer to one job while retaining pipeline provenance.

### Endpoints

- `GET /internal/v1/analyses/{analysis_id}/report` returns a typed scientific report, including acquisition dates and quality, spatial/model metadata, scientific component results, missing-data reasons, limitations, truncation flags and an allowlisted artifact manifest.
- `GET /internal/v1/analyses/{analysis_id}/artifacts` returns the published artifact catalog.
- `GET /internal/v1/analyses/{analysis_id}/artifacts/{artifact_id}` streams one allowlisted file. The response includes a safe attachment filename, media type and `X-Content-Type-Options: nosniff`.

Example catalog:

```json
{
  "analysis_id": "59ad5e2f-313d-46a8-a686-785521ff6ac0",
  "artifacts": [
    {
      "artifact_id": "change_map",
      "display_name": "Prithvi change map",
      "artifact_type": "change_map",
      "media_type": "image/tiff",
      "size_bytes": 16384,
      "retrieval_url": "/internal/v1/analyses/59ad5e2f-313d-46a8-a686-785521ff6ac0/artifacts/change_map"
    }
  ]
}
```

HTTP semantics: `404` for unknown/malformed job IDs or unknown/unlisted artifact IDs; `409` while queued/running and for failed/interrupted jobs; `500` for missing expected reports, corrupt reports, report/job identity or status mismatch, and invalid/missing manifest files. A technically completed job with scientific status `unavailable` and an explicit `no_scenes_found` or `no_eligible_scenes` reason gets a typed unavailable report with null dates, empty measurements/collections, preserved reasons and limitations. No inference or measurements are invented. An unavailable result catalog is empty.

### Publication and allowlist

The pipeline's `artifact_manifest` is the source of truth. Retrieval verifies each manifest entry, byte size, path confinement, regular-file status, and the readability of supported GeoTIFF/PNG/JSON artifacts. Files merely present in the output directory are never published. Stable IDs are mapped to fixed relative paths; clients cannot provide file paths. Symlinks, traversal, absolute paths, cross-job references, empty files and corrupt supported formats are rejected. The job output allowlist is:

- GeoTIFF: `change/prithvi_change_map.tif`, `change/patch_valid_coverage.tif`, `anomaly/anomaly_zscore.tif`, `anomaly/anomaly_mask.tif`, `anomaly/anomaly_quality_class.tif`, `anomaly/patch_valid_coverage.tif`, `anomaly/neighborhood_quality.tif`, `comparison/ndvi_anomaly_zscore.tif`, `comparison/ndmi_anomaly_zscore.tif`, `comparison/anomaly_comparison.tif`.
- PNG: `advanced_satellite_analysis.png`.
- JSON evidence: `explanation/anomaly_explanation.json`.

Embeddings, downloaded HLS inputs, configuration, model files, internal reports and unlisted files are not artifact downloads. The report endpoint filters its returned manifest to the same allowlist. A complete or partial technical job requires a valid persisted `report.json`; a missing expected report fails the job safely. A report-less unavailable completion is allowed only for explicit acquisition outcomes `no_scenes_found` or `no_eligible_scenes`. A report is finalized with canonical identity and acquisition truncation metadata before the job's durable completed transition. If acquisition truncation makes an otherwise complete report partial, both report status fields and the persisted job scientific status are set to `partial`.

A missing report is synthesized only for completed unavailable jobs whose persisted missing-data reasons explicitly identify no scenes or no eligible scenes. Other missing or malformed reports return `500`. Failed, interrupted, queued and running jobs cannot publish even if files remain on disk. Restart recovery retains completed job state and outputs; queued/running jobs become interrupted and remain inaccessible.

### Security boundary and limitations

This service remains an internal microservice and must not be exposed publicly. UUIDs are identifiers, not authentication or authorization. The service does not establish plot ownership. The Qatra backend must enforce user authorization and plot ownership when it is integrated in Phase 2. The current local queue and job index assume one service process and a trusted data volume. Manifest/path checks protect against client-controlled traversal and symlinks; they do not defend against a hostile local actor concurrently rewriting the trusted volume between validation and file streaming.

Some HTTP clients canonicalize literal dot segments before sending a request. For example, a URL ending in `/artifacts/..` is normalized to the job-status URL and can legitimately return the JSON job record with HTTP 200; it does not reach artifact retrieval. Encoded and double-encoded traversal inputs are tested against the ASGI path/raw-path values and must never return an artifact.

Report/artifact access is read-only and does not rerun inference. Large files are streamed. Physical cancellation of a blocked Earth Engine/PyTorch worker thread is not guaranteed; interrupted jobs remain unpublished and late output is removed when the thread returns.

Historical Phase 1C.3 offline validation command (superseded by the current tests-only mount below):

```powershell
$service = (Resolve-Path .\services\prithvi).Path
docker run --rm --network none -i -v "${service}:/app:ro" -v "qatra-prithvi-cache:/root/.cache/huggingface:ro" -e HF_HUB_OFFLINE=1 -e PYTHONPATH=/app --entrypoint python qatra-prithvi-api-test:latest -m pytest -q -p no:cacheprovider --basetemp=/tmp/prithvi-pytest /app/tests
```
# Optional Qatra Compose service (Phase 1C.4)

Prithvi is an experimental internal service on port `8090`. It joins the default network created by the existing Qatra Compose project, so Qatra containers can address it as `http://prithvi:8090`. It has no host port and no dependency from `api`, `web`, or `worker`. Enable it only with the `prithvi` profile. Existing Postgres and Redis definitions and volumes are untouched. The service has no authentication; the Qatra backend must enforce authorization before any Phase 2 integration.

## Phase 1C.4 Docker build and Compose operation

The final Phase 1C.5.8 validation summary and detailed measured results are in [docs/VALIDATION_REPORT.md](docs/VALIDATION_REPORT.md). It records the baked-image test run, two real HTTP analyses, raster reproducibility comparison, HTTP/persistence checks, resource measurements, and remaining risks.

The internal Qatra backend client, its feature gate, lifecycle, independent test results, artifact streaming contract, and remaining Phase 2 integration work are documented in [docs/BACKEND_INTEGRATION.md](docs/BACKEND_INTEGRATION.md). This backend integration report is separate from the scientific validation report.

### Dependency and image layers

The production dependency ownership is explicit: `requirements-model.txt` owns the CPU scientific stack (PyTorch, Torchvision, TerraTorch, NumPy, SciPy, Rasterio, Hugging Face Hub, timm, Lightning, Matplotlib and Pillow); `requirements.txt` owns FastAPI, Uvicorn, Pydantic, Earth Engine, requests, Shapely and pyproj; `requirements-test.txt` owns only HTTPX and pytest. `cpu-constraints.txt` constrains later pip resolution to `torch==2.16.0+cpu` and `torchvision==0.29.2+cpu`. Each layer runs `pip check`. The model build also imports the scientific stack, checks the measured versions, and asserts `torch.version.cuda is None` and CUDA unavailable without loading weights. No `transformers` dependency is added.

Direct dependency pins do not make these images fully reproducible: transitive packages remain unlocked, Debian packages can change, and base image tags are mutable. Stronger reproducibility would require a complete transitive lock with hashes and immutable base-image digests (and pinned OS repository snapshots).

### PATH A: reuse the existing model image

This low-disk compatibility path was validated manually. `qatra-prithvi:latest` reported Python 3.11.18 on Debian 13.8 Trixie; all 11 expected scientific dependency versions matched, PyTorch and Torchvision were CPU-only, and `pip check` passed. The existing image was tagged as `qatra-prithvi-model:latest`; tagging reused its image layers.

```powershell
docker image inspect qatra-prithvi:latest --format '{{.Id}} {{.Os}}/{{.Architecture}}'
if ($LASTEXITCODE -ne 0) { throw 'Existing model image inspection failed; do not tag it.' }
docker run --rm --entrypoint python qatra-prithvi:latest -c "import importlib.metadata as m, sys, torch, torchvision; expected={'torch':'2.16.0+cpu','torchvision':'0.29.2+cpu','terratorch':'1.2.11','numpy':'2.4.6','scipy':'1.17.1','rasterio':'1.4.4','huggingface-hub':'2.8.0','timm':'1.0.32','lightning':'2.6.6','matplotlib':'3.11.2','pillow':'13.0.0'}; actual={k:m.version(k) for k in expected}; print(actual); assert sys.version_info[:2]==(3,11) and actual==expected and torch.version.cuda is None and not torch.cuda.is_available()"
if ($LASTEXITCODE -ne 0) { throw 'Scientific runtime mismatch; do not tag the model image.' }
docker run --rm --entrypoint python qatra-prithvi:latest -m pip check
if ($LASTEXITCODE -ne 0) { throw 'pip check failed; do not tag the model image.' }
docker run --rm --entrypoint sh qatra-prithvi:latest -c "dpkg-query -W libgomp1 libgl1 libglib2.0-0t64 git"
if ($LASTEXITCODE -ne 0) { throw 'Required Debian runtime package missing; do not tag the model image.' }
docker tag qatra-prithvi:latest qatra-prithvi-model:latest
```

Tagging adds another name for the same image layers; it does not duplicate them. Before replacing the previously validated API tag, preserve it separately:

```powershell
docker tag qatra-prithvi-api:latest qatra-prithvi-api:phase-1c3-validated
```

The API image build completed in 104.4 seconds (exit code 0), and the dedicated test image build completed in 10.5 seconds (exit code 0). All 18 checked API/scientific dependency versions matched. Application source and configuration are baked into the API image. Before replacing the validated API tag, it was preserved as `qatra-prithvi-api:phase-1c3-validated`.

The validated build commands, from the repository root, were:

```powershell
$service = (Resolve-Path .\services\prithvi).Path
Push-Location $service
docker build -t qatra-prithvi-api:latest -f Dockerfile .
docker build -t qatra-prithvi-api-test:latest -f Dockerfile.test .
Pop-Location
```

The offline regression suite passed: 156 passed, zero failures, 40 existing affine `PendingDeprecationWarning`s, 25.32 seconds, exit code 0. Networking was disabled; only the tests directory was mounted from the host, and application code was loaded from the built test image. PATH A validates API/test layering against the reused local model image. It does not validate clean `Dockerfile.model` reproducibility.

### PATH B: clean model-layer build

The complete clean build procedure is to build `Dockerfile.model`, then the API image, then the test image. Defer this path until the host has sufficient free disk for the large scientific dependencies and intermediate image layers. Do not remove existing images, model caches, analysis data, or database volumes to make room. From the repository root:

```powershell
$service = (Resolve-Path .\services\prithvi).Path
Push-Location $service
docker build -t qatra-prithvi-model:latest -f Dockerfile.model .
docker build -t qatra-prithvi-api:latest -f Dockerfile .
docker build -t qatra-prithvi-api-test:latest -f Dockerfile.test .
Pop-Location
```

### Compose configuration and targeted startup

Use all four existing Compose files and preserve the local project name/network. `docker-compose.local.yml` defines `qatra-satellite-week5`, which attaches to `qatra-satellite-week5_default`. Validate merged Compose configuration without exposing interpolated values using:

```powershell
$compose = @("-f", "docker-compose.yml", "-f", "docker-compose.local.yml", "-f", "docker-compose.gee.yml", "-f", "docker-compose.prithvi.yml")
docker compose @compose config --quiet
```

Merged configuration validation passed. Prithvi remains disabled by default and starts only with the optional `prithvi` profile. Runtime validation confirmed the container became healthy; `/health`, `/ready`, and `/v1/model/info` each returned HTTP 200 and were reachable from the Qatra backend at internal DNS hostname `prithvi`, URL `http://prithvi:8090`. No host port was published. Earth Engine credentials were mounted read-only, and persistent data and model-cache volumes were mounted. The container had a 4 GiB memory limit and 4 CPU limit; the measured idle snapshot was 644.4 MiB and 0.12% CPU.

After explicitly building the API image, start only Prithvi; this does not build or recreate Qatra services:

```powershell
docker compose @compose --profile prithvi up -d --no-build --no-deps prithvi
docker compose @compose ps prithvi
docker compose @compose logs -f prithvi
docker compose @compose exec prithvi python -c "import urllib.request; print(urllib.request.urlopen('http://127.0.0.1:8090/health').read().decode()); print(urllib.request.urlopen('http://127.0.0.1:8090/ready').read().decode())"
docker compose @compose stop prithvi
docker compose @compose start prithvi
```

Compose declares existing external volumes `qatra-prithvi-data` and `qatra-prithvi-cache` by exact names. `/data` stores analyses and `/root/.cache/huggingface` stores model weights. Do not remove or migrate either volume. Set `GEE_PROJECT_ID=qatra-satellite-research`; the read-only credential mount defaults to `./backend/artifacts/earthengine` and can be configured with `GEE_EARTHENGINE_CREDENTIALS_DIR`. Missing credentials cause acquisition failure when requested, but do not trigger interactive startup authentication. `/ready` makes no Earth Engine requests.

`HF_HUB_OFFLINE=0` allows first startup to initialize an empty cache online. Set `HF_HUB_OFFLINE=1` only after model weights are cached. Swagger/OpenAPI remain disabled by default. The service has no host port; a separate local override may bind `127.0.0.1:8090:8090` for debugging.

The initial resource defaults are 4 CPUs and 4 GiB (`PRITHVI_CPUS`, `PRITHVI_MEMORY_LIMIT`), configurable to host capacity. The 4 GiB memory setting is not a validated maximum inference requirement. `PRITHVI_CPU_THREADS=2`, `PRITHVI_MAX_PENDING_JOBS=3`, and `PRITHVI_JOB_SHUTDOWN_TIMEOUT_SECONDS=5` match the application defaults. Compose allows 75 seconds for shutdown. Restart policy `unless-stopped` restarts after host/daemon recovery; nonterminal jobs become interrupted and are not automatically retried. Avoid `down -v`.

For the current offline test procedure, use the dedicated test image, `--network none`, the existing cache mounted read-only, only the tests directory mounted read-only, offline Hugging Face mode, `PYTHONPATH=/app`, and disabled pytest cache. Application code comes from the built image:

```powershell
$tests = (Resolve-Path .\services\prithvi\tests).Path
docker run --rm --network none -i -v "${tests}:/app/tests:ro" -v "qatra-prithvi-cache:/root/.cache/huggingface:ro" -e HF_HUB_OFFLINE=1 -e PYTHONPATH=/app --entrypoint python qatra-prithvi-api-test:latest -m pytest -q -p no:cacheprovider --basetemp=/tmp/prithvi-pytest /app/tests
```

The test suite uses injected fake extractors and does not load pretrained weights or access Earth Engine. Historical validation commands earlier in this README record prior results; use the current image build and test procedures in this section for subsequent checks.

### Runtime persistence check and remaining limits

The Prithvi container was force-recreated successfully and its container ID changed. A test marker in `/data` survived recreation, the model reloaded, and backend-to-Prithvi communication remained functional. The effective `HF_HUB_OFFLINE` value during this persistence test was `0`; strict offline reload was not established by this check. Model load time was approximately 3.164 seconds after recreation. Seven other Docker container identities were preserved (7/7).

### Separate strict offline backbone loading test

A separate test successfully loaded the pretrained backbone from the existing Hugging Face cache using `qatra-prithvi-api:latest`, `--network none`, and `qatra-prithvi-cache:/root/.cache/huggingface:ro`. It set `HF_HUB_OFFLINE=1`, `OMP_NUM_THREADS=2`, `MKL_NUM_THREADS=2`, and `torch.set_num_threads(2)`, then loaded `prithvi_eo_v2_tiny_tl` with `pretrained=True` and evaluation mode. Output:

```text
Model loaded successfully
Parameters: 5634050
Device: cpu
Load time: 0.649
OFFLINE MODEL LOADING: PASS
```

Loading pretrained weights from this existing cache did not require Hugging Face connectivity. This experiment tested backbone loading only; it did not test the complete FastAPI lifecycle offline, change the running Compose service configuration, or test HLS acquisition offline. Dynamic NASA HLS acquisition still requires Google Earth Engine connectivity. The 0.649 second load time is a single measurement, not a performance guarantee.

- The clean `Dockerfile.model` build (PATH B) remains unverified. PATH A does not establish full clean-build reproducibility.
- Host free disk space decreased from 17.09 GB to 14.27 GB during the validated work.
- Peak memory was measured as a cumulative container-lifetime value; an isolated per-job peak is not available.
- Persistence of the two real completed HTTP jobs was verified across container recreation.
- Real acquisition through the HTTP job API was exercised, but broader Earth Engine and scene/date validation remains future work.
- Backend authentication and ownership enforcement remain pending Phase 2.
- Scientific maturity remains experimental.

Future work remains outside this phase: Phase 2 adds authenticated backend integration and plot-level authorization; Phase 3 covers frontend/cartographic visualization; Phase 4 covers XAI and Ask AI integration; Phase 5 covers scientific and agronomic validation. Visualization ideas include parcel boundaries, a scale bar, north arrow, explicit NoData legend, consistent RGB stretching, and interactive patch inspection. Classical NDVI/NDMI processing remains unchanged.
