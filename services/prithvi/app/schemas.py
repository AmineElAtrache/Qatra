from datetime import date
from typing import Literal
from pydantic import BaseModel, Field, model_validator

class AnalysisRequest(BaseModel):
    plot_id: str = Field(min_length=1,max_length=64,pattern=r"^[A-Za-z0-9_-]+$")
    geometry: dict
    start_date: date
    end_date: date
    min_parcel_valid_pct: float = Field(default=90,gt=0,le=100)
    min_context_valid_pct: float = Field(default=90,gt=0,le=100)
    max_acquisitions: int = Field(default=20,ge=2,le=40)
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
