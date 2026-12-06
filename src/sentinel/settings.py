"""Application settings.

All configuration is environment-driven with the ``SENTINEL_`` prefix. Defaults
are safe for local development with synthetic data.
"""

from __future__ import annotations

from functools import lru_cache

from pydantic import AliasChoices, Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="SENTINEL_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = "Sentinel"
    environment: str = "dev"
    host: str = "127.0.0.1"
    port: int = 8000
    dashboard_origin: str = "http://localhost:3000"

    database_url: str = "sqlite+pysqlite:///./sentinel.db"
    sqlite_busy_timeout_ms: int = Field(default=30_000, ge=1)

    api_key: str | None = None

    policy_bundle_path: str = "config/policies/bundle.yaml"
    verification_on_ingest: bool = False
    verification_idle_timeout_seconds: int = Field(default=300, ge=0)
    verification_worker_enabled: bool = True
    verification_worker_poll_seconds: float = Field(default=1.0, gt=0)
    verification_worker_lease_seconds: int = Field(default=60, ge=1)
    verification_worker_max_attempts: int = Field(default=5, ge=1)
    semantic_enabled: bool = False
    llm_api_key: str | None = Field(
        default=None,
        validation_alias=AliasChoices("LLM_API_KEY", "SENTINEL_LLM_API_KEY"),
    )
    llm_model: str = "gemini-2.5-flash"
    llm_base_url: str = "https://generativelanguage.googleapis.com/v1beta/openai"
    llm_timeout_seconds: float = Field(default=30.0, gt=0)
    llm_max_tokens: int = Field(default=512, ge=1, le=8_192)
    llm_prompt_version: str = "semantic-v2"
    llm_redaction_version: str = "id-redaction-v1"
    mlflow_enabled: bool = False
    mlflow_tracking_uri: str = "file:./mlruns"
    mlflow_experiment: str = "sentinel-semantic"

    max_event_bytes: int = Field(default=32_768, ge=1)
    max_batch_size: int = Field(default=500, ge=1)
    max_events_per_conversation: int = Field(default=2_000, ge=1)
    max_transcript_chars: int = Field(default=1_000_000, ge=1)

    @property
    def is_sqlite(self) -> bool:
        return self.database_url.startswith("sqlite")


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
