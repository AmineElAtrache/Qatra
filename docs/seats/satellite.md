# Seat · Satellite

**Branch:** `seat/satellite`

## Owns

- `backend/app/services/satellite_service.py`
- Cloud mask, NDVI, NDWI, valid pixel %, vigor PNG
- Sentinel-1 fallback when optical is too cloudy
- Fixtures under `backend/tests/fixtures/`

## Original MVP checklist

This is retained as historical context. The current live provider is Google
Earth Engine, not a Copernicus Data Space client stub.

1. [x] Compute NDVI / Gao NDWI/NDMI for `MA-001` or return null with a reason
2. [x] If `valid_pixel_pct < 70`, try Sentinel-1 without producing optical indices
3. [x] Write observations with source, date and quality flags
4. [x] Never invent an index when imagery is missing

## Implementation notes

The reusable implementation is in `backend/app/services/satellite_service.py`.
It accepts a parcel GeoJSON polygon, validates it with Shapely, and searches
`COPERNICUS/S2_SR_HARMONIZED` in a configurable date window. SCL classes 0,
1, 2, 3, 8, 9, 10 and 11 (NoData, defective, dark/shadow, cloud, cirrus
and snow/ice) are masked. Valid pixels
are counted only inside the parcel. The quality threshold is 70 percent.

NDVI is `(B08 - B04) / (B08 + B04)`. Since the service uses Gao NDWI, NDWI is
`(B08 - B11) / (B08 + B11)`. Sentinel-2 surface reflectance is explicitly
converted from its 10,000 scale before calculation. If the optical result is
not usable, Sentinel-1 is recorded only when an actual scene is found; it
never supplies NDVI or NDWI.

The current shared contract does not contain `radar_fallback`, quality details,
or an overlay path. These are therefore kept on `SatelliteObservation` and are
not emitted by `to_contract_dict()` until the team approves a contract change.

### Earth Engine configuration

Install the backend requirements, create `.env` from `.env.example`, and set
`GEE_PROJECT_ID` to the Google Cloud project used by Earth Engine. Configure
Application Default Credentials or a service-account JSON path in
`GEE_CREDENTIALS_PATH`. The backend calls `ee.Initialize(project=...)`; it
does not run interactive authentication. Docker must receive the environment
variables and mount the credentials file read-only if a file path is used.

### Offline scene manifest

Set `offline_dir` when calling `fetch_indices`. A manifest is a previously
downloaded/processed scene and must preserve its real acquisition date:

```json
{
  "type": "qatra-satellite-scene",
  "observed_at": "2025-06-01T10:20:00Z",
  "bounds": [-8, 33, -7, 34],
  "ndvi": 0.61,
  "ndwi": 0.18,
  "valid_pixel_pct": 88,
  "vigor_map_path": "artifacts/satellite/ndvi_2025-06-01.png"
}
```

An absent or incomplete manifest returns missing values; it is never treated as
a recent acquisition.

### Existing recommendation integration

The current orchestrator calls `fetch_indices(geojson=parcel, plot_id=plot_id)`
and maps `observation.to_contract_dict()` to the five existing Satellite
fields. The authenticated time-series report is a separate service call and
does not change the shared recommendation contract.

## Contract fields

`ndvi`, `ndwi`, `ndvi_observed_at`, `valid_pixel_pct`, `satellite_source`

## Temporal monitoring seam

`backend/app/services/satellite_service.py` also exposes the Satellite-owned
optical time-series seam without changing the shared contract:

- `fetch_acquisitions(geojson, start_date, end_date, max_acquisitions=None)` returns sorted,
  de-duplicated `SatelliteAcquisition` values with `scene_id`, acquisition
  date, `ndvi`, explicit `ndmi` (the same Gao formula retained as contract
  `ndwi`), valid-pixel percentage, quality, bounds, and sanitized scientific
  quality details. For Earth Engine, a limit selects the most recent scenes
  first, then returns the retained scenes chronologically. `fetch_acquisitions`
  remains uncapped when its limit is omitted. The analysis report defaults to
  `DEFAULT_ANALYSIS_MAX_ACQUISITIONS` (50). Explicit requested scene IDs are
  unioned with the recent set, if they resolve inside the parcel and date
  window; this can make `returned_count` greater than the cap.
- `compare_acquisitions(earlier, later)` returns raw `ndvi_change`,
  `ndmi_change`, and minimum shared valid coverage only for compatible,
  chronological, same-geometry Sentinel-2 observations with `good` quality
  and at least 70% valid pixels. It applies no agronomic thresholds.

Backend can later persist these observations or expose a plot-scoped history
endpoint. Interface can use the returned dates and scene IDs for date
selection and render separate NDVI/NDMI layers. Sentinel-1 is intentionally
not part of this time-series path because it cannot provide optical indices.

The Earth Engine implementation maps one summary feature per image on the
server, combining NDVI, NDMI, valid coverage, date, and scene ID into one
FeatureCollection response. It does not download images or issue separate
regional `getInfo()` calls for each acquisition.

The report adds `acquisition_selection` without removing existing response
fields:

```json
{
  "total_available_count": 92,
  "returned_count": 50,
  "truncated": true,
  "selection_policy": "recent_first_chronological",
  "max_acquisitions": 50,
  "explicitly_requested_scene_ids": []
}
```

When a list is truncated, the report includes the reason
`acquisition_list_truncated` and has `status: "partial"`; it cannot claim a
complete acquisition list or comparison window. Explicit scene IDs are
preserved outside the recent cap when resolvable. A missing explicit scene
adds `requested_scene_not_found_in_geometry_and_date_window` (plus the
legacy earlier/later-specific reason). All returned acquisitions are sorted
chronologically after selection.

Each acquisition has a safe, allowlisted `quality_details` object: SCL mask
and excluded classes, required bands, index definitions, native band
resolutions, requested processing resolution, whether `bestEffort` is in use,
and resampling limitations. `effective_reduction_scale_m` is `null` because
this workflow does not retrieve the effective scale selected by Earth Engine.
Native B4/B8 are 10 m; native B11/SCL are 20 m. Where the requested processing
grid is 10 m, Earth Engine's default nearest-neighbor sampling places B11 and
SCL values on that grid; it does not add 10 m native detail. `bestEffort=True`
may increase the effective scale for reductions. PNG metadata reports a
1024 px maximum visualization dimension; it does not claim a 10 m raster.

`compare_scene_maps(geojson, earlier_scene_id, later_scene_id, plot_id=None)` resolves the
verified Sentinel-2 `PRODUCT_ID` or `system:index` values, aligns both dates
to the later scene's B08 projection at 10 m, intersects both SCL/band masks,
and optionally renders `ndvi_delta` and `ndmi_delta` parcel overlays. Delta
maps use a symmetric `[-1, 1]` scale and diverging palette centered at zero.
The function rejects missing scenes, non-chronological dates, missing bands,
and any individual or shared valid coverage below the existing 70% quality
rule. Backend/Interface can later expose these paths through a reviewed
scene-selection endpoint; no contract fields are added here.

## Reusable analysis report

`build_satellite_analysis_report(geojson, start_date, end_date,
earlier_scene_id=None, later_scene_id=None,
include_spatial_difference=False, generate_overlays=False, client=None,
spatial_client=None, max_acquisitions=50, plot_id=None)` returns a plain,
JSON-serializable dictionary for later Backend integration. It calls
`fetch_acquisitions()` once, reuses those observations for
`compare_acquisitions()`, and calls `compare_scene_maps()` only when spatial
analysis is explicitly enabled and two compatible scenes are available.

When scene IDs are omitted, the earliest and latest acquisitions in the recent
capped set are selected for the temporal summary. Explicit IDs are preserved
even if older than the cap, but must resolve in the requested geometry and
date window. Missing observations are never replaced with estimates. The
analysis window is bounded to 366 days.

The result contains `schema_version`, `status`, plot bounds, date range,
`acquisition_selection`, top-level scientific `quality_details`,
`available_acquisitions`, `temporal_comparison`, optional
`spatial_difference` metadata and overlay paths, `missing_data_reasons`, and a
scientific `limitations` list. A typical shape is:

```json
{
  "schema_version": "satellite-analysis-v1",
  "status": "complete",
  "plot": {"bounds": [-7.5898, 33.5731, -7.5888, 33.574]},
  "date_range": {"start": "2026-01-01", "end": "2026-01-31"},
  "acquisition_selection": {
    "total_available_count": 2,
    "returned_count": 2,
    "truncated": false,
    "selection_policy": "recent_first_chronological",
    "max_acquisitions": 50,
    "explicitly_requested_scene_ids": []
  },
  "available_acquisitions": [],
  "temporal_comparison": {
    "ndvi_change": 0.13,
    "ndmi_change": -0.06,
    "valid_pixel_pct": 88.0
  },
  "spatial_difference": {
    "overlay_paths": {"ndvi_delta": null, "ndmi_delta": null},
    "bounds": [-7.5898, 33.5731, -7.5888, 33.574]
  },
  "missing_data_reasons": [],
  "limitations": ["Spectral indices are indicators, not direct diagnoses."]
}
```

If overlay generation was requested and either spatial delta artifact is
unavailable, the report adds `spatial_overlay_generation_incomplete` and uses
`status: "partial"`; `overlay_paths` stays explicit with null for unavailable
artifacts. A calculation-only report can still be complete when overlay
generation was not requested.

### API request and response contract for Backend

The existing route is `POST /api/v1/plots/{public_id}/satellite-analysis`.
Extend its existing `SatelliteAnalysisRequest` (which forbids extra fields)
with two booleans defaulting to `false`; do not add another analysis route:

```json
{
  "start_date": "2026-10-01",
  "end_date": "2026-12-16",
  "earlier_scene_id": "20261002T110901_20261002T111530_T29SPT",
  "later_scene_id": "20261216T111359_20261216T111441_T29SPT",
  "max_acquisitions": 50,
  "include_spatial_difference": true,
  "generate_overlays": true
}
```

Field types and validation: `start_date` / `end_date` are ISO `date`, the two
scene identifiers are optional strings but must be supplied together and be
distinct, `max_acquisitions` is an integer from 2 to 100 (default 50), and both
new switches are booleans (default false). Keep the existing ordered,
maximum-366-day window validation. The route must call the same
`build_satellite_analysis_report()` with
`plot_id=plot.public_id, **body.model_dump()` after it authorizes the plot and
loads its stored geometry.

Stable report fields are: `status` (`complete | partial | no_data |
unavailable`), `plot.bounds` and overlay `bounds` as
`[west, south, east, north]` numeric arrays; `date_range` as ISO dates;
`acquisition_selection` counts as integers, `truncated` as boolean, policy as
string and requested IDs as strings; acquisition `scene_id`, `observed_at`,
nullable numeric `ndvi` / `ndmi` / `valid_pixel_pct`, `quality`, `bounds`, and
allowlisted `quality_details`; nullable `temporal_comparison`; nullable
`spatial_difference`; and `missing_data_reasons` as string codes. A
`spatial_difference` includes both scene IDs and dates, three valid-pixel
percentages, `quality`, `bounds`, `overlay_paths` keyed by `ndvi_delta` and
`ndmi_delta` with nullable local artifact paths, and scientific `metadata`.
Each `metadata.overlay_metadata[kind]` contains `index_type`, `formula`,
`observed_at`, `bounds`, `palette`, and nullable local `path`.

`overlay_paths` and `metadata.*.path` are service-local filesystem paths, not
public URLs. Backend must authorize the same owner/assigned advisor and serve
only an allowlisted index type from its configured artifact directory. For an
exact artifact lookup, call `find_overlay_path()` with the stored geometry,
trusted `plot.public_id`, date and exact scene ID; for deltas, pass the
`earlier_scene_id + "__" + later_scene_id` pair. Return the bounds/date/scene
metadata alongside a short-lived or authenticated URL (or stream the PNG
directly); never accept a filesystem path from the client. The legacy
`GET /plots/{public_id}/satellite-overlay` remains recommendation-only.

For Interface, show complete spatial status only when its required fields are
present. Render each acquisition's NDVI/NDMI values or an unavailable state
when null; show the actual `observed_at`, `valid_pixel_pct`, and `quality`.
Treat truncation (`acquisition_selection.truncated`) as partial and display
`acquisition_list_truncated`. Use `overlay_metadata.*.bounds` to place a PNG
on the map; PNG itself is an RGBA visualization and does not contain an
embedded geotransform. A null overlay URL/path means unavailable and should
not be replaced with a demo image.

### Backend and Interface handoff

The existing authenticated Backend handler must pass its trusted
`plot.public_id` to `build_satellite_analysis_report(..., plot_id=plot.public_id)`.
It must also expose `include_spatial_difference` and `generate_overlays` as
validated request options and forward them to this existing report function;
it must not create a second analysis route. Scene IDs must remain constrained
by the stored authorized geometry and requested date window.

Overlay paths are local artifacts, not browser URLs. Backend must resolve and
serve a requested `ndvi`, `ndmi`, `ndvi_delta`, or `ndmi_delta` artifact only
after the same plot authorization check, binding it to the trusted plot ID,
geometry digest, acquisition date and scene ID/pair. Return its bounds and
observed date as metadata; do not return raw filesystem paths as usable URLs.
The historic `GET .../satellite-overlay` remains the legacy NDVI-recommendation
path and does not serve analysis delta artifacts.

Interface should consume `status` (`complete`, `partial`, `no_data`,
`unavailable`), `missing_data_reasons`, `acquisition_selection`, and each
acquisition's `scene_id`, `observed_at`, `ndvi`, `ndmi`, `valid_pixel_pct`,
`quality`, `bounds`, and safe `quality_details`. It must surface truncation as
partial, display dates and quality with values, preserve null values, and load
overlays only through Backend-authorized URLs. The legacy shared recommendation
contract continues to call Gao NDWI/NDMI `ndwi`; the analysis report calls it
`ndmi`.

## Integration function reference

All functions below are Satellite-owned and live in
`backend/app/services/satellite_service.py`.

### `fetch_indices`

```python
async def fetch_indices(
    bbox: list[float] | None = None,
    *, geojson: Mapping[str, Any] | BaseGeometry | None = None,
    analysis_date: date | str | None = None,
    start_date: date | str | None = None,
    end_date: date | str | None = None,
    offline_dir: str | Path | None = None,
    client: SceneClient | None = None,
    radar_client: SceneClient | None = None,
    generate_overlay: bool = True,
    plot_id: str | None = None,
) -> SatelliteObservation
```

Use for the existing five-field observation path. A missing or unusable optical
observation preserves `None` for NDVI and contract `ndwi`. Sentinel-1 fallback
is marked with `satellite_source="sentinel-1"` and `quality="radar_fallback"`;
it never supplies optical indices. Invalid geometry, provider failure, stale
imagery and low coverage are represented by `reason`/`quality`; values are
never fabricated. `to_contract_dict()` returns only the existing five fields.

### `fetch_acquisitions`

```python
async def fetch_acquisitions(
    *, geojson: Mapping[str, Any] | BaseGeometry,
    start_date: date | str, end_date: date | str,
    client: TimeSeriesSceneClient | None = None,
    max_acquisitions: int | None = None,
) -> list[SatelliteAcquisition]
```

Returns sorted, de-duplicated Sentinel-2 observations with scene ID, date,
NDVI, Gao NDWI/NDMI (`ndmi`), coverage, quality and bounds. Radar fallback is
not used. Missing scenes produce `[]`; invalid dates or max counts raise
`SatelliteServiceError`. `max_acquisitions` bounds provider processing.

### `compare_acquisitions`

```python
def compare_acquisitions(
    earlier: SatelliteAcquisition,
    later: SatelliteAcquisition,
) -> SatelliteComparison
```

Returns raw NDVI/NDMI changes and minimum valid coverage. It raises
`IncompatibleSatelliteObservations` for missing IDs/dates, non-optical sources,
non-chronological scenes, geometry mismatch, missing indices, low coverage or
non-`good` quality. No agronomic threshold is applied.

### `compare_scene_maps`

```python
async def compare_scene_maps(
    *, geojson: Mapping[str, Any] | BaseGeometry,
    earlier_scene_id: str, later_scene_id: str,
    generate_overlay: bool = True,
    client: SpatialDifferenceClient | None = None,
) -> SatelliteSpatialDifference
```

Resolves Sentinel-2 `PRODUCT_ID` or `system:index` values, intersects SCL and
B4/B8/B11 masks on the later B08 10 m grid, and returns dates, coverage,
quality, bounds, formulas and optional NDVI/NDMI delta PNG paths. It raises
`IncompatibleSatelliteObservations` for missing/incompatible scenes or coverage
below 70%. Overlay download failure leaves its path `None`.

### `build_satellite_analysis_report`

```python
async def build_satellite_analysis_report(
    *, geojson: Mapping[str, Any] | BaseGeometry,
    start_date: date | str, end_date: date | str,
    earlier_scene_id: str | None = None,
    later_scene_id: str | None = None,
    include_spatial_difference: bool = False,
    generate_overlays: bool = False,
    client: TimeSeriesSceneClient | None = None,
    spatial_client: SpatialDifferenceClient | None = None,
    max_acquisitions: int | None = None,
) -> dict[str, Any]
```

Fetches acquisitions once, reuses them for temporal comparison, and invokes
spatial processing only when explicitly enabled. It returns `no_data` for an
empty acquisition set, `unavailable` for a provider error, and `partial` with
`missing_data_reasons` for incomplete selection or spatial failure. Invalid
geometry/date windows and ranges over 366 days raise before provider work.

### Historical MA-001 demonstration

Real historical demonstration captured on 2026-11-11; it is not a current-day
fixture or a promise of future availability:

```json
{
  "plot_id": "MA-001",
  "date_range": ["2026-09-01", "2026-11-11"],
  "earlier": {"scene_id": "20260902T110621_20260902T111416_T29SPT", "ndvi": 0.0749943906, "ndmi": -0.0859788342, "valid_pixel_pct": 100.0},
  "later": {"scene_id": "20261101T111211_20261101T112054_T29SPT", "ndvi": 0.0787901117, "ndmi": -0.0942158232, "valid_pixel_pct": 100.0},
  "temporal": {"ndvi_change": 0.003796, "ndmi_change": -0.008237, "quality": "compatible"},
  "spatial": {"shared_valid_pixel_pct": 100.0, "quality": "good", "bounds": [-7.5898, 33.5731, -7.5888, 33.574]},
  "limitations": ["Spectral indices are indicators, not direct crop-disease or water-stress diagnoses."]
}
```

The corresponding ignored JSON report and `ndvi_delta_*`/`ndmi_delta_*` PNGs
are stored under `backend/artifacts/satellite/`.

## Handoff risks and boundaries

- Backend still needs an adapter/API decision for the richer report; no shared
  contract change is required for initial integration.
- Overlay paths are local filesystem paths and need deployment storage/serving
  decisions before production use.
- Earth Engine requires configured `GEE_PROJECT_ID` and credentials; live tests
  are not deterministic CI tests.
- Scene selections must use the `scene_id` values returned by
  `fetch_acquisitions()`; the report does not fabricate or silently substitute
  scenes.
- Spectral indices do not diagnose disease or water stress without agronomic,
  weather and field observations.

The Satellite test suite covers masking, formulas, nulls, freshness, temporal
and spatial comparisons, report complete/partial/no-data cases, overlays and
provider graph optimizations. No additional Satellite-owned bug was identified
in this handoff review.
