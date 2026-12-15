FROM python:3.11-slim AS lock

COPY --from=ghcr.io/astral-sh/uv:0.13.7 /uv /usr/local/bin/uv

WORKDIR /lock
COPY pyproject.toml uv.lock ./
RUN uv export --locked --no-dev --no-emit-project --no-hashes --no-annotate > all.txt \
 && sed -n 's/^torch==\([^ ;]*\).*/\1/p' all.txt | head -n 1 > torch-version \
 && grep -vE '^(torch|triton|nvidia-|cuda-)' all.txt > requirements.txt

FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    HF_HOME=/models/hf

WORKDIR /app

COPY --from=lock /lock/torch-version /tmp/torch-version
RUN --mount=from=ghcr.io/astral-sh/uv:0.13.7,source=/uv,target=/bin/uv \
    uv pip install --system --no-cache "torch==$(cat /tmp/torch-version)" \
      --index-url https://download.pytorch.org/whl/cpu \
 && rm -rf /usr/local/lib/python3.*/site-packages/torch/test

COPY --from=lock /lock/requirements.txt /tmp/requirements.txt
RUN --mount=from=ghcr.io/astral-sh/uv:0.13.7,source=/uv,target=/bin/uv \
    uv pip install --system --no-cache --no-deps -r /tmp/requirements.txt

ENV PYTHONPATH=/app/src
COPY --link src ./src

EXPOSE 8000
# One worker on purpose. Chats run in parallel anyway (40 threads, capped by
# MAX_CONCURRENT_CHATS). More workers would each load the models again
# (GBs of RAM), and embedded Chroma allows only ONE process writing to its
# folder. Chat history, caches, rate limits and the index version are
# already in Redis, so the API is ready for more processes once ingest runs
# in a single writer process (the background-jobs module).
CMD ["uvicorn", "rag_assistant.api:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1"]
