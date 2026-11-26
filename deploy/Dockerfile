FROM python:3.12-slim

LABEL org.opencontainers.image.title="jiren-shiguang-api" \
      org.opencontainers.image.description="几人食光 (jiren-shiguang) V1.0 — 快引擎 + 多号池大模型调度网关后端服务"

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    APP_ENV=production \
    PORT=8000 \
    DB_PATH=/app/data/jiren_shiguang.db

WORKDIR /app

COPY backend/pyproject.toml /app/pyproject.toml
COPY backend/app /app/app
COPY backend/scripts /app/scripts

RUN pip install --no-cache-dir . && mkdir -p /app/data

VOLUME ["/app/data"]

EXPOSE 8000

HEALTHCHECK --interval=20s --timeout=5s --retries=3 \
    CMD python3 -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health')"

CMD ["sh", "-c", "uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000}"]
