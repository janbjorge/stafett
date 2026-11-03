# Build context is the repo root (see docker-compose.yml). Three images:
# `--target enqueue` and `--target deliver` are the self-hosted roles, the
# default target is the portal.
#
# Keep the uv and python bases on the same Python and Debian release: the venv
# built in one runs on the interpreter of the other.
FROM ghcr.io/astral-sh/uv:0.12.3-python3.14-trixie-slim AS uv

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never

WORKDIR /app

# Wheels ship with debug symbols; stripping them saves ~36MB per image.
RUN apt-get update && apt-get install -y --no-install-recommends binutils


# Dependencies only. The project itself is never installed into the venv, so
# the venv layer changes only when uv.lock does and a code deploy pushes the
# small source layer alone. PYTHONPATH makes the source importable.
FROM uv AS worker-build
COPY worker/pyproject.toml worker/uv.lock ./
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --locked --no-install-project --no-dev && \
    find .venv -name '*.so' -exec strip --strip-unneeded {} +

FROM uv AS portal-build
COPY portal/pyproject.toml portal/uv.lock portal/README.md ./
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --locked --no-install-project --no-dev && \
    find .venv -name '*.so' -exec strip --strip-unneeded {} +


# The Helm chart repository the site serves at /charts (adapters/web/charts.py).
# `helm repo index` without --url writes relative URLs, so no origin is baked in.
# values.yaml, the schema, and the plain manifest sit next to the package, so a
# browser can read them.
FROM alpine/helm:4.3.1 AS charts
COPY deploy/helm/stafett-worker /src/stafett-worker
COPY examples/kubernetes/stafett-worker.yaml /charts/install.yaml
RUN helm package /src/stafett-worker --destination /charts && \
    helm repo index /charts && \
    cp /src/stafett-worker/values.yaml /src/stafett-worker/values.schema.json /charts/


# PYTHONSAFEPATH keeps cwd off sys.path, so a writable working directory can
# never shadow an import. /app stays root-owned: the app user reads its code,
# never rewrites it. Pair with a read-only root filesystem.
FROM python:3.14.7-slim-trixie AS base

ENV PATH="/app/.venv/bin:$PATH" \
    PYTHONPATH=/app/src \
    PYTHONSAFEPATH=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app
RUN useradd --uid 10001 --user-group --no-create-home --shell /usr/sbin/nologin app
EXPOSE 8000


# One image per role, differing only in CMD, so they share every layer and
# one tag. No console script since the project is not installed.
# `docker run <image> setup` installs the schema in either (ADR 0004).
FROM base AS worker
COPY --from=worker-build /app/.venv /app/.venv
COPY worker/src /app/src
USER app
ENTRYPOINT ["python", "-m", "stafett_worker.main"]

FROM worker AS enqueue
CMD ["enqueue"]

FROM worker AS deliver
CMD ["deliver"]


FROM base AS portal
COPY --from=portal-build /app/.venv /app/.venv
COPY portal/src /app/src
# schema.py resolves migrations next to src/.
COPY portal/migrations /app/migrations
COPY portal/pyproject.toml /app/pyproject.toml
# The in-app /docs shell renders the repo-root Markdown docs.
COPY docs/ /app/docs/
ENV STAFETT_DOCS_DIR=/app/docs
COPY --from=charts /charts /app/charts
ENV STAFETT_CHARTS_DIR=/app/charts
USER app
# web_app opens Postgres at startup, so it needs STAFETT_DATABASE_URL.
# --no-control-socket: gunicorn 25.1+ opens a control socket that can shut down
# the arbiter and wants a writable $HOME, which a read-only root denies.
CMD ["gunicorn", "stafett.app:web_app", "-k", "uvicorn.workers.UvicornWorker", "-b", "0.0.0.0:8000", "--graceful-timeout", "25", "--no-control-socket"]
