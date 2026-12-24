import json
import asyncio
from datetime import date
from typing import Any, Literal
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel, EmailStr, Field, model_validator
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.deps import get_current_farmer
from app.core.database import get_db
from app.core.config import settings
from app.core.geo import coordinates_to_geojson, geojson_to_text, parse_plot_geom
from app.domain.models import Farmer, Plot, Recommendation
from app.services.explain import refresh_snapshot_analysis
from app.services.satellite_service import InvalidGeoJSON, find_overlay_path, validate_polygon
from app.services import satellite_service
from app.services.land_suitability import assess_plot_suitability, require_suitable_for_analysis

router = APIRouter()


class AdvisorAssignment(BaseModel):
    model_config = {"extra": "forbid"}
    advisor_id: int | None = None
    advisor_email: EmailStr | None = None


@router.put("/{public_id}/advisor")
def assign_advisor(
    public_id: str,
    body: AdvisorAssignment,
    db: Session = Depends(get_db),
    farmer: Farmer = Depends(get_current_farmer),
) -> dict:
    plot = db.query(Plot).filter(Plot.public_id == public_id, Plot.owner_id == farmer.id).first()
    if plot is None:
        raise HTTPException(status_code=404, detail="Plot not found")
    if not body.model_fields_set or len(body.model_fields_set) != 1:
        raise HTTPException(422, "Specify an advisor or explicitly remove access")
    advisor_id = body.advisor_id
    if body.advisor_email is not None or advisor_id is not None:
        advisor = (db.query(Farmer).filter_by(email=body.advisor_email).first()
                   if body.advisor_email else db.get(Farmer, advisor_id))
        if advisor is None or advisor.role != "advisor":
            raise HTTPException(status_code=422, detail="A valid advisor is required")
        if settings.production and advisor.email.casefold() == "advisor@example.com":
            raise HTTPException(status_code=422, detail="A valid advisor is required")
        advisor_id = advisor.id
    plot.advisor_id = advisor_id
    db.commit()
    return {"public_id": plot.public_id, "advisor_id": plot.advisor_id}


class PlotCreate(BaseModel):
    public_id: str = Field(..., min_length=1, max_length=64, examples=["MA-001"])
    crop: str = "citrus"
    stage: str = "fruit_growth"
    irrigation_method: str = "drip"
    area_ha: float = Field(default=1.2, gt=0, allow_inf_nan=False)
    last_irrigation_on: date | None = None
    coordinates: list[list[list[float]]] | None = None
    geojson: dict[str, Any] | None = None
    confirm_uncertain_suitability: bool = False


class SuitabilityCheckIn(BaseModel):
    model_config = {"extra": "forbid"}
    geojson: dict[str, Any]


class PlotOut(BaseModel):
    advisor_id: int | None = None
    id: int
    public_id: str
    crop: str
    stage: str
    irrigation_method: str
    area_ha: float
    last_irrigation_on: date | None = None
    geojson: dict[str, Any] | None = None

    model_config = {"from_attributes": True}


class PlotUpdate(BaseModel):
    """Omitted fields stay unchanged; only the irrigation date may be cleared."""

    model_config = {"extra": "forbid"}
    crop: str | None = Field(default=None, min_length=1, max_length=64, pattern=r"\S")
    stage: str | None = Field(default=None, min_length=1, max_length=64, pattern=r"\S")
    irrigation_method: str | None = Field(default=None, min_length=1, max_length=32, pattern=r"\S")
    area_ha: float | None = Field(default=None, gt=0, allow_inf_nan=False)
    last_irrigation_on: date | None = None
    coordinates: list[list[list[float]]] | None = None
    geojson: dict[str, Any] | None = None
    confirm_uncertain_suitability: bool = False

    @model_validator(mode="after")
    def validate_changes(self):
        changed = self.model_fields_set - {"confirm_uncertain_suitability"}
        if not changed:
            raise ValueError("At least one field is required")
        for key in changed - {"last_irrigation_on"}:
            if getattr(self, key) is None:
                raise ValueError(f"{key} cannot be null")
        if {"geojson", "coordinates"} <= changed:
            raise ValueError("Supply either geojson or coordinates")
        return self


class SatelliteAnalysisRequest(BaseModel):
    model_config = {"extra": "forbid"}
    start_date: date
    end_date: date
    earlier_scene_id: str | None = Field(default=None, min_length=1, max_length=256)
    later_scene_id: str | None = Field(default=None, min_length=1, max_length=256)
    max_acquisitions: int = Field(default=50, ge=2, le=100)
    include_spatial_difference: bool = False
    generate_overlays: bool = False
    confirm_uncertain_suitability: bool = False

    @model_validator(mode="after")
    def validate_window(self):
        if not 0 <= (self.end_date - self.start_date).days <= satellite_service.MAX_ANALYSIS_RANGE_DAYS:
            raise ValueError("Date window must be ordered and at most 366 days")
        if bool(self.earlier_scene_id) != bool(self.later_scene_id):
            raise ValueError("Both scene identifiers are required when selecting scenes")
        if self.earlier_scene_id and self.earlier_scene_id == self.later_scene_id:
            raise ValueError("Select two different scenes")
        return self


def _normalize_feature(body: PlotCreate | PlotUpdate) -> dict[str, Any] | None:
    if body.geojson:
        data = body.geojson
        if data.get("type") == "Feature":
            return data
        if data.get("type") in {"Polygon", "MultiPolygon"}:
            return {"type": "Feature", "properties": {}, "geometry": data}
        if "geometry" in data:
            return data
    if body.coordinates:
        return coordinates_to_geojson(body.coordinates)
    return None


def _plot_out(plot: Plot) -> PlotOut:
    return PlotOut(
        advisor_id=plot.advisor_id,
        id=plot.id,
        public_id=plot.public_id,
        crop=plot.crop,
        stage=plot.stage,
        irrigation_method=plot.irrigation_method,
        area_ha=plot.area_ha,
        last_irrigation_on=plot.last_irrigation_on,
        geojson=parse_plot_geom(plot.geom),
    )


@router.patch("/{public_id}", response_model=PlotOut)
def update_plot(
    public_id: str,
    body: PlotUpdate,
    db: Session = Depends(get_db),
    farmer: Farmer = Depends(get_current_farmer),
) -> PlotOut:
    plot = db.query(Plot).filter(Plot.public_id == public_id, Plot.owner_id == farmer.id).first()
    if plot is None:
        raise HTTPException(status_code=404, detail="Plot not found")
    changes = body.model_dump(exclude_unset=True)
    changes.pop("confirm_uncertain_suitability", None)
    geometry_changed = False
    if "geojson" in changes or "coordinates" in changes:
        try:
            feature = _normalize_feature(body)
            if feature is None:
                raise ValueError("Plot polygon is required")
            validate_polygon(feature)
        except (InvalidGeoJSON, ValueError, IndexError, TypeError) as exc:
            raise HTTPException(status_code=422, detail="A valid plot polygon is required") from exc
        geometry = geojson_to_text(feature)
        if geometry != plot.geom:
            suitability = assess_plot_suitability(feature)
            require_suitable_for_analysis(suitability, confirmed_uncertain=body.confirm_uncertain_suitability,
                                          block_incompatible=False)
            plot.geom = geometry
            # Keep the last result for history, but mark it explicitly stale so
            # it cannot be mistaken for evidence about the edited boundary.
            if isinstance(plot.satellite_analysis, dict):
                plot.satellite_analysis = {**plot.satellite_analysis, "geometry_staleness": "stale"}
            geometry_changed = True
    for key, value in changes.items():
        if key not in {"geojson", "coordinates"}:
            setattr(plot, key, value)
    db.commit()
    if geometry_changed:
        refresh_snapshot_analysis(public_id, None)
    db.refresh(plot)
    return _plot_out(plot)


@router.post("/suitability-check")
def check_plot_suitability(body: SuitabilityCheckIn,
                           farmer: Farmer = Depends(get_current_farmer)) -> dict[str, Any]:
    del farmer  # Authentication is required; submitted boundaries are checked before storage.
    try:
        validate_polygon(body.geojson)
    except (InvalidGeoJSON, ValueError, TypeError, IndexError) as exc:
        raise HTTPException(status_code=422, detail="A valid plot polygon is required") from exc
    return assess_plot_suitability(body.geojson)


@router.post("/{public_id}/satellite-analysis")
async def analyze_satellite(
    public_id: str,
    body: SatelliteAnalysisRequest,
    db: Session = Depends(get_db),
    user: Farmer = Depends(get_current_farmer),
) -> dict[str, Any]:
    query = db.query(Plot).filter(Plot.public_id == public_id)
    query = query.filter(Plot.advisor_id == user.id) if user.role == "advisor" else query.filter(Plot.owner_id == user.id)
    plot = query.first()
    if plot is None:
        raise HTTPException(status_code=404, detail="Plot not found")
    try:
        geojson = parse_plot_geom(plot.geom)
        if geojson is None:
            raise ValueError("Missing geometry")
        validate_polygon(geojson)
    except (InvalidGeoJSON, ValueError, TypeError, KeyError) as exc:
        raise HTTPException(status_code=422, detail="A valid stored plot polygon is required") from exc
    suitability = await asyncio.to_thread(assess_plot_suitability, geojson)
    require_suitable_for_analysis(suitability, confirmed_uncertain=body.confirm_uncertain_suitability,
                                  block_incompatible=True)
    report = await satellite_service.build_satellite_analysis_report(
        geojson=geojson,
        plot_id=public_id,
        **body.model_dump(exclude={"confirm_uncertain_suitability"}),
    )
    analysis_id = uuid4().hex
    overlays = {}
    acquisitions = report.get("available_acquisitions") or []
    comparison = report.get("temporal_comparison") or {}
    later_id = comparison.get("later_scene_id") or body.later_scene_id
    later = next((item for item in acquisitions if item["scene_id"] == later_id), None)
    if later is None and not body.later_scene_id and acquisitions:
        later = acquisitions[-1]
    if body.generate_overlays and later:
        try:
            generated = await satellite_service.generate_scene_overlays(
                geojson=geojson, plot_id=public_id,
                scene_id=later["scene_id"], observed=later["observed_at"],
            )
            for key, path in generated.items():
                if path:
                    overlays[key] = {"scene_id": later["scene_id"], "observed_at": later["observed_at"]}
        except satellite_service.SatelliteServiceError as exc:
            report["missing_data_reasons"].append(str(exc))
        if not all(key in overlays for key in ("ndvi", "ndmi")):
            report["missing_data_reasons"].append("index_overlay_generation_incomplete")
    spatial = report.get("spatial_difference")
    if spatial:
        paths = spatial.pop("overlay_paths", {})
        for key, path in paths.items():
            if path:
                overlays[key] = {
                    "scene_id": f"{spatial['earlier_scene_id']}__{spatial['later_scene_id']}",
                    "observed_at": spatial["later_observed_at"],
                }
        for metadata in spatial.get("metadata", {}).get("overlay_metadata", {}).values():
            metadata.pop("path", None)
    if report.get("missing_data_reasons") and report["status"] == "complete":
        report["status"] = "partial"
    report["analysis_id"] = analysis_id
    report["overlays"] = overlays
    # A failed/partial analysis supersedes an older success. Never attach a
    # result to a polygon that was edited while the provider was running.
    summary = {key: report.get(key) for key in ("status", "temporal_comparison", "missing_data_reasons")}
    summary.update({"analysis_id": analysis_id, "overlays": overlays})
    if not query.filter(Plot.geom == plot.geom).update({Plot.satellite_analysis: summary}):
        raise HTTPException(status_code=409, detail="Plot changed during analysis")
    db.commit()
    refresh_snapshot_analysis(public_id, summary)
    return {**report, "plot_id": public_id}


@router.get("/{public_id}/satellite-overlays/{index_type}")
def get_analysis_overlay(
    public_id: str,
    index_type: Literal["ndvi", "ndmi", "ndvi_delta", "ndmi_delta"],
    analysis_id: str,
    db: Session = Depends(get_db),
    user: Farmer = Depends(get_current_farmer),
) -> FileResponse:
    query = db.query(Plot).filter(Plot.public_id == public_id)
    query = query.filter(Plot.advisor_id == user.id) if user.role == "advisor" else query.filter(Plot.owner_id == user.id)
    plot = query.first()
    if plot is None:
        raise HTTPException(status_code=404, detail="Plot not found")
    analysis = plot.satellite_analysis or {}
    if analysis.get("analysis_id") != analysis_id:
        raise HTTPException(status_code=409, detail="Satellite analysis changed. Run the analysis again.")
    if analysis.get("geometry_staleness") == "stale":
        raise HTTPException(status_code=409, detail="Plot geometry changed. Run the analysis again.")
    layer = analysis.get("overlays", {}).get(index_type)
    if not layer:
        raise HTTPException(status_code=404, detail="Satellite layer unavailable")
    try:
        geometry = validate_polygon(parse_plot_geom(plot.geom))
    except (InvalidGeoJSON, TypeError, ValueError) as exc:
        raise HTTPException(status_code=404, detail="Plot geometry unavailable") from exc
    path = find_overlay_path(
        plot_id=public_id, geometry=geometry, observed=layer["observed_at"],
        index_type=index_type, scene_id=layer["scene_id"], directory=settings.satellite_overlay_dir,
    )
    if path is None:
        raise HTTPException(status_code=404, detail="Satellite layer unavailable. Run the analysis again.")
    return FileResponse(path, media_type="image/png", headers={
        "Cache-Control": "no-store",
        "X-Qatra-Overlay-Bounds": json.dumps(list(geometry.bounds)),
        "X-Qatra-Overlay-Observed-At": layer["observed_at"],
    })


@router.get("/{public_id}/satellite-overlay")
def get_satellite_overlay(
    public_id: str,
    db: Session = Depends(get_db),
    user: Farmer = Depends(get_current_farmer),
) -> FileResponse:
    """Serve the latest authorized real satellite overlay as a PNG."""
    query = db.query(Plot).filter(Plot.public_id == public_id)
    if user.role == "advisor":
        query = query.filter(Plot.advisor_id == user.id)
    else:
        query = query.filter(Plot.owner_id == user.id)
    plot = query.first()
    if plot is None:
        raise HTTPException(status_code=404, detail="Plot not found")

    latest = (
        db.query(Recommendation)
        .filter(Recommendation.plot_id == plot.id)
        .order_by(Recommendation.created_at.desc())
        .first()
    )
    payload = latest.payload if latest is not None and isinstance(latest.payload, dict) else {}
    observed = payload.get("ndvi_observed_at")
    if not observed or payload.get("satellite_source") != "sentinel-2":
        raise HTTPException(status_code=404, detail="Satellite overlay not available")

    geojson = parse_plot_geom(plot.geom)
    try:
        geometry = validate_polygon(geojson) if geojson else None
    except InvalidGeoJSON as exc:
        raise HTTPException(status_code=404, detail="Plot geometry unavailable") from exc
    if geometry is None:
        raise HTTPException(status_code=404, detail="Plot geometry unavailable")

    overlay = find_overlay_path(
        plot_id=plot.public_id,
        geometry=geometry,
        observed=str(observed)[:10],
        directory=settings.satellite_overlay_dir,
    )
    if overlay is None:
        raise HTTPException(status_code=404, detail="Satellite overlay not available")

    bounds = [float(value) for value in geometry.bounds]
    return FileResponse(
        overlay,
        media_type="image/png",
        headers={
            "Cache-Control": "no-store",
            "X-Qatra-Overlay-Bounds": json.dumps(bounds, separators=(",", ":")),
            "X-Qatra-Overlay-Observed-At": str(observed)[:10],
        },
    )


@router.post("", response_model=PlotOut)
def create_plot(
    body: PlotCreate,
    db: Session = Depends(get_db),
    farmer: Farmer = Depends(get_current_farmer),
) -> PlotOut:
    if db.query(Plot).filter(Plot.public_id == body.public_id).first():
        raise HTTPException(status_code=400, detail="public_id already exists")
    plot = Plot(
        public_id=body.public_id,
        owner_id=farmer.id,
        crop=body.crop,
        stage=body.stage,
        irrigation_method=body.irrigation_method,
        area_ha=body.area_ha,
        last_irrigation_on=body.last_irrigation_on,
    )
    try:
        feature = _normalize_feature(body)
        if feature is None:
            raise ValueError("Plot polygon is required")
        validate_polygon(feature)
    except (InvalidGeoJSON, ValueError, IndexError, TypeError) as exc:
        raise HTTPException(status_code=422, detail="A valid plot polygon is required") from exc
    suitability = assess_plot_suitability(feature)
    require_suitable_for_analysis(suitability, confirmed_uncertain=body.confirm_uncertain_suitability,
                                  block_incompatible=False)
    plot.geom = geojson_to_text(feature)
    db.add(plot)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "public_id already exists") from None
    db.refresh(plot)
    return _plot_out(plot)


@router.get("", response_model=list[PlotOut])
def list_plots(
    db: Session = Depends(get_db),
    farmer: Farmer = Depends(get_current_farmer),
) -> list[PlotOut]:
    plots = db.query(Plot).filter(Plot.owner_id == farmer.id).all()
    return [_plot_out(p) for p in plots]


@router.get("/{public_id}", response_model=PlotOut)
def get_plot(
    public_id: str,
    db: Session = Depends(get_db),
    farmer: Farmer = Depends(get_current_farmer),
) -> PlotOut:
    plot = db.query(Plot).filter(Plot.public_id == public_id, Plot.owner_id == farmer.id).first()
    if not plot:
        raise HTTPException(status_code=404, detail="Plot not found")
    return _plot_out(plot)
