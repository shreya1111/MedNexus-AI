# MedNexus-AI backend (FastAPI).
#
# Build context is the REPOSITORY ROOT, because the API imports the RAG code in
# ../scripts and reads ../config:
#
#   docker build -f backend/Dockerfile -t mednexus-backend .

FROM python:3.11-slim AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

# libgomp: required by torch / onnx runtimes used by the embedding stack.
RUN apt-get update \
    && apt-get install -y --no-install-recommends libgomp1 curl \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /srv

# CPU-only torch first: the default wheel pulls ~2 GB of CUDA libraries that a
# CPU container never uses.
RUN pip install --index-url https://download.pytorch.org/whl/cpu "torch>=2.2.0"

# Dependencies change less often than code, so install them before copying it.
COPY requirements-kb.txt ./requirements-kb.txt
COPY backend/requirements.txt ./backend/requirements.txt
RUN pip install -r backend/requirements.txt -r requirements-kb.txt

COPY config ./config
COPY scripts ./scripts
COPY backend ./backend

# Run as an unprivileged user. /data holds uploads; /srv/storage holds the
# vector index (mounted read-write); /srv/backend/storage holds chat sessions.
RUN useradd --system --create-home --uid 10001 app \
    && mkdir -p /data/uploads /srv/storage /srv/backend/storage/sessions /srv/logs \
    && chown -R app:app /data /srv/storage /srv/backend/storage /srv/logs \
    && chmod +x /srv/backend/docker-entrypoint.sh
USER app

WORKDIR /srv/backend
ENV UPLOAD_DIR=/data/uploads \
    HF_HOME=/srv/storage/hf-cache \
    PORT=8000

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=10s --start-period=60s --retries=3 \
    CMD curl -fsS http://127.0.0.1:8000/live || exit 1

ENTRYPOINT ["/srv/backend/docker-entrypoint.sh"]
# One worker: the embedding model and vector index are loaded per process.
# Scale out with more containers rather than more workers.
CMD ["sh", "-c", "exec uvicorn app.main:app --host 0.0.0.0 --port ${PORT} --workers ${WEB_CONCURRENCY:-1} --proxy-headers --forwarded-allow-ips='*'"]
