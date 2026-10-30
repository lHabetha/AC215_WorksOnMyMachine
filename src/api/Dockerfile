# Build from the repo root: docker build -f src/api/Dockerfile .

# Stage 1: the frontend (src/frontend, Vite) -> dist/, served by the API for MS2 (frontend contract 7). Until the SPA is
# merged, src/frontend has no package.json: the stage leaves dist/ empty and the API serves its placeholder page.
FROM node:22-slim AS web
WORKDIR /web
# The bundle knows the image's git sha, so the app can see when the server runs a newer one (VersionBanner).
ARG GIT_SHA=dev
ENV VITE_APP_VERSION=$GIT_SHA
COPY src/frontend/ ./
RUN mkdir -p dist && if [ -f package.json ]; then \
      npm ci --no-audit --no-fund && (npm run build || npx vite build); \
    fi

FROM ghcr.io/astral-sh/uv:0.12.24-python3.14-trixie-slim
WORKDIR /app
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never
# rasterio's manylinux wheel bundles GDAL but links the system libexpat, which slim images lack.
RUN apt-get update && apt-get install -y --no-install-recommends libexpat1 && rm -rf /var/lib/apt/lists/*

# 1) Third-party dependencies only, from the lock file. This layer is reused until uv.lock changes.
RUN --mount=type=cache,target=/root/.cache/uv \
    --mount=type=bind,source=uv.lock,target=uv.lock \
    --mount=type=bind,source=pyproject.toml,target=pyproject.toml \
    uv sync --frozen --no-dev --no-install-workspace --package earthgrep-api

# 2) Our code: this package and earthgrep-common.
COPY pyproject.toml uv.lock ./
COPY src/ src/
RUN --mount=type=cache,target=/root/.cache/uv uv sync --frozen --no-dev --package earthgrep-api
COPY --from=web /web/dist /app/frontend/dist

ARG GIT_SHA=dev
ENV PATH="/app/.venv/bin:$PATH" EARTHGREP_DATA_DIR=/data EARTHGREP_VERSION=$GIT_SHA \
    EARTHGREP_FRONTEND_DIST=/app/frontend/dist
# Run as an unprivileged user (uid 10001); nothing in the image or its mounts needs root.
RUN useradd --system --uid 10001 --no-create-home earthgrep
USER earthgrep
EXPOSE 9000
CMD ["uvicorn", "earthgrep_api.app:app", "--host", "0.0.0.0", "--port", "9000", "--no-server-header"]
