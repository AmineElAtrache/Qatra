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
