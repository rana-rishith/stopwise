# Route Optimizer image.  Build: docker build -t route-optimizer .
# Run with PostgreSQL: docker compose up --build -d   (see SETUP.md, "Docker")
# Run alone on SQLite:  docker run -p 8000:8000 -v ro-data:/data --env-file .env route-optimizer
#
# The image holds code only. API keys and passwords arrive at run time from
# .env / environment variables (.env is excluded by .dockerignore).
FROM python:3.15-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

# Install dependencies first so code-only changes rebuild quickly.
COPY pyproject.toml README.md ./
COPY src ./src
RUN pip install ".[postgres]"

# Run as an unprivileged user; /data holds the SQLite file (if used),
# session secret, proof-of-delivery photos, matrix cache and audit log.
RUN useradd --create-home --uid 10001 app && mkdir -p /data && chown app:app /data
USER app
ENV RO_DATA_DIR=/data
VOLUME ["/data"]

EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=30s --retries=3 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=4)"

# 1) create/upgrade the schema (+ demo data only when RO_SEED=1), 2) serve.
CMD ["sh", "-c", "route-optimizer init-db $([ \"$RO_SEED\" = 1 ] && echo --seed) && route-optimizer serve --host 0.0.0.0 --port 8000"]
