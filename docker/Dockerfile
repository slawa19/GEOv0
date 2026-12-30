# GEO Hub — canonical base/production image. BuildKit skips tools for a core-only build.
FROM python:3.11-slim AS runtime
WORKDIR /app
COPY requirements-core.txt ./
RUN pip install --no-cache-dir -r requirements-core.txt
COPY app/ ./app/
# Dockerfile.dockerignore excludes the development composition and simulator.
RUN mv app/core_config.py app/config.py && mv app/db/models/core_models.py app/db/models/__init__.py

FROM runtime AS tools
COPY requirements-tools.txt ./
RUN pip install --no-cache-dir -r requirements-tools.txt
COPY migrations/ ./migrations/
COPY scripts/reconcile_debts.py scripts/take_reconciliation_baseline.py ./scripts/
CMD ["alembic", "-c", "migrations/alembic.ini", "upgrade", "head"]

FROM runtime AS core
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=10s --start-period=5s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=5)"
CMD ["uvicorn", "app.hub_app:app", "--host", "0.0.0.0", "--port", "8000", "--no-proxy-headers", "--no-access-log"]
