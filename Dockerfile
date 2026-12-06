FROM python:3.13-slim@sha256:168d3a5d10f2152f8e8d77b6843ac82c22a846cfefeef7afdf9aa630404e82a7

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app/src \
    SENTINEL_HOST=0.0.0.0 \
    SENTINEL_PORT=8000 \
    SENTINEL_DATABASE_URL=sqlite+pysqlite:///./sentinel.db \
    SENTINEL_VERIFICATION_ON_INGEST=false \
    SENTINEL_VERIFICATION_WORKER_ENABLED=true

WORKDIR /app
COPY pyproject.toml uv.lock README.md ./
COPY config ./config
COPY scripts ./scripts
COPY src ./src
RUN pip install --no-cache-dir uv==0.13.5 && uv sync --frozen --no-dev

EXPOSE 8000
CMD ["sh", "-c", "uv run --no-sync python scripts/seed_demo.py && exec uv run --no-sync uvicorn sentinel.main:app --host 0.0.0.0 --port 8000"]
