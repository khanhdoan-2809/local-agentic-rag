# Stage 1: turn uv.lock into two small files, the torch version and the
# other locked requirements. The image below copies only these files, so a
# Docker layer is rebuilt only when the versions it installs change: editing
# README.md, the code or the project version keeps the dependency layers cached.
FROM python:3.11-slim AS lock

COPY --from=ghcr.io/astral-sh/uv:0.13.7 /uv /usr/local/bin/uv

WORKDIR /lock
COPY pyproject.toml uv.lock ./
# The lock has the CUDA build of torch for Linux (several GB), so torch and its
# CUDA packages are left out here and installed CPU-only below, like in CI.
RUN uv export --locked --no-dev --no-emit-project --no-hashes --no-annotate > all.txt \
 && sed -n 's/^torch==\([^ ;]*\).*/\1/p' all.txt | head -n 1 > torch-version \
 && grep -vE '^(torch|triton|nvidia-|cuda-)' all.txt > requirements.txt

# Stage 2: the API image
FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    HF_HOME=/models/hf

# uv binary, pinned to the same version used locally
COPY --from=ghcr.io/astral-sh/uv:0.13.7 /uv /usr/local/bin/uv

WORKDIR /app

# Layer 1: CPU-only torch at the uv.lock version (avoids ~3 GB of CUDA wheels).
# Rebuilt only when the torch version changes.
COPY --from=lock /lock/torch-version /tmp/torch-version
RUN uv pip install --system --no-cache "torch==$(cat /tmp/torch-version)" \
    --index-url https://download.pytorch.org/whl/cpu

# Layer 2: every other dependency at the uv.lock version, the same versions CI
# tests. Rebuilt only when that list changes.
COPY --from=lock /lock/requirements.txt /tmp/requirements.txt
RUN uv pip install --system --no-cache --no-deps -r /tmp/requirements.txt

# Layer 3: your code (changes often, so it goes last)
COPY pyproject.toml README.md ./
COPY src ./src
RUN uv pip install --system --no-cache --no-deps -e .

EXPOSE 8000
CMD ["uvicorn", "rag_assistant.api:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1"]
