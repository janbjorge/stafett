"""Worker configuration, from the environment only (model doc table)."""

from __future__ import annotations

from enum import StrEnum
from typing import Self

from pydantic import Field, PostgresDsn, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Role(StrEnum):
    api = "api"
    worker = "worker"


class SetupSettings(BaseSettings):
    """``stafett-worker setup`` needs the database and nothing else."""

    model_config = SettingsConfigDict(extra="ignore")

    database_url: PostgresDsn = Field(validation_alias="DATABASE_URL")


class WorkerSettings(BaseSettings):
    model_config = SettingsConfigDict(extra="ignore")

    # No default: enqueue and delivery scale on different signals, so every
    # install picks one per deployment (decided 2026-10-24).
    role: Role = Field(validation_alias="STAFETT_ROLE")

    # The only database setting, and a direct connection: the worker LISTENs
    # on it, which transaction poolers break. Poolers are out of scope.
    database_url: PostgresDsn = Field(validation_alias="DATABASE_URL")

    # Only the worker signs, so API pods never hold the secret.
    signing_secret: SecretStr | None = Field(
        default=None, validation_alias="STAFETT_SIGNING_SECRET"
    )
    # Optional here so a missing key gets the "get a key" message at startup,
    # not a validation error. Every role verifies it (ADR 0002).
    license_key: SecretStr | None = Field(
        default=None, validation_alias="STAFETT_LICENSE_KEY"
    )
    # Overridable so tests and staging can point at their own portal.
    report_url: str = Field(
        default="https://api.stafett.dev/v1/usage",
        validation_alias="STAFETT_REPORT_URL",
    )
    report_interval_seconds: float = Field(
        default=300.0,
        gt=0,
        validation_alias="STAFETT_REPORT_INTERVAL_SECONDS",
    )
    # Self-hosted users often deliver to internal services, which is the point
    # (ADR 0001). On, it refuses private, loopback, and metadata addresses.
    block_private_urls: bool = Field(
        default=False,
        validation_alias="STAFETT_BLOCK_PRIVATE_URLS",
    )

    host: str = Field(default="0.0.0.0", validation_alias="STAFETT_HOST")
    port: int = Field(default=8000, ge=1, le=65535, validation_alias="STAFETT_PORT")
    # Deliveries in flight in this process. pgqueuer dequeues in batches of
    # half the cap, and a batch holds at least one job.
    concurrency: int = Field(
        default=10,
        ge=2,
        validation_alias="STAFETT_CONCURRENCY",
    )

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
    def _worker_has_a_signing_secret(self) -> Self:
        if self.role is Role.worker:
            self.worker_signing_secret()
        return self

    def worker_signing_secret(self) -> SecretStr:
        if self.signing_secret is None:
            raise ValueError(
                "STAFETT_SIGNING_SECRET is required when STAFETT_ROLE=worker"
            )
        return self.signing_secret

    def required_license_key(self) -> SecretStr:
        if self.license_key is None:
            raise ValueError("STAFETT_LICENSE_KEY is not set")
        return self.license_key

    @model_validator(mode="after")
    def _retry_delays_are_ordered(self) -> Self:
        if self.retry_max_delay_seconds < self.retry_initial_delay_seconds:
            raise ValueError(
                "retry max delay must be greater than or equal to initial delay"
            )
        return self
