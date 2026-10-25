# Build from the repo root: docker build -f src/agents/Dockerfile .
FROM ghcr.io/astral-sh/uv:0.12.24-python3.14-trixie-slim
WORKDIR /app
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never
# rasterio's manylinux wheel bundles GDAL but links the system libexpat, which slim images lack.
RUN apt-get update && apt-get install -y --no-install-recommends libexpat1 && rm -rf /var/lib/apt/lists/*

# 1) Third-party dependencies only, from the lock file. This layer is reused until uv.lock changes.
RUN --mount=type=cache,target=/root/.cache/uv \
    --mount=type=bind,source=uv.lock,target=uv.lock \
    --mount=type=bind,source=pyproject.toml,target=pyproject.toml \
    uv sync --frozen --no-dev --no-install-workspace --package earthgrep-agents

# 2) Our code: this package and earthgrep-common.
COPY pyproject.toml uv.lock ./
COPY src/ src/
RUN --mount=type=cache,target=/root/.cache/uv uv sync --frozen --no-dev --package earthgrep-agents

ARG GIT_SHA=dev
ENV PATH="/app/.venv/bin:$PATH" EARTHGREP_DATA_DIR=/data EARTHGREP_VERSION=$GIT_SHA
# arq worker on the Redis queue earthgrep:jobs (no HTTP port); `python -m earthgrep_agents --check` = healthcheck
# Run as an unprivileged user (uid 10001); /app/data/traces holds traces when no gs:// store is set.
RUN useradd --system --uid 10001 --no-create-home earthgrep && mkdir -p /app/data/traces && chown -R earthgrep /app/data
USER earthgrep
CMD ["python", "-m", "earthgrep_agents"]
