FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY app ./app
COPY knowledge_base ./knowledge_base
COPY data/seed_orders.json ./data/seed_orders.json

# Run as a non-root user. /app/state holds the SQLite database (a Docker volume).
RUN useradd --create-home appuser \
    && mkdir -p /app/state \
    && chown -R appuser /app
USER appuser

ENV CS_DB_PATH=/app/state/support.db
EXPOSE 8000

CMD ["uvicorn", "--factory", "app.main:create_app", "--host", "0.0.0.0", "--port", "8000"]
