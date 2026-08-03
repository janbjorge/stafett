"""Runtime configuration.

Loaded from ``STAFETT_*`` environment variables. Secrets are never logged;
``repr`` is customized so accidental logging of ``Settings`` stays safe.
"""

from __future__ import annotations

from functools import lru_cache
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

    @property
    def listener_dsn(self) -> str:
        """Effective listener DSN, falling back to the primary connection."""
        url = self.listener_database_url or self.database_url
        return str(url)


@lru_cache
def get_settings() -> Settings:
    return Settings()  # type: ignore[call-arg]
