FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    HF_HUB_DISABLE_TELEMETRY=1

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY app ./app
COPY samples ./samples

# Run as a non-root user. /app/state holds the SQLite database, clips waiting to be
# transcribed, and the downloaded speech model (a Docker volume).
RUN useradd --create-home appuser \
    && mkdir -p /app/state \
    && chown -R appuser /app
USER appuser

ENV RECEPTION_DB_PATH=/app/state/reception.db \
    RECEPTION_UPLOAD_DIR=/app/state/uploads \
    RECEPTION_WHISPER_CACHE_DIR=/app/state/models
EXPOSE 8000

CMD ["uvicorn", "--factory", "app.main:create_app", "--host", "0.0.0.0", "--port", "8000"]
