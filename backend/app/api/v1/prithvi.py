"""Authenticated public API for experimental Prithvi analyses."""
from __future__ import annotations

import asyncio
import json
import re
from datetime import date, datetime
from copy import deepcopy
from typing import Any, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import Response, StreamingResponse
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from starlette.background import BackgroundTask

from app.api.deps import get_current_farmer
from app.core.config import settings
from app.core.database import SessionLocal, get_db
from app.domain.models import Farmer, Plot, SatelliteExplanation
from app.core.geo import parse_plot_geom
from app.services.land_suitability import assess_plot_suitability, require_suitable_for_analysis
from app.services.prithvi_client import (
    PrithviArtifactNotFound, PrithviClient, PrithviClientError,
    PrithviInvalidResponse,
    PrithviNotReady, PrithviReportNotAvailable, PrithviSizeLimitExceeded,
    PrithviUnavailable,
)
from app.services.prithvi_persistence import (
    PrithviInvalidStateUpdate, PrithviPendingInputConflict, PrithviPlotNotAccessible,
    PrithviStateConflict, create_prithvi_analysis, get_prithvi_analysis,
    list_prithvi_analyses, synchronize_prithvi_analysis,
)
from app.services.prithvi_inputs import PrithviInputValidationError
from app.services.prithvi_submission import (
    PrithviReconciliationConflict, PrithviReconciliationNotStale,
    PrithviReconciliationUnresolved, PrithviSubmissionNotClaimed,
    reconcile_prithvi_submission, submit_prithvi_analysis,
)
from app.services.prithvi_pdf import generate_farmer_prithvi_pdf
from app.services.prithvi_geography import enrich_report_anomaly_locations
from app.services.satellite_explanation import (
    PROMPT_VERSION,
    evidence_from_report,
    generate_explanation,
    report_fingerprint,
)

router = APIRouter()
_UUID_RE = re.compile(r"^[0-9a-fA-F-]{36}$")


class PrithviAnalysisCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    start_date: date
    end_date: date
    min_parcel_valid_pct: float = Field(default=90, gt=0, le=100, allow_inf_nan=False)
    min_context_valid_pct: float = Field(default=90, gt=0, le=100, allow_inf_nan=False)
    max_acquisitions: int = Field(default=20, ge=2, le=40)
    confirm_uncertain_suitability: bool = False

    @field_validator("min_parcel_valid_pct", "min_context_valid_pct", mode="before")
    @classmethod
    def reject_boolean_thresholds(cls, value):
        if isinstance(value, bool):
            raise ValueError("threshold must be numeric")
        return value

    @model_validator(mode="after")
    def valid_window(self):
        if self.start_date > self.end_date or (self.end_date - self.start_date).days >= 365:
            raise ValueError("Date range must be ordered and at most 365 inclusive days")
        return self


class PrithviAnalysisOut(BaseModel):
    analysis_id: UUID
    start_date: date
    end_date: date
    submission_status: str
    submission_error_code: str | None
    technical_status: str | None
    scientific_status: str | None
    current_stage: str | None
    safe_error_code: str | None
    created_at: datetime
    updated_at: datetime
    submission_started_at: datetime | None
    submitted_at: datetime | None
    started_at: datetime | None
    finished_at: datetime | None
    last_synced_at: datetime | None
    execution_duration_seconds: float | None
    missing_data_reasons: list[str]
    provider_search_truncated: bool | None
    acquisition_selection_truncated: bool | None
    geometry_staleness: str
    plot_id: str


class PrithviHistoryOut(BaseModel):
    items: list[PrithviAnalysisOut]
    page: int
    page_size: int
    total: int
    total_pages: int


class SatelliteExplanationIn(BaseModel):
    language: Literal["fr", "ar", "en"] = "fr"
    retry: bool = False


class SatelliteExplanationOut(BaseModel):
    analysis_id: UUID
    language: Literal["fr", "ar", "en"]
    content: dict[str, Any]
    model: str
    cached: bool


class PrithviArtifactOut(BaseModel):
    artifact_id: str
    display_name: str
    artifact_type: str
    media_type: str
    size_bytes: int
    retrieval_url: str


class PrithviArtifactCatalogOut(BaseModel):
    analysis_id: UUID
    artifacts: list[PrithviArtifactOut]


def _uuid(value: str) -> UUID:
    if not _UUID_RE.fullmatch(value):
        raise HTTPException(404, "analysis_not_found")
    try:
        return UUID(value)
    except ValueError:
        raise HTTPException(404, "analysis_not_found") from None


def _enabled(request: Request) -> PrithviClient:
    if not settings.prithvi_enabled:
        raise HTTPException(503, "prithvi_disabled")
    client = getattr(request.app.state, "prithvi_client", None)
    if client is None:
        raise HTTPException(503, "prithvi_unavailable")
    return client


def _tx(operation):
    db = SessionLocal()
    # Route helpers return detached, read-only projections after closing the
    # session. Keep their already-loaded scalar fields available after commit.
    db.expire_on_commit = False
    try:
        value = operation(db)
        db.commit()
        return value
    except BaseException:
        db.rollback()
        raise
    finally:
        db.close()


def _create(public_id, requester_id, body):
    return _tx(lambda db: create_prithvi_analysis(
        db, plot_public_id=public_id, requester_id=requester_id,
        start_date=body.start_date, end_date=body.end_date,
        min_parcel_valid_pct=body.min_parcel_valid_pct,
        min_context_valid_pct=body.min_context_valid_pct,
        max_acquisitions=body.max_acquisitions,
    ))


def _view(public_id, requester_id, analysis_id):
    return _tx(lambda db: get_prithvi_analysis(
        db, plot_public_id=public_id, requester_id=requester_id, analysis_id=analysis_id,
    ))


def _history(public_id, requester_id, page, page_size):
    return _tx(lambda db: list_prithvi_analyses(
        db, plot_public_id=public_id, requester_id=requester_id, page=page, page_size=page_size,
    ))


def _authorized_plot_geometry(public_id: str, requester_id: int):
    with SessionLocal() as db:
        requester = db.get(Farmer, requester_id)
        query = db.query(Plot).filter(Plot.public_id == public_id)
        if requester is None:
            raise HTTPException(404, "analysis_not_found")
        query = query.filter(Plot.advisor_id == requester_id) if requester.role == "advisor" else query.filter(Plot.owner_id == requester_id)
        plot = query.first()
        if plot is None:
            raise HTTPException(404, "analysis_not_found")
        return parse_plot_geom(plot.geom)


def _sync(analysis_id, status, revision):
    return _tx(lambda db: synchronize_prithvi_analysis(
        db, analysis_id, status, expected_sync_revision=revision,
    ))


def _record(view):
    row = view.analysis
    return {
        "analysis_id": str(row.id), "start_date": row.start_date, "end_date": row.end_date,
        "submission_status": row.submission_status,
        "submission_error_code": row.submission_error_code,
        "technical_status": row.technical_status, "scientific_status": row.scientific_status,
        "current_stage": row.current_stage, "safe_error_code": row.safe_error_code,
        "created_at": row.created_at, "updated_at": row.updated_at,
        "submission_started_at": row.submission_started_at, "submitted_at": row.submitted_at,
        "started_at": row.started_at, "finished_at": row.finished_at,
        "last_synced_at": row.last_synced_at,
        "execution_duration_seconds": row.remote_execution_duration_seconds,
        "missing_data_reasons": row.missing_data_reasons or [],
        "provider_search_truncated": row.provider_search_truncated,
        "acquisition_selection_truncated": row.acquisition_selection_truncated,
        "geometry_staleness": view.geometry_staleness.value,
        "plot_id": row.plot_public_id_snapshot,
    }


def _raise(exc):
    if isinstance(exc, PrithviPlotNotAccessible):
        raise HTTPException(404, "analysis_not_found") from None
    if isinstance(exc, PrithviPendingInputConflict):
        raise HTTPException(409, "plot_or_requester_changed") from None
    if isinstance(exc, PrithviStateConflict):
        raise HTTPException(409, "analysis_state_conflict") from None
    if isinstance(exc, PrithviInvalidStateUpdate):
        raise HTTPException(502, "upstream_invalid_response") from None
    raise exc


@router.post("/{public_id}/prithvi-analyses", status_code=202, response_model=PrithviAnalysisOut)
async def create_analysis(public_id: str, body: PrithviAnalysisCreate, request: Request,
                          user: Farmer = Depends(get_current_farmer)):
    client = _enabled(request)
    # Route dependencies and the orchestration use separate sessions. Keep
    # only stable scalar identities across the async/network boundary: the
    # orchestration returns an ORM row detached from its short-lived session.
    requester_id = int(user.id)
    try:
        geometry = await asyncio.to_thread(_authorized_plot_geometry, public_id, requester_id)
        suitability = await asyncio.to_thread(assess_plot_suitability, geometry)
        require_suitable_for_analysis(suitability, confirmed_uncertain=body.confirm_uncertain_suitability)
        row = await asyncio.to_thread(_create, public_id, requester_id, body)
    except (PrithviPlotNotAccessible, PrithviPendingInputConflict, PrithviInvalidStateUpdate) as exc:
        _raise(exc)
    except PrithviInputValidationError as exc:
        raise HTTPException(422, exc.code) from None
    # Capture the local key while `_create`'s session is active. In production
    # SessionLocal uses expire_on_commit=True; the returned row from submission
    # is detached and must never be dereferenced after its transaction closes.
    local_id = UUID(str(row.id))
    try:
        await submit_prithvi_analysis(client, local_id, session_factory=SessionLocal)
    except PrithviSubmissionNotClaimed:
        pass
    except PrithviClientError:
        # Existing durable local row remains visible and safely retryable only
        # when the orchestration has persisted not_transmitted.
        pass
    view = await asyncio.to_thread(_view, public_id, requester_id, local_id)
    row = view.analysis
    if row.submission_status == "rejected":
        code = row.submission_error_code
        raise HTTPException(429 if code == "queue_full" else 422, code or "submission_rejected")
    return _record(view)


@router.get("/{public_id}/prithvi-analyses", response_model=PrithviHistoryOut)
async def history(public_id: str, request: Request, page: int = Query(1, ge=1),
                  page_size: int = Query(20, ge=1, le=100),
                  user: Farmer = Depends(get_current_farmer)):
    _enabled(request)
    requester_id = int(user.id)
    try:
        result = await asyncio.to_thread(_history, public_id, requester_id, page, page_size)
    except PrithviInvalidStateUpdate as exc:
        _raise(exc)
    except PrithviPlotNotAccessible as exc:
        _raise(exc)
    return {"items": [_record(item) for item in result.items], "page": result.page,
            "page_size": result.page_size, "total": result.total, "total_pages": result.total_pages}


@router.get("/{public_id}/prithvi-analyses/{analysis_id}", response_model=PrithviAnalysisOut)
async def get_analysis(public_id: str, analysis_id: str, request: Request,
                       user: Farmer = Depends(get_current_farmer)):
    client = _enabled(request)
    requester_id = int(user.id)
    local_id = _uuid(analysis_id)
    try:
        view = await asyncio.to_thread(_view, public_id, requester_id, local_id)
        row = view.analysis
        if row.submission_status == "accepted" and row.remote_analysis_id:
            remote = await client.get_analysis(row.remote_analysis_id)
            try:
                await asyncio.to_thread(_sync, row.id, remote, row.sync_revision)
            except PrithviStateConflict:
                pass
            view = await asyncio.to_thread(_view, public_id, requester_id, local_id)
        return _record(view)
    except PrithviPlotNotAccessible as exc:
        _raise(exc)
    except PrithviInvalidStateUpdate:
        raise HTTPException(502, "upstream_invalid_response") from None
    except PrithviClientError:
        return _record(view)


@router.post("/{public_id}/prithvi-analyses/{analysis_id}/reconcile", response_model=PrithviAnalysisOut)
async def reconcile(public_id: str, analysis_id: str, request: Request,
                    user: Farmer = Depends(get_current_farmer)):
    client = _enabled(request)
    requester_id = int(user.id)
    local_id = _uuid(analysis_id)
    try:
        authorized = await asyncio.to_thread(_view, public_id, requester_id, local_id)
        if authorized.analysis.submission_status == "not_transmitted":
            # The transport proved no request bytes were sent. Reuse the local
            # UUID as the durable key; no new local row can be created here.
            await submit_prithvi_analysis(client, local_id, session_factory=SessionLocal)
        else:
            await reconcile_prithvi_submission(client, local_id, session_factory=SessionLocal)
        return _record(await asyncio.to_thread(_view, public_id, requester_id, local_id))
    except PrithviPlotNotAccessible as exc:
        _raise(exc)
    except PrithviReconciliationUnresolved:
        raise HTTPException(409, "submission_unresolved") from None
    except PrithviReconciliationNotStale:
        raise HTTPException(409, "submission_not_reconcilable") from None
    except PrithviReconciliationConflict:
        raise HTTPException(502, "upstream_invalid_response") from None
    except PrithviStateConflict:
        raise HTTPException(409, "analysis_state_conflict") from None
    except PrithviInvalidStateUpdate:
        raise HTTPException(502, "upstream_invalid_response") from None
    except PrithviSubmissionNotClaimed:
        raise HTTPException(409, "submission_not_reconcilable") from None
    except PrithviClientError as exc:
        raise HTTPException(503, "prithvi_unavailable") from exc


@router.get("/{public_id}/prithvi-analyses/{analysis_id}/report")
async def report(public_id: str, analysis_id: str, request: Request,
                 user: Farmer = Depends(get_current_farmer)):
    client = _enabled(request)
    requester_id = int(user.id)
    local_id = _uuid(analysis_id)
    try:
        view = await asyncio.to_thread(_view, public_id, requester_id, local_id)
        row = view.analysis
        if row.technical_status != "completed":
            raise HTTPException(409, "report_not_ready")
        if row.scientific_status == "unavailable" or not row.report_generated:
            raise HTTPException(404, "scientific_result_unavailable")
        # Capture everything used after the transaction/session closes. The
        # analysis instance is detached and may be expired on commit.
        remote_id = UUID(str(row.remote_analysis_id))
        start_date, end_date = row.start_date, row.end_date
        stored_geometry = deepcopy(row.geometry_snapshot)
        result = await client.report(remote_id)
        catalog = await client.get_artifacts(remote_id)
        payload = result.model_dump(mode="json", by_alias=True)
        payload = enrich_report_anomaly_locations(payload, stored_geometry)
        payload["analysis_id"] = str(local_id)
        payload["plot_id"] = public_id
        payload["requested_start_date"] = start_date.isoformat()
        payload["requested_end_date"] = end_date.isoformat()
        payload.pop("pipeline_analysis_id", None)
        payload.pop("artifact_manifest", None)
        payload.pop("model_config", None)
        payload["artifact_urls"] = {
            item.artifact_id: f"/api/v1/plots/{public_id}/prithvi-analyses/{local_id}/artifacts/{item.artifact_id}"
            for item in catalog.artifacts
        }
        return payload
    except PrithviPlotNotAccessible as exc:
        _raise(exc)
    except PrithviReportNotAvailable:
        raise HTTPException(409, "report_not_ready") from None
    except PrithviNotReady:
        raise HTTPException(409, "report_not_ready") from None
    except PrithviClientError as exc:
        raise HTTPException(502 if isinstance(exc, PrithviInvalidResponse) else 503,
                            "upstream_invalid_response" if isinstance(exc, PrithviInvalidResponse) else "prithvi_unavailable") from exc


@router.post(
    "/{public_id}/prithvi-analyses/{analysis_id}/explanation",
    response_model=SatelliteExplanationOut,
)
async def satellite_explanation(
    public_id: str,
    analysis_id: str,
    body: SatelliteExplanationIn,
    request: Request,
    db: Session = Depends(get_db),
    user: Farmer = Depends(get_current_farmer),
) -> SatelliteExplanationOut:
    client = _enabled(request)
    local_id = _uuid(analysis_id)
    try:
        view = await asyncio.to_thread(_view, public_id, int(user.id), local_id)
        row = view.analysis
        if row.technical_status != "completed":
            raise HTTPException(409, "report_not_ready")
        if row.scientific_status == "unavailable" or not row.report_generated:
            raise HTTPException(404, "scientific_result_unavailable")

        report = await client.report(UUID(str(row.remote_analysis_id)))
        report_payload = report.model_dump(mode="json", by_alias=True)
        report_payload = enrich_report_anomaly_locations(
            report_payload, deepcopy(row.geometry_snapshot)
        )
        evidence = evidence_from_report(report_payload)
        report_hash = report_fingerprint(evidence)
        query = db.query(SatelliteExplanation).filter_by(
            analysis_id=local_id,
            language=body.language,
            report_hash=report_hash,
            prompt_version=PROMPT_VERSION,
        )
        cached = None if body.retry else query.first()
        if cached is not None:
            return SatelliteExplanationOut(
                analysis_id=local_id,
                language=body.language,
                content={**cached.content, "mode": "gemini", "retryable": False},
                model=cached.model,
                cached=True,
            )

        db.rollback()
        content = await generate_explanation(evidence, body.language)
        if content["mode"] != "gemini":
            return SatelliteExplanationOut(
                analysis_id=local_id,
                language=body.language,
                content=content,
                model=settings.gemini_model,
                cached=False,
            )

        cached = SatelliteExplanation(
            analysis_id=local_id,
            language=body.language,
            report_hash=report_hash,
            prompt_version=PROMPT_VERSION,
            content={key: content[key] for key in ("observed", "flag_reason", "actions", "limitations")},
            model=settings.gemini_model,
        )
        db.add(cached)
        try:
            db.commit()
        except IntegrityError:
            db.rollback()
            cached = query.first()
            if cached is None:
                raise
            return SatelliteExplanationOut(
                analysis_id=local_id,
                language=body.language,
                content={**cached.content, "mode": "gemini", "retryable": False},
                model=cached.model,
                cached=True,
            )
        db.refresh(cached)
        return SatelliteExplanationOut(
            analysis_id=local_id,
            language=body.language,
            content=content,
            model=settings.gemini_model,
            cached=False,
        )
    except PrithviPlotNotAccessible as exc:
        _raise(exc)
    except PrithviReportNotAvailable:
        raise HTTPException(409, "report_not_ready") from None
    except PrithviNotReady:
        raise HTTPException(409, "report_not_ready") from None
    except PrithviClientError as exc:
        raise HTTPException(
            502 if isinstance(exc, PrithviInvalidResponse) else 503,
            "upstream_invalid_response" if isinstance(exc, PrithviInvalidResponse)
            else "prithvi_unavailable",
        ) from exc


@router.get("/{public_id}/prithvi-analyses/{analysis_id}/report/pdf")
async def farmer_pdf_report(public_id: str, analysis_id: str, request: Request,
                            user: Farmer = Depends(get_current_farmer)):
    """Generate a farmer PDF from the completed saved job; never submit/reacquire."""
    client = _enabled(request)
    requester_id = int(user.id)
    local_id = _uuid(analysis_id)
    try:
        view = await asyncio.to_thread(_view, public_id, requester_id, local_id)
    except PrithviPlotNotAccessible as exc:
        _raise(exc)
    row = view.analysis
    if row.technical_status != "completed":
        raise HTTPException(409, "report_not_ready")
    if row.scientific_status == "unavailable" or not row.report_generated:
        raise HTTPException(404, "scientific_result_unavailable")
    # Snapshot scalars and the immutable geometry before any network await.
    remote_id = UUID(str(row.remote_analysis_id))
    start_date, end_date = row.start_date, row.end_date
    stored_geometry = deepcopy(row.geometry_snapshot)
    is_stale = view.geometry_staleness.value == "stale"
    try:
        report_dto = await client.report(remote_id)
    except PrithviReportNotAvailable:
        raise HTTPException(409, "report_not_ready") from None
    except PrithviNotReady:
        raise HTTPException(409, "report_not_ready") from None
    except PrithviClientError as exc:
        raise HTTPException(502 if isinstance(exc, PrithviInvalidResponse) else 503,
                            "upstream_invalid_response" if isinstance(exc, PrithviInvalidResponse) else "prithvi_unavailable") from exc
    report_data = report_dto.model_dump(mode="json", by_alias=True)
    report_data = enrich_report_anomaly_locations(report_data, stored_geometry)
    raster_png = None
    raster_bounds = None
    advanced_png = None
    catalog = None
    try:
        catalog = await client.get_artifacts(remote_id)
    except PrithviClientError:
        catalog = None
    if catalog and any(item.artifact_id == "prithvi_anomaly_mask" for item in catalog.artifacts):
        try:
            preview = await client.raster_preview(remote_id, "prithvi_anomaly_mask")
            from shapely.geometry import box, shape
            west, south, east, north = preview.bounds
            stored_shape = shape(stored_geometry)
            if stored_shape.is_valid and stored_shape.intersects(box(west, south, east, north)):
                raster_png, raster_bounds = preview.content, preview.bounds
        except PrithviClientError:
            pass
    if catalog and any(item.artifact_id == "advanced_satellite_analysis" for item in catalog.artifacts):
        try:
            chunks = bytearray()
            async with client.open_artifact(remote_id, "advanced_satellite_analysis") as upstream:
                async for chunk in upstream.iter_bytes():
                    if len(chunks) + len(chunk) > 8 * 1024 * 1024:
                        chunks.clear()
                        break
                    chunks.extend(chunk)
            advanced_png = bytes(chunks) if chunks else None
        except PrithviClientError:
            advanced_png = None
    try:
        pdf_bytes = await asyncio.to_thread(
            generate_farmer_prithvi_pdf,
            plot_id=public_id, requested_start=start_date, requested_end=end_date,
            geometry_snapshot=stored_geometry, report=report_data,
            raster_png=raster_png, raster_bounds=raster_bounds,
            advanced_png=advanced_png, geometry_stale=is_stale,
        )
    except Exception:
        raise HTTPException(502, "report_generation_failed") from None
    filename = f"Qatra_Rapport_{public_id}_{date.today().isoformat()}.pdf"
    return Response(pdf_bytes, media_type="application/pdf", headers={
        "Content-Disposition": f'attachment; filename="{filename}"',
        "Content-Length": str(len(pdf_bytes)), "Cache-Control": "private, no-store",
        "X-Content-Type-Options": "nosniff",
    })


@router.get("/{public_id}/prithvi-analyses/{analysis_id}/artifacts", response_model=PrithviArtifactCatalogOut)
async def artifacts(public_id: str, analysis_id: str, request: Request,
                    user: Farmer = Depends(get_current_farmer)):
    client = _enabled(request)
    requester_id = int(user.id)
    local_id = _uuid(analysis_id)
    try:
        view = await asyncio.to_thread(_view, public_id, requester_id, local_id)
        row = view.analysis
        if row.technical_status != "completed":
            raise HTTPException(409, "result_not_ready")
        catalog = await client.get_artifacts(row.remote_analysis_id)
        return {"analysis_id": str(local_id), "artifacts": [
            {"artifact_id": item.artifact_id, "display_name": item.display_name,
             "artifact_type": item.artifact_type, "media_type": item.media_type,
             "size_bytes": item.size_bytes,
             "retrieval_url": f"/api/v1/plots/{public_id}/prithvi-analyses/{local_id}/artifacts/{item.artifact_id}"}
            for item in catalog.artifacts
        ]}
    except PrithviPlotNotAccessible as exc:
        _raise(exc)
    except PrithviNotReady:
        raise HTTPException(409, "result_not_ready") from None
    except PrithviClientError as exc:
        if isinstance(exc, PrithviArtifactNotFound):
            raise HTTPException(404, "artifact_not_found") from exc
        raise HTTPException(502 if isinstance(exc, PrithviInvalidResponse) else 503,
                            "upstream_invalid_response" if isinstance(exc, PrithviInvalidResponse) else "prithvi_unavailable") from exc


@router.get("/{public_id}/prithvi-analyses/{analysis_id}/map-layers/{artifact_id}")
async def prithvi_map_layer(public_id: str, analysis_id: str, artifact_id: str, request: Request,
                            user: Farmer = Depends(get_current_farmer)):
    client = _enabled(request)
    requester_id = int(user.id)
    local_id = _uuid(analysis_id)
    try:
        view = await asyncio.to_thread(_view, public_id, requester_id, local_id)
        if view.analysis.technical_status != "completed":
            raise HTTPException(409, "result_not_ready")
        preview = await client.raster_preview(view.analysis.remote_analysis_id, artifact_id)
        try:
            from shapely.geometry import box, shape
            plot_geometry = shape(view.analysis.geometry_snapshot)
            west, south, east, north = preview.bounds
            if plot_geometry.is_empty or not plot_geometry.is_valid or not plot_geometry.intersects(box(west, south, east, north)):
                raise ValueError("raster_context_does_not_intersect_plot_snapshot")
        except Exception:
            raise HTTPException(502, "upstream_invalid_response") from None
        return Response(preview.content, media_type="image/png", headers={
            "X-Qatra-Raster-Bounds": json.dumps(preview.bounds, separators=(",", ":")),
            "X-Qatra-Observed-At": preview.observed_at,
            "X-Qatra-Raster-CRS": "EPSG:4326",
            "Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff",
        })
    except PrithviPlotNotAccessible as exc:
        _raise(exc)
    except PrithviArtifactNotFound:
        raise HTTPException(404, "artifact_not_found") from None
    except PrithviNotReady:
        raise HTTPException(409, "result_not_ready") from None
    except PrithviClientError as exc:
        raise HTTPException(502 if isinstance(exc, PrithviInvalidResponse) else 503,
                            "upstream_invalid_response" if isinstance(exc, PrithviInvalidResponse) else "prithvi_unavailable") from exc


@router.get("/{public_id}/prithvi-analyses/{analysis_id}/artifacts/{artifact_id}")
async def artifact(public_id: str, analysis_id: str, artifact_id: str, request: Request,
                   user: Farmer = Depends(get_current_farmer)):
    client = _enabled(request)
    requester_id = int(user.id)
    local_id = _uuid(analysis_id)
    try:
        view = await asyncio.to_thread(_view, public_id, requester_id, local_id)
        row = view.analysis
        if row.technical_status != "completed":
            raise HTTPException(409, "result_not_ready")
        stream = await client.prepare_artifact_stream(row.remote_analysis_id, artifact_id)
        filename = f"prithvi-{local_id}-{artifact_id}.{ 'png' if stream.media_type == 'image/png' else 'json' if stream.media_type == 'application/json' else 'tif'}"
        return StreamingResponse(stream.body(), media_type=stream.media_type,
            headers={"Content-Disposition": f'attachment; filename="{filename}"', "X-Content-Type-Options": "nosniff"},
            background=BackgroundTask(stream.aclose))
    except PrithviPlotNotAccessible as exc:
        _raise(exc)
    except PrithviArtifactNotFound:
        raise HTTPException(404, "artifact_not_found") from None
    except PrithviSizeLimitExceeded:
        raise HTTPException(502, "upstream_invalid_response") from None
    except PrithviNotReady:
        raise HTTPException(409, "result_not_ready") from None
    except PrithviClientError as exc:
        raise HTTPException(502 if isinstance(exc, PrithviInvalidResponse) else 503,
                            "upstream_invalid_response" if isinstance(exc, PrithviInvalidResponse) else "prithvi_unavailable") from exc
