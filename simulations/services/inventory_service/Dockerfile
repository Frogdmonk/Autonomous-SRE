FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 UV_SYSTEM_PYTHON=1
RUN apt-get update && apt-get install -y --no-install-recommends curl && rm -rf /var/lib/apt/lists/* \
    && pip install --no-cache-dir uv==0.5.11

WORKDIR /app
COPY pyproject.toml README.md ./
COPY simulations ./simulations
RUN uv pip install --system --no-cache fastapi uvicorn[standard] httpx pydantic pyyaml sqlalchemy psycopg[binary] prometheus-client opentelemetry-api opentelemetry-sdk opentelemetry-exporter-otlp-proto-grpc opentelemetry-instrumentation-fastapi opentelemetry-instrumentation-httpx opentelemetry-instrumentation-sqlalchemy \
    && useradd --create-home --shell /bin/bash appuser
USER appuser

EXPOSE 8103
CMD ["uvicorn", "simulations.services.inventory_service.app:app", "--host", "0.0.0.0", "--port", "8103"]
