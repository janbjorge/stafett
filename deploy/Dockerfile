# Build context is the repo root (see examples/quickstart/docker-compose.yml).
# One image. The command picks the role: enqueue, deliver, or setup.
#
# Keep the uv and python bases on the same Python and Debian release: the venv
# built in one runs on the interpreter of the other.
# A tag bump changes the tag and the digest together.
FROM ghcr.io/astral-sh/uv:0.12.3-python3.14-trixie-slim@sha256:93035a1ae478ef905cc75b107bfe1fde62cdebf5b1996206dd4e5089a9f0a6d3 AS uv

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never

WORKDIR /app

# Wheels ship with debug symbols; stripping them saves ~36MB per image.
# git is needed only while pgqueuer comes from git; roadmap T3.9 removes it.
RUN apt-get update && apt-get install -y --no-install-recommends binutils git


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
FROM python:3.14.7-slim-trixie@sha256:51dafde81dbdb6ebde285137a295cf18a47ca95234fe388a343719cb97305b3d AS base

ENV PATH="/app/.venv/bin:$PATH" \
    PYTHONPATH=/app/src \
    PYTHONSAFEPATH=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app
RUN useradd --uid 10001 --user-group --no-create-home --shell /usr/sbin/nologin app
EXPOSE 8000


# No role CMD: with no command the image prints the usage line and exits
# non-zero. No console script since the project is not installed.
# `docker run <image> setup` installs the schema (ADR 0004).
FROM base
COPY --from=worker-build /app/.venv /app/.venv
COPY worker/src /app/src
USER 10001
ENTRYPOINT ["python", "-m", "stafett_worker.main"]

