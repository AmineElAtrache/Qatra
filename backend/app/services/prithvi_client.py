"""Typed transport for the optional internal Prithvi service.

This module deliberately contains no route, authorization, persistence, or
retry behavior. Callers must scope access to a Qatra plot before using it.
"""

import hashlib
import json
import logging
import math
import posixpath
import re
import time
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import date, datetime
from typing import Literal
from uuid import UUID
from urllib.parse import urlsplit

import httpx
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.core.config import Settings

logger = logging.getLogger(__name__)
ARTIFACT_IDS = frozenset({
    "advanced_satellite_analysis", "prithvi_anomaly_mask", "anomaly_quality_class",
    "prithvi_anomaly_zscore", "neighborhood_quality", "anomaly_patch_coverage",
    "change_patch_coverage", "change_map", "anomaly_comparison",
    "ndmi_anomaly_zscore", "ndvi_anomaly_zscore", "anomaly_explanation",
    "prithvi_spectral_influence", "prithvi_spectral_influence_plot",
})
ARTIFACT_MEDIA_TYPES = {
    "advanced_satellite_analysis": "image/png",
    "anomaly_explanation": "application/json",
    "prithvi_spectral_influence": "application/json",
    "prithvi_spectral_influence_plot": "image/png",
    **{artifact_id: "image/tiff" for artifact_id in ARTIFACT_IDS - {
        "advanced_satellite_analysis", "anomaly_explanation",
        "prithvi_spectral_influence", "prithvi_spectral_influence_plot",
    }},
}
_JSON_RESPONSE_LIMIT = 2 * 1024 * 1024


def _assert_finite_tree(value) -> None:
    if isinstance(value, float) and not math.isfinite(value):
        raise ValueError("non-finite numeric value")
    if isinstance(value, dict):
        for child in value.values():
            _assert_finite_tree(child)
    elif isinstance(value, (list, tuple)):
        for child in value:
            _assert_finite_tree(child)


def _json_reject_constant(value: str):
    raise ValueError("non-finite JSON number")


def _parse_bounded_json(payload: bytes):
    value = json.loads(payload, parse_constant=_json_reject_constant)
    _assert_finite_tree(value)
    return value


def _normalize_analysis_id(value: UUID | str) -> UUID:
    if not isinstance(value, (UUID, str)):
        raise PrithviInvalidIdentifier("Invalid Prithvi analysis identifier")
    try:
        return value if isinstance(value, UUID) else UUID(value)
    except (ValueError, TypeError, AttributeError):
        raise PrithviInvalidIdentifier("Invalid Prithvi analysis identifier") from None


def _safe_manifest_path(value: str) -> str:
    if (
        not value or value.startswith("/") or "\\" in value
        or any(ord(char) < 32 or ord(char) == 127 for char in value)
        or urlsplit(value).scheme
        or re.match(r"^[A-Za-z]:", value)
        or not re.fullmatch(r"[A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)*", value)
    ):
        raise ValueError("unsafe artifact manifest path")
    # Inspect the original components before any path normalization.
    if any(part in {"", ".", ".."} for part in value.split("/")):
        raise ValueError("unsafe artifact manifest path")
    if posixpath.isabs(value):
        raise ValueError("unsafe artifact manifest path")
    return value


class PrithviClientError(Exception):
    """Base class for safe, transport-level Prithvi errors."""


class PrithviFeatureDisabled(PrithviClientError):
    """Feature gate is off; no transport was initialized."""


class PrithviInvalidIdentifier(PrithviClientError):
    """A local analysis identifier is not a UUID."""


class PrithviUnavailable(PrithviClientError):
    """Prithvi could not be reached or returned a server failure."""


class PrithviTimeout(PrithviUnavailable):
    """A bounded connection, read, write, or pool timeout occurred."""


class PrithviAmbiguousSubmission(PrithviClientError):
    """A submit request may have been accepted before its response was lost."""


class PrithviSubmissionNotSent(PrithviUnavailable):
    """Connection setup failed before an analysis request could be transmitted."""


class PrithviQueueFull(PrithviClientError):
    """Prithvi has no pending-job capacity."""


class PrithviNotFound(PrithviClientError):
    """The remote analysis or artifact was not found."""


class PrithviNotReady(PrithviClientError):
    """A report or artifact is not available yet."""


class PrithviReportNotAvailable(PrithviNotReady):
    """The completed job has no report available."""


class PrithviRequestRejected(PrithviClientError):
    """Prithvi rejected the supplied request."""


class PrithviIdempotencyConflict(PrithviClientError):
    """A stable submission key is already bound to a different request."""


class PrithviInvalidRequest(PrithviClientError):
    """A local request DTO failed validation before any HTTP request."""


class PrithviInvalidResponse(PrithviClientError):
    """Prithvi returned an invalid status or response schema."""


class PrithviUnexpectedStatus(PrithviInvalidResponse):
    """Prithvi returned an unrecognized HTTP status."""


class PrithviSizeLimitExceeded(PrithviClientError):
    """An upstream JSON body or artifact exceeds its configured cap."""


class PrithviArtifactNotFound(PrithviNotFound):
    """Artifact identifier is not in the fixed service allowlist."""


class PrithviAnalysisRequest(BaseModel):
    plot_id: str = Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_-]+$")
    geometry: dict
    start_date: date
    end_date: date
    min_parcel_valid_pct: float = Field(default=90, gt=0, le=100, allow_inf_nan=False)
    min_context_valid_pct: float = Field(default=90, gt=0, le=100, allow_inf_nan=False)
    max_acquisitions: int = Field(default=20, ge=2, le=40)

    @field_validator("min_parcel_valid_pct", "min_context_valid_pct", mode="before")
    @classmethod
    def reject_boolean_thresholds(cls, value):
        if isinstance(value, bool):
            raise ValueError("threshold must be numeric")
        return value

    @model_validator(mode="after")
    def validate_date_order(self):
        if self.start_date > self.end_date:
            raise ValueError("start_date must not exceed end_date")
        return self


class PrithviHealth(BaseModel):
    status: Literal["ok"]
    service: Literal["prithvi"]
    experimental: bool


class PrithviReadiness(BaseModel):
    status: Literal["initializing", "ready", "failed", "stopping"]
    ready: bool


class PrithviModelInfo(BaseModel):
    model_name: Literal["Prithvi-EO-2.0-tiny-TL"]
    model_version: str
    pretrained: bool
    device: str
    expected_spectral_bands: list[str]
    input_dimensions: tuple[int, int]
    source_resolution_m: float = Field(allow_inf_nan=False)
    patch_size_pixels: int
    patch_resolution_m: float = Field(allow_inf_nan=False)
    embedding_dimension: int
    scientific_maturity: Literal["experimental"]
    analysis_scope: Literal["surrounding_context"]


class PrithviAnalysisAccepted(BaseModel):
    analysis_id: UUID
    technical_status: Literal["queued"]
    status_url: str

    @model_validator(mode="after")
    def validate_local_status_route(self):
        expected = f"/internal/v1/analyses/{self.analysis_id}"
        if self.status_url != expected:
            raise ValueError("accepted response contains an unexpected status route")
        return self


class PrithviJobStatus(BaseModel):
    analysis_id: UUID
    plot_id: str
    technical_status: Literal["queued", "running", "completed", "failed", "interrupted"]
    current_stage: Literal["queued", "acquiring", "analyzing", "completed", "failed", "interrupted"]
    created_at: datetime
    started_at: datetime | None = None
    finished_at: datetime | None = None
    execution_duration_seconds: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    safe_error_code: str | None = None
    scientific_report_status: Literal["complete", "partial", "unavailable"] | None = None
    missing_data_reasons: list[str] = Field(default_factory=list)
    provider_search_truncated: bool = False
    acquisition_selection_truncated: bool = False
    report_generated: bool = False


class PrithviIdempotencyLookup(BaseModel):
    idempotency_key: UUID
    request_fingerprint: str = Field(pattern=r"^[0-9a-f]{64}$")
    job: PrithviJobStatus


def prithvi_request_fingerprint(request: PrithviAnalysisRequest) -> str:
    """Match the service fingerprint of the validated effective request DTO."""
    canonical = json.dumps(
        request.model_dump(mode="json"),
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    ).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()


class PrithviArtifactManifestItem(BaseModel):
    artifact_id: str
    size_bytes: int = Field(ge=1)

    @field_validator("artifact_id")
    @classmethod
    def valid_relative_manifest_path(cls, value: str) -> str:
        return _safe_manifest_path(value)


class PrithviReport(BaseModel):
    """Validated service report shape; additional scientific fields are retained."""

    model_config = ConfigDict(extra="allow", populate_by_name=True)

    analysis_id: UUID
    pipeline_analysis_id: str | None = None
    plot_id: str
    model: str
    model_version: str
    execution_status: Literal["complete", "partial", "unavailable"]
    status: Literal["complete", "partial", "unavailable"]
    scientific_maturity: Literal["experimental"]
    acquisition_dates: list[str]
    target_date: str | None
    historical_reference_dates: list[str]
    acquisition_metadata: list[dict]
    quality: list[dict]
    spatial: dict
    model_configuration: dict = Field(alias="model_config")
    change_detection: dict
    anomaly_detection: dict
    ndvi_ndmi_comparison: dict
    visualization: object
    anomaly_evidence: object
    spectral_xai: dict | None = None
    artifact_manifest: list[PrithviArtifactManifestItem]
    missing_data_reasons: list[str]
    scientific_limitations: list[str]
    provider_search_truncated: bool = False
    acquisition_selection_truncated: bool = False

    @field_validator("pipeline_analysis_id")
    @classmethod
    def canonical_pipeline_uuid(cls, value: str | None) -> str | None:
        if value is None:
            return None
        try:
            if str(UUID(value)) != value:
                raise ValueError
        except (TypeError, ValueError, AttributeError):
            raise ValueError("invalid pipeline analysis UUID") from None
        return value

    @model_validator(mode="after")
    def validate_report_consistency(self):
        _assert_finite_tree(self.model_dump(mode="python", by_alias=True))
        if self.status != self.execution_status:
            raise ValueError("scientific report status mismatch")
        parsed = [date.fromisoformat(value) for value in self.acquisition_dates]
        refs = [date.fromisoformat(value) for value in self.historical_reference_dates]
        target = date.fromisoformat(self.target_date) if self.target_date is not None else None
        if parsed != sorted(set(parsed)):
            raise ValueError("scientific report dates must be unique and ordered")
        if (parsed and (target is None or target != parsed[-1])) or (not parsed and target is not None):
            raise ValueError("scientific report target date mismatch")
        if refs != [value for value in parsed if target is not None and value < target]:
            raise ValueError("scientific report references mismatch")
        return self


class PrithviArtifact(BaseModel):
    artifact_id: str
    display_name: str
    artifact_type: Literal[
        "change_map", "anomaly_map", "quality_map", "comparison_map",
        "visualization", "anomaly_evidence",
    ]
    media_type: Literal["image/tiff", "image/png", "application/json"]
    size_bytes: int = Field(ge=1)
    retrieval_url: str

    @field_validator("artifact_id")
    @classmethod
    def allowlisted_artifact_id(cls, value: str) -> str:
        if value not in ARTIFACT_IDS:
            raise ValueError("unknown artifact identifier")
        return value

    @model_validator(mode="after")
    def validate_expected_media_type(self):
        if ARTIFACT_MEDIA_TYPES[self.artifact_id] != self.media_type:
            raise ValueError("artifact media type does not match artifact identifier")
        return self


class PrithviArtifactCatalog(BaseModel):
    analysis_id: UUID
    artifacts: list[PrithviArtifact]

    @model_validator(mode="after")
    def validate_local_retrieval_routes(self):
        for item in self.artifacts:
            expected = f"/internal/v1/analyses/{self.analysis_id}/artifacts/{item.artifact_id}"
            if item.retrieval_url != expected:
                raise ValueError("artifact catalog contains an unexpected retrieval route")
        return self


@dataclass(frozen=True)
class PrithviRasterPreview:
    content: bytes
    bounds: tuple[float, float, float, float]
    observed_at: str


class PrithviClient:
    """Pooled async client for the fixed internal service URL."""

    def __init__(
        self,
        base_url: str,
        *,
        connect_timeout: float = 3.0,
        read_timeout: float = 15.0,
        write_timeout: float = 10.0,
        pool_timeout: float = 3.0,
        artifact_read_timeout: float = 30.0,
        max_report_bytes: int = 33_554_432,
        max_artifact_bytes: int = 67_108_864,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        normalized_url = Settings(_env_file=None, prithvi_base_url=base_url).prithvi_base_url
        timeout = httpx.Timeout(
            connect=connect_timeout,
            read=read_timeout,
            write=write_timeout,
            pool=pool_timeout,
        )
        self._client = httpx.AsyncClient(
            base_url=normalized_url,
            timeout=timeout,
            transport=transport,
            follow_redirects=False,
            trust_env=False,
        )
        self._artifact_read_timeout = artifact_read_timeout
        self._max_report_bytes = max_report_bytes
        self._max_artifact_bytes = max_artifact_bytes

    @classmethod
    def from_settings(cls, settings: Settings) -> "PrithviClient":
        return cls(
            settings.prithvi_base_url,
            connect_timeout=settings.prithvi_connect_timeout_seconds,
            read_timeout=settings.prithvi_read_timeout_seconds,
            write_timeout=settings.prithvi_write_timeout_seconds,
            pool_timeout=settings.prithvi_pool_timeout_seconds,
            artifact_read_timeout=settings.prithvi_artifact_read_timeout_seconds,
            max_report_bytes=settings.prithvi_max_report_bytes,
            max_artifact_bytes=settings.prithvi_max_artifact_bytes,
        )

    async def aclose(self) -> None:
        await self._client.aclose()

    async def health(self) -> PrithviHealth:
        return await self._request("GET", "/health", PrithviHealth)

    async def readiness(self) -> PrithviReadiness:
        return await self._request("GET", "/ready", PrithviReadiness, readiness=True)

    async def model_info(self) -> PrithviModelInfo:
        return await self._request("GET", "/v1/model/info", PrithviModelInfo, model_info=True)

    async def submit_analysis(
        self,
        request: PrithviAnalysisRequest,
        idempotency_key: UUID | str | None = None,
    ) -> PrithviAnalysisAccepted:
        # Intentionally one attempt: timeout may occur after remote acceptance.
        try:
            request = PrithviAnalysisRequest.model_validate(request.model_dump(mode="python"))
        except (AttributeError, ValueError, TypeError):
            raise PrithviInvalidRequest("Invalid Prithvi analysis request") from None
        headers = None
        if idempotency_key is not None:
            normalized_key = _normalize_analysis_id(idempotency_key)
            headers = {"Idempotency-Key": str(normalized_key)}
        accepted = await self._request(
            "POST", "/internal/v1/analyses", PrithviAnalysisAccepted,
            json=request.model_dump(mode="json"),
            headers=headers,
            submission=True,
        )
        return accepted

    async def get_analysis_by_idempotency_key(
        self, idempotency_key: UUID | str
    ) -> PrithviIdempotencyLookup:
        normalized_key = _normalize_analysis_id(idempotency_key)
        result = await self._request(
            "GET",
            f"/internal/v1/analyses/by-idempotency-key/{normalized_key}",
            PrithviIdempotencyLookup,
        )
        if result.idempotency_key != normalized_key:
            raise PrithviInvalidResponse("Prithvi returned a mismatched idempotency key")
        if result.job.plot_id == "":
            raise PrithviInvalidResponse("Prithvi returned an invalid job identity")
        return result

    async def get_analysis(self, analysis_id: UUID | str) -> PrithviJobStatus:
        analysis_id = _normalize_analysis_id(analysis_id)
        result = await self._request(
            "GET", f"/internal/v1/analyses/{analysis_id}", PrithviJobStatus,
        )
        if result.analysis_id != analysis_id:
            raise PrithviInvalidResponse("Prithvi returned a mismatched analysis")
        return result

    async def report(self, analysis_id: UUID | str) -> PrithviReport:
        analysis_id = _normalize_analysis_id(analysis_id)
        started = time.monotonic()
        try:
            async with self._client.stream("GET", f"/internal/v1/analyses/{analysis_id}/report") as response:
                self._raise_for_status(response.status_code, "report")
                payload = await self._read_bounded(response, self._max_report_bytes)
                try:
                    report = PrithviReport.model_validate(_parse_bounded_json(payload))
                except (ValueError, TypeError, json.JSONDecodeError):
                    raise PrithviInvalidResponse("Prithvi returned an invalid response") from None
        except httpx.TimeoutException:
            raise PrithviTimeout("Prithvi request timed out") from None
        except httpx.HTTPError:
            raise PrithviUnavailable("Prithvi request failed") from None
        self._verify_identity(report.analysis_id, analysis_id)
        logger.info("Prithvi operation=report duration_ms=%d status=200", int((time.monotonic()-started)*1000))
        return report

    async def get_artifacts(self, analysis_id: UUID | str) -> PrithviArtifactCatalog:
        analysis_id = _normalize_analysis_id(analysis_id)
        result = await self._request(
            "GET", f"/internal/v1/analyses/{analysis_id}/artifacts",
            PrithviArtifactCatalog,
        )
        self._verify_identity(result.analysis_id, analysis_id)
        return result

    async def raster_preview(self, analysis_id: UUID | str, artifact_id: str) -> PrithviRasterPreview:
        analysis_id = _normalize_analysis_id(analysis_id)
        if artifact_id not in {"change_map", "prithvi_anomaly_zscore", "prithvi_anomaly_mask",
                               "anomaly_quality_class", "anomaly_patch_coverage", "neighborhood_quality",
                               "ndvi_anomaly_zscore", "ndmi_anomaly_zscore", "anomaly_comparison"}:
            raise PrithviArtifactNotFound("Prithvi artifact was not found")
        response = None
        try:
            request = self._client.build_request(
                "GET", f"/internal/v1/analyses/{analysis_id}/artifacts/{artifact_id}/preview",
                timeout=httpx.Timeout(connect=self._client.timeout.connect,
                                      read=self._artifact_read_timeout,
                                      write=self._client.timeout.write, pool=self._client.timeout.pool),
            )
            response = await self._client.send(request, stream=True)
            self._raise_for_status(response.status_code, "artifact")
            if response.headers.get("content-type", "").split(";", 1)[0].lower() != "image/png":
                raise PrithviInvalidResponse("Prithvi returned an unsupported preview type")
            content = await self._read_bounded(response, 8 * 1024 * 1024)
            if not content.startswith(b"\x89PNG\r\n\x1a\n"):
                raise PrithviInvalidResponse("Prithvi returned an invalid raster preview")
            try:
                raw = json.loads(response.headers["X-Qatra-Raster-Bounds"])
                bounds = tuple(float(value) for value in raw)
            except (KeyError, ValueError, TypeError, json.JSONDecodeError):
                raise PrithviInvalidResponse("Prithvi returned invalid raster bounds") from None
            if len(bounds) != 4 or not all(math.isfinite(v) for v in bounds):
                raise PrithviInvalidResponse("Prithvi returned invalid raster bounds")
            west, south, east, north = bounds
            if not (-180 <= west < east <= 180 and -90 <= south < north <= 90):
                raise PrithviInvalidResponse("Prithvi returned invalid raster bounds")
            return PrithviRasterPreview(content, bounds, response.headers.get("X-Qatra-Observed-At", ""))
        except httpx.TimeoutException:
            raise PrithviTimeout("Prithvi raster preview timed out") from None
        except httpx.HTTPError:
            raise PrithviUnavailable("Prithvi raster preview failed") from None
        finally:
            if response is not None:
                await response.aclose()

    @asynccontextmanager
    async def open_artifact(self, analysis_id: UUID | str, artifact_id: str):
        analysis_id = _normalize_analysis_id(analysis_id)
        if artifact_id not in ARTIFACT_IDS or not re.fullmatch(r"[a-z][a-z0-9_]{0,63}", artifact_id):
            raise PrithviArtifactNotFound("Prithvi artifact was not found")
        response = None
        started = time.monotonic()
        try:
            request = self._client.build_request(
                "GET", f"/internal/v1/analyses/{analysis_id}/artifacts/{artifact_id}",
                timeout=httpx.Timeout(
                    connect=self._client.timeout.connect,
                    read=self._artifact_read_timeout,
                    write=self._client.timeout.write,
                    pool=self._client.timeout.pool,
                ),
            )
            response = await self._client.send(request, stream=True)
            if response.status_code != 200:
                if 200 <= response.status_code < 300:
                    raise PrithviUnexpectedStatus("Prithvi returned an unexpected success status")
                self._raise_for_status(response.status_code, "artifact")
            self._raise_for_status(response.status_code, "artifact")
            media_type = response.headers.get("content-type", "").split(";", 1)[0].strip().lower()
            expected_media_type = ARTIFACT_MEDIA_TYPES[artifact_id]
            if media_type != expected_media_type:
                raise PrithviInvalidResponse("Prithvi returned an unsupported artifact type")
            declared = response.headers.get("content-length")
            if declared is not None:
                try:
                    size = int(declared)
                except ValueError:
                    raise PrithviInvalidResponse("Prithvi returned an invalid artifact length") from None
                if size < 1:
                    raise PrithviInvalidResponse("Prithvi returned an invalid artifact length")
                if size > self._max_artifact_bytes:
                    raise PrithviSizeLimitExceeded("Prithvi artifact exceeds configured limit")
            yield BoundedArtifactStream(response, self._max_artifact_bytes, media_type)
            logger.info("Prithvi operation=artifact duration_ms=%d status=200", int((time.monotonic()-started)*1000))
        except httpx.TimeoutException:
            raise PrithviTimeout("Prithvi artifact request timed out") from None
        except httpx.HTTPError:
            raise PrithviUnavailable("Prithvi artifact request failed") from None
        finally:
            if response is not None:
                await response.aclose()

    async def prepare_artifact_stream(
        self, analysis_id: UUID | str, artifact_id: str,
    ) -> "PreparedArtifactStream":
        """Validate/open upstream headers before a caller starts an HTTP response."""
        context = self.open_artifact(analysis_id, artifact_id)
        stream = await context.__aenter__()
        return PreparedArtifactStream(context, stream)

    @staticmethod
    def _verify_identity(actual: UUID, expected: UUID) -> None:
        if actual != expected:
            raise PrithviInvalidResponse("Prithvi returned a mismatched analysis")

    @staticmethod
    def _raise_for_status(status: int, operation: str) -> None:
        if status == 429:
            raise PrithviQueueFull("Prithvi queue is full")
        if status == 404:
            if operation == "artifact":
                raise PrithviArtifactNotFound("Prithvi artifact was not found")
            raise PrithviNotFound("Prithvi resource was not found")
        if status == 409:
            if operation == "report":
                raise PrithviReportNotAvailable("Prithvi report is not available")
            raise PrithviNotReady("Prithvi result is not ready")
        if status == 422:
            raise PrithviRequestRejected("Prithvi rejected the request")
        if status == 503 and operation == "model_info":
            raise PrithviNotReady("Prithvi model is not ready")
        if status == 503 and operation != "ready":
            raise PrithviUnavailable("Prithvi is unavailable")
        if status == 503 and operation == "ready":
            return
        if status >= 500:
            raise PrithviUnavailable("Prithvi is unavailable")
        if not 200 <= status < 300:
            raise PrithviUnexpectedStatus("Prithvi returned an unexpected status")

    async def _read_bounded(self, response: httpx.Response, limit: int) -> bytes:
        declared = response.headers.get("content-length")
        if declared is not None:
            try:
                length = int(declared)
            except ValueError:
                raise PrithviInvalidResponse("Prithvi returned an invalid content length") from None
            if length < 0:
                raise PrithviInvalidResponse("Prithvi returned an invalid content length")
            if length > limit:
                raise PrithviSizeLimitExceeded("Prithvi response exceeds configured limit")
        content = bytearray()
        async for chunk in response.aiter_bytes():
            content.extend(chunk)
            if len(content) > limit:
                raise PrithviSizeLimitExceeded("Prithvi response exceeds configured limit")
        return bytes(content)

    async def _request(self, method: str, path: str, response_type: type[BaseModel], **kwargs):
        started = time.monotonic()
        readiness = kwargs.pop("readiness", False)
        model_info = kwargs.pop("model_info", False)
        submission = kwargs.pop("submission", False)
        try:
            async with self._client.stream(method, path, **kwargs) as response:
                operation = "ready" if readiness else "model_info" if model_info else path.rstrip("/").split("/")[-1]
                if submission:
                    if response.status_code == 422:
                        raise PrithviRequestRejected("Prithvi rejected the analysis request")
                    if response.status_code == 429:
                        raise PrithviQueueFull("Prithvi queue is full")
                    if response.status_code == 409:
                        raise PrithviIdempotencyConflict("Prithvi idempotency key conflicts with an earlier request")
                    if response.status_code != 202:
                        raise PrithviAmbiguousSubmission("Prithvi submission outcome is unknown")
                else:
                    if response.status_code != 200 and not (readiness and response.status_code == 503):
                        if 200 <= response.status_code < 300:
                            raise PrithviUnexpectedStatus("Prithvi returned an unexpected success status")
                        self._raise_for_status(response.status_code, operation)
                    self._raise_for_status(response.status_code, operation)
                payload = await self._read_bounded(response, _JSON_RESPONSE_LIMIT)
                try:
                    result = response_type.model_validate(_parse_bounded_json(payload))
                except (ValueError, TypeError, json.JSONDecodeError):
                    if submission:
                        raise PrithviAmbiguousSubmission("Prithvi submission outcome is unknown") from None
                    raise PrithviInvalidResponse("Prithvi returned an invalid response") from None
                if readiness and response.status_code == 503 and result.ready:
                    raise PrithviInvalidResponse("Prithvi returned inconsistent readiness")
                status_code = response.status_code
        except PrithviClientError as exc:
            if submission and not isinstance(exc, (
                PrithviRequestRejected, PrithviQueueFull, PrithviIdempotencyConflict,
                PrithviAmbiguousSubmission,
            )):
                raise PrithviAmbiguousSubmission("Prithvi submission outcome is unknown") from None
            raise
        except (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout) as exc:
            logger.warning("Prithvi operation=%s error=not_transmitted", path.strip("/").split("/")[-1])
            if submission:
                raise PrithviSubmissionNotSent("Prithvi connection failed before submission") from None
            if isinstance(exc, httpx.TimeoutException):
                raise PrithviTimeout("Prithvi connection timed out") from None
            raise PrithviUnavailable("Prithvi connection failed") from None
        except httpx.TimeoutException:
            logger.warning("Prithvi operation=%s error=timeout", path.strip("/").split("/")[-1])
            if submission:
                raise PrithviAmbiguousSubmission("Prithvi submission outcome is unknown") from None
            raise PrithviTimeout("Prithvi request timed out") from None
        except httpx.HTTPError:
            # Do not include request URLs, headers, or upstream response bodies.
            if submission:
                raise PrithviAmbiguousSubmission("Prithvi submission outcome is unknown") from None
            raise PrithviUnavailable("Prithvi request failed") from None

        logger.info("Prithvi operation=%s duration_ms=%d status=%d", operation, int((time.monotonic()-started)*1000), status_code)
        return result


class BoundedArtifactStream:
    """One-pass artifact stream enforcing a rolling byte limit."""

    def __init__(self, response: httpx.Response, limit: int, media_type: str) -> None:
        self._response = response
        self._limit = limit
        self.media_type = media_type
        self.bytes_read = 0

    async def iter_bytes(self):
        async for chunk in self._response.aiter_bytes():
            self.bytes_read += len(chunk)
            if self.bytes_read > self._limit:
                raise PrithviSizeLimitExceeded("Prithvi artifact exceeds configured limit")
            yield chunk


class PreparedArtifactStream:
    """Own an open artifact context for a later StreamingResponse body iterator.

    Prepare this object before sending public response headers. Pass ``body()``
    to StreamingResponse and close it in a response background task as a
    fallback. The body iterator keeps the upstream response open until completion
    or cancellation. Once public headers are sent, a size or transport failure
    discovered while iterating can only terminate the stream; its HTTP status
    can no longer be replaced.
    """

    def __init__(self, context, stream: BoundedArtifactStream) -> None:
        self._context = context
        self._stream = stream
        self.media_type = stream.media_type
        self._closed = False

    async def body(self):
        try:
            async for chunk in self._stream.iter_bytes():
                yield chunk
        except BaseException as exc:
            await self.aclose(type(exc), exc, exc.__traceback__)
            raise
        else:
            await self.aclose()

    async def aclose(self, exc_type=None, exc=None, traceback=None) -> None:
        if self._closed:
            return
        self._closed = True
        await self._context.__aexit__(exc_type, exc, traceback)


def get_prithvi_client(request) -> PrithviClient:
    """FastAPI dependency for later routes; raises explicitly while disabled."""
    client = getattr(request.app.state, "prithvi_client", None)
    if client is None:
        raise PrithviFeatureDisabled("Prithvi integration is disabled")
    return client


@asynccontextmanager
async def manage_prithvi_client(application, settings: Settings):
    """Own the optional pooled client for the application lifespan."""
    client = PrithviClient.from_settings(settings) if settings.prithvi_enabled else None
    application.state.prithvi_client = client
    try:
        yield client
    finally:
        if client is not None:
            await client.aclose()
