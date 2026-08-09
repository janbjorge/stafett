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

    # --- Passwordless login (ADR 0037) -----------------------------------
    #
    # Resend API key. Unset means no provider, so magic-link login is off and
    # the login page says so; the operator password still works.
    resend_api_key: SecretStr | None = Field(
        default=None,
        validation_alias="STAFETT_RESEND_API_KEY",
    )

    # Verified From identity, e.g. "Stafett <login@stafett.dev>". Resend
    # refuses anything on an unverified domain, so there is no sane default.
    email_from: str | None = Field(
        default=None,
        validation_alias="STAFETT_EMAIL_FROM",
    )

    # Development escape hatch: log the message (magic link and all) instead of
    # sending it. It writes a working credential to the log, so it is opt-in
    # and refused whenever a provider is configured.
    email_log_links: bool = Field(
        default=False,
        validation_alias="STAFETT_EMAIL_LOG_LINKS",
    )

    # Absolute origin the login link points at, e.g. https://stafett.dev. The
    # request's own host is not trusted for this: a Host header is attacker
    # controlled, and this URL carries a credential. Unset disables magic-link
    # login for the same reason a missing API key does.
    public_base_url: str | None = Field(
        default=None,
        validation_alias="STAFETT_PUBLIC_BASE_URL",
    )

    login_link_ttl_minutes: int = Field(
        default=15,
        ge=1,
        le=1440,
        validation_alias="STAFETT_LOGIN_LINK_TTL_MINUTES",
    )

    # Open self-serve sign-up: an unknown address that redeems a link gets an
    # account and a freshly minted tenant. Turning this off leaves login
    # working for existing accounts only.
    signup_enabled: bool = Field(
        default=True,
        validation_alias="STAFETT_SIGNUP_ENABLED",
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

    @model_validator(mode="after")
    def _email_sender_is_complete(self) -> Self:
        if self.resend_api_key is not None and not self.email_from:
            raise ValueError(
                "STAFETT_EMAIL_FROM is required when STAFETT_RESEND_API_KEY is set"
            )
        if self.resend_api_key is not None and self.email_log_links:
            raise ValueError(
                "STAFETT_EMAIL_LOG_LINKS writes login links to the log and is a "
                "development-only stand-in; it cannot be combined with a "
                "configured provider"
            )
        return self

    @model_validator(mode="after")
    def _public_base_url_is_absolute(self) -> Self:
        if self.public_base_url is None:
            return self
        url = self.public_base_url.rstrip("/")
        if not url.startswith(("http://", "https://")):
            raise ValueError("STAFETT_PUBLIC_BASE_URL must be an absolute http(s) URL")
        # Normalised once here so every link builder can concatenate a path.
        self.public_base_url = url
        return self

    @property
    def email_configured(self) -> bool:
        """Whether outbound email has somewhere to go."""
        return self.resend_api_key is not None or self.email_log_links

    @property
    def magic_link_login_enabled(self) -> bool:
        """Whether customers can sign in with an emailed link.

        Needs both a way to send the mail and an absolute origin to put in it.
        """
        return self.email_configured and self.public_base_url is not None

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
