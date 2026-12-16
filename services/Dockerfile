# docu-store backend — single image, multiple entrypoints
#
# Default CMD runs the FastAPI API server.
# Workers override CMD in docker-compose:
#   read-worker:      .venv/bin/python -m infrastructure.read_worker
#   pipeline-worker:  .venv/bin/python -m infrastructure.pipeline_worker
#   temporal-worker:  .venv/bin/python -m infrastructure.temporal.worker
#   llm-worker:       .venv/bin/python -m infrastructure.temporal.llm_worker
#   plugin-consumer:  .venv/bin/python -m infrastructure.plugins.plugin_consumer

FROM python:3.15-slim

# System deps: librdkafka for confluent-kafka, poppler for pdf2image, wget for healthcheck,
# libgl1-mesa-glx + libglib2.0-0 for opencv (required by DECIMER/OCSR),
# libreoffice-impress (PPTX) + libreoffice-writer (DOCX) for Office→PDF conversion
# (ingestion) — same converter, format-specific LibreOffice filters.
# `upgrade` pulls Debian security fixes the base image hasn't picked up yet.
RUN apt-get update && \
    apt-get upgrade -y && \
    apt-get install -y --no-install-recommends \
      build-essential \
      librdkafka-dev \
      poppler-utils \
      wget \
      libgl1 \
      libglib2.0-0 \
      libreoffice-impress \
      libreoffice-writer \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY --from=ghcr.io/astral-sh/uv:latest /uv /uvx /bin/

# Deps layer — only re-runs when actual dependencies change (not version bumps)
COPY uv.lock ./
COPY pyproject.toml ./tmp_pyproject.toml
# Pin a placeholder version (instead of deleting the line) so the stripped file
# is identical across version bumps — keeping the deps layer cached — while still
# satisfying uv, which now requires project.version to be set or dynamic.
RUN sed 's/^version *=.*/version = "0.0.0"/' ./tmp_pyproject.toml > ./pyproject.toml && rm ./tmp_pyproject.toml
RUN uv sync --no-dev --no-install-project --frozen

# Point XLA at the cuda_nvcc wheel (libdevice + ptxas). Without this, DECIMER's
# GPU XLA convolutions fail "libdevice not found" and CSER silently extracts 0
# compounds. Harmless for non-TF/CPU processes sharing this image.
ENV XLA_FLAGS="--xla_gpu_cuda_data_dir=/app/.venv/lib/python3.12/site-packages/nvidia/cuda_nvcc"

# Restore real pyproject.toml (with version) + application code
COPY pyproject.toml ./
COPY application/ application/
COPY domain/ domain/
COPY infrastructure/ infrastructure/
COPY interfaces/ interfaces/

# Security fixes published since the cached apt layer above was built. Release
# and publish builds pass a fresh SECURITY_REFRESH, which re-runs only this
# layer and the ones after it; the dependency layers stay cached. --with-new-pkgs
# lets a fix that needs new dependencies through (LibreOffice 26.8 did); it
# still never removes a package.
ARG SECURITY_REFRESH
RUN apt-get update && apt-get upgrade -y --with-new-pkgs && rm -rf /var/lib/apt/lists/*

# Fail the build on a LibreOffice older than the October 2026 security batch
# (DSA-6543-1); base trixie lags trixie-security. Kept late so it never
# invalidates the cached dependency layers above.
RUN v="$(dpkg-query -W -f='${Version}' libreoffice-core)" && \
    dpkg --compare-versions "$v" ge "4:25.2.3-2+deb13u8" || \
    { echo "libreoffice-core $v predates DSA-6543-1" >&2; exit 1; }

# Non-root user (UID 1000 — standard for k8s SecurityContext). Volume mount
# points are created up front: a fresh named volume takes its owner from the
# image, and a path the image lacks is mounted root-owned and unwritable.
RUN useradd -r -u 1000 -m docustore && \
    mkdir -p /app/logs /data/blobs /home/docustore/.cache/huggingface && \
    chown -R docustore:docustore /app/logs /data/blobs /home/docustore/.cache
USER docustore

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=30s --retries=3 \
  CMD wget -qO- http://localhost:8000/health || exit 1

CMD [".venv/bin/uvicorn", "interfaces.api.main:app", "--host", "0.0.0.0", "--port", "8000", "--no-server-header"]
