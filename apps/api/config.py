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
    checkout_api_url: str = Field(default="http://127.0.0.1:8101")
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
    target_monitor_enabled: bool = Field(default=False)

    eval_operator: str = Field(default="eval-harness")
    eval_results_dir: str = Field(default="evaluation/results")

    # Enterprise Production Controls
    remediation_backend: str = Field(default="sim")  # "sim" | "kubernetes"
    k8s_api_server: str = Field(default="")
    k8s_bearer_token: str = Field(default="")
    k8s_namespace: str = Field(default="production")
    k8s_dry_run: bool = Field(default=True)
    k8s_verify_ssl: bool = Field(default=True)

    auth_jwt_secret: str = Field(default="local-dev-jwt-secret-change-in-prod")
    auth_jwt_ttl_minutes: int = Field(default=480, ge=5, le=10080)
    rbac_strict_mode: bool = Field(default=False)

    slack_signing_secret: str = Field(default="")
    slack_webhook_url: str = Field(default="")
    pagerduty_webhook_secret: str = Field(default="")
    job_worker_enabled: bool = Field(default=True)

    # Observability & Twilio Voice Alerts
    grafana_url: str = Field(default="http://127.0.0.1:3000/observability")
    twilio_account_sid: str = Field(default="")
    twilio_auth_token: str = Field(default="")
    twilio_from_number: str = Field(default="")
    twilio_oncall_number: str = Field(default="")
    twilio_webhook_base_url: str = Field(default="")
    twilio_call_cooldown_seconds: int = Field(default=300, ge=0, le=86400)
    approval_alert_wait_seconds: int = Field(default=120, ge=5, le=86400)

    # Vobiz Voice Call Alerts on CRITICAL logs
    vobiz_auth_id: str = Field(default="")
    vobiz_auth_token: str = Field(default="")
    vobiz_from_number: str = Field(default="")
    oncall_numbers: str = Field(default="")
    public_base_url: str = Field(default="")
    alert_cooldown_seconds: int = Field(default=600, ge=0, le=86400)
    vobiz_max_calls_per_hour: int = Field(default=5, ge=1, le=100)
    dry_run: bool = Field(default=False)

    @property
    def langfuse_enabled(self) -> bool:
        return bool(self.langfuse_public_key and self.langfuse_secret_key)

    @property
    def twilio_enabled(self) -> bool:
        return bool(
            self.twilio_account_sid
            and self.twilio_auth_token
            and self.twilio_from_number
            and self.twilio_oncall_number
        )


@lru_cache
def get_settings() -> Settings:
    return Settings()
