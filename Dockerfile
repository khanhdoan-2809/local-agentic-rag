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

# Who may sign the certificate of an RDS database. DATABASE_URL names this file:
# ?sslmode=verify-full&sslrootcert=/etc/ssl/rds.pem
ADD --chmod=644 https://truststore.pki.rds.amazonaws.com/ap-southeast-1/ap-southeast-1-bundle.pem /etc/ssl/rds.pem

ENV PYTHONPATH=/app/src
COPY --link src ./src

EXPOSE 8000
# API processes: uvicorn reads WEB_CONCURRENCY. 1 is usually right: chats
# already run in parallel (40 threads, capped by MAX_CONCURRENT_CHATS), and
# every extra process loads the models again (GBs of RAM).
# More than 1 needs INGEST_WORKER=external (the API checks at startup):
# embedded Chroma allows one writing process, so the separate worker is it.
ENV WEB_CONCURRENCY=1
CMD ["uvicorn", "rag_assistant.api:app", "--host", "0.0.0.0", "--port", "8000"]
