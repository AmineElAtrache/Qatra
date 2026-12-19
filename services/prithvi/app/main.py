"""FastAPI lifecycle and lightweight introspection for the Prithvi service."""
from __future__ import annotations

import logging
import json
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

from .acquisition import BANDS, acquire
from .pipeline import load_analysis_config, run_analysis
from .preprocessing import HLSPreprocessor
from .feature_extractor import PrithviFeatureExtractor
from .schemas import AnalysisRequest, AnalysisResponse, HealthResponse, ModelInfoResponse, ReadyResponse

logger = logging.getLogger("qatra.prithvi.service")
LifecycleState = Literal["initializing", "ready", "failed", "stopping"]
ModelLoader = Callable[["ServiceSettings"], Any]


@dataclass(frozen=True)
class ServiceSettings:
    data_root: Path
    model_config_path: Path
    analysis_config_path: Path
    device: str = "cpu"
    cpu_threads: int = 2
    enable_docs: bool = False
    log_level: str = "INFO"

    def __post_init__(self):
        if type(self.enable_docs) is not bool:
            raise ValueError("invalid_service_configuration")
        if not isinstance(self.log_level, str) or self.log_level.upper() not in {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}:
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
            if not data_value.strip() or not model_value.strip() or not analysis_value.strip():
                raise ValueError
            if device != "cpu" and not re.fullmatch(r"cuda(?::[0-9]+)?", device):
                raise ValueError
            if threads < 1 or threads > 64:
                raise ValueError
            if log_level not in {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}:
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
        )


@dataclass
class ServiceRuntime:
    lifecycle: LifecycleState = "initializing"
    model: Any | None = None
    settings: ServiceSettings | None = None
    model_load_seconds: float | None = None
    failure_type: str | None = None
    configuration_failure_type: str | None = None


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
        started = time.perf_counter()
        try:
            if runtime.configuration_failure_type:
                raise ValueError("invalid_service_configuration")
            loader = model_loader or _load_pretrained_model
            logger.info("model_loading_started", extra={"model_name": "Prithvi-EO-2.0-tiny-TL", "device": runtime.settings.device})
            runtime.model = loader(runtime.settings)
            if runtime.model is None:
                raise RuntimeError("model_loader_returned_none")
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
        payload = ReadyResponse(status=state.lifecycle, ready=state.lifecycle == "ready")
        if not payload.ready:
            return JSONResponse(status_code=503, content=payload.model_dump())
        return payload

    @application.get("/v1/model/info", response_model=ModelInfoResponse)
    def model_info(request: Request) -> ModelInfoResponse:
        state: ServiceRuntime = request.app.state.runtime
        if state.lifecycle != "ready" or state.model is None:
            raise HTTPException(status_code=503, detail="model_not_ready")
        return _model_metadata(state)

    # Retain the existing synchronous internal route for compatibility. The
    # process-scoped extractor is injected; model construction never occurs here.
    @application.post("/internal/v1/analysis", response_model=AnalysisResponse)
    def analyze(req: AnalysisRequest, request: Request):
        state: ServiceRuntime = request.app.state.runtime
        if state.lifecycle != "ready" or state.model is None or state.settings is None:
            raise HTTPException(status_code=503, detail="model_not_ready")
        root = state.settings.data_root
        data = (root / req.plot_id / "input").resolve()
        out = (root / req.plot_id / "runs").resolve()
        if root not in data.parents or root not in out.parents:
            raise HTTPException(status_code=400, detail="invalid_artifact_location")
        try:
            acquire(
                req.geometry,
                req.plot_id,
                req.start_date,
                req.end_date,
                data,
                min_parcel_valid_pct=req.min_parcel_valid_pct,
                min_context_valid_pct=req.min_context_valid_pct,
                max_acquisitions=req.max_acquisitions,
            )
            return run_analysis(
                data,
                out,
                state.settings.analysis_config_path,
                model=state.model,
            )
        except ValueError as exc:
            # User-input errors are deliberately generic here; internal path or
            # provider details must not escape through HTTP responses.
            raise HTTPException(status_code=422, detail="invalid_analysis_request") from exc
        except Exception as exc:
            raise HTTPException(status_code=503, detail="analysis_unavailable") from exc

    return application


app = create_app()
