# syntax=docker/dockerfile:1.7
# Multi-target image: `api` (REST API + review website + tests + eval tooling) and `worker`
# (adds Docling).

FROM python:3.12-slim AS base
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_LINK_MODE=copy \
    UV_COMPILE_BYTECODE=1 \
    UV_PROJECT_ENVIRONMENT=/opt/venv \
    HF_HOME=/opt/hf \
    PATH="/opt/venv/bin:$PATH"
RUN apt-get update \
    && apt-get install -y --no-install-recommends libzbar0 libglib2.0-0 curl \
    && rm -rf /var/lib/apt/lists/*
COPY --from=ghcr.io/astral-sh/uv:0.13.10 /uv /uvx /bin/
WORKDIR /app
COPY pyproject.toml uv.lock ./

FROM base AS api
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-install-project --no-default-groups --group dev --group eval
COPY . .
EXPOSE 8000
CMD ["sh", "-c", "alembic upgrade head && uvicorn api.main:app --host 0.0.0.0 --port 8000"]

FROM base AS worker
ARG INSTALL_OCR=false
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-install-project --no-default-groups --group eval --group parsing \
    && if [ "$INSTALL_OCR" = "true" ]; then \
         uv sync --frozen --no-install-project --no-default-groups --group eval --group parsing --group ocr; \
       fi
# Pre-fetch Docling's layout/table models so the first job doesn't download them.
RUN docling-tools models download || echo "docling model prefetch skipped"
COPY . .
CMD ["python", "-m", "worker.main"]
