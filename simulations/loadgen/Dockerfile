FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
RUN pip install --no-cache-dir httpx==0.28.1 \
    && useradd --create-home --shell /bin/bash appuser

WORKDIR /app
COPY simulations ./simulations
USER appuser

CMD ["python", "-m", "simulations.loadgen.main"]
