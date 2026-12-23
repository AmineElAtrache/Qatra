"""Persistent, bounded, single-worker analysis job orchestration."""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import re
import shutil
import tempfile
import time
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from .schemas import AnalysisJobRecord, AnalysisRequest

logger = logging.getLogger("qatra.prithvi.jobs")


class JobQueueFull(Exception):
    pass


class JobManagerStopping(Exception):
    pass


class JobPersistenceError(Exception):
    pass


class IdempotencyConflict(Exception):
    """A durable key was reused for a different effective request."""


_FINGERPRINT_RE = re.compile(r"[0-9a-f]{64}\Z")


def normalize_idempotency_key(value: str | uuid.UUID) -> str:
    try:
        key = value if isinstance(value, uuid.UUID) else uuid.UUID(value)
    except (ValueError, TypeError, AttributeError):
        raise ValueError("invalid_idempotency_key") from None
    return str(key)


def analysis_request_fingerprint(request: AnalysisRequest) -> str:
    """Hash the validated effective request using stable UTF-8 JSON."""
    payload = request.model_dump(mode="json")
    canonical = json.dumps(
        payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
    ).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()


@dataclass
class _QueuedJob:
    record: AnalysisJobRecord
    request: AnalysisRequest


class AnalysisJobManager:
    """One event-loop worker; all blocking acquisition and inference run off-loop."""

    def __init__(
        self,
        data_root: Path,
        *,
        max_pending: int = 3,
        shutdown_timeout_seconds: float = 5.0,
        acquirer: Callable[..., Any],
        analysis_runner: Callable[..., dict],
        analysis_config_path: Path,
        publication_validator: Callable[[Path, dict], None] | None = None,
    ):
        if isinstance(max_pending, bool) or not isinstance(max_pending, int) or max_pending < 1:
            raise ValueError("invalid_job_queue_capacity")
        self.data_root = Path(data_root).resolve()
        self.jobs_root = self.data_root / "analyses"
        self.max_pending = max_pending
        self.shutdown_timeout_seconds = float(shutdown_timeout_seconds)
        self.acquirer = acquirer
        self.analysis_runner = analysis_runner
        self.analysis_config_path = Path(analysis_config_path)
        self.publication_validator = publication_validator
        self.model: Any | None = None
        self._queue: asyncio.Queue[_QueuedJob | None] = asyncio.Queue(maxsize=max_pending)
        self._jobs: dict[str, AnalysisJobRecord] = {}
        # Each keyed job.json stores its key and request fingerprint together
        # with the job snapshot; this map is only a rebuilt in-memory index.
        self._idempotency: dict[str, tuple[str, str]] = {}
        self._job_idempotency: dict[str, tuple[str, str]] = {}
        self._job_locks: dict[str, asyncio.Lock] = {}
        self._submission_lock = asyncio.Lock()
        self._worker_task: asyncio.Task | None = None
        self._active_id: str | None = None
        self._accepting = False
        self._recovered = False
        self._stopping = False
        self._worker_available = False
        self._storage_healthy = True

    @property
    def accepting(self) -> bool:
        return (
            self._accepting and not self._stopping and self._worker_available
            and self._storage_healthy and self._worker_task is not None
            and not self._worker_task.done()
        )

    async def recover(self) -> None:
        if self._recovered:
            return
        resolved_jobs_root = self.jobs_root.resolve()
        if resolved_jobs_root != self.data_root and self.data_root not in resolved_jobs_root.parents:
            raise ValueError("invalid_job_store_location")
        self.jobs_root.mkdir(parents=True, exist_ok=True)
        for directory in self.jobs_root.iterdir():
            if directory.is_symlink() or not directory.is_dir():
                continue
            try:
                job_id = str(uuid.UUID(directory.name))
                if job_id != directory.name.lower():
                    continue
                state_path = directory / "job.json"
                if state_path.is_symlink():
                    continue
                raw = await asyncio.to_thread(state_path.read_text, encoding="utf-8")
                payload = json.loads(raw)
                if not isinstance(payload, dict):
                    raise JobPersistenceError()
                record = AnalysisJobRecord.model_validate_json(raw)
                if str(record.analysis_id) != job_id:
                    continue
                stored_key = payload.get("idempotency_key")
                stored_fingerprint = payload.get("request_fingerprint")
                if (stored_key is None) != (stored_fingerprint is None):
                    raise JobPersistenceError()
                if stored_key is not None:
                    try:
                        normalized_key = normalize_idempotency_key(stored_key)
                    except ValueError:
                        raise JobPersistenceError() from None
                    if stored_key != normalized_key or not isinstance(stored_fingerprint, str) or not _FINGERPRINT_RE.fullmatch(stored_fingerprint):
                        raise JobPersistenceError()
                    if normalized_key in self._idempotency:
                        # Conflicting durable records make lookup ambiguous. Fail
                        # closed instead of selecting one of them arbitrarily.
                        raise JobPersistenceError()
                    self._idempotency[normalized_key] = (stored_fingerprint, job_id)
                    self._job_idempotency[job_id] = (normalized_key, stored_fingerprint)
                if record.technical_status in {"queued", "running"}:
                    finished = _utc_now()
                    record = record.model_copy(update={
                        "technical_status": "interrupted", "current_stage": "interrupted",
                        "finished_at": finished, "safe_error_code": "service_restarted",
                        "execution_duration_seconds": _duration(record.started_at, finished),
                    })
                    await self._persist(record)
                    self._log("job_interrupted", record, error_code="service_restarted", reason="restart_recovery")
                self._jobs[job_id] = record
            except FileNotFoundError:
                continue
            except JobPersistenceError:
                raise
            except Exception:
                # Corrupt state is not exposed and does not prevent service startup.
                logger.warning("job_state_recovery_skipped", extra={"reason": "invalid_persisted_state"})
        self._recovered = True

    async def start(self, model: Any) -> None:
        await self.recover()
        if self._worker_task is not None and not self._worker_task.done():
            raise RuntimeError("job_worker_already_started")
        self.model = model
        self._stopping = False
        self._storage_healthy = True
        self._worker_available = True
        self._accepting = True
        self._worker_task = asyncio.create_task(self._worker(), name="prithvi-analysis-worker")

    def lookup_by_idempotency_key(self, key: str | uuid.UUID) -> tuple[str, AnalysisJobRecord] | None:
        normalized = normalize_idempotency_key(key)
        indexed = self._idempotency.get(normalized)
        if indexed is None:
            return None
        fingerprint, job_id = indexed
        record = self.get(job_id)
        if record is None:
            raise JobPersistenceError()
        return fingerprint, record

    def find_matching_idempotent_request(
        self, key: str | uuid.UUID, request: AnalysisRequest
    ) -> AnalysisJobRecord | None:
        normalized = normalize_idempotency_key(key)
        indexed = self._idempotency.get(normalized)
        if indexed is None:
            return None
        fingerprint, job_id = indexed
        if analysis_request_fingerprint(request) != fingerprint:
            raise IdempotencyConflict()
        # Admission may be between durable write and in-memory queue insertion.
        # Let submit() wait for the lock and return that existing record.
        return self.get(job_id)

    async def submit(
        self, request: AnalysisRequest, idempotency_key: str | uuid.UUID | None = None
    ) -> AnalysisJobRecord:
        normalized_key = normalize_idempotency_key(idempotency_key) if idempotency_key is not None else None
        fingerprint = analysis_request_fingerprint(request) if normalized_key is not None else None
        async with self._submission_lock:
            if normalized_key is not None:
                existing = self._idempotency.get(normalized_key)
                if existing is not None:
                    existing_fingerprint, job_id = existing
                    if existing_fingerprint != fingerprint:
                        raise IdempotencyConflict()
                    record = self.get(job_id)
                    if record is None:
                        raise JobPersistenceError()
                    return record
            if not self.accepting:
                raise JobManagerStopping()
            if self._queue.full():
                raise JobQueueFull()
            job_id = uuid.uuid4()
            now = _utc_now()
            record = AnalysisJobRecord(
                analysis_id=job_id,
                plot_id=request.plot_id,
                technical_status="queued",
                current_stage="queued",
                created_at=now,
            )
            queued = _QueuedJob(record=record, request=request.model_copy(deep=True))
            job_id_text = str(job_id)
            if normalized_key is not None:
                self._idempotency[normalized_key] = (fingerprint, job_id_text)
                self._job_idempotency[job_id_text] = (normalized_key, fingerprint)
            try:
                await self._persist(record)
            except asyncio.CancelledError:
                # A thread-backed atomic write may complete after this task is
                # cancelled. Fail closed until recovery rebuilds the index.
                self._storage_healthy = False
                self._accepting = False
                raise
            except Exception as exc:
                if normalized_key is not None:
                    self._idempotency.pop(normalized_key, None)
                    self._job_idempotency.pop(job_id_text, None)
                raise JobPersistenceError() from exc
            # Persistence yields to the event loop. The worker may have failed
            # during that await; do not accept or enqueue work without a live
            # consumer.
            if not self.accepting:
                finished = _utc_now()
                interrupted = record.model_copy(update={
                    "technical_status": "interrupted", "current_stage": "interrupted",
                    "finished_at": finished, "safe_error_code": "worker_unavailable",
                    "execution_duration_seconds": 0.0,
                })
                try:
                    await self._persist(interrupted)
                except JobPersistenceError:
                    pass
                self._jobs[str(job_id)] = interrupted
                self._log("job_interrupted", interrupted, error_code="worker_unavailable", reason="admission_race")
                raise JobManagerStopping()
            self._jobs[str(job_id)] = record
            try:
                self._queue.put_nowait(queued)
            except asyncio.QueueFull as exc:
                # Do not leave a durable queued record that will never execute.
                # A keyed record remains mapped to the interrupted outcome.
                interrupted = record.model_copy(update={
                    "technical_status": "interrupted", "current_stage": "interrupted",
                    "finished_at": _utc_now(), "safe_error_code": "queue_admission_race",
                    "execution_duration_seconds": 0.0,
                })
                await self._persist(interrupted)
                self._jobs[str(job_id)] = interrupted
                raise JobManagerStopping() from exc
            self._log("job_accepted", record, queue_depth=self._queue.qsize())
            return record.model_copy(deep=True)

    def get(self, raw_id: str) -> AnalysisJobRecord | None:
        try:
            job_id = str(uuid.UUID(raw_id))
            if raw_id.lower() != job_id:
                return None
        except (ValueError, AttributeError, TypeError):
            return None
        record = self._jobs.get(job_id)
        if record is None:
            return None
        result = record.model_copy(deep=True)
        if result.technical_status == "running" and result.started_at is not None:
            result.execution_duration_seconds = _duration(result.started_at, _utc_now())
        return result

    async def stop(self) -> None:
        worker = self._worker_task
        async with self._submission_lock:
            self._accepting = False
            self._stopping = True
            # Exclude concurrent submissions while draining and recording the
            # abandoned queue. The active item has already left the queue.
            abandoned: list[_QueuedJob] = []
            while True:
                try:
                    item = self._queue.get_nowait()
                except asyncio.QueueEmpty:
                    break
                if item is not None:
                    abandoned.append(item)
                self._queue.task_done()
            for item in abandoned:
                try:
                    await self._finish_interrupted(item.record, "service_shutdown")
                except JobPersistenceError:
                    pass
            if worker is not None and not worker.done():
                self._queue.put_nowait(None)
        if worker is None or worker.done():
            self.model = None
            return
        try:
            await asyncio.wait_for(asyncio.shield(worker), timeout=self.shutdown_timeout_seconds)
            self.model = None
        except asyncio.TimeoutError:
            active = self._jobs.get(self._active_id or "")
            if active is not None and active.technical_status == "running":
                try:
                    await self._finish_interrupted(active, "shutdown_grace_period_expired")
                except JobPersistenceError:
                    pass
            logger.warning("job_worker_shutdown_timeout", extra={"timeout_seconds": self.shutdown_timeout_seconds})
            # Do not cancel the thread-backed operation: Python cannot forcibly
            # terminate a blocked Earth Engine, Rasterio or PyTorch call.

    async def _worker(self) -> None:
        unexpected = False
        try:
            while True:
                queued = await self._queue.get()
                if queued is None:
                    self._queue.task_done()
                    break
                self._active_id = str(queued.record.analysis_id)
                try:
                    await self._execute(queued)
                except JobPersistenceError:
                    active = self._jobs.get(self._active_id or "")
                    if active is not None:
                        try:
                            await self._finish_interrupted(active, "worker_unavailable")
                        except JobPersistenceError:
                            pass
                    unexpected = True
                    break
                except Exception:
                    await self._finish_failed(queued.record, "job_worker_failed")
                finally:
                    self._active_id = None
                    self._queue.task_done()
        except Exception:
            unexpected = True
        finally:
            if unexpected:
                self._accepting = False
                self._worker_available = False
                logger.error("job_worker_unavailable", extra={"reason": "worker_or_storage_failure"})
                await self._interrupt_pending("worker_unavailable")
            elif not self._stopping:
                # A worker that exits without a shutdown sentinel is not healthy.
                self._accepting = False
                self._worker_available = False
                logger.error("job_worker_unavailable", extra={"reason": "unexpected_worker_exit"})

    async def _interrupt_pending(self, code: str) -> None:
        while True:
            try:
                queued = self._queue.get_nowait()
            except asyncio.QueueEmpty:
                break
            if queued is not None:
                try:
                    await self._finish_interrupted(queued.record, code)
                except JobPersistenceError:
                    pass
            self._queue.task_done()

    async def _execute(self, queued: _QueuedJob) -> None:
        job_id = str(queued.record.analysis_id)
        record = self._jobs[job_id]
        started = _utc_now()
        if not await self._transition(record, {
            "technical_status": "running", "started_at": started, "current_stage": "acquiring",
        }):
            return
        record = self._jobs[job_id]
        self._log("job_started", record, stage=record.current_stage)
        self._log("job_stage_changed", record, stage=record.current_stage)
        request = queued.request
        job_root = self._job_directory(record.analysis_id)
        input_dir = job_root / "input"
        output_dir = job_root / "output"
        try:
            acquisition = await asyncio.to_thread(
                self.acquirer,
                request.geometry,
                request.plot_id,
                request.start_date,
                request.end_date,
                input_dir,
                min_parcel_valid_pct=request.min_parcel_valid_pct,
                min_context_valid_pct=request.min_context_valid_pct,
                max_acquisitions=request.max_acquisitions,
            )
            if self._is_terminal(job_id):
                await self._discard_interrupted_outputs(input_dir, output_dir)
                return
            metadata = acquisition.get("metadata", acquisition)
            discovery = acquisition.get("discovery", {})
            download = acquisition.get("download", {})
            missing = list(dict.fromkeys(
                list(metadata.get("missing_data_reasons", []))
                + list(discovery.get("missing_data_reasons", []))
                + list(download.get("missing_data_reasons", []))
            ))
            provider_truncated = bool(metadata.get("provider_search_truncated", False) or discovery.get("provider_search_truncated", False))
            selection_truncated = bool(metadata.get("acquisition_selection_truncated", False) or discovery.get("acquisition_selection_truncated", False))
            acquisition_is_partial = (
                metadata.get("status") == "partial"
                or download.get("status") == "partial"
                or discovery.get("execution_status") in {"partial", "complete_with_warnings"}
                or provider_truncated or selection_truncated
            )
            await self._transition(record, {
                "missing_data_reasons": missing,
                "provider_search_truncated": provider_truncated,
                "acquisition_selection_truncated": selection_truncated,
            })
            record = self._jobs[job_id]
            if record.technical_status == "interrupted":
                await self._discard_interrupted_outputs(input_dir, output_dir)
                return
            if discovery.get("execution_status") == "provider_error" or download.get("status") == "provider_error":
                await self._finish_failed(record, "hls_provider_failure", report_status="unavailable")
                return
            target_date = metadata.get("requested_target_date", metadata.get("target_date"))
            target_downloaded = metadata.get("target_downloaded", target_date is None)
            if target_date is not None and not target_downloaded:
                await self._finish_failed(record, "target_acquisition_failed", report_status="unavailable")
                return
            if target_date is None and not metadata.get("scenes"):
                # Only explicit, supported no-imagery outcomes may complete
                # without a scientific report. Other missing reports are failures.
                if set(missing).intersection({"no_scenes_found", "no_eligible_scenes"}):
                    await self._finish_completed(record, report_status="unavailable")
                else:
                    await self._finish_failed(record, "scientific_report_missing", report_status="unavailable")
                return
            if not await self._transition(record, {"current_stage": "analyzing"}):
                await self._discard_interrupted_outputs(input_dir, output_dir)
                return
            record = self._jobs[job_id]
            logger.info("job_stage_changed", extra={"analysis_id": str(record.analysis_id), "plot_id": record.plot_id, "stage": record.current_stage})
            report = await asyncio.to_thread(
                self.analysis_runner,
                input_dir,
                output_dir,
                self.analysis_config_path,
                model=self.model,
            )
            if self._is_terminal(job_id):
                await self._discard_interrupted_outputs(input_dir, output_dir)
                return
            report_status = report.get("execution_status", report.get("status")) if isinstance(report, dict) else None
            if report_status == "failed" or report_status not in {"complete", "partial", "unavailable"}:
                await self._finish_failed(record, "analysis_execution_failed")
                return
            report_generated = await self._finalize_scientific_report(
                report, output_dir, job_id=job_id, plot_id=record.plot_id,
                expected_target_date=target_date,
                provider_truncated=provider_truncated,
                selection_truncated=selection_truncated,
                acquisition_is_partial=acquisition_is_partial,
                acquisition_reasons=missing,
            )
            report_status = report.get("execution_status", report.get("status"))
            published = await self._finish_completed(record, report_status=report_status, report_generated=report_generated)
            if not published and self._is_terminal(job_id):
                await self._discard_interrupted_outputs(input_dir, output_dir)
        except JobPersistenceError:
            raise
        except Exception:
            current = self._jobs.get(job_id, record)
            if current.technical_status == "interrupted":
                await self._discard_interrupted_outputs(input_dir, output_dir)
                return
            code = "acquisition_failed" if current.current_stage == "acquiring" else "analysis_failed"
            await self._finish_failed(record, code)

    async def _finish_completed(self, record: AnalysisJobRecord, *, report_status: str, report_generated: bool = False) -> bool:
        if report_status not in {"complete", "partial", "unavailable"}:
            raise ValueError("invalid_scientific_report_status")
        if report_generated:
            output_dir = self._job_directory(record.analysis_id) / "output"
            report_path = output_dir / "report.json"
            try:
                if report_path.is_symlink() or not report_path.is_file() or report_path.stat().st_size <= 0:
                    raise ValueError("scientific_report_missing")
                payload = json.loads(
                    await asyncio.to_thread(report_path.read_text, encoding="utf-8"),
                    parse_constant=lambda _: (_ for _ in ()).throw(ValueError("nonfinite_json_value")),
                )
                if (
                    not isinstance(payload, dict)
                    or payload.get("analysis_id") != str(record.analysis_id)
                    or payload.get("plot_id") != record.plot_id
                    or payload.get("status") != report_status
                    or payload.get("execution_status") != report_status
                ):
                    raise ValueError("scientific_report_invalid")
                if self.publication_validator is not None:
                    await asyncio.to_thread(self.publication_validator, output_dir, payload)
            except Exception as exc:
                raise ValueError("scientific_report_invalid") from exc
        else:
            supported_unavailable = (
                report_status == "unavailable"
                and bool(set(record.missing_data_reasons).intersection({"no_scenes_found", "no_eligible_scenes"}))
            )
            if not supported_unavailable:
                raise ValueError("scientific_report_missing")
        finished = _utc_now()
        if not await self._transition(record, {
            "technical_status": "completed", "current_stage": "completed", "finished_at": finished,
            "execution_duration_seconds": _duration(record.started_at, finished),
            "scientific_report_status": report_status,
            "report_generated": report_generated,
        }):
            return False
        current = self._jobs[str(record.analysis_id)]
        self._log("job_completed", current, report_status=report_status, duration_seconds=current.execution_duration_seconds)
        return True

    async def _finish_failed(self, record: AnalysisJobRecord, code: str, *, report_status: str | None = None) -> None:
        finished = _utc_now()
        if not await self._transition(record, {
            "technical_status": "failed", "current_stage": "failed", "finished_at": finished,
            "execution_duration_seconds": _duration(record.started_at, finished),
            "safe_error_code": code, "scientific_report_status": report_status,
        }):
            return
        current = self._jobs[str(record.analysis_id)]
        self._log("job_failed", current, error_code=code, duration_seconds=current.execution_duration_seconds)

    async def _finish_interrupted(self, record: AnalysisJobRecord, code: str) -> None:
        finished = _utc_now()
        updates = {
            "technical_status": "interrupted", "current_stage": "interrupted", "finished_at": finished,
            "execution_duration_seconds": _duration(record.started_at, finished), "safe_error_code": code,
        }
        try:
            changed = await self._transition(record, updates)
        except JobPersistenceError:
            # A late thread must not publish success even if interruption cannot
            # be written durably. Startup recovery will repair the older state.
            job_id = str(record.analysis_id)
            current = self._jobs.get(job_id, record)
            if current.technical_status not in {"completed", "failed", "interrupted"}:
                self._jobs[job_id] = current.model_copy(update=updates)
            raise
        if not changed:
            return
        current = self._jobs[str(record.analysis_id)]
        self._log("job_interrupted", current, error_code=code, duration_seconds=current.execution_duration_seconds)

    async def _transition(self, record: AnalysisJobRecord, updates: dict[str, Any]) -> bool:
        job_id = str(record.analysis_id)
        lock = self._job_locks.setdefault(job_id, asyncio.Lock())
        async with lock:
            current = self._jobs.get(job_id, record)
            if current.technical_status in {"completed", "failed", "interrupted"}:
                return False
            candidate = current.model_copy(update=updates)
            # Persist the candidate before publishing it in memory. Status readers
            # therefore cannot observe a terminal state before durable replacement.
            await self._write_snapshot_unlocked(candidate)
            self._jobs[job_id] = candidate
            return True

    def _is_terminal(self, job_id: str) -> bool:
        current = self._jobs.get(job_id)
        return current is None or current.technical_status in {"completed", "failed", "interrupted"}

    async def _persist(self, record: AnalysisJobRecord) -> None:
        job_id = str(record.analysis_id)
        lock = self._job_locks.setdefault(job_id, asyncio.Lock())
        async with lock:
            await self._write_snapshot_unlocked(self._jobs.get(job_id, record))

    async def _write_snapshot_unlocked(self, record: AnalysisJobRecord) -> None:
        directory = self._job_directory(record.analysis_id)
        payload = record.model_dump(mode="json")
        idempotency = self._job_idempotency.get(str(record.analysis_id))
        if idempotency is not None:
            payload["idempotency_key"], payload["request_fingerprint"] = idempotency
        last_error: Exception | None = None
        for delay in (0.0, 0.01, 0.05):
            if delay:
                await asyncio.sleep(delay)
            try:
                await asyncio.to_thread(_atomic_write_json, directory / "job.json", payload)
                return
            except Exception as exc:
                last_error = exc
        self._storage_healthy = False
        self._accepting = False
        logger.error("job_storage_unavailable", extra={"reason": "state_persistence_failed"})
        raise JobPersistenceError() from last_error

    async def _finalize_scientific_report(
        self, report: dict, output_dir: Path, *, job_id: str, plot_id: str,
        expected_target_date: str | None,
        provider_truncated: bool, selection_truncated: bool,
        acquisition_is_partial: bool, acquisition_reasons: list[str],
    ) -> bool:
        if not isinstance(report, dict):
            raise ValueError("invalid_scientific_report")
        if report.get("status") != report.get("execution_status"):
            raise ValueError("scientific_report_status_mismatch")
        returned_report = report
        report_path = output_dir / "report.json"
        generated = report_path.is_file()
        if not generated:
            report_status = report.get("execution_status", report.get("status"))
            supported_unavailable = (
                report_status == "unavailable"
                and bool(set(acquisition_reasons).intersection({"no_scenes_found", "no_eligible_scenes"}))
            )
            if not supported_unavailable:
                raise ValueError("scientific_report_missing")
        persisted = None
        if generated:
            def load_report():
                return json.loads(report_path.read_text(encoding="utf-8"), parse_constant=lambda _: (_ for _ in ()).throw(ValueError("nonfinite_json_value")))
            persisted = await asyncio.to_thread(load_report)
            if not isinstance(persisted, dict):
                raise ValueError("invalid_scientific_report")
            if persisted.get("status") != report.get("status") or persisted.get("execution_status") != report.get("execution_status"):
                raise ValueError("scientific_report_status_mismatch")
            if persisted.get("status") != persisted.get("execution_status"):
                raise ValueError("scientific_report_status_mismatch")
            try:
                returned_id = str(uuid.UUID(report.get("analysis_id")))
            except (TypeError, ValueError, AttributeError) as exc:
                raise ValueError("scientific_report_identity_mismatch") from exc
            if returned_id != report.get("analysis_id"):
                raise ValueError("scientific_report_identity_mismatch")
            if persisted.get("analysis_id") != report.get("analysis_id"):
                raise ValueError("scientific_report_identity_mismatch")
            if persisted.get("plot_id") != plot_id or report.get("plot_id") != plot_id:
                raise ValueError("scientific_report_plot_mismatch")
            if report.get("target_date") != expected_target_date or persisted.get("target_date") != expected_target_date:
                raise ValueError("scientific_report_target_mismatch")
            report = persisted
        pipeline_id = report.get("analysis_id")
        if pipeline_id is not None and pipeline_id != job_id:
            report["pipeline_analysis_id"] = pipeline_id
        report["analysis_id"] = job_id
        report["plot_id"] = plot_id
        report["provider_search_truncated"] = provider_truncated
        report["acquisition_selection_truncated"] = selection_truncated
        report["missing_data_reasons"] = list(dict.fromkeys(
            list(report.get("missing_data_reasons", [])) + acquisition_reasons
        ))
        if acquisition_is_partial and (report.get("execution_status") == "complete" or report.get("status") == "complete"):
            report["execution_status"] = "partial"
            report["status"] = "partial"
        # Update the returned report for status aggregation and persist canonical
        # identity/provenance before terminal job publication.
        if report is not returned_report:
            returned_report.clear()
            returned_report.update(report)
            report = returned_report
        if generated:
            if self.publication_validator is not None:
                await asyncio.to_thread(self.publication_validator, output_dir, report)
            await asyncio.to_thread(_atomic_write_json, report_path, report)
        return generated

    async def _discard_interrupted_outputs(self, input_dir: Path, output_dir: Path) -> None:
        job_root = input_dir.parent.resolve()
        for candidate in (input_dir, output_dir):
            try:
                resolved = candidate.resolve()
                if not candidate.is_symlink() and resolved.parent == job_root and candidate.name in {"input", "output"}:
                    await asyncio.to_thread(shutil.rmtree, resolved, True)
            except Exception:
                logger.warning("interrupted_job_output_cleanup_failed", extra={"reason": "safe_cleanup_failed"})

    def _job_directory(self, job_id: uuid.UUID) -> Path:
        jobs_root = self.jobs_root.resolve()
        if jobs_root != self.data_root and self.data_root not in jobs_root.parents:
            raise ValueError("invalid_job_directory")
        directory = self.jobs_root / str(job_id)
        if directory.is_symlink():
            raise ValueError("invalid_job_directory")
        if directory.resolve().parent != jobs_root:
            raise ValueError("invalid_job_directory")
        return directory

    @staticmethod
    def _log(event: str, record: AnalysisJobRecord, **fields: Any) -> None:
        logger.info(event, extra={"analysis_id": str(record.analysis_id), "plot_id": record.plot_id, **fields})


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _duration(started: datetime | None, finished: datetime) -> float:
    return max(0.0, (finished - started).total_seconds()) if started else 0.0


def _atomic_write_json(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=".job-", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(payload, stream, allow_nan=False, separators=(",", ":"))
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)
