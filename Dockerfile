FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    HF_HOME=/models/hf

# uv binary (pin to the version you use locally: `uv --version`)
COPY --from=ghcr.io/astral-sh/uv:latest /uv /usr/local/bin/uv

WORKDIR /app

# Layer 1: CPU-only torch (avoids ~3 GB of CUDA wheels)
RUN uv pip install --system --no-cache \
    torch --index-url https://download.pytorch.org/whl/cpu

#  Layer 2: dependencies only, cached until pyproject.toml changes
COPY pyproject.toml README.md ./
RUN uv pip install --system --no-cache -r pyproject.toml

# Layer 3: your code (changes often, so it goes last)
COPY src ./src
RUN uv pip install --system --no-cache --no-deps -e .

EXPOSE 8000
CMD ["uvicorn", "rag_assistant.api:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1"]