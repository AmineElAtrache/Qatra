"""Local persistence operations for experimental Prithvi analyses.

The caller owns the SQLAlchemy transaction. This module validates authorization
and inputs, adds one analysis, and flushes it without committing or closing the
session. A failed flush must be rolled back by the caller.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from datetime import date, datetime, timezone
from typing import NoReturn
from uuid import UUID, uuid4

from sqlalchemy import and_, func, or_, select, update
from sqlalchemy import inspect as sa_inspect
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.domain.models import Farmer, Plot, PrithviAnalysis
from app.services.prithvi_client import (
    PrithviAnalysisAccepted,
    PrithviIdempotencyLookup,
    PrithviJobStatus,
)
from app.services.prithvi_inputs import (
    GeometryStaleness,
    compare_geometry_hash,
    prepare_analysis_input,
)


_MAX_DB_INTEGER = 2_147_483_647
_SAFE_CODE = re.compile(r"[a-z][a-z0-9_]{0,63}\Z")
_STAGE_FOR_STATUS = {
    "queued": {"queued"},
    "running": {"acquiring", "analyzing"},
    "completed": {"completed"},
    "failed": {"failed"},
    "interrupted": {"interrupted"},
}
_STAGE_RANK = {None: -1, "queued": 0, "acquiring": 1, "analyzing": 2,
               "completed": 3, "failed": 3, "interrupted": 3}


@dataclass(frozen=True)
class PrithviAnalysisView:
    analysis: PrithviAnalysis
    geometry_staleness: GeometryStaleness


@dataclass(frozen=True)
class PrithviAnalysisPage:
    items: tuple[PrithviAnalysisView, ...]
    page: int
    page_size: int
    total: int
    total_pages: int


class PrithviPersistenceError(Exception):
    """Base class for safe local persistence errors."""

    code = "prithvi_persistence_error"
    message = "The Prithvi analysis could not be created."

    def __init__(self) -> None:
        super().__init__(self.message)


class PrithviRequesterUnavailable(PrithviPersistenceError):
    """The requester does not exist or cannot request a Prithvi analysis."""

    code = "requester_unavailable"
    message = "Requester is unavailable"


class PrithviPlotNotAccessible(PrithviPersistenceError):
    """The plot does not exist or is not accessible to the requester."""

    code = "plot_not_accessible"
    message = "Plot is not accessible"


class PrithviPendingInputConflict(PrithviPersistenceError):
    code = "pending_input_conflict"
    message = "Target plot or requester has pending changes"


class PrithviStateConflict(PrithviPersistenceError):
    code = "state_conflict"
    message = "Analysis state changed; reload and retry if safe"


class PrithviInvalidStateUpdate(PrithviPersistenceError):
    code = "invalid_state_update"
    message = "Analysis state update is invalid"


def _invalid_requester_id() -> NoReturn:
    raise PrithviRequesterUnavailable()


def _normalize_analysis_id(value: UUID | str) -> UUID:
    try:
        if isinstance(value, UUID):
            return value
        if isinstance(value, str):
            return UUID(value)
    except (ValueError, TypeError, AttributeError):
        pass
    raise PrithviPlotNotAccessible()


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _validated_now(value: datetime | None) -> datetime:
    instant = _utc_now() if value is None else value
    if not isinstance(instant, datetime) or instant.tzinfo is None or instant.utcoffset() is None:
        raise PrithviInvalidStateUpdate()
    return instant


def _safe_code(value: str | None) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str) or not _SAFE_CODE.fullmatch(value):
        raise PrithviInvalidStateUpdate()
    return value


def _has_pending_target_changes(db: Session, model, target_id: int, fields: set[str]) -> bool:
    for candidate in db.dirty:
        if not isinstance(candidate, model):
            continue
        state = sa_inspect(candidate)
        if state.identity and state.identity[0] == target_id:
            if any(state.attrs[name].history.has_changes() for name in fields):
                return True
    for candidate in db.deleted:
        if isinstance(candidate, model):
            state = sa_inspect(candidate)
            if state.identity and state.identity[0] == target_id:
                return True
    return False


def _validate_requester_id(requester_id: object) -> int:
    if (
        not isinstance(requester_id, int)
        or isinstance(requester_id, bool)
        or requester_id <= 0
        or requester_id > _MAX_DB_INTEGER
    ):
        _invalid_requester_id()
    return requester_id


def _validate_access_requester_id(requester_id: object) -> int:
    try:
        return _validate_requester_id(requester_id)
    except PrithviRequesterUnavailable:
        raise PrithviPlotNotAccessible() from None


def create_prithvi_analysis(
    db: Session,
    *,
    plot_public_id: str,
    requester_id: int,
    start_date: date | str,
    end_date: date | str,
    min_parcel_valid_pct: int | float = 90,
    min_context_valid_pct: int | float = 90,
    max_acquisitions: int = 20,
) -> PrithviAnalysis:
    """Create and flush a local Prithvi analysis for an authorized plot.

    The requester ID must come from trusted authenticated application context,
    not a public request body. Current persisted plot and requester values are
    selected directly, so stale caller-held ORM objects are not trusted.

    The service does not commit, roll back, close the session, or perform
    network calls. ``flush`` may flush other pending caller work; the caller
    retains transaction ownership and must roll back after a failed flush.
    PostgreSQL row locks remain held until the caller ends the transaction.
    SQLite tests cover functional behavior only and do not establish those
    PostgreSQL concurrency guarantees.
    """
    requester_id = _validate_requester_id(requester_id)
    if not isinstance(plot_public_id, str) or not plot_public_id or len(plot_public_id) > 64:
        raise PrithviPlotNotAccessible()

    # Avoid autoflushing unrelated caller changes before authorization checks.
    with db.no_autoflush:
        requester = db.execute(
            select(Farmer.id, Farmer.role).where(Farmer.id == requester_id).with_for_update()
        ).one_or_none()
        if requester is None or requester.role not in {"farmer", "advisor"}:
            raise PrithviRequesterUnavailable()
        plot = db.execute(
            select(Plot.id, Plot.owner_id, Plot.advisor_id, Plot.geom)
            .where(Plot.public_id == plot_public_id)
            .with_for_update()
        ).one_or_none()
        if plot is None:
            raise PrithviPlotNotAccessible()
        if (requester.role == "farmer" and plot.owner_id != requester_id) or (
            requester.role == "advisor" and plot.advisor_id != requester_id
        ):
            raise PrithviPlotNotAccessible()

        if _has_pending_target_changes(
            db, Farmer, requester_id, {"id", "role"}
        ) or _has_pending_target_changes(
            db, Plot, plot.id, {"id", "public_id", "owner_id", "advisor_id", "geom"}
        ):
            raise PrithviPendingInputConflict()

        # Geometry is sourced only from the authorized, current database row.
        prepared = prepare_analysis_input(
            plot.geom,
            start_date=start_date,
            end_date=end_date,
            min_parcel_valid_pct=min_parcel_valid_pct,
            min_context_valid_pct=min_context_valid_pct,
            max_acquisitions=max_acquisitions,
        )

        # Export a fresh detached dictionary; no caller-provided snapshots or
        # status fields are accepted by this API.
        analysis = PrithviAnalysis(
            id=uuid4(),
            plot_id=plot.id,
            plot_public_id_snapshot=plot_public_id,
            requester_id=requester_id,
            geometry_snapshot=prepared.geometry_snapshot,
            geometry_hash=prepared.geometry_hash,
            start_date=prepared.parameters.start_date,
            end_date=prepared.parameters.end_date,
            min_parcel_valid_pct=prepared.parameters.min_parcel_valid_pct,
            min_context_valid_pct=prepared.parameters.min_context_valid_pct,
            max_acquisitions=prepared.parameters.max_acquisitions,
            submission_status="pending",
            sync_revision=0,
        )
        db.add(analysis)
        db.flush()
        return analysis


def _validate_pagination(page: int, page_size: int) -> tuple[int, int]:
    if (
        not isinstance(page, int) or isinstance(page, bool) or not 1 <= page <= _MAX_DB_INTEGER
        or not isinstance(page_size, int) or isinstance(page_size, bool) or not 1 <= page_size <= 100
    ):
        raise PrithviInvalidStateUpdate()
    return page, page_size


def _staleness(analysis: PrithviAnalysis, plot_geom: str | None) -> GeometryStaleness:
    return compare_geometry_hash(analysis.geometry_hash, plot_geom)


def get_prithvi_analysis(
    db: Session, *, plot_public_id: str, requester_id: int, analysis_id: UUID | str
) -> PrithviAnalysisView:
    """Fetch one analysis only through current plot authorization."""
    requester_id = _validate_access_requester_id(requester_id)
    local_id = _normalize_analysis_id(analysis_id)
    row = db.execute(
        select(PrithviAnalysis, Plot.geom)
        .join(Plot, Plot.id == PrithviAnalysis.plot_id)
        .join(Farmer, Farmer.id == requester_id)
        .where(
            PrithviAnalysis.id == local_id,
            Plot.public_id == plot_public_id,
            or_(
                and_(
                    Farmer.role == "farmer",
                    Plot.owner_id == requester_id,
                    PrithviAnalysis.requester_id == requester_id,
                ),
                and_(Farmer.role == "advisor", Plot.advisor_id == requester_id),
            ),
        )
    ).one_or_none()
    if row is None:
        raise PrithviPlotNotAccessible()
    analysis, current_geom = row
    return PrithviAnalysisView(analysis, _staleness(analysis, current_geom))


def list_prithvi_analyses(
    db: Session, *, plot_public_id: str, requester_id: int, page: int = 1, page_size: int = 20
) -> PrithviAnalysisPage:
    """List authorized plot history with stable descending pagination."""
    requester_id = _validate_access_requester_id(requester_id)
    page, page_size = _validate_pagination(page, page_size)
    authorized = db.execute(
        select(Plot.id)
        .join(Farmer, Farmer.id == requester_id)
        .where(
            Plot.public_id == plot_public_id,
            or_(
                and_(Farmer.role == "farmer", Plot.owner_id == requester_id),
                and_(Farmer.role == "advisor", Plot.advisor_id == requester_id),
            ),
        )
    ).scalar_one_or_none()
    if authorized is None:
        raise PrithviPlotNotAccessible()
    current_access = or_(
        and_(
            Farmer.role == "farmer",
            Plot.owner_id == requester_id,
            PrithviAnalysis.requester_id == requester_id,
        ),
        and_(Farmer.role == "advisor", Plot.advisor_id == requester_id),
    )
    base = (
        select(PrithviAnalysis, Plot.geom)
        .join(Plot, Plot.id == PrithviAnalysis.plot_id)
        .join(Farmer, Farmer.id == requester_id)
        .where(PrithviAnalysis.plot_id == authorized, Plot.public_id == plot_public_id, current_access)
    )
    total = db.scalar(
        select(func.count())
        .select_from(PrithviAnalysis)
        .join(Plot, Plot.id == PrithviAnalysis.plot_id)
        .join(Farmer, Farmer.id == requester_id)
        .where(PrithviAnalysis.plot_id == authorized, Plot.public_id == plot_public_id, current_access)
    ) or 0
    rows = db.execute(
        base.order_by(PrithviAnalysis.created_at.desc(), PrithviAnalysis.id.desc())
        .offset((page - 1) * page_size).limit(page_size)
    ).all()
    items = tuple(PrithviAnalysisView(item, _staleness(item, geom)) for item, geom in rows)
    return PrithviAnalysisPage(items, page, page_size, total, (total + page_size - 1) // page_size)


def _locked_analysis(db: Session, analysis_id: UUID | str) -> PrithviAnalysis:
    local_id = _normalize_analysis_id(analysis_id)
    record = db.execute(
        select(PrithviAnalysis).where(PrithviAnalysis.id == local_id).with_for_update()
    ).scalar_one_or_none()
    if record is None:
        raise PrithviPlotNotAccessible()
    return record


def claim_prithvi_submission(
    db: Session, analysis_id: UUID | str, *, now: datetime | None = None
) -> bool:
    """Atomically claim pending/not-transmitted work; unknown is never retried.

    The caller must commit this short transaction before making the remote HTTP
    request. Otherwise the claim lock would remain held across network I/O.
    """
    local_id = _normalize_analysis_id(analysis_id)
    instant = _validated_now(now)
    result = db.execute(
        update(PrithviAnalysis)
        .where(PrithviAnalysis.id == local_id, PrithviAnalysis.submission_status.in_(("pending", "not_transmitted")))
        .values(
            submission_status="submitting", submission_started_at=instant,
            submission_error_code=None, sync_revision=PrithviAnalysis.sync_revision + 1,
            updated_at=instant,
        )
        .execution_options(synchronize_session=False)
    )
    if result.rowcount:
        db.expire_all()
        return True
    return False


def _set_submission_outcome(
    db: Session, analysis_id: UUID | str, status: str, *, error_code: str | None = None,
    accepted: PrithviAnalysisAccepted | None = None, now: datetime | None = None,
    reconciled: bool = False,
) -> PrithviAnalysis:
    local_id = _normalize_analysis_id(analysis_id)
    safe_error = _safe_code(error_code)
    instant = _validated_now(now)
    record = _locked_analysis(db, local_id)
    if status == "accepted":
        if not isinstance(accepted, PrithviAnalysisAccepted):
            raise PrithviInvalidStateUpdate()
        if accepted.technical_status != "queued":
            raise PrithviInvalidStateUpdate()
        remote_id = accepted.analysis_id
        if record.submission_status == "accepted":
            if record.remote_analysis_id == remote_id:
                return record
            raise PrithviStateConflict()
        if record.submission_status != "submitting" and not (
            reconciled and record.submission_status in {"unknown", "submitting"}
        ):
            raise PrithviStateConflict()
        duplicate_remote = db.scalar(
            select(PrithviAnalysis.id).where(
                PrithviAnalysis.remote_analysis_id == remote_id,
                PrithviAnalysis.id != local_id,
            )
        )
        if duplicate_remote is not None:
            raise PrithviStateConflict()
        values = {
            "submission_status": "accepted", "submission_error_code": None,
            "remote_analysis_id": remote_id, "technical_status": "queued",
            "current_stage": None, "scientific_status": None,
            "submitted_at": instant, "remote_created_at": None,
            "started_at": None, "finished_at": None, "last_synced_at": None,
            "remote_execution_duration_seconds": None, "safe_error_code": None,
            "missing_data_reasons": None, "provider_search_truncated": None,
            "acquisition_selection_truncated": None, "report_generated": None,
        }
    else:
        if record.submission_status != "submitting":
            raise PrithviStateConflict()
        values = {"submission_status": status, "submission_error_code": safe_error}
        if status in {"not_transmitted", "rejected", "unknown"} and safe_error is None:
            raise PrithviInvalidStateUpdate()
    if record.sync_revision >= _MAX_DB_INTEGER:
        raise PrithviStateConflict()
    values["sync_revision"] = record.sync_revision + 1
    values["updated_at"] = instant
    try:
        result = db.execute(
            update(PrithviAnalysis).where(
                PrithviAnalysis.id == local_id,
                PrithviAnalysis.submission_status == record.submission_status,
                PrithviAnalysis.sync_revision == record.sync_revision,
            ).values(**values).execution_options(synchronize_session=False)
        )
    except IntegrityError:
        # The database unique constraint remains the authority under concurrent
        # acceptance races. The caller must roll back this failed transaction.
        raise PrithviStateConflict() from None
    if result.rowcount != 1:
        raise PrithviStateConflict()
    db.expire_all()
    return db.get(PrithviAnalysis, local_id, populate_existing=True)


def mark_prithvi_submission_not_transmitted(
    db: Session, analysis_id: UUID | str, *, error_code: str, now: datetime | None = None
) -> PrithviAnalysis:
    return _set_submission_outcome(db, analysis_id, "not_transmitted", error_code=error_code, now=now)


def mark_prithvi_submission_rejected(
    db: Session, analysis_id: UUID | str, *, error_code: str, now: datetime | None = None
) -> PrithviAnalysis:
    return _set_submission_outcome(db, analysis_id, "rejected", error_code=error_code, now=now)


def mark_prithvi_submission_unknown(
    db: Session, analysis_id: UUID | str, *, error_code: str, now: datetime | None = None
) -> PrithviAnalysis:
    return _set_submission_outcome(db, analysis_id, "unknown", error_code=error_code, now=now)


def accept_prithvi_submission(
    db: Session, analysis_id: UUID | str, accepted: PrithviAnalysisAccepted, *, now: datetime | None = None
) -> PrithviAnalysis:
    return _set_submission_outcome(db, analysis_id, "accepted", accepted=accepted, now=now)


def attach_reconciled_prithvi_submission(
    db: Session,
    analysis_id: UUID | str,
    lookup: PrithviIdempotencyLookup,
    *,
    expected_fingerprint: str,
    now: datetime | None = None,
) -> PrithviAnalysis:
    """Attach a verified durable key lookup, including unknown/stale submits.

    The lookup key, effective-request fingerprint, and persisted plot identity
    must be checked by the caller before using this operation. They are also
    checked here so a future caller cannot attach an uncorrelated status DTO.
    The caller owns this transaction and must commit both admission and status
    synchronization together.
    """
    local_id = _normalize_analysis_id(analysis_id)
    if not isinstance(lookup, PrithviIdempotencyLookup):
        raise PrithviInvalidStateUpdate()
    if lookup.idempotency_key != local_id or lookup.request_fingerprint != expected_fingerprint:
        raise PrithviInvalidStateUpdate()
    record = _locked_analysis(db, local_id)
    # Reconciliation must use the immutable identity that was submitted. The
    # current plot identifier may have changed since the remote job was
    # admitted; comparing against it would make a valid durable key impossible
    # to recover after a rename.
    if lookup.job.plot_id != record.plot_public_id_snapshot:
        raise PrithviInvalidStateUpdate()
    if record.submission_status not in {"unknown", "submitting", "accepted"}:
        raise PrithviStateConflict()
    if record.submission_status == "accepted" and record.remote_analysis_id != lookup.job.analysis_id:
        raise PrithviStateConflict()
    accepted = PrithviAnalysisAccepted(
        analysis_id=lookup.job.analysis_id,
        technical_status="queued",
        status_url=f"/internal/v1/analyses/{lookup.job.analysis_id}",
    )
    if record.submission_status != "accepted":
        record = _set_submission_outcome(
            db, local_id, "accepted", accepted=accepted, now=now, reconciled=True
        )
    return synchronize_prithvi_analysis(
        db,
        local_id,
        lookup.job,
        expected_sync_revision=record.sync_revision,
        now=now,
    )


def _validate_job_status(status: PrithviJobStatus, expected_plot_id: str) -> None:
    if not isinstance(status, PrithviJobStatus) or status.plot_id != expected_plot_id:
        raise PrithviInvalidStateUpdate()
    if status.current_stage not in _STAGE_FOR_STATUS[status.technical_status]:
        raise PrithviInvalidStateUpdate()
    if status.created_at.tzinfo is None or status.created_at.utcoffset() is None:
        raise PrithviInvalidStateUpdate()
    for timestamp in (status.started_at, status.finished_at):
        if timestamp is not None and (timestamp.tzinfo is None or timestamp.utcoffset() is None):
            raise PrithviInvalidStateUpdate()
    if status.started_at and status.finished_at and status.finished_at < status.started_at:
        raise PrithviInvalidStateUpdate()
    if status.technical_status == "running" and (status.started_at is None or status.finished_at is not None):
        raise PrithviInvalidStateUpdate()
    if status.technical_status in {"completed", "failed", "interrupted"} and status.finished_at is None:
        raise PrithviInvalidStateUpdate()
    if status.technical_status == "completed":
        if status.scientific_report_status is None:
            raise PrithviInvalidStateUpdate()
        if status.report_generated and status.scientific_report_status is None:
            raise PrithviInvalidStateUpdate()
        if status.scientific_report_status in {"complete", "partial"} and not status.report_generated:
            raise PrithviInvalidStateUpdate()
    elif status.scientific_report_status is not None or status.report_generated:
        raise PrithviInvalidStateUpdate()
    _safe_code(status.safe_error_code)
    if any(not isinstance(reason, str) or not _SAFE_CODE.fullmatch(reason) for reason in status.missing_data_reasons):
        raise PrithviInvalidStateUpdate()
    if status.execution_duration_seconds is not None and (
        not math.isfinite(status.execution_duration_seconds) or status.execution_duration_seconds < 0
    ):
        raise PrithviInvalidStateUpdate()


def _same_terminal_projection(record: PrithviAnalysis, status: PrithviJobStatus) -> bool:
    def same_timestamp(left: datetime | None, right: datetime | None) -> bool:
        if left is None or right is None:
            return left is right
        # SQLite drops timezone offsets on round-trip; stored remote times are
        # written as UTC, so a naive SQLite value represents UTC here.
        left = left.replace(tzinfo=timezone.utc) if left.tzinfo is None else left.astimezone(timezone.utc)
        right = right.replace(tzinfo=timezone.utc) if right.tzinfo is None else right.astimezone(timezone.utc)
        return left == right

    expected = {
        "technical_status": status.technical_status,
        "current_stage": status.current_stage,
        "scientific_status": status.scientific_report_status,
        "safe_error_code": status.safe_error_code,
        "missing_data_reasons": status.missing_data_reasons,
        "provider_search_truncated": status.provider_search_truncated,
        "acquisition_selection_truncated": status.acquisition_selection_truncated,
        "report_generated": status.report_generated,
        "remote_execution_duration_seconds": status.execution_duration_seconds,
        "remote_created_at": status.created_at,
        "started_at": status.started_at,
        "finished_at": status.finished_at,
    }
    return all(
        same_timestamp(getattr(record, key), value)
        if key in {"remote_created_at", "started_at", "finished_at"}
        else getattr(record, key) == value
        for key, value in expected.items()
    )


def synchronize_prithvi_analysis(
    db: Session,
    analysis_id: UUID | str,
    status: PrithviJobStatus,
    *,
    expected_sync_revision: int,
    now: datetime | None = None,
) -> PrithviAnalysis:
    """CAS-apply one validated remote poll without regressing local state.

    The caller fetches remotely without a DB transaction, captures the current
    sync revision first, then calls this function in its short write transaction.
    A stale revision is a local conflict; it is safe to refetch status later.
    """
    local_id = _normalize_analysis_id(analysis_id)
    if (
        not isinstance(expected_sync_revision, int)
        or isinstance(expected_sync_revision, bool)
        or not 0 <= expected_sync_revision < _MAX_DB_INTEGER
    ):
        raise PrithviInvalidStateUpdate()
    if not isinstance(status, PrithviJobStatus):
        raise PrithviInvalidStateUpdate()
    record = db.execute(
        select(PrithviAnalysis).where(PrithviAnalysis.id == local_id).with_for_update()
    ).scalar_one_or_none()
    if record is None:
        raise PrithviPlotNotAccessible()
    if record.submission_status != "accepted" or record.remote_analysis_id != status.analysis_id:
        raise PrithviInvalidStateUpdate()
    # A remote job is correlated to the public plot identity in the original
    # request. The current Plot.public_id may have changed since submission.
    _validate_job_status(status, record.plot_public_id_snapshot)
    if record.sync_revision != expected_sync_revision:
        raise PrithviStateConflict()
    ranks = {"queued": 0, "running": 1, "completed": 2, "failed": 2, "interrupted": 2}
    current = record.technical_status
    if current is None or ranks[status.technical_status] < ranks[current]:
        raise PrithviStateConflict()
    if _STAGE_RANK[status.current_stage] < _STAGE_RANK[record.current_stage]:
        raise PrithviStateConflict()
    if current in {"completed", "failed", "interrupted"}:
        if status.technical_status != current or not _same_terminal_projection(record, status):
            raise PrithviStateConflict()
    instant = _validated_now(now)
    result = db.execute(
        update(PrithviAnalysis).where(
            PrithviAnalysis.id == local_id,
            PrithviAnalysis.submission_status == "accepted",
            PrithviAnalysis.remote_analysis_id == status.analysis_id,
            PrithviAnalysis.sync_revision == expected_sync_revision,
        ).values(
            technical_status=status.technical_status,
            current_stage=status.current_stage,
            scientific_status=status.scientific_report_status,
            safe_error_code=_safe_code(status.safe_error_code),
            missing_data_reasons=list(status.missing_data_reasons),
            provider_search_truncated=status.provider_search_truncated,
            acquisition_selection_truncated=status.acquisition_selection_truncated,
            report_generated=status.report_generated,
            remote_execution_duration_seconds=status.execution_duration_seconds,
            remote_created_at=status.created_at,
            started_at=status.started_at,
            finished_at=status.finished_at,
            last_synced_at=instant,
            sync_revision=expected_sync_revision + 1,
            updated_at=instant,
        ).execution_options(synchronize_session=False)
    )
    if result.rowcount != 1:
        raise PrithviStateConflict()
    db.expire_all()
    return db.get(PrithviAnalysis, local_id, populate_existing=True)
