from datetime import date, datetime
from typing import Literal
from uuid import UUID
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

class AnalysisRequest(BaseModel):
    plot_id: str = Field(min_length=1,max_length=64,pattern=r"^[A-Za-z0-9_-]+$")
    geometry: dict
    start_date: date
    end_date: date
    min_parcel_valid_pct: float = Field(default=90,gt=0,le=100)
    min_context_valid_pct: float = Field(default=90,gt=0,le=100)
    max_acquisitions: int = Field(default=20,ge=2,le=40)

    @field_validator("min_parcel_valid_pct", "min_context_valid_pct", mode="before")
    @classmethod
    def finite_numeric_threshold(cls, value):
        if isinstance(value, bool):
            raise ValueError("threshold_must_be_numeric")
        return value
    @model_validator(mode="after")
    def valid_dates(self):
        if self.start_date > self.end_date: raise ValueError("start_date must not exceed end_date")
        return self

class AnalysisResponse(BaseModel):
    analysis_id: str
    plot_id: str
    model: str
    model_version: str
    status: Literal["complete","partial","unavailable"]
    acquisition_dates: list[str]
    acquisitions: list[dict]
    quality: list[dict]
    spatial: dict
    change_detection: dict
    anomaly_detection: dict
    ndvi_ndmi_comparison: dict
    artifacts: list[str]
    missing_data_reasons: list[str]
    scientific_limitations: list[str]


class HealthResponse(BaseModel):
    status: Literal["ok"]
    service: Literal["prithvi"]
    experimental: bool


class ReadyResponse(BaseModel):
    status: Literal["initializing", "ready", "failed", "stopping"]
    ready: bool


class ModelInfoResponse(BaseModel):
    model_name: Literal["Prithvi-EO-2.0-tiny-TL"]
    model_version: str
    pretrained: bool
    device: str
    expected_spectral_bands: list[str]
    input_dimensions: tuple[int, int]
    source_resolution_m: float
    patch_size_pixels: int
    patch_resolution_m: float
    embedding_dimension: int
    scientific_maturity: Literal["experimental"]
    analysis_scope: Literal["surrounding_context"]


class AnalysisJobAccepted(BaseModel):
    analysis_id: UUID
    technical_status: Literal["queued"]
    status_url: str


class AnalysisJobRecord(BaseModel):
    analysis_id: UUID
    plot_id: str
    technical_status: Literal["queued", "running", "completed", "failed", "interrupted"]
    current_stage: Literal["queued", "acquiring", "analyzing", "completed", "failed", "interrupted"]
    created_at: datetime
    started_at: datetime | None = None
    finished_at: datetime | None = None
    execution_duration_seconds: float | None = None
    safe_error_code: str | None = None
    scientific_report_status: Literal["complete", "partial", "unavailable"] | None = None
    missing_data_reasons: list[str] = Field(default_factory=list)
    provider_search_truncated: bool = False
    acquisition_selection_truncated: bool = False
    report_generated: bool = False


class IdempotencyLookupResponse(BaseModel):
    idempotency_key: UUID
    request_fingerprint: str = Field(pattern=r"^[0-9a-f]{64}$")
    job: AnalysisJobRecord


class ArtifactManifestEntry(BaseModel):
    artifact_id: str
    size_bytes: int = Field(ge=1)


class ScientificReportResponse(BaseModel):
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
    artifact_manifest: list[ArtifactManifestEntry]
    missing_data_reasons: list[str]
    scientific_limitations: list[str]
    provider_search_truncated: bool = False
    acquisition_selection_truncated: bool = False

    @field_validator("pipeline_analysis_id")
    @classmethod
    def valid_pipeline_identifier(cls, value):
        if value is None:
            return None
        try:
            if str(UUID(value)) != value:
                raise ValueError
        except (TypeError, ValueError, AttributeError) as exc:
            raise ValueError("invalid_pipeline_analysis_id") from exc
        return value

    @model_validator(mode="after")
    def consistent_report_status_and_dates(self):
        if self.status != self.execution_status:
            raise ValueError("scientific_report_status_mismatch")
        try:
            parsed = [date.fromisoformat(value) for value in self.acquisition_dates]
            target = date.fromisoformat(self.target_date) if self.target_date is not None else None
            references = [date.fromisoformat(value) for value in self.historical_reference_dates]
        except (TypeError, ValueError) as exc:
            raise ValueError("invalid_scientific_report_date") from exc
        if parsed != sorted(set(parsed)):
            raise ValueError("invalid_scientific_report_dates")
        if (parsed and (target is None or target != parsed[-1])) or (not parsed and target is not None):
            raise ValueError("scientific_report_target_mismatch")
        expected_references = [value for value in parsed if target is not None and value < target]
        if references != expected_references:
            raise ValueError("scientific_report_reference_mismatch")
        return self


class ArtifactCatalogItem(BaseModel):
    artifact_id: str
    display_name: str
    artifact_type: Literal[
        "change_map", "anomaly_map", "quality_map", "comparison_map",
        "visualization", "anomaly_evidence",
    ]
    media_type: Literal["image/tiff", "image/png", "application/json"]
    size_bytes: int = Field(ge=1)
    retrieval_url: str


class ArtifactCatalogResponse(BaseModel):
    analysis_id: UUID
    artifacts: list[ArtifactCatalogItem]
