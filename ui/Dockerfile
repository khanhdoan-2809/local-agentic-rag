FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

# Small image: Streamlit + requests only (no torch, no models).
COPY requirements.txt .
RUN pip install --no-cache-dir --require-hashes -r requirements.txt \
 && pip uninstall -y setuptools wheel

COPY app.py .

# Don't run as root.
RUN useradd --create-home ui
USER ui

EXPOSE 8501
CMD ["streamlit", "run", "app.py", \
     "--server.address=0.0.0.0", "--server.port=8501", \
     "--server.headless=true", "--browser.gatherUsageStats=false", \
     "--client.toolbarMode=viewer"]