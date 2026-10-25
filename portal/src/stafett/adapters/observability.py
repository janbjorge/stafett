"""Telemetry output adapter: Logfire for the portal (ADR 0008)."""

from __future__ import annotations

import logging
import os

import logfire
from fastapi import FastAPI
from logfire.integrations.logging import LogfireLoggingHandler
from starlette.requests import Request
from starlette.websockets import WebSocket

from stafett import __version__

# Logfire's own variable rather than a STAFETT_ one: the SDK reads it directly,
# and a second name for the same secret is one more thing to keep in sync.
TOKEN_ENV = "LOGFIRE_TOKEN"

API_SERVICE_NAME = "stafett-api"

# Routes that must not become spans. Two different reasons:
#
# /login/verify carries a live login token in its query string, and a server
# span records the whole URL — the one attribute Logfire's scrubbing is
# documented never to touch. Excluding the route is the only thing that keeps
# the credential out (ADR 0008: a login link is a credential, never logged).
#
# The rest are noise.
EXCLUDED_URLS = "/login/verify,/health,/static/"


def configure_observability(*, service_name: str) -> bool:
    """Wire Logfire for this process. A no-op, returning False, without a token.

    Configuration is per process, so it has to happen after gunicorn forks.
    That holds today because gunicorn imports the app module in the worker;
    running with ``--preload`` would move the import into the arbiter and leave
    every worker unconfigured.

    The return value is the caller's to keep: nothing here remembers whether it
    ran, so a caller that instruments an app decides that from what it got back.
    """
    if not os.environ.get(TOKEN_ENV):
        return False

    logfire.configure(
        service_name=service_name,
        service_version=__version__,
        # Environment (dev / preview / production) comes from LOGFIRE_ENVIRONMENT
        # so one image can serve all three.
        console=False,
    )
    logfire.instrument_asyncpg()
    logfire.instrument_system_metrics()
    logging.getLogger().addHandler(LogfireLoggingHandler())

    return True


def instrument_app(app: FastAPI) -> None:
    """Record a span per request, minus the request's own arguments.

    Only call this when ``configure_observability`` returned True.
    """
    logfire.instrument_fastapi(
        app,
        excluded_urls=EXCLUDED_URLS,
        request_attributes_mapper=_drop_request_arguments,
    )


def _drop_request_arguments(
    _request: Request | WebSocket,
    attributes: dict[str, object],
) -> dict[str, object]:
    """Replace parsed endpoint arguments with the shape of their failures.

    Form fields carry emails and passwords. Scrubbing does not cover them,
    because it matches on names and these are legitimate field names, so the
    values go wholesale and only the validation outcome survives.
    """
    errors = attributes.get("errors")
    if not isinstance(errors, list):
        return {}

    locations: list[str] = []
    for error in errors:
        if not isinstance(error, dict):
            continue
        location = error.get("loc")
        field = (
            ".".join(str(part) for part in location)
            if isinstance(location, (list, tuple))
            else "?"
        )
        locations.append(f"{field}: {error.get('type')}")
    return {"validation_errors": locations}
