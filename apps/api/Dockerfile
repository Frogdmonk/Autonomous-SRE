FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_SYSTEM_PYTHON=1

RUN apt-get update && apt-get install -y --no-install-recommends curl && rm -rf /var/lib/apt/lists/* \
    && pip install --no-cache-dir uv==0.5.11

WORKDIR /app

COPY pyproject.toml README.md ./
COPY apps ./apps
COPY agents ./agents
COPY workflows ./workflows
COPY integrations ./integrations
COPY memory ./memory
COPY database ./database
COPY simulations ./simulations
COPY evaluation ./evaluation

RUN uv pip install --system --no-cache -e . \
    && useradd --create-home --shell /bin/bash appuser \
    && mkdir -p /models \
    && chown -R appuser:appuser /app /models

USER appuser

EXPOSE 8000

CMD ["sh", "-c", "alembic -c database/alembic.ini upgrade head && uvicorn apps.api.main:app --host 0.0.0.0 --port 8000"]
