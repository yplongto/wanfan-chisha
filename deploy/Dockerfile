FROM python:3.12-slim

LABEL org.opencontainers.image.title="wanfan-chisha-api" \
      org.opencontainers.image.description="晚饭吃啥 (wanfan-chisha) FastAPI 后端服务"

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    OMP_NUM_THREADS=1 \
    OPENBLAS_NUM_THREADS=1 \
    OPENCV_FOR_THREADS_NUM=1 \
    MALLOC_ARENA_MAX=2 \
    DB_PATH=/app/data/wanfan_chisha.db \
    VISION_MODEL_DIR=/app/models \
    FORWARDED_ALLOW_IPS=""

WORKDIR /app

RUN apt-get update \
    && glib_package=libglib2.0-0 \
    && if apt-cache show libglib2.0-0t64 >/dev/null 2>&1; then glib_package=libglib2.0-0t64; fi \
    && apt-get install -y --no-install-recommends libgomp1 "$glib_package" \
    && rm -rf /var/lib/apt/lists/*

# 依赖由 pyproject.toml 声明。保留 app/static 与 app/data 中的运行时资源。
COPY backend/pyproject.toml ./
COPY backend/app/ ./app/
RUN pip install --no-cache-dir . \
    && pip uninstall -y opencv-python \
    && pip install --no-cache-dir opencv-python-headless \
    && python3 -c "from rapidocr_onnxruntime import RapidOCR" \
    && find /app/app -type d ! -perm -0005 -exec chmod 0755 {} + \
    && find /app/app -type f ! -perm -0004 -exec chmod 0644 {} + \
    && groupadd --gid 10001 app \
    && useradd --uid 10001 --gid app --no-create-home --shell /usr/sbin/nologin app \
    && install -d -m 0750 -o app -g app /app/data

COPY backend/scripts/ ./scripts/
RUN python3 /app/scripts/download_vision_models.py --dest /app/models \
    && pip install --no-cache-dir --target /tmp/onnx-build 'onnx>=1.17,<2' \
    && PYTHONPATH=/tmp/onnx-build python3 /app/scripts/prepare_dish_encoder.py --dest /app/models --optimize \
    && PYTHONPATH=/tmp/onnx-build python3 /app/scripts/prepare_recipe_mask.py --dest /app/models \
    && find /app/models -type d ! -perm -0005 -exec chmod 0755 {} + \
    && find /app/models -type f ! -perm -0004 -exec chmod 0644 {} + \
    && rm -rf /tmp/onnx-build

VOLUME ["/app/data"]
EXPOSE 8000
USER 10001:10001

HEALTHCHECK --interval=20s --timeout=5s --start-period=5s --retries=3 \
    CMD ["python3", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=3)"]

# Store 已启用 WAL，并在进程内串行化写入。单 worker 共用一个 Store。
CMD ["python3", "-m", "uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1"]
