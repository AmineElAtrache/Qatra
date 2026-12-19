"""FastAPI lifecycle and lightweight introspection for the Prithvi service."""
from __future__ import annotations

import logging
import json
import math
import os
import re
import sys
import time
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Literal, Mapping

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse

from .acquisition import BANDS, prepare_hls_dataset, validate_date_range, validate_geometry, validate_plot_id
from .pipeline import load_analysis_config, run_analysis
from .preprocessing import HLSPreprocessor
from .feature_extractor import PrithviFeatureExtractor
from .schemas import AnalysisJobAccepted, AnalysisJobRecord, AnalysisRequest, HealthResponse, ModelInfoResponse, ReadyResponse
from .job_manager import AnalysisJobManager, JobManagerStopping, JobPersistenceError, JobQueueFull

logger = logging.getLogger("qatra.prithvi.service")
LifecycleState = Literal["initializing", "ready", "failed", "stopping"]
ModelLoader = Callable[["ServiceSettings"], Any]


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
    async def submit_analysis(req: AnalysisRequest, request: Request) -> AnalysisJobAccepted:
        state: ServiceRuntime = request.app.state.runtime
        manager = state.job_manager
        if state.lifecycle != "ready" or manager is None or not manager.accepting:
            raise HTTPException(status_code=503, detail="service_unavailable")
        try:
            validate_plot_id(req.plot_id)
            validate_geometry(req.geometry)
            validate_date_range(req.start_date, req.end_date)
            for threshold in (req.min_parcel_valid_pct, req.min_context_valid_pct):
                if not math.isfinite(threshold) or not 0 < threshold <= 100:
                    raise ValueError("invalid_quality_threshold")
            record = await manager.submit(req)
        except (ValueError, TypeError) as exc:
            raise HTTPException(status_code=422, detail="invalid_analysis_request") from exc
        except JobQueueFull as exc:
            raise HTTPException(status_code=429, detail="analysis_queue_full") from exc
        except (JobManagerStopping, JobPersistenceError) as exc:
            raise HTTPException(status_code=503, detail="service_unavailable") from exc
        return AnalysisJobAccepted(
            analysis_id=record.analysis_id,
            technical_status="queued",
            status_url=f"/internal/v1/analyses/{record.analysis_id}",
        )

    @application.get("/internal/v1/analyses/{analysis_id}", response_model=AnalysisJobRecord)
    def get_analysis_status(analysis_id: str, request: Request) -> AnalysisJobRecord:
        manager: AnalysisJobManager | None = request.app.state.runtime.job_manager
        record = manager.get(analysis_id) if manager is not None else None
        if record is None:
            raise HTTPException(status_code=404, detail="analysis_not_found")
        return record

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
