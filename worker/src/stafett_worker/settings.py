"""Worker configuration, from the environment only (model doc table)."""

from __future__ import annotations

from pydantic import Field, PostgresDsn, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class SetupSettings(BaseSettings):
    """``stafett-worker setup`` needs the database and nothing else."""

    model_config = SettingsConfigDict(extra="ignore", hide_input_in_errors=True)

    database_url: PostgresDsn = Field(validation_alias="DATABASE_URL")


class WorkerSettings(BaseSettings):
    model_config = SettingsConfigDict(extra="ignore", hide_input_in_errors=True)

    # The only database setting, and a direct connection: the worker LISTENs
    # on it, which transaction poolers break. Poolers are out of scope.
    database_url: PostgresDsn = Field(validation_alias="DATABASE_URL")

    # Optional: unset, deliveries carry no signature and the caller's headers
    # go out as given (ADR 0003). Only stafett-deliver signs, so enqueue
    # pods never hold the secret.
    signing_secret: SecretStr | None = Field(
        default=None, validation_alias="STAFETT_SIGNING_SECRET"
    )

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
    # 20 attempts retry for about an hour: long enough to ride out a
    # receiver's deploy or a short outage before the job is dead.
    max_delivery_attempts: int = Field(
        default=20,
        ge=1,
        validation_alias="STAFETT_MAX_DELIVERY_ATTEMPTS",
    )
