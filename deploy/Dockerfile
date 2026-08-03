# Build context is the repo root (see docker-compose.yml / fly deploy).
# Multi-stage: install deps with uv, then a slim runtime.
FROM ghcr.io/astral-sh/uv:python3.14-bookworm-slim AS build

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PROJECT_ENVIRONMENT=/app/.venv \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

# Layer deps separately from source for cache reuse.
COPY backend/pyproject.toml backend/uv.lock backend/README.md ./
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --no-install-project --no-dev

COPY backend/ ./
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --no-dev


FROM python:3.14-slim-bookworm AS runtime

ENV PATH="/app/.venv/bin:$PATH" \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

RUN useradd --create-home --uid 10001 app

# uv sync installs the project editable, so runtime needs the venv plus the
# source tree and SQL migrations (schema.py resolves migrations next to src/).
COPY --from=build --chown=app:app /app/.venv /app/.venv
COPY --from=build --chown=app:app /app/src /app/src
COPY --from=build --chown=app:app /app/migrations /app/migrations
COPY --from=build --chown=app:app /app/pyproject.toml /app/pyproject.toml

# The Markdown docs are rendered by the in-app /docs shell but live at the
# repository root, outside the installed package. STAFETT_DOCS_DIR points there.
COPY --chown=app:app docs/ /app/docs/
ENV STAFETT_DOCS_DIR=/app/docs

USER app

EXPOSE 8000
# API via gunicorn + uvicorn workers. Delivery worker uses pgqueuer's ``pgq run``.
# Keep graceful shutdown inside Fly's kill_timeout (30s).
CMD ["gunicorn", "stafett.app:app", "-k", "uvicorn.workers.UvicornWorker", "-b", "0.0.0.0:8000", "--graceful-timeout", "25"]
