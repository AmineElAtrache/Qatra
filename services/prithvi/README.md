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

Shapely and pyproj are declared by the service. The test image's runtime availability was not independently checked in this task; import them to verify before running the offline suite. No Earth Engine authentication or model weights are needed by spatial tests.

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
'@ | docker run --rm -i -v "${service}:/app:ro" -v "qatra-prithvi-cache:/root/.cache" --entrypoint python qatra-prithvi-test:latest -
```

The comparator can be run against mounted reference and current output directories:

```powershell
$reference = 'C:\Users\siham\ENIAD\s9\qatra\model\results_agri_001_full'
$current = 'C:\Users\siham\ENIAD\s9\qatra\model\results_integration_regression'
docker run --rm -i -v "${service}:/app:ro" -v "${reference}:/reference:ro" -v "${current}:/current:ro" --entrypoint python qatra-prithvi-test:latest /app/tests/compare_regression.py /reference /current
```

### Limitations and follow-up

- This is experimental analysis, not a validated agronomic diagnosis; there is no ground-truth validation.
- 480 m patch resolution describes surrounding context, not parcel-level conditions.
- Temporal and location embeddings are not currently supplied to the model.
- Anomaly evidence must not directly trigger irrigation recommendations.
- GeoTIFF warnings about Photometric interpretation and ExtraSamples remain for Phase 1B metadata cleanup; they were not suppressed and did not affect the confirmed grid/value/mask comparisons.
