"""Environment-only application configuration via pydantic-settings."""

from __future__ import annotations

from functools import lru_cache

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = "autonomous-sre-api"
    environment: str = Field(default="local")
    log_level: str = Field(default="INFO")

    database_url: str = Field(
        default="postgresql+psycopg://sre:change-me-locally@platform-db:5432/sre"
    )

    llm_provider: str = Field(default="auto")
    groq_api_key: str = Field(default="")
    groq_model: str = Field(default="")
    gemini_api_key: str = Field(default="")
    gemini_model: str = Field(default="gemini-3.5-flash-lite")

    langfuse_public_key: str = Field(default="")
    langfuse_secret_key: str = Field(default="")
    langfuse_host: str = Field(default="https://cloud.langfuse.com")

    sim_controller_url: str = Field(default="http://sim-controller:8110")
    sim_controller_token: str = Field(default="change-me-locally")
    api_dev_token: str = Field(default="change-me-locally")

    prometheus_url: str = Field(default="http://prometheus:9090")
    loki_url: str = Field(default="http://loki:3100")
    tempo_url: str = Field(default="http://tempo:3200")

    embedding_model: str = Field(default="BAAI/bge-small-en-v1.5")
    embedding_cache_dir: str = Field(default="/models")
    retrieval_mode: str = Field(default="hybrid")

    approval_ttl_minutes: int = Field(default=30, ge=1, le=1440)
    execution_timeout_seconds: int = Field(default=10, ge=1, le=60)
    verify_timeout_seconds: int = Field(default=240, ge=1, le=600)
    verify_settle_seconds: int = Field(default=30, ge=0, le=120)
    verify_poll_seconds: int = Field(default=15, ge=1, le=60)

    detector_poll_interval_seconds: int = Field(default=10, ge=1, le=300)
    detector_enabled: bool = Field(default=False)

    eval_operator: str = Field(default="eval-harness")
    eval_results_dir: str = Field(default="evaluation/results")

    @property
    def langfuse_enabled(self) -> bool:
        return bool(self.langfuse_public_key and self.langfuse_secret_key)


@lru_cache
def get_settings() -> Settings:
    return Settings()
