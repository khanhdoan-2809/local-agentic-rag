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

WORKDIR /app

# uv (pinned to the version used locally) is mounted only while installing,
# so it is not shipped in the image (42 MB).

# Layer 1: CPU-only torch at the uv.lock version (avoids ~3 GB of CUDA wheels).
# Rebuilt only when the torch version changes. torch/test is 109 MB of C++
# test programs that torch never loads, so it is removed in the same step.
COPY --from=lock /lock/torch-version /tmp/torch-version
RUN --mount=from=ghcr.io/astral-sh/uv:0.13.7,source=/uv,target=/bin/uv \
    uv pip install --system --no-cache "torch==$(cat /tmp/torch-version)" \
      --index-url https://download.pytorch.org/whl/cpu \
 && rm -rf /usr/local/lib/python3.*/site-packages/torch/test

# Layer 2: every other dependency at the uv.lock version, the same versions CI
# tests. Rebuilt only when that list changes.
COPY --from=lock /lock/requirements.txt /tmp/requirements.txt
RUN --mount=from=ghcr.io/astral-sh/uv:0.13.7,source=/uv,target=/bin/uv \
    uv pip install --system --no-cache --no-deps -r /tmp/requirements.txt

# Layer 3: your code (changes often, so it goes last). Python finds it through
# PYTHONPATH instead of `pip install -e .`. With --link and no RUN after it,
# Docker builds this layer without unpacking the 1.5 GB of layers above, so a
# code change rebuilds in seconds (in CI they are not even downloaded).
# The CLI runs as `python -m rag_assistant.cli` inside the container.
ENV PYTHONPATH=/app/src
COPY --link src ./src

EXPOSE 8000
CMD ["uvicorn", "rag_assistant.api:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1"]
