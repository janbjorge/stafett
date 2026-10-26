# Build context is the repo root (see docker-compose.yml).
#
# Three stages: uv installs deps, a trim stage strips the CPython install, and
# the runtime is debian-slim plus that trimmed /usr/local. The trimming has to
# happen in a stage that is COPYed *from* — deleting files in the final stage
# only writes whiteouts over layers that still carry the bytes.
#
# glibc throughout, deliberately: Alpine/musl builds ~30MB smaller here but
# changes the allocator under asyncpg and orjson, which is not a trade worth
# making blind on a 256mb Machine.
#
# Bases are pinned to exact patch versions. These tags still get rebuilt
# upstream, so a rebuild can pick up new base layers without this file changing
# — that buys automatic CVE patching at the cost of bit-for-bit
# reproducibility. Keep all three on the same Debian release: mismatched glibc
# between the CPython build and the runtime breaks the copied interpreter.
FROM ghcr.io/astral-sh/uv:0.12.3-python3.14-trixie-slim AS build

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PROJECT_ENVIRONMENT=/app/.venv \
    UV_PYTHON_DOWNLOADS=never \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

# Dependencies only. The project itself is never installed into the venv: an
# editable install rewrites venv metadata on every source edit, which changes
# the ~57MB venv layer and forces a full re-push on a one-line code change.
# Deps go in a layer keyed on uv.lock; source rides in a ~2MB layer of its own,
# and the app is importable via PYTHONPATH (see runtime).
COPY portal/pyproject.toml portal/uv.lock portal/README.md ./
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --no-install-project --no-dev

# Wheels ship with debug symbols; uvloop and asyncpg alone drop ~25MB here.
RUN apt-get update && apt-get install -y --no-install-recommends binutils && \
    find /app/.venv -name '*.so' -exec strip --strip-unneeded {} +


FROM python:3.14.7-slim-trixie AS pytrim

# Nothing installs packages or builds C extensions at runtime. Dropping pip and
# setuptools is mostly an attack-surface call — no package installer sitting in
# the image — and takes the dev-only stdlib corners with it.
RUN apt-get update && apt-get install -y --no-install-recommends binutils && \
    rm -rf /usr/local/lib/python3.14/ensurepip \
           /usr/local/lib/python3.14/idlelib \
           /usr/local/lib/python3.14/pydoc_data \
           /usr/local/lib/python3.14/turtledemo \
           /usr/local/lib/python3.14/tkinter \
           /usr/local/lib/python3.14/site-packages/pip* \
           /usr/local/lib/python3.14/site-packages/setuptools* \
           /usr/local/lib/python3.14/site-packages/pkg_resources \
           /usr/local/include/python3.14 && \
    find /usr/local/lib/python3.14 -name '*.so' -exec strip --strip-unneeded {} +


# The self-hosted worker image, `--target worker`. Same layering as the portal:
# a deps-only venv keyed on worker/uv.lock, source in a small layer of its own.
FROM ghcr.io/astral-sh/uv:0.12.3-python3.14-trixie-slim AS worker-build

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PROJECT_ENVIRONMENT=/app/.venv \
    UV_PYTHON_DOWNLOADS=never \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

COPY worker/pyproject.toml worker/uv.lock ./
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --no-install-project --no-dev

RUN apt-get update && apt-get install -y --no-install-recommends binutils && \
    find /app/.venv -name '*.so' -exec strip --strip-unneeded {} +


FROM debian:13.6-slim AS worker

# The same shared libraries as the portal runtime below; see there.
RUN apt-get update && apt-get install -y --no-install-recommends \
      ca-certificates \
      libbz2-1.0 \
      libdb5.3t64 \
      libffi8 \
      libgdbm6t64 \
      liblzma5 \
      libncursesw6 \
      libreadline8t64 \
      libsqlite3-0 \
      libssl3t64 \
      libtinfo6 \
      libuuid1 \
      libzstd1 \
      tzdata \
      zlib1g && \
    rm -rf /var/lib/apt/lists/*

COPY --from=pytrim /usr/local /usr/local

ENV PATH="/app/.venv/bin:$PATH" \
    PYTHONPATH=/app/src \
    PYTHONSAFEPATH=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

RUN useradd --uid 10001 --user-group --no-create-home --shell /usr/sbin/nologin app

COPY --from=worker-build /app/.venv /app/.venv
COPY worker/src /app/src

USER app

EXPOSE 8000
# The project is never installed (see the portal's build stage), so there is no
# stafett-worker console script; `python -m` is the same entrypoint. Arguments
# go to it: `docker run <image> setup` installs the schema (ADR 0004), and no
# argument serves STAFETT_ROLE.
ENTRYPOINT ["python", "-m", "stafett_worker.main"]


FROM debian:13.6-slim AS runtime

# Exactly the shared libraries the interpreter and its extension modules link
# against (derived with ldd over lib-dynload), plus CA roots and zoneinfo.
RUN apt-get update && apt-get install -y --no-install-recommends \
      ca-certificates \
      libbz2-1.0 \
      libdb5.3t64 \
      libffi8 \
      libgdbm6t64 \
      liblzma5 \
      libncursesw6 \
      libreadline8t64 \
      libsqlite3-0 \
      libssl3t64 \
      libtinfo6 \
      libuuid1 \
      libzstd1 \
      tzdata \
      zlib1g && \
    rm -rf /var/lib/apt/lists/*

COPY --from=pytrim /usr/local /usr/local

# PYTHONSAFEPATH keeps the script directory and cwd off sys.path, so a writable
# working directory can never shadow a stdlib or package import. PYTHONPATH is
# what makes the uninstalled project importable.
ENV PATH="/app/.venv/bin:$PATH" \
    PYTHONPATH=/app/src \
    PYTHONSAFEPATH=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

RUN useradd --uid 10001 --user-group --no-create-home --shell /usr/sbin/nologin app

# Everything under /app stays root-owned and world-readable: the app user needs
# to read its code, never to rewrite it. Combine with a read-only root
# filesystem in the orchestrator (see docker-compose.yml).
# The venv layer is deps-only and changes only when uv.lock does. Source and
# migrations come straight from the build context (schema.py resolves
# migrations next to src/), so a code deploy pushes ~2MB, not ~60MB.
COPY --from=build /app/.venv /app/.venv
COPY portal/src /app/src
COPY portal/migrations /app/migrations
COPY portal/pyproject.toml /app/pyproject.toml

# The Markdown docs are rendered by the in-app /docs shell but live at the
# repository root, outside the installed package. STAFETT_DOCS_DIR points there.
COPY docs/ /app/docs/
ENV STAFETT_DOCS_DIR=/app/docs

USER app

EXPOSE 8000
# The web service (public site + control plane, split by host) via gunicorn +
# uvicorn workers. ``web_app`` opens Postgres at startup, so a bare
# `docker run` of this image fails without STAFETT_DATABASE_URL pointing
# somewhere real. docker-compose.yml runs one app per origin.
# --no-control-socket: gunicorn 25.1+ opens a Unix control socket that can
# reload, shut down and rescale the arbiter. Nothing here uses gunicornc, and it
# also wants a writable $HOME, which a read-only root filesystem denies.
CMD ["gunicorn", "stafett.app:web_app", "-k", "uvicorn.workers.UvicornWorker", "-b", "0.0.0.0:8000", "--graceful-timeout", "25", "--no-control-socket"]
