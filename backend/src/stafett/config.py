"""Runtime configuration.

Loaded from ``STAFETT_*`` environment variables. Secrets are never logged;
``repr`` is customized so accidental logging of ``Settings`` stays safe.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Self

from pydantic import Field, PostgresDsn, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="STAFETT_",
        extra="ignore",
    )

    # Primary connection: enqueue, status, admin queries.
    database_url: PostgresDsn = Field(
        validation_alias="STAFETT_DATABASE_URL",
    )

    # LISTEN/NOTIFY connection. MUST be a direct, non-pooled session —
    # pgbouncer transaction pooling breaks listeners. Defaults to database_url
    # only for single-node/dev; set explicitly in any pooled deployment.
    listener_database_url: PostgresDsn | None = Field(
        default=None,
        validation_alias="STAFETT_LISTENER_DATABASE_URL",
    )

    # HMAC signing key (Standard Webhooks). Never log this.
    signing_secret: SecretStr = Field(
        validation_alias="STAFETT_SIGNING_SECRET",
    )

    # Operator password for the control plane at /app. Unset means nobody can
    # log in: there is deliberately no default, since a shipped default password
    # on an internet-facing dashboard is worse than a disabled one.
    operator_password: SecretStr | None = Field(
        default=None,
        validation_alias="STAFETT_OPERATOR_PASSWORD",
    )

    # Signs the operator session cookie. Must be shared by every API process:
    # gunicorn runs several workers, and a per-process value would invalidate a
    # session on every request that lands on a different worker.
    session_secret: SecretStr | None = Field(
        default=None,
        validation_alias="STAFETT_SESSION_SECRET",
    )

    # Where the Markdown documentation lives, for the in-app /docs shell. The
    # files sit at the repository root rather than inside the package (they are
    # also the source for the public docs site), so a container image has to say
    # where it copied them. Unset falls back to the repository layout.
    docs_dir: Path | None = Field(
        default=None,
        validation_alias="STAFETT_DOCS_DIR",
    )

    # Rows per page in the jobs ledger and the dead-letter queue.
    dashboard_page_size: int = Field(
        default=25,
        ge=1,
        le=200,
        validation_alias="STAFETT_DASHBOARD_PAGE_SIZE",
    )

    # Callback delivery must be bounded: a stuck-but-alive endpoint would
    # otherwise hold a worker slot forever. The default is generous enough for
    # genuinely slow handlers; long-running execution is out of scope, so
    # raising this far is a signal the workload belongs elsewhere.
    delivery_timeout_seconds: float = Field(
        default=30.0,
        gt=0,
        validation_alias="STAFETT_DELIVERY_TIMEOUT_SECONDS",
    )

    # Separate, short bound: a host that never completes a TCP/TLS handshake
    # is dead, not slow.
    delivery_connect_timeout_seconds: float = Field(
        default=5.0,
        gt=0,
        validation_alias="STAFETT_DELIVERY_CONNECT_TIMEOUT_SECONDS",
    )

    # Enqueue admission control (ADR 0030), applied per tenant on
    # POST /enqueue. Cron fires bypass it: the composition root wires
    # ScheduleService to the unlimited service. Protects the shared queue
    # from a flooding tenant; not billing-grade accounting.
    enqueue_rate_per_minute: int = Field(
        default=60,
        ge=1,
        validation_alias="STAFETT_ENQUEUE_RATE_PER_MINUTE",
    )
    max_active_jobs_per_tenant: int = Field(
        default=1_000,
        ge=1,
        validation_alias="STAFETT_MAX_ACTIVE_JOBS_PER_TENANT",
    )

    max_delivery_attempts: int = Field(
        default=5,
        ge=1,
        validation_alias="STAFETT_MAX_DELIVERY_ATTEMPTS",
    )
    retry_initial_delay_seconds: float = Field(
        default=1.0,
        gt=0,
        validation_alias="STAFETT_RETRY_INITIAL_DELAY_SECONDS",
    )
    retry_max_delay_seconds: float = Field(
        default=300.0,
        gt=0,
        validation_alias="STAFETT_RETRY_MAX_DELAY_SECONDS",
    )
    retry_backoff_multiplier: float = Field(
        default=2.0,
        gt=1,
        validation_alias="STAFETT_RETRY_BACKOFF_MULTIPLIER",
    )

    @model_validator(mode="after")
    def _retry_delays_are_ordered(self) -> Self:
        if self.retry_max_delay_seconds < self.retry_initial_delay_seconds:
            raise ValueError(
                "retry max delay must be greater than or equal to initial delay"
            )
        return self

    @model_validator(mode="after")
    def _session_secret_present_when_dashboard_enabled(self) -> Self:
        if self.operator_password is not None and self.session_secret is None:
            raise ValueError(
                "STAFETT_SESSION_SECRET is required when "
                "STAFETT_OPERATOR_PASSWORD is set"
            )
        return self

    @property
    def dashboard_enabled(self) -> bool:
        """Whether an operator can log in to the control plane."""
        return self.operator_password is not None

    @property
    def listener_dsn(self) -> str:
        """Effective listener DSN, falling back to the primary connection."""
        url = self.listener_database_url or self.database_url
        return str(url)


@lru_cache
def get_settings() -> Settings:
    return Settings()  # type: ignore[call-arg]
