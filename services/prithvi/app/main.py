"""FastAPI lifecycle and lightweight introspection for the Prithvi service."""
from __future__ import annotations

import logging
import json
import math
import os
import re
import sys
import stat
import time
import uuid
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from pathlib import PurePosixPath
from typing import Any, Callable, Literal, Mapping

from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
import rasterio
from rasterio.windows import Window
from PIL import Image

from .acquisition import BANDS, prepare_hls_dataset, validate_date_range, validate_geometry, validate_plot_id
from .pipeline import LIMITATIONS, load_analysis_config, run_analysis
from .preprocessing import HLSPreprocessor
from .feature_extractor import PrithviFeatureExtractor
from .schemas import (
    AnalysisJobAccepted, AnalysisJobRecord, AnalysisRequest, ArtifactCatalogItem,
    ArtifactCatalogResponse, ArtifactManifestEntry, HealthResponse, ModelInfoResponse,
    ReadyResponse, ScientificReportResponse, IdempotencyLookupResponse,
)
from .job_manager import (
    AnalysisJobManager, IdempotencyConflict, JobManagerStopping,
    JobPersistenceError, JobQueueFull, normalize_idempotency_key,
)

logger = logging.getLogger("qatra.prithvi.service")
LifecycleState = Literal["initializing", "ready", "failed", "stopping"]
ModelLoader = Callable[["ServiceSettings"], Any]

_ARTIFACTS = {
    "change_map": ("change/prithvi_change_map.tif", "Prithvi change map", "change_map", "image/tiff"),
    "change_patch_coverage": ("change/patch_valid_coverage.tif", "Change patch coverage", "quality_map", "image/tiff"),
    "prithvi_anomaly_zscore": ("anomaly/anomaly_zscore.tif", "Prithvi anomaly z-score", "anomaly_map", "image/tiff"),
    "prithvi_anomaly_mask": ("anomaly/anomaly_mask.tif", "Prithvi anomaly mask", "anomaly_map", "image/tiff"),
    "anomaly_quality_class": ("anomaly/anomaly_quality_class.tif", "Anomaly quality class", "quality_map", "image/tiff"),
    "anomaly_patch_coverage": ("anomaly/patch_valid_coverage.tif", "Anomaly patch coverage", "quality_map", "image/tiff"),
    "neighborhood_quality": ("anomaly/neighborhood_quality.tif", "Neighborhood quality", "quality_map", "image/tiff"),
    "ndvi_anomaly_zscore": ("comparison/ndvi_anomaly_zscore.tif", "NDVI anomaly z-score", "comparison_map", "image/tiff"),
    "ndmi_anomaly_zscore": ("comparison/ndmi_anomaly_zscore.tif", "NDMI anomaly z-score", "comparison_map", "image/tiff"),
    "anomaly_comparison": ("comparison/anomaly_comparison.tif", "Anomaly comparison", "comparison_map", "image/tiff"),
    "advanced_satellite_analysis": ("advanced_satellite_analysis.png", "Advanced satellite analysis", "visualization", "image/png"),
    "anomaly_explanation": ("explanation/anomaly_explanation.json", "Anomaly evidence", "anomaly_evidence", "application/json"),
    "prithvi_spectral_influence": ("explanation/spectral_xai.json", "Spectral band sensitivity", "anomaly_evidence", "application/json"),
    "prithvi_spectral_influence_plot": ("explanation/spectral_xai.png", "Spectral band sensitivity chart", "visualization", "image/png"),
}
_ARTIFACTS_BY_PATH = {entry[0]: (key, *entry[1:]) for key, entry in _ARTIFACTS.items()}
_LEGITIMATE_UNAVAILABLE_REASONS = {"no_scenes_found", "no_eligible_scenes"}
_MAX_REPORT_BYTES = 32 * 1024 * 1024


def _anomaly_mask_preview_rgba(values, valid):
    """Farmer map colors: valid normal, anomaly, and transparent nodata."""
    import numpy as np
    rgba = np.zeros((*values.shape, 4), dtype=np.uint8)
    rgba[valid & (values <= 0)] = (52, 145, 91, 105)
    rgba[valid & (values > 0)] = (214, 69, 65, 205)
    return rgba


def _production_acquirer(analysis_config_path: Path) -> Callable[..., dict]:
    """Use the same validated analysis configuration for acquisition and inference."""
    def acquire_for_analysis(
        geometry, plot_id, start_date, end_date, output_dir, *,
        min_parcel_valid_pct, min_context_valid_pct, max_acquisitions,
    ):
        config = load_analysis_config(analysis_config_path)
        config.update({
            "min_parcel_valid_pct": min_parcel_valid_pct,
            "min_context_valid_pct": min_context_valid_pct,
            "max_acquisitions": max_acquisitions,
        })
        return prepare_hls_dataset(
            plot_id, geometry, start_date, end_date, config, output_dir,
        )
    return acquire_for_analysis


def _safe_report_value(value: Any, key: str = "") -> None:
    forbidden_key = re.compile(r"(?i)(password|secret|credential|token|url|traceback|exception|raw.?error|error.?detail|error.?message|provider.?error|(^|_)error($|_))")
    if forbidden_key.search(key):
        raise ValueError("unsafe_report_content")
    if isinstance(value, dict):
        for child_key, child in value.items():
            _safe_report_value(child, str(child_key))
    elif isinstance(value, list):
        for child in value:
            _safe_report_value(child, key)
    elif isinstance(value, float) and not math.isfinite(value):
        raise ValueError("nonfinite_report_value")
    elif isinstance(value, str):
        if re.search(r"(?i)(https?://|file://|[A-Z]:[\\/]|\\\\)", value) or value.startswith("/") or re.search(r"(?:^|\s)/[A-Za-z0-9_.-]+/", value):
            raise ValueError("unsafe_report_content")


def _job_output_directory(manager: AnalysisJobManager, record: AnalysisJobRecord) -> Path:
    job_root = manager._job_directory(record.analysis_id)
    output = job_root / "output"
    if output.is_symlink():
        raise ValueError("unsafe_output_directory")
    resolved_job = job_root.resolve(strict=True)
    resolved_output = output.resolve()
    if resolved_output.parent != resolved_job or resolved_job.parent != manager.jobs_root.resolve():
        raise ValueError("unsafe_output_directory")
    return output


def _verified_output_file(output_root: Path, relative: str, *, expected_size: int | None = None) -> Path:
    if not isinstance(relative, str) or "\\" in relative or not re.fullmatch(r"[A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)*", relative):
        raise ValueError("invalid_artifact_manifest")
    rel = PurePosixPath(relative)
    if rel.is_absolute() or any(part in {"", ".", ".."} for part in rel.parts):
        raise ValueError("invalid_artifact_manifest")
    root = output_root.resolve(strict=True)
    if output_root.is_symlink() or not output_root.is_dir():
        raise ValueError("unsafe_output_directory")
    candidate = output_root
    for part in rel.parts:
        candidate = candidate / part
        if candidate.is_symlink():
            raise ValueError("unsafe_artifact_path")
    resolved = candidate.resolve(strict=True)
    if root not in resolved.parents:
        raise ValueError("unsafe_artifact_path")
    info = candidate.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_size <= 0 or getattr(info, "st_nlink", 1) != 1:
        raise ValueError("invalid_artifact_file")
    if expected_size is not None and info.st_size != expected_size:
        raise ValueError("artifact_manifest_size_mismatch")
    return candidate


def _validated_manifest(output_root: Path, payload: dict) -> list[dict[str, Any]]:
    manifest = payload.get("artifact_manifest")
    if not isinstance(manifest, list):
        raise ValueError("invalid_artifact_manifest")
    seen: set[str] = set()
    validated = []
    for raw in manifest:
        if not isinstance(raw, dict) or not isinstance(raw.get("artifact_id"), str) or isinstance(raw.get("size_bytes"), bool) or not isinstance(raw.get("size_bytes"), int):
            raise ValueError("invalid_artifact_manifest")
        entry = ArtifactManifestEntry.model_validate(raw)
        if entry.artifact_id in seen:
            raise ValueError("duplicate_artifact_manifest_entry")
        seen.add(entry.artifact_id)
        path = _verified_output_file(output_root, entry.artifact_id, expected_size=entry.size_bytes)
        if entry.artifact_id in _ARTIFACTS_BY_PATH:
            _validate_supported_artifact(path, entry.artifact_id)
        validated.append(entry.model_dump())
    return validated


def _validate_supported_artifact(path: Path, relative: str) -> None:
    if relative.endswith(".tif"):
        with rasterio.open(path) as raster:
            if raster.driver != "GTiff" or raster.count < 1 or raster.width < 1 or raster.height < 1:
                raise ValueError("invalid_geotiff_artifact")
            raster.read(1, window=Window(0, 0, 1, 1))
    elif relative.endswith(".png"):
        with Image.open(path) as image:
            image.verify()
    elif relative.endswith(".json"):
        value = json.loads(path.read_text(encoding="utf-8"), parse_constant=lambda _: (_ for _ in ()).throw(ValueError("nonfinite_json_value")))
        _safe_report_value(value)


def _unavailable_report(record: AnalysisJobRecord) -> dict[str, Any]:
    reason = next((x for x in record.missing_data_reasons if x in _LEGITIMATE_UNAVAILABLE_REASONS), None)
    if reason is None or record.report_generated:
        raise HTTPException(status_code=500, detail="scientific_report_missing")
    component = {"status": "unavailable", "reason": reason}
    return {
        "analysis_id": record.analysis_id,
        "pipeline_analysis_id": None,
        "plot_id": record.plot_id,
        "model": "Prithvi-EO-2.0-tiny-TL",
        "model_version": "pretrained",
        "execution_status": "unavailable",
        "status": "unavailable",
        "scientific_maturity": "experimental",
        "acquisition_dates": [],
        "target_date": None,
        "historical_reference_dates": [],
        "acquisition_metadata": [],
        "quality": [],
        "spatial": {},
        "model_config": {},
        "change_detection": dict(component),
        "anomaly_detection": dict(component),
        "ndvi_ndmi_comparison": dict(component),
        "visualization": dict(component),
        "anomaly_evidence": dict(component),
        "artifact_manifest": [],
        "missing_data_reasons": list(record.missing_data_reasons),
        "scientific_limitations": list(LIMITATIONS),
        "provider_search_truncated": record.provider_search_truncated,
        "acquisition_selection_truncated": record.acquisition_selection_truncated,
    }


def _load_completed_report(manager: AnalysisJobManager, record: AnalysisJobRecord) -> tuple[dict[str, Any], Path | None]:
    try:
        output = _job_output_directory(manager, record)
    except (OSError, ValueError):
        raise HTTPException(status_code=500, detail="scientific_report_invalid") from None
    report_path = output / "report.json"
    if report_path.is_symlink():
        raise HTTPException(status_code=500, detail="scientific_report_invalid")
    if not report_path.exists():
        return _unavailable_report(record), None
    try:
        report_file = _verified_output_file(output, "report.json")
        if report_file.stat().st_size > _MAX_REPORT_BYTES:
            raise ValueError("scientific_report_too_large")
        payload = json.loads(
            report_path.read_text(encoding="utf-8"),
            parse_constant=lambda _: (_ for _ in ()).throw(ValueError("nonfinite_json_value")),
        )
        if not isinstance(payload, dict):
            raise ValueError("invalid_scientific_report")
        _safe_report_value(payload)
        if payload.get("analysis_id") != str(record.analysis_id) or payload.get("plot_id") != record.plot_id:
            raise ValueError("scientific_report_identity_mismatch")
        if payload.get("status") != record.scientific_report_status or payload.get("execution_status") != record.scientific_report_status:
            raise ValueError("scientific_report_status_mismatch")
        if type(payload.get("provider_search_truncated")) is not bool or payload["provider_search_truncated"] != record.provider_search_truncated:
            raise ValueError("scientific_report_truncation_mismatch")
        if type(payload.get("acquisition_selection_truncated")) is not bool or payload["acquisition_selection_truncated"] != record.acquisition_selection_truncated:
            raise ValueError("scientific_report_truncation_mismatch")
        reasons = payload.get("missing_data_reasons")
        if not isinstance(reasons, list) or not set(record.missing_data_reasons).issubset(reasons):
            raise ValueError("scientific_report_missing_reason_mismatch")
        manifest = _validated_manifest(output, payload)
        payload["artifact_manifest"] = [entry for entry in manifest if entry["artifact_id"] in _ARTIFACTS_BY_PATH]
        response = ScientificReportResponse.model_validate(payload).model_dump(mode="json", by_alias=True)
        return response, output
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(status_code=500, detail="scientific_report_invalid") from None


def _catalog_items(analysis_id: uuid.UUID, payload: dict, output_root: Path) -> ArtifactCatalogResponse:
    items = []
    for entry in payload.get("artifact_manifest", []):
        mapping = _ARTIFACTS_BY_PATH.get(entry["artifact_id"])
        if mapping is None:
            continue
        artifact_id, display_name, artifact_type, media_type = mapping
        items.append(ArtifactCatalogItem(
            artifact_id=artifact_id,
            display_name=display_name,
            artifact_type=artifact_type,
            media_type=media_type,
            size_bytes=entry["size_bytes"],
            retrieval_url=f"/internal/v1/analyses/{analysis_id}/artifacts/{artifact_id}",
        ))
    return ArtifactCatalogResponse(analysis_id=analysis_id, artifacts=items)


def _validate_report_publication(output_root: Path, payload: dict) -> None:
    """Validate the report contract and every manifest entry before job completion."""
    _safe_report_value(payload)
    _validated_manifest(output_root, payload)
    ScientificReportResponse.model_validate(payload)


@dataclass(frozen=True)
class ServiceSettings:
    data_root: Path
    model_config_path: Path
    analysis_config_path: Path
    device: str = "cpu"
    cpu_threads: int = 2
    enable_docs: bool = False
    log_level: str = "INFO"
    max_pending_jobs: int = 3
    job_shutdown_timeout_seconds: float = 5.0

    def __post_init__(self):
        if type(self.enable_docs) is not bool:
            raise ValueError("invalid_service_configuration")
        if not isinstance(self.log_level, str) or self.log_level.upper() not in {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}:
            raise ValueError("invalid_service_configuration")
        if isinstance(self.max_pending_jobs, bool) or not isinstance(self.max_pending_jobs, int) or not 1 <= self.max_pending_jobs <= 100:
            raise ValueError("invalid_service_configuration")
        if isinstance(self.job_shutdown_timeout_seconds, bool) or not isinstance(self.job_shutdown_timeout_seconds, (int, float)) or not math.isfinite(float(self.job_shutdown_timeout_seconds)) or not 0.1 <= float(self.job_shutdown_timeout_seconds) <= 60:
            raise ValueError("invalid_service_configuration")

    @classmethod
    def from_env(cls, environ: Mapping[str, str] | None = None) -> "ServiceSettings":
        env = os.environ if environ is None else environ
        service_dir = Path(__file__).resolve().parents[1]
        try:
            data_value = env.get("PRITHVI_DATA_ROOT", "/data")
            model_value = env.get("PRITHVI_MODEL_CONFIG", env.get("PRITHVI_CONFIG", str(service_dir / "config" / "prithvi_config.json")))
            analysis_value = env.get("PRITHVI_ANALYSIS_CONFIG", str(service_dir / "config" / "analysis_config.json"))
            device = env.get("PRITHVI_DEVICE", "cpu").strip().lower()
            threads_raw = env.get("PRITHVI_CPU_THREADS", "2")
            threads = int(threads_raw)
            docs_raw = env.get("PRITHVI_ENABLE_DOCS", "false").strip().lower()
            if docs_raw not in {"true", "false"}:
                raise ValueError
            enable_docs = docs_raw == "true"
            log_level = env.get("PRITHVI_LOG_LEVEL", "INFO").strip().upper()
            max_pending_jobs = int(env.get("PRITHVI_MAX_PENDING_JOBS", "3"))
            shutdown_timeout = float(env.get("PRITHVI_JOB_SHUTDOWN_TIMEOUT_SECONDS", "5"))
            if not data_value.strip() or not model_value.strip() or not analysis_value.strip():
                raise ValueError
            if device != "cpu" and not re.fullmatch(r"cuda(?::[0-9]+)?", device):
                raise ValueError
            if threads < 1 or threads > 64:
                raise ValueError
            if log_level not in {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}:
                raise ValueError
            if not 1 <= max_pending_jobs <= 100 or not 0.1 <= shutdown_timeout <= 60:
                raise ValueError
        except (AttributeError, TypeError, ValueError, OverflowError) as exc:
            raise ValueError("invalid_service_configuration") from exc
        return cls(
            data_root=Path(data_value).expanduser().resolve(),
            model_config_path=Path(model_value).expanduser().resolve(),
            analysis_config_path=Path(analysis_value).expanduser().resolve(),
            device=device,
            cpu_threads=threads,
            enable_docs=enable_docs,
            log_level=log_level,
            max_pending_jobs=max_pending_jobs,
            job_shutdown_timeout_seconds=shutdown_timeout,
        )


@dataclass
class ServiceRuntime:
    lifecycle: LifecycleState = "initializing"
    model: Any | None = None
    settings: ServiceSettings | None = None
    model_load_seconds: float | None = None
    failure_type: str | None = None
    configuration_failure_type: str | None = None
    job_manager: AnalysisJobManager | None = None


class _StructuredFormatter(logging.Formatter):
    """Render application event names and extra fields as one JSON log line."""
    _reserved = set(logging.makeLogRecord({}).__dict__) | {"message", "asctime"}

    def format(self, record: logging.LogRecord) -> str:
        payload = {
            "timestamp": time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(record.created)),
            "level": record.levelname,
            "logger": record.name,
            "event": record.getMessage(),
        }
        payload.update({key: value for key, value in record.__dict__.items() if key not in self._reserved and not key.startswith("_")})
        return json.dumps(payload, default=str, separators=(",", ":"), allow_nan=False)


def _configure_application_logging(level_name: str) -> logging.Logger:
    """Configure only qatra.prithvi, idempotently; leave Uvicorn/root alone."""
    namespace = logging.getLogger("qatra.prithvi")
    namespace.setLevel(getattr(logging, level_name.upper()))
    namespace.propagate = False
    owned = [handler for handler in namespace.handlers if getattr(handler, "_qatra_prithvi_handler", False)]
    if owned:
        handler = owned[0]
        for duplicate in owned[1:]:
            namespace.removeHandler(duplicate)
            duplicate.close()
        handler.setLevel(logging.NOTSET)
        handler.setFormatter(_StructuredFormatter())
    else:
        handler = logging.StreamHandler(sys.stderr)
        handler._qatra_prithvi_handler = True
        handler.setLevel(logging.NOTSET)
        handler.setFormatter(_StructuredFormatter())
        namespace.addHandler(handler)
    return namespace


def _load_pretrained_model(settings: ServiceSettings) -> PrithviFeatureExtractor:
    """Build one existing feature extractor/model for this service process."""
    import torch

    analysis_cfg = load_analysis_config(settings.analysis_config_path)
    if settings.device == "cpu":
        torch.set_num_threads(settings.cpu_threads)
    preprocessor = HLSPreprocessor(
        str(settings.model_config_path),
        min_valid_pct=analysis_cfg.get("min_valid_pct", 90),
    )
    return PrithviFeatureExtractor(preprocessor, device=settings.device)


def _model_metadata(runtime: ServiceRuntime) -> ModelInfoResponse:
    extractor = runtime.model
    preprocessor = extractor.preprocessor
    config = preprocessor.config
    image_size = config["img_size"]
    if isinstance(image_size, (list, tuple)):
        dimensions = (int(image_size[-2]), int(image_size[-1]))
    else:
        dimensions = (int(image_size), int(image_size))
    patch_size = int(preprocessor.patch_size)
    resolution = float(load_analysis_config(runtime.settings.analysis_config_path).get("resolution", 30))
    return ModelInfoResponse(
        model_name="Prithvi-EO-2.0-tiny-TL",
        model_version="Tiny-TL pretrained",
        pretrained=True,
        device=str(extractor.device),
        expected_spectral_bands=list(BANDS),
        input_dimensions=dimensions,
        source_resolution_m=resolution,
        patch_size_pixels=patch_size,
        patch_resolution_m=resolution * patch_size,
        embedding_dimension=int(extractor.embedding_dim),
        scientific_maturity="experimental",
        analysis_scope="surrounding_context",
    )


def create_app(
    *,
    settings: ServiceSettings | None = None,
    model_loader: ModelLoader | None = None,
    job_acquirer: Callable[..., Any] | None = None,
    analysis_runner: Callable[..., dict] | None = None,
) -> FastAPI:
    configuration_failure_type = None
    try:
        effective_settings = settings if settings is not None else ServiceSettings.from_env()
        # Validate directly constructed/injected dataclass instances as well.
        effective_settings.__post_init__()
    except Exception as exc:
        configuration_failure_type = type(exc).__name__
        # Keep a minimal live app with docs disabled; readiness will report failed.
        effective_settings = ServiceSettings.from_env({})
    _configure_application_logging(effective_settings.log_level)
    runtime = ServiceRuntime(settings=effective_settings, configuration_failure_type=configuration_failure_type)

    @asynccontextmanager
    async def lifespan(application: FastAPI):
        runtime.lifecycle = "initializing"
        runtime.model = None
        runtime.failure_type = None
        logger.info("service_starting", extra={"lifecycle": runtime.lifecycle, "model_name": "Prithvi-EO-2.0-tiny-TL"})
        manager = AnalysisJobManager(
            runtime.settings.data_root,
            max_pending=runtime.settings.max_pending_jobs,
            shutdown_timeout_seconds=runtime.settings.job_shutdown_timeout_seconds,
            acquirer=job_acquirer if job_acquirer is not None else _production_acquirer(runtime.settings.analysis_config_path),
            analysis_runner=analysis_runner or run_analysis,
            analysis_config_path=runtime.settings.analysis_config_path,
            publication_validator=_validate_report_publication,
        )
        runtime.job_manager = manager
        application.state.job_manager = manager
        try:
            if runtime.configuration_failure_type:
                raise ValueError("invalid_service_configuration")
            await manager.recover()
            started = time.perf_counter()
            loader = model_loader or _load_pretrained_model
            logger.info("model_loading_started", extra={"model_name": "Prithvi-EO-2.0-tiny-TL", "device": runtime.settings.device})
            runtime.model = loader(runtime.settings)
            if runtime.model is None:
                raise RuntimeError("model_loader_returned_none")
            await manager.start(runtime.model)
            runtime.model_load_seconds = time.perf_counter() - started
            runtime.lifecycle = "ready"
            logger.info(
                "service_ready",
                extra={"lifecycle": runtime.lifecycle, "model_name": "Prithvi-EO-2.0-tiny-TL", "device": str(getattr(runtime.model, "device", runtime.settings.device)), "model_load_seconds": runtime.model_load_seconds},
            )
        except Exception as exc:
            runtime.model = None
            runtime.failure_type = type(exc).__name__
            runtime.lifecycle = "failed"
            logger.error(
                "service_initialization_failed",
                extra={"lifecycle": runtime.lifecycle, "failure_type": runtime.failure_type},
            )
        try:
            yield
        finally:
            runtime.lifecycle = "stopping"
            logger.info("service_stopping", extra={"lifecycle": runtime.lifecycle})
            await manager.stop()
            runtime.model = None

    application = FastAPI(
        title="Qatra Prithvi Experimental Service",
        version="1.0.0",
        docs_url="/docs" if effective_settings.enable_docs else None,
        redoc_url="/redoc" if effective_settings.enable_docs else None,
        openapi_url="/openapi.json" if effective_settings.enable_docs else None,
        lifespan=lifespan,
    )
    application.state.runtime = runtime

    @application.get("/health", response_model=HealthResponse)
    def health() -> HealthResponse:
        return HealthResponse(status="ok", service="prithvi", experimental=True)

    @application.get("/ready", response_model=ReadyResponse, responses={503: {"model": ReadyResponse}})
    def ready(request: Request):
        state: ServiceRuntime = request.app.state.runtime
        manager = state.job_manager
        manager_ready = manager is not None and manager.accepting
        is_ready = state.lifecycle == "ready" and manager_ready
        payload = ReadyResponse(status=state.lifecycle if is_ready else ("failed" if state.lifecycle == "ready" else state.lifecycle), ready=is_ready)
        if not payload.ready:
            return JSONResponse(status_code=503, content=payload.model_dump())
        return payload

    @application.get("/v1/model/info", response_model=ModelInfoResponse)
    def model_info(request: Request) -> ModelInfoResponse:
        state: ServiceRuntime = request.app.state.runtime
        if state.lifecycle != "ready" or state.model is None:
            raise HTTPException(status_code=503, detail="model_not_ready")
        return _model_metadata(state)

    @application.post("/internal/v1/analyses", response_model=AnalysisJobAccepted, status_code=202)
    async def submit_analysis(
        req: AnalysisRequest,
        request: Request,
        idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    ) -> AnalysisJobAccepted:
        state: ServiceRuntime = request.app.state.runtime
        manager = state.job_manager
        if manager is None:
            raise HTTPException(status_code=503, detail="service_unavailable")
        try:
            normalized_key = normalize_idempotency_key(idempotency_key) if idempotency_key is not None else None
            validate_plot_id(req.plot_id)
            validate_geometry(req.geometry)
            validate_date_range(req.start_date, req.end_date)
            for threshold in (req.min_parcel_valid_pct, req.min_context_valid_pct):
                if not math.isfinite(threshold) or not 0 < threshold <= 100:
                    raise ValueError("invalid_quality_threshold")
            if normalized_key is not None:
                existing = manager.find_matching_idempotent_request(normalized_key, req)
                if existing is not None:
                    return AnalysisJobAccepted(
                        analysis_id=existing.analysis_id,
                        technical_status="queued",
                        status_url=f"/internal/v1/analyses/{existing.analysis_id}",
                    )
            if state.lifecycle != "ready" or not manager.accepting:
                raise JobManagerStopping()
            record = await manager.submit(req, normalized_key)
        except (ValueError, TypeError) as exc:
            raise HTTPException(status_code=422, detail="invalid_analysis_request") from exc
        except IdempotencyConflict as exc:
            raise HTTPException(status_code=409, detail="idempotency_key_conflict") from exc
        except JobQueueFull as exc:
            raise HTTPException(status_code=429, detail="analysis_queue_full") from exc
        except (JobManagerStopping, JobPersistenceError) as exc:
            raise HTTPException(status_code=503, detail="service_unavailable") from exc
        return AnalysisJobAccepted(
            analysis_id=record.analysis_id,
            technical_status="queued",
            status_url=f"/internal/v1/analyses/{record.analysis_id}",
        )

    @application.get(
        "/internal/v1/analyses/by-idempotency-key/{key}",
        response_model=IdempotencyLookupResponse,
    )
    def get_by_idempotency_key(key: str, request: Request) -> IdempotencyLookupResponse:
        manager: AnalysisJobManager | None = request.app.state.runtime.job_manager
        if manager is None:
            raise HTTPException(status_code=503, detail="service_unavailable")
        try:
            normalized = normalize_idempotency_key(key)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail="invalid_idempotency_key") from exc
        found = manager.lookup_by_idempotency_key(normalized)
        if found is None:
            raise HTTPException(status_code=404, detail="idempotency_key_not_found")
        fingerprint, job = found
        return IdempotencyLookupResponse(
            idempotency_key=normalized,
            request_fingerprint=fingerprint,
            job=job,
        )

    @application.get("/internal/v1/analyses/{analysis_id}", response_model=AnalysisJobRecord)
    def get_analysis_status(analysis_id: str, request: Request) -> AnalysisJobRecord:
        manager: AnalysisJobManager | None = request.app.state.runtime.job_manager
        record = manager.get(analysis_id) if manager is not None else None
        if record is None:
            raise HTTPException(status_code=404, detail="analysis_not_found")
        return record

    def completed_job(analysis_id: str, request: Request) -> tuple[AnalysisJobRecord, AnalysisJobManager]:
        manager: AnalysisJobManager | None = request.app.state.runtime.job_manager
        record = manager.get(analysis_id) if manager is not None else None
        if record is None:
            raise HTTPException(status_code=404, detail="analysis_not_found")
        if record.technical_status != "completed":
            raise HTTPException(status_code=409, detail="analysis_results_not_ready")
        return record, manager

    @application.get("/internal/v1/analyses/{analysis_id}/report", response_model=ScientificReportResponse)
    def get_analysis_report(analysis_id: str, request: Request) -> ScientificReportResponse:
        record, manager = completed_job(analysis_id, request)
        payload, _ = _load_completed_report(manager, record)
        try:
            return ScientificReportResponse.model_validate(payload)
        except Exception:
            raise HTTPException(status_code=500, detail="scientific_report_invalid") from None

    @application.get("/internal/v1/analyses/{analysis_id}/artifacts", response_model=ArtifactCatalogResponse)
    def get_analysis_artifacts(analysis_id: str, request: Request) -> ArtifactCatalogResponse:
        record, manager = completed_job(analysis_id, request)
        payload, output = _load_completed_report(manager, record)
        if output is None:
            return ArtifactCatalogResponse(analysis_id=record.analysis_id, artifacts=[])
        return _catalog_items(record.analysis_id, payload, output)

    @application.get("/internal/v1/analyses/{analysis_id}/artifacts/{artifact_id}")
    def get_analysis_artifact(analysis_id: str, artifact_id: str, request: Request):
        if not re.fullmatch(r"[a-z][a-z0-9_]{0,63}", artifact_id):
            raise HTTPException(status_code=404, detail="artifact_not_found")
        artifact_spec = _ARTIFACTS.get(artifact_id)
        if artifact_spec is None:
            raise HTTPException(status_code=404, detail="artifact_not_found")
        record, manager = completed_job(analysis_id, request)
        payload, output = _load_completed_report(manager, record)
        if output is None:
            raise HTTPException(status_code=404, detail="artifact_not_found")
        relative, display_name, artifact_type, media_type = artifact_spec
        entry = next((item for item in payload["artifact_manifest"] if item["artifact_id"] == relative), None)
        if entry is None:
            raise HTTPException(status_code=404, detail="artifact_not_found")
        try:
            path = _verified_output_file(output, relative, expected_size=entry["size_bytes"])
        except Exception:
            raise HTTPException(status_code=500, detail="artifact_invalid") from None
        return FileResponse(
            path,
            media_type=media_type,
            filename=Path(relative).name,
            headers={"X-Content-Type-Options": "nosniff", "Cache-Control": "no-store"},
        )

    @application.get("/internal/v1/analyses/{analysis_id}/artifacts/{artifact_id}/preview")
    def get_analysis_raster_preview(analysis_id: str, artifact_id: str, request: Request):
        """Create a small EPSG:4326 transparent PNG for Leaflet from an allowlisted TIFF."""
        from io import BytesIO
        import numpy as np
        import rasterio
        from rasterio.enums import Resampling
        from rasterio.warp import calculate_default_transform, reproject, transform_bounds
        from matplotlib import colormaps
        from matplotlib.colors import Normalize
        from PIL import Image
        from starlette.responses import Response

        if artifact_id not in {"change_map", "prithvi_anomaly_zscore", "prithvi_anomaly_mask",
                               "anomaly_quality_class", "anomaly_patch_coverage", "neighborhood_quality",
                               "ndvi_anomaly_zscore", "ndmi_anomaly_zscore", "anomaly_comparison"}:
            raise HTTPException(status_code=404, detail="artifact_not_found")
        record, manager = completed_job(analysis_id, request)
        payload, output = _load_completed_report(manager, record)
        spec = _ARTIFACTS[artifact_id]
        entry = next((item for item in payload["artifact_manifest"] if item["artifact_id"] == spec[0]), None)
        if output is None or entry is None:
            raise HTTPException(status_code=404, detail="artifact_not_found")
        try:
            path = _verified_output_file(output, spec[0], expected_size=entry["size_bytes"])
            with rasterio.open(path) as source:
                if source.crs is None or source.count != 1:
                    raise ValueError("invalid raster grid")
                expected_spatial = payload.get("spatial") if isinstance(payload.get("spatial"), dict) else {}
                expected_bounds = expected_spatial.get("bounds")
                expected_crs = expected_spatial.get("crs")
                if (isinstance(expected_bounds, list) and len(expected_bounds) == 4
                        and isinstance(expected_crs, str)):
                    if any(not isinstance(value, (int, float)) or not np.isfinite(value) for value in expected_bounds):
                        raise ValueError("invalid_analysis_context_bounds")
                    context_bounds = transform_bounds(expected_crs, source.crs, *expected_bounds, densify_pts=21)
                    left, bottom, right, top = source.bounds
                    c_left, c_bottom, c_right, c_top = context_bounds
                    if right < c_left or c_right < left or top < c_bottom or c_top < bottom:
                        raise ValueError("raster_outside_analysis_context")
                width, height = min(source.width, 1024), min(source.height, 1024)
                transform, out_width, out_height = calculate_default_transform(
                    source.crs, "EPSG:4326", source.width, source.height, *source.bounds,
                    dst_width=width, dst_height=height,
                )
                if out_width < 1 or out_height < 1 or transform.a <= 0 or transform.e >= 0:
                    raise ValueError("invalid_geographic_orientation")
                values = np.full((out_height, out_width), np.nan, dtype=np.float32)
                reproject(source=rasterio.band(source, 1), destination=values,
                          src_transform=source.transform, src_crs=source.crs,
                          dst_transform=transform, dst_crs="EPSG:4326",
                          src_nodata=source.nodata, dst_nodata=np.nan,
                          resampling=Resampling.nearest)
                valid = np.isfinite(values)
                if artifact_id == "prithvi_anomaly_mask":
                    rgba = _anomaly_mask_preview_rgba(values, valid)
                else:
                    if not valid.any():
                        raise ValueError("empty raster")
                    low, high = np.nanpercentile(values[valid], [5, 95])
                    if not np.isfinite(low) or not np.isfinite(high) or low == high:
                        high = low + 1
                    palette = "RdYlBu_r" if artifact_id in {"change_map", "ndvi_anomaly_zscore", "ndmi_anomaly_zscore"} else "magma" if artifact_id == "prithvi_anomaly_zscore" else "viridis"
                    rgba = (colormaps[palette](Normalize(float(low), float(high), clip=True)(np.nan_to_num(values)), bytes=True)).astype(np.uint8)
                    rgba[~valid, 3] = 0
                image = Image.fromarray(rgba, mode="RGBA")
                buffer = BytesIO(); image.save(buffer, format="PNG", optimize=True)
                corners = [transform * pixel for pixel in ((0, 0), (out_width, 0), (0, out_height), (out_width, out_height))]
                bounds = [float(min(point[0] for point in corners)), float(min(point[1] for point in corners)),
                          float(max(point[0] for point in corners)), float(max(point[1] for point in corners))]
                west, south, east, north = bounds
                if not all(np.isfinite(value) for value in bounds) or not (-180 <= west < east <= 180 and -90 <= south < north <= 90):
                    raise ValueError("invalid_geographic_bounds")
            observed = payload.get("target_date") or ""
            return Response(buffer.getvalue(), media_type="image/png", headers={
                "X-Qatra-Raster-Bounds": json.dumps(bounds, separators=(",", ":")),
                "X-Qatra-Observed-At": str(observed), "X-Qatra-Raster-CRS": "EPSG:4326",
                "Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff",
            })
        except HTTPException:
            raise
        except Exception:
            raise HTTPException(status_code=502, detail="artifact_invalid") from None

    # No in-repository callers use the synchronous route. Retire it so callers
    # cannot bypass queue admission or execute inference outside the sole worker.
    @application.post("/internal/v1/analysis", status_code=410)
    def analyze(request: Request):
        state: ServiceRuntime = request.app.state.runtime
        if state.lifecycle != "ready":
            raise HTTPException(status_code=503, detail="service_unavailable")
        raise HTTPException(status_code=410, detail="use_internal_v1_analyses")

    return application


app = create_app()
