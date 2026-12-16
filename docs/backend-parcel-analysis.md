# Backend handoff: parcel editing and satellite analysis

Both routes use the existing `/api/v1` prefix and Bearer JWT authentication.
They are available in Swagger at `/docs`. No database migration is needed.

## Edit a parcel

`PATCH /api/v1/plots/{public_id}` — owner only; other accounts receive 404.

```json
{
  "stage": "flowering",
  "irrigation_method": "drip",
  "area_ha": 1.2,
  "last_irrigation_on": "2026-12-14"
}
```

Optional fields: `crop`, `stage`, `irrigation_method`, `area_ha`,
`last_irrigation_on`, and either `geojson` or `coordinates` for the boundary.
Omitted fields remain unchanged. Only `last_irrigation_on` accepts explicit
null, to clear the date. Empty updates, unknown fields, blank text, invalid
polygons and nonpositive/nonfinite areas return 422. Public ID, ownership
and advisor assignment cannot be changed through this route.

The response is the existing plot representation, now also including
`last_irrigation_on` in create, list, detail and update responses. Existing
clients may ignore that additional field.

Editing does not recalculate or rewrite stored recommendations. The UI should
offer recalculation with `POST /plots/{public_id}/recommendation` after saving.
The next calculation uses the current profile and boundary. The irrigation
date is stored but is not yet an irrigation-event/water-volume integration
into the agronomy engine. No scientific formulas change in this work.

## Request a satellite report

`POST /api/v1/plots/{public_id}/satellite-analysis` — owner or assigned advisor.
Other accounts receive 404, unauthenticated requests 401.

```json
{
  "start_date": "2026-11-01",
  "end_date": "2026-12-01",
  "max_acquisitions": 50
}
```

Dates are required, ordered and at most 366 days apart. Acquisition count
defaults to 50 and is limited to 2–100. Optional `earlier_scene_id` and
`later_scene_id` must be supplied together, must differ, and should come from
the returned acquisitions. Without them, the service compares the earliest
and latest returned acquisitions. The provider selects acquisitions in date
order up to the requested cap, so this may cover only part of a busy window.

The route uses the authorized parcel's stored polygon; callers cannot supply
another geometry. Missing/invalid stored geometry returns 422. It reuses the
Satellite seat's `satellite-analysis-v1` report unchanged and adds `plot_id`.
Key fields include `available_acquisitions`, `temporal_comparison`,
`missing_data_reasons`, `index_definitions` and `limitations`.

Valid requests return 200 with report status `complete`, `partial`, `no_data`
or `unavailable`. The UI must inspect this status and missing-data reasons;
HTTP success alone does not imply imagery exists. Missing indices stay null.
Reports are computed on demand and are not persisted as recommendations.

This initial endpoint performs temporal analysis only. Spatial-difference
processing and generated filesystem overlay paths are deliberately not
exposed as request options; `spatial_difference` remains null. Existing
authenticated `/plots/{public_id}/satellite-overlay` behavior is unchanged.
Live reports require configured Earth Engine access. Deterministic API tests
replace provider calls and do not prove live provider availability.

## Verification

`backend/tests/test_backend_access.py` covers access isolation, partial update
persistence, geometry validation, history preservation, recalculation using
edited details, bounded report requests and missing-data responses.

Run from `backend`: `python -m pytest -q`.
