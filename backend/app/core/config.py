from functools import lru_cache
from pathlib import Path

from pydantic import Field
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
    ollama_base_url: str = "http://localhost:11434"
    ollama_model: str = "llama3.2"
    llm_config: str = Field(default="local", validation_alias="LLM_config")
    grok_api: str = ""
    grok_model: str = "grok-3-mini"
    api_key_gemini: str = Field(default="", validation_alias="API_KEY_gemini")
    gemini_model: str = "gemini-2.5-flash"
    knowledge_dir: str = "knowledge"
    last_stored_state_path: str = "artifacts/last_stored_state.json"
    telegram_bot_token: str = ""
    telegram_webhook_secret: str = ""
    whatsapp_verify_token: str = ""
    whatsapp_app_secret: str = ""
    notification_channel: str = "web"
    speech_backend: str = "webspeech"

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
