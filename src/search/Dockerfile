# Build from the repo root: docker build -f src/search/Dockerfile .
FROM ghcr.io/astral-sh/uv:0.12.24-python3.14-trixie-slim
WORKDIR /app
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never
# rasterio's manylinux wheel bundles GDAL but links the system libexpat, which slim images lack.
RUN apt-get update && apt-get install -y --no-install-recommends libexpat1 && rm -rf /var/lib/apt/lists/*

# 1) Third-party dependencies only, from the lock file. This layer is reused until uv.lock changes.
RUN --mount=type=cache,target=/root/.cache/uv \
    --mount=type=bind,source=uv.lock,target=uv.lock \
    --mount=type=bind,source=pyproject.toml,target=pyproject.toml \
    uv sync --frozen --no-dev --no-install-workspace --package earthgrep-search

# 2) Our code: this package and earthgrep-common.
COPY pyproject.toml uv.lock ./
COPY src/ src/
RUN --mount=type=cache,target=/root/.cache/uv uv sync --frozen --no-dev --package earthgrep-search

ENV PATH="/app/.venv/bin:$PATH" EARTHGREP_DATA_DIR=/data
# Run as an unprivileged user (uid 10001); /cache (named volume search-cache) is created owned by it.
RUN useradd --system --uid 10001 --no-create-home earthgrep && mkdir -p /cache && chown earthgrep /cache
USER earthgrep
EXPOSE 9200
CMD ["uvicorn", "earthgrep_search.app:app", "--host", "0.0.0.0", "--port", "9200"]
