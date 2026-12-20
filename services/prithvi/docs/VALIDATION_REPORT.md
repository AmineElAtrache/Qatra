# Prithvi Microservice Validation Report

**Validation scope:** Phase 1C.5.8 documentation of the final Prithvi runtime validation on `seat/satellite-final-prithvi` at `f7b98b9`.

**Status:** the microservice and real HTTP validation completed. This report records supplied measured results; no tests, Docker commands, image builds, satellite analyses, or Earth Engine calls were run while preparing this documentation.

## Executive summary

The experimental Prithvi service ran as an independent FastAPI container on the existing Qatra Compose network. It remained internal at `http://prithvi:8090`, with no published host port. Both real HTTP analyses completed technically and returned scientific reports (one complete and one partial due to acquisition selection truncation). The offline baked-image regression suite passed 156 tests. HTTP contract, artifact integrity, persistence, and numerical comparison checks passed as detailed below.

PATH A reused an existing compatible scientific model image and validated API/test image builds. It does not validate a clean build of `Dockerfile.model`, full clean-build reproducibility, or a universal numerical guarantee.

## Architecture

- Independent experimental FastAPI microservice using the pretrained **Prithvi-EO-2.0-tiny-TL** backbone.
- CPU inference; measured model parameter count: **5,634,050**.
- Dynamic NASA HLS S30 acquisition through Google Earth Engine.
- Six model input bands: B2, B3, B4, B8A, B11, and B12, plus a seventh binary validity-mask band used for data quality.
- Input grid: 224 × 224 pixels at 30 m, covering 6.72 × 6.72 km.
- Model patch dimensions: 16 × 16 input pixels, corresponding to an effective 480 m patch resolution; output grid is 14 × 14 patches with 192-dimensional embeddings.
- Inference is single-frame. Temporal history is used in downstream comparison and anomaly calculations; temporal and location coordinates are not supplied as model conditioning.
- Asynchronous job submission uses a bounded in-process queue and persistent storage. Technical execution status is separate from scientific report status.
- Report publication validates report identity and the artifact manifest. Retrieval uses a fixed allowlist and path, size, regular-file, and supported-format checks.
- Optional Docker Compose `prithvi` profile, one Uvicorn worker, no published host port, persistent `/data` and Hugging Face cache volumes.

The 480 m patches summarize surrounding context. They are **not parcel-level measurements** and do not establish the condition of an individual field or crop.

## Automated test validation

The latest validated baked Docker test image reported:

| Result | Measurement |
|---|---:|
| Tests passed | 156 |
| Failures | 0 |
| Warnings | 40 |
| Duration | 25.32 seconds |
| Exit code | 0 |

The warnings were Rasterio affine `PendingDeprecationWarning`s. The test run disabled networking, mounted only the tests directory from the host, and loaded application code from the built image. These are previously measured results; no new test run was performed for this report.

## Real HTTP analysis: MA-001

Analysis ID: `4b9d5b55-d150-4277-9aed-ac24e99349bd`

| Metric | Result |
|---|---:|
| Technical status | completed |
| Scientific status | complete |
| Available acquisitions | 16 |
| Selected acquisitions | 10 |
| Historical references | 9 |
| First acquisition | 2026-10-02 |
| Target acquisition | 2026-12-16 |
| Total execution duration | 39.024409 s |
| Shared temporal coverage | 93.30357142857143% |
| Valid anomaly patches | 171/196 |
| Mean change distance | 0.031895846128463745 |
| Maximum change distance | 0.12666523456573486 |
| Maximum Prithvi robust Z-score | 11.998364448547363 |
| Prithvi / NDVI / NDMI anomalies | 4 / 51 / 19 |
| Classical union | 67 |
| Common / Prithvi-only / classical-only anomalies | 1 / 3 / 66 |
| No detected anomaly | 101 |
| XAI evidence records | 70 |
| Published artifacts | 12 |
| Final input GeoTIFF validation | 10/10 PASS |

## Real HTTP analysis: AGRI-001

Analysis ID: `998b8ca4-19eb-4332-a141-9bd72e9ede20`

| Metric | Result |
|---|---:|
| Technical status | completed |
| Scientific status | partial |
| Partial reason | `acquisition_selection_truncated` |
| Selected acquisitions / historical references | 20 / 19 |
| First acquisition / target acquisition | 2026-10-14 / 2026-12-16 |
| HTTP job execution duration | 71.387697 s |
| Previous independent acquisition and analysis duration | 74.47 s |
| Shared temporal coverage | 99.30843431122449% |
| Valid anomaly patches | 194/196 |
| Mean / maximum change distance | approximately 0.075687230 / approximately 0.245254219 |
| Maximum Prithvi robust Z-score | 6.725693225860596 |
| Prithvi / NDVI / NDMI anomalies | 1 / 0 / 5 |
| Common / Prithvi-only / classical-only anomalies | 1 / 0 / 4 |
| No detected anomaly | 189 |
| XAI evidence records | 5 |
| Published artifacts | 12 |
| Final input GeoTIFF validation | 20/20 PASS |

The common anomaly is at zero-based patch coordinates **(5, 5)**. Scores: Prithvi 6.725693225860596, NDVI -0.15995588898658752, and NDMI 6.355005741119385. Valid pixel coverage and neighborhood quality were both 100%.

This observation is not confirmation of water stress, irrigation demand, or crop disease. Anomaly evidence is not causal attribution, and anomaly scores are not calibrated confidence.

## Numerical reproducibility comparison

The independent AGRI-001 pipeline and HTTP service used identical scene IDs and chronological order, geometry and spatial grid, SHA-256 hashes for all 20 input GeoTIFFs, and shared validity masks.

The initial strict raster comparison passed 9/10 rasters. The Prithvi Z-score raster exceeded the initial `1e-5` tolerance. Diagnostics found small float32 embedding differences and their amplification during robust normalization:

| Quantity | Maximum absolute difference |
|---|---:|
| Temporal embeddings | 4.76837158203125e-6 |
| Change map | 2.384185791015625e-7 |
| Anomaly distance | 2.980232238769531e-7 |
| Historical reference distance | 2.384185791015625e-7 |
| Historical variability | 3.5762786865234375e-7 |
| Prithvi Z-score | 0.00010898426990024745 |

Prithvi Z-score mean absolute difference was 1.2430277042158101e-5 and RMSE was 1.8604136763453224e-5. The minimum distance to the scientific anomaly threshold was 1.7548723. The exact low-level cause of embedding differences was not isolated; the observations are consistent with floating-point execution variability.

Final empirical comparison criteria and outcome:

| Data | Criterion |
|---|---|
| Embeddings | `atol=1e-5`, `rtol=1e-5` |
| Continuous change and distance rasters | `atol=1e-6`, `rtol=0` |
| Prithvi Z-score | `atol=5e-4`, `rtol=0` |
| Classical Z-scores | `atol=1e-6`, `rtol=0` |
| Validity masks, quality classes, categorical anomaly maps | exact equality |
| Final raster result | **RASTER REPRODUCIBILITY: 13/13 PASS** |

The scientific anomaly threshold remained **3.5**, unchanged. Anomaly classification and coordinates were identical. The Prithvi Z-score tolerance is provisional and empirically validated on this comparison only; it is not a universal numerical guarantee and needs validation across runs and environments.

## HTTP contract, artifact integrity, and persistence

Measured validation results:

- HTTP contract: **22/22 PASS**.
- Invalid-request side effects: none detected.
- Persistent jobs: 2; unexpected jobs: 0.
- Completed jobs recovered after container recreation: **2/2**.
- Report SHA-256 integrity: **2/2**; catalog SHA-256 integrity: **2/2**; artifact SHA-256 integrity: **24/24**.
- Other Docker container identities preserved: **7/7**.
- Final integrity after negative HTTP tests: **PASS**.
- No published host port.

The HTTP checks covered malformed requests, invalid geometry, reversed dates, invalid acquisition counts, unsafe plot IDs, unknown resources, internal artifact access, path traversal, disabled documentation, and the retired synchronous endpoint. These checks do not establish comprehensive security or user-level authorization.

The 22/22 HTTP contract result breaks down by expected status: HTTP 200, **3** tests; HTTP 422, **6**; HTTP 404, **12**; and HTTP 410, **1**. These counts total 22.

On force recreation, the Prithvi container ID changed and a marker in `/data` survived. The two completed HTTP jobs and their hashes were recovered and verified. Backend-to-Prithvi communication remained functional. The effective `HF_HUB_OFFLINE` value during the persistence test was **0**; this check does not establish strict offline model loading.

### Separate strict offline backbone loading test

A separate successful test loaded the pretrained backbone from the existing Hugging Face cache using image `qatra-prithvi-api:latest`, Docker `--network none`, and a read-only mount `qatra-prithvi-cache:/root/.cache/huggingface:ro`. It set `HF_HUB_OFFLINE=1`, `OMP_NUM_THREADS=2`, `MKL_NUM_THREADS=2`, and `torch.set_num_threads(2)`. The backbone was `prithvi_eo_v2_tiny_tl`, loaded with `pretrained=True`, and put in evaluation mode. The observed terminal output was:

```text
Model loaded successfully
Parameters: 5634050
Device: cpu
Load time: 0.649
OFFLINE MODEL LOADING: PASS
```

Loading pretrained weights from the existing cache did not require Hugging Face connectivity. This is evidence for backbone loading only. It does not establish that the complete FastAPI service lifecycle was tested offline, does not change the running Compose service configuration, and does not demonstrate that dynamic HLS acquisition works offline. Google Earth Engine connectivity remains necessary for dynamic HLS acquisition. The 0.649-second measurement is one observed load, not a general performance guarantee.

## Compose and resource validation

- Merged Compose configuration validation passed.
- Prithvi was disabled by default; the optional `prithvi` profile worked.
- Container became healthy. `/health`, `/ready`, and `/v1/model/info` each returned HTTP 200 and were reachable from the Qatra backend.
- Internal DNS hostname and URL: `prithvi`, `http://prithvi:8090`.
- No host port was published.
- Earth Engine credentials were mounted read-only; persistent data and model cache volumes were mounted.
- Memory limit: 4 GiB; CPU limit: 4 CPUs; inference threads: 2.
- One idle snapshot measured 644.4 MiB and 0.12% CPU. After recreation, idle CPU measured 0.25% and memory was 652 MiB.
- Cumulative container-lifetime memory peak: 1126.88 MiB. This is not an isolated per-job peak.
- AGRI-001 memory was 742.8 MiB before execution and 785 MiB after execution.
- Model load was approximately 3.164 seconds after recreation.

The timing comparison is a single observation; it does not establish a general performance improvement.

## Image validation

PATH A reused a compatible existing model image. Measured model-image properties were Python 3.11.18, Debian 13.8 Trixie, all 11 expected scientific dependency versions matched, CPU-only PyTorch and Torchvision, and `pip check` passed. The API image built in 104.4 seconds and the dedicated test image in 10.5 seconds; both exited 0. All 18 checked API/scientific dependency versions matched. Application source and configuration were baked into the image. The previously validated API image was preserved as `qatra-prithvi-api:phase-1c3-validated`.

The clean `Dockerfile.model` build (PATH B) remains unverified. PATH A does not validate clean model-layer reproducibility. Direct dependency pins are not a complete lock: transitive dependencies are not fully locked and base-image tags are mutable. Stronger reproducibility requires a complete transitive lock and immutable base-image digests (plus pinned OS package inputs).

## Limitations and remaining risks

- Scientific maturity is experimental; there is no ground-truth agronomic validation, calibrated anomaly confidence, validated seasonal baseline, or broad generalization evidence.
- Analysis is context-level, not parcel-level. The 480 m patches represent surrounding context. Shared retrospective validity uses the target acquisition as well as historical acquisitions.
- Acquisition selection can truncate the requested candidate set; AGRI-001 returned a partial scientific status for this reason.
- Temporary provider TIFF warnings were observed during acquisition. Final GeoTIFF files were read successfully without these warnings.
- Numerical tolerance needs further validation across runs and environments.
- Job execution is a single-process asynchronous worker with a bounded queue. Distributed queue behavior and horizontal scaling were not validated.
- The service assumes trusted local persistent storage. It has no user-level authentication or plot authorization; backend authorization and ownership enforcement remain Phase 2 work.
- PATH A was validated using an existing compatible model image; clean PATH B has not been independently validated.
- The dependency set is not fully transitively locked and the base image is not pinned by immutable digest.
- The existing Qatra worker was stopped with `Exited (1)`, unrelated to this Prithvi validation.
- A backend clean image rebuild has an unresolved dependency-resolution issue.
- The persistence test used `HF_HUB_OFFLINE=0`; strict offline loading was not validated by that test.
- Peak memory during a real inference job is not isolated from cumulative container lifetime.

## Future phases (not implemented here)

- **Phase 2:** authenticated Qatra backend integration and plot-level authorization.
- **Phase 3:** frontend and interactive cartographic visualization.
- **Phase 4:** XAI and Ask AI integration.
- **Phase 5:** scientific and agronomic validation.

Potential visualization work includes parcel boundaries, a scale bar, north arrow, explicit NoData legend, consistent RGB stretching, and interactive patch inspection. Classical NDVI/NDMI processing remains unchanged.

Prithvi remains experimental and must not be merged without Amine's approval.
