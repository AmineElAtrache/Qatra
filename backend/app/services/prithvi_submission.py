"""Internal submission and reconciliation orchestration for Prithvi.

These functions are not public API handlers. Any future route must perform
current plot authorization before calling them. SQLAlchemy sessions are opened,
used, committed, and closed inside worker threads; no database transaction spans
an HTTP request.
"""

from __future__ import annotations

import asyncio
import threading
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Callable
from uuid import UUID

from sqlalchemy.orm import Session

from app.core.database import SessionLocal
from app.domain.models import Plot, PrithviAnalysis
from app.services.prithvi_client import (
    PrithviAnalysisRequest,
    PrithviAmbiguousSubmission,
    PrithviClient,
    PrithviClientError,
    PrithviIdempotencyConflict,
    PrithviInvalidRequest,
    PrithviNotFound,
    PrithviQueueFull,
    PrithviRequestRejected,
    PrithviSubmissionNotSent,
    prithvi_request_fingerprint,
)
from app.services.prithvi_persistence import (
    PrithviInvalidStateUpdate,
    PrithviPlotNotAccessible,
    PrithviStateConflict,
    accept_prithvi_submission,
    attach_reconciled_prithvi_submission,
    claim_prithvi_submission,
    mark_prithvi_submission_not_transmitted,
    mark_prithvi_submission_rejected,
    mark_prithvi_submission_unknown,
)


PRITHVI_SUBMISSION_STALE_AFTER_SECONDS = 300
_ACTIVE_SUBMISSIONS: set[str] = set()
_ACTIVE_LOCK = threading.Lock()


class PrithviSubmissionNotClaimed(Exception):
    """The local record cannot be claimed and must not be resubmitted."""


class PrithviReconciliationUnresolved(Exception):
    """Remote lookup did not establish whether the submission was accepted."""


class PrithviReconciliationConflict(Exception):
    """Remote key, fingerprint, or plot identity does not match local input."""


class PrithviReconciliationNotStale(Exception):
    """The submission is too recent or active for conservative reconciliation."""


@dataclass(frozen=True)
class _SubmissionPlan:
    local_id: UUID
    request: PrithviAnalysisRequest | None


def _transaction(session_factory: Callable[[], Session], operation):
    db = session_factory()
    try:
        result = operation(db)
        db.commit()
        return result
    except BaseException:
        db.rollback()
        raise
    finally:
        db.close()


def _prepare_submission(session_factory: Callable[[], Session], analysis_id: UUID | str) -> _SubmissionPlan:
    def operation(db: Session) -> _SubmissionPlan:
        claimed = claim_prithvi_submission(db, analysis_id)
        record = db.get(PrithviAnalysis, UUID(str(analysis_id)))
        if record is None:
            raise PrithviPlotNotAccessible()
        if not claimed:
            if record.submission_status == "accepted":
                return _SubmissionPlan(record.id, None)
            raise PrithviSubmissionNotClaimed()
        plot = db.get(Plot, record.plot_id)
        if plot is None:
            raise PrithviPlotNotAccessible()
        request = PrithviAnalysisRequest(
            plot_id=record.plot_public_id_snapshot,
            geometry=record.geometry_snapshot,
            start_date=record.start_date,
            end_date=record.end_date,
            min_parcel_valid_pct=record.min_parcel_valid_pct,
            min_context_valid_pct=record.min_context_valid_pct,
            max_acquisitions=record.max_acquisitions,
        )
        return _SubmissionPlan(record.id, request)

    return _transaction(session_factory, operation)


def _load_local(session_factory: Callable[[], Session], analysis_id: UUID) -> PrithviAnalysis:
    def operation(db: Session) -> PrithviAnalysis:
        record = db.get(PrithviAnalysis, analysis_id)
        if record is None:
            raise PrithviPlotNotAccessible()
        return record

    return _transaction(session_factory, operation)


def _save_outcome(session_factory: Callable[[], Session], method, analysis_id: UUID, code: str) -> PrithviAnalysis:
    return _transaction(session_factory, lambda db: method(db, analysis_id, error_code=code))


def _mark_unknown_after_cancel(session_factory: Callable[[], Session], analysis_id: UUID) -> None:
    try:
        _save_outcome(session_factory, mark_prithvi_submission_unknown, analysis_id, "submission_cancelled")
    except Exception:
        # A failed local write leaves `submitting`; stale reconciliation uses
        # the same durable key after the configured conservative age.
        return


async def submit_prithvi_analysis(
    client: PrithviClient,
    analysis_id: UUID | str,
    *,
    session_factory: Callable[[], Session] | None = None,
) -> PrithviAnalysis:
    """Claim, commit, submit once by local UUID, then persist a safe outcome.

    Authorization is intentionally outside this internal function and must be
    enforced by every future public caller. All DB work runs in worker threads.
    """
    session_factory = session_factory or SessionLocal
    local_id = UUID(str(analysis_id))
    plan = await asyncio.to_thread(_prepare_submission, session_factory, local_id)
    if plan.request is None:
        return await asyncio.to_thread(_load_local, session_factory, local_id)

    with _ACTIVE_LOCK:
        _ACTIVE_SUBMISSIONS.add(str(local_id))
    try:
        try:
            accepted = await client.submit_analysis(plan.request, idempotency_key=local_id)
        except asyncio.CancelledError:
            cleanup = asyncio.create_task(
                asyncio.to_thread(_mark_unknown_after_cancel, session_factory, local_id)
            )
            try:
                await asyncio.shield(cleanup)
            except asyncio.CancelledError:
                pass
            raise
        except PrithviSubmissionNotSent:
            return await asyncio.to_thread(
                _save_outcome, session_factory, mark_prithvi_submission_not_transmitted,
                local_id, "connection_not_transmitted",
            )
        except (PrithviRequestRejected, PrithviInvalidRequest):
            return await asyncio.to_thread(
                _save_outcome, session_factory, mark_prithvi_submission_rejected,
                local_id, "request_rejected",
            )
        except PrithviQueueFull:
            return await asyncio.to_thread(
                _save_outcome, session_factory, mark_prithvi_submission_rejected,
                local_id, "queue_full",
            )
        except (PrithviAmbiguousSubmission, PrithviIdempotencyConflict):
            return await asyncio.to_thread(
                _save_outcome, session_factory, mark_prithvi_submission_unknown,
                local_id, "submission_ambiguous",
            )
        except PrithviClientError:
            # An unexpected client failure during POST is conservatively
            # ambiguous; no retry is attempted.
            return await asyncio.to_thread(
                _save_outcome, session_factory, mark_prithvi_submission_unknown,
                local_id, "submission_client_error",
            )

        def persist_acceptance(db: Session) -> PrithviAnalysis:
            return accept_prithvi_submission(db, local_id, accepted)

        # If this write fails after remote admission, the durable remote key
        # allows later reconciliation. Never repeat the POST here.
        return await asyncio.to_thread(_transaction, session_factory, persist_acceptance)
    finally:
        with _ACTIVE_LOCK:
            _ACTIVE_SUBMISSIONS.discard(str(local_id))


def _utc(value: datetime) -> datetime:
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


@dataclass(frozen=True)
class _ReconciliationInput:
    record: PrithviAnalysis
    request: PrithviAnalysisRequest


def _load_reconciliation_input(
    session_factory: Callable[[], Session], analysis_id: UUID
) -> _ReconciliationInput:
    def operation(db: Session) -> _ReconciliationInput:
        record = db.get(PrithviAnalysis, analysis_id)
        if record is None:
            raise PrithviPlotNotAccessible()
        if record.submission_status not in {"unknown", "submitting"}:
            raise PrithviStateConflict()
        plot = db.get(Plot, record.plot_id)
        if plot is None:
            raise PrithviPlotNotAccessible()
        return _ReconciliationInput(
            record,
            PrithviAnalysisRequest(
                plot_id=record.plot_public_id_snapshot,
                geometry=record.geometry_snapshot,
                start_date=record.start_date,
                end_date=record.end_date,
                min_parcel_valid_pct=record.min_parcel_valid_pct,
                min_context_valid_pct=record.min_context_valid_pct,
                max_acquisitions=record.max_acquisitions,
            ),
        )

    return _transaction(session_factory, operation)


async def reconcile_prithvi_submission(
    client: PrithviClient,
    analysis_id: UUID | str,
    *,
    session_factory: Callable[[], Session] | None = None,
    now: datetime | None = None,
    stale_after_seconds: int = PRITHVI_SUBMISSION_STALE_AFTER_SECONDS,
) -> PrithviAnalysis:
    """Explicitly reconcile a stale `unknown` or abandoned `submitting` row.

    A key lookup returning 404 is inconclusive and leaves the local state
    untouched. It never causes a resubmission. The process-local active set
    excludes live work in this backend process; the 300-second minimum age is
    a conservative fallback after process loss. There is no multi-process
    lease, scheduler, or distributed coordination in this phase.
    """
    session_factory = session_factory or SessionLocal
    local_id = UUID(str(analysis_id))
    if (
        not isinstance(stale_after_seconds, int)
        or isinstance(stale_after_seconds, bool)
        or stale_after_seconds < PRITHVI_SUBMISSION_STALE_AFTER_SECONDS
    ):
        raise PrithviReconciliationNotStale()
    with _ACTIVE_LOCK:
        if str(local_id) in _ACTIVE_SUBMISSIONS:
            raise PrithviReconciliationNotStale()
    loaded = await asyncio.to_thread(_load_reconciliation_input, session_factory, local_id)
    started = loaded.record.submission_started_at
    instant = _utc(now or datetime.now(timezone.utc))
    if started is None or instant - _utc(started) < timedelta(seconds=stale_after_seconds):
        raise PrithviReconciliationNotStale()

    try:
        remote = await client.get_analysis_by_idempotency_key(local_id)
    except PrithviNotFound:
        raise PrithviReconciliationUnresolved() from None
    expected_fingerprint = prithvi_request_fingerprint(loaded.request)
    if (
        remote.idempotency_key != local_id
        or remote.request_fingerprint != expected_fingerprint
        or remote.job.plot_id != loaded.record.plot_public_id_snapshot
    ):
        raise PrithviReconciliationConflict()

    def attach(db: Session) -> PrithviAnalysis:
        return attach_reconciled_prithvi_submission(
            db,
            local_id,
            remote,
            expected_fingerprint=expected_fingerprint,
            now=instant,
        )

    return await asyncio.to_thread(_transaction, session_factory, attach)
