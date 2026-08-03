# Build context is the repo root (see docker-compose.yml / fly deploy).
# Multi-stage: install deps with uv, then a slim runtime.
FROM ghcr.io/astral-sh/uv:python3.14-bookworm-slim AS build

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PROJECT_ENVIRONMENT=/app/.venv

WORKDIR /app

# Layer deps separately from source for cache reuse.
COPY backend/pyproject.toml backend/uv.lock ./
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --no-install-project --no-dev

COPY backend/ ./
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --no-dev


FROM python:3.14-slim-bookworm AS runtime

ENV PATH="/app/.venv/bin:$PATH" \
    PYTHONUNBUFFERED=1

WORKDIR /app
COPY --from=build /app /app

# The Markdown docs are rendered by the in-app /docs shell but live at the
# repository root, outside the installed package. STAFETT_DOCS_DIR points there.
COPY docs/ /app/docs/
ENV STAFETT_DOCS_DIR=/app/docs

RUN useradd --create-home --uid 10001 app
USER app

EXPOSE 8000
# API via gunicorn + uvicorn workers. Delivery worker uses pgqueuer's ``pgq run``.
CMD ["gunicorn", "stafett.app:app", "-k", "uvicorn.workers.UvicornWorker", "-b", "0.0.0.0:8000"]
