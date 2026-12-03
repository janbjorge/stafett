# Build context is the repo root (see examples/quickstart/docker-compose.yml).
# Two images, one per role: `--target enqueue` and `--target deliver`.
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

