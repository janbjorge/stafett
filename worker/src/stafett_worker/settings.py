"""Worker configuration, from the environment only (model doc table)."""

from __future__ import annotations

from enum import StrEnum

from pydantic import Field, PostgresDsn, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Role(StrEnum):
    """The process an image runs, given as its command (decided 2026-11-03).

    No default: enqueue and delivery scale on different signals, so every
    install runs one image per role.
    """

    enqueue = "enqueue"
    deliver = "deliver"


class SetupSettings(BaseSettings):
    """``stafett-worker setup`` needs the database and nothing else."""

    model_config = SettingsConfigDict(extra="ignore")

    database_url: PostgresDsn = Field(validation_alias="DATABASE_URL")


class WorkerSettings(BaseSettings):
    model_config = SettingsConfigDict(extra="ignore")

    # The only database setting, and a direct connection: the worker LISTENs
    # on it, which transaction poolers break. Poolers are out of scope.
    database_url: PostgresDsn = Field(validation_alias="DATABASE_URL")

    # Optional: unset, deliveries carry no signature and the caller's headers
    # go out as given (ADR 0003). Only stafett-deliver signs, so enqueue
    # pods never hold the secret.
    signing_secret: SecretStr | None = Field(
        default=None, validation_alias="STAFETT_SIGNING_SECRET"
    )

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
    retry_max_delay_seconds: float = Field(
        default=300.0,
        gt=0,
        validation_alias="STAFETT_RETRY_MAX_DELAY_SECONDS",
    )
