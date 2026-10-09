# Build from the repo root: docker build -f src/index/Dockerfile .
FROM ghcr.io/astral-sh/uv:0.8.15-python3.12-bookworm-slim
WORKDIR /app
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never
# Workspace lock + all member manifests, then only this package and its deps.
COPY pyproject.toml uv.lock ./
COPY src/ src/
RUN uv sync --frozen --no-dev --package earthgrep-index
ENV PATH="/app/.venv/bin:$PATH" EARTHGREP_DATA_DIR=/data
EXPOSE 9100
CMD ["uvicorn", "earthgrep_index.app:app", "--host", "0.0.0.0", "--port", "9100"]
