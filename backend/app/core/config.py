from functools import lru_cache
import ipaddress
import math
from pathlib import Path
import re
from typing import Literal
from urllib.parse import urlsplit

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parents[3]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=str(PROJECT_ROOT / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    database_url: str = "postgresql+psycopg://qatra:qatra@localhost:5432/qatra"
    redis_url: str = "redis://localhost:6379/0"
    jwt_secret: str = "dev-secret-change-me"
    production: bool = False
    jwt_algorithm: str = "HS256"
    access_token_expire_minutes: int = 60 * 24 * 7
    engine_version: str = "0.1.0"
    cors_origins: str = "http://localhost:3000,http://localhost:3001,http://127.0.0.1:3000,http://127.0.0.1:3001"

    open_meteo_base_url: str = "https://api.open-meteo.com/v1"
    copernicus_client_id: str = ""
    copernicus_client_secret: str = ""
    gee_project_id: str = ""
    gee_credentials_path: str = ""
    satellite_overlay_dir: str = "artifacts/satellite"
    # When true and GEE has no usable scene, use an explicit demo optical sample
    # (never invents numbers in production — for local MVP demos only).
    satellite_demo_fallback: bool = False
    land_suitability_lookback_days: int = Field(default=120, ge=30, le=365)
    land_suitability_min_observations: int = Field(default=3, ge=1, le=30)
    land_suitability_min_valid_coverage_pct: float = Field(default=55, gt=0, le=100)
    land_suitability_incompatible_class_pct: float = Field(default=65, gt=50, le=100)
    land_suitability_combined_incompatible_pct: float = Field(default=80, gt=60, le=100)
    ollama_base_url: str = "http://localhost:11434"
    ollama_model: str = "llama3.2"
    llm_config: str = Field(default="gemini", validation_alias="LLM_config")
    grok_api: str = ""
    grok_model: str = "grok-3-mini"
    api_key_gemini: str = Field(default="", validation_alias="API_KEY_gemini")
    gemini_model: str = "gemini-2.5-flash"
    knowledge_dir: str = "knowledge"
    last_stored_state_path: str = "artifacts/last_stored_state.json"
    telegram_bot_token: str = ""
    telegram_chat_id: str = ""
    telegram_demo_account_email: str = ""
    telegram_bot_username: str = "Qatra_Eniad_bot"
    telegram_language: Literal["en", "fr", "ar", "darija"] = "darija"
    telegram_webhook_secret: str = ""
    whatsapp_verify_token: str = ""
    whatsapp_app_secret: str = ""
    notification_channel: str = "web"
    speech_backend: str = "webspeech"

    # Experimental Prithvi integration is opt-in and does not affect startup.
    prithvi_enabled: bool = False
    prithvi_evaluation_dir: str = "/app/prithvi-evaluations"
    prithvi_base_url: str = "http://prithvi:8090"
    prithvi_connect_timeout_seconds: float = Field(default=3.0, gt=0, le=60)
    prithvi_read_timeout_seconds: float = Field(default=15.0, gt=0, le=120)
    prithvi_write_timeout_seconds: float = Field(default=10.0, gt=0, le=120)
    prithvi_pool_timeout_seconds: float = Field(default=3.0, gt=0, le=60)
    prithvi_artifact_read_timeout_seconds: float = Field(default=30.0, gt=0, le=300)
    prithvi_max_report_bytes: int = Field(default=33_554_432, ge=1, le=33_554_432)
    prithvi_max_artifact_bytes: int = Field(default=67_108_864, ge=1, le=134_217_728)

    @field_validator(
        "prithvi_connect_timeout_seconds", "prithvi_read_timeout_seconds",
        "prithvi_write_timeout_seconds", "prithvi_pool_timeout_seconds",
        "prithvi_artifact_read_timeout_seconds",
    )
    @classmethod
    def finite_prithvi_timeouts(cls, value: float) -> float:
        if not math.isfinite(value):
            raise ValueError("Prithvi timeout must be finite")
        return value

    @field_validator("prithvi_max_report_bytes", "prithvi_max_artifact_bytes", mode="before")
    @classmethod
    def integer_prithvi_byte_limits(cls, value):
        if isinstance(value, bool) or isinstance(value, float):
            raise ValueError("Prithvi byte limits must be positive integers")
        return value

    @field_validator("prithvi_base_url")
    @classmethod
    def validate_prithvi_base_url(cls, value: str) -> str:
        normalized = value.strip().rstrip("/")
        try:
            parsed = urlsplit(normalized)
            hostname = parsed.hostname
            # Accessing .port also validates malformed/out-of-range port values.
            parsed.port
        except ValueError as exc:
            raise ValueError("PRITHVI_BASE_URL must be a valid HTTP(S) URL") from exc
        if (
            parsed.scheme not in {"http", "https"}
            or not hostname
            or parsed.username is not None
            or parsed.password is not None
            or parsed.query
            or parsed.fragment
            or "?" in normalized
            or "#" in normalized
            or parsed.path not in {"", "/"}
        ):
            raise ValueError("PRITHVI_BASE_URL must be an HTTP(S) origin without credentials, path, query, or fragment")
        try:
            ipaddress.ip_address(hostname)
        except ValueError:
            if len(hostname) > 253 or not re.fullmatch(
                r"(?=.{1,253}$)(?:[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?)(?:\.(?:[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?))*",
                hostname,
            ):
                raise ValueError("PRITHVI_BASE_URL must contain a valid hostname")
        return normalized

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
