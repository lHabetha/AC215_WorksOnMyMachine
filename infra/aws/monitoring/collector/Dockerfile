FROM ghcr.io/astral-sh/uv:0.12.24-python3.14-trixie-slim
WORKDIR /app
ENV UV_COMPILE_BYTECODE=1 PYTHONUNBUFFERED=1
COPY infra/aws/monitoring/collector/pyproject.toml infra/aws/monitoring/collector/uv.lock ./
RUN uv sync --frozen --no-dev
COPY infra/aws/monitoring/collector/collector.py ./
USER 65532:65532
CMD ["/app/.venv/bin/python", "collector.py"]
