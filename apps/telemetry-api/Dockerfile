FROM python:3.11-slim

WORKDIR /app

COPY apps/telemetry-api/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY apps/telemetry-api/ /app/apps/telemetry-api/
COPY shared /app/shared/

ENV PYTHONPATH=/app
WORKDIR /app/apps/telemetry-api

EXPOSE 8080
CMD ["sh", "-c", "alembic upgrade head && exec uvicorn main:app --host 0.0.0.0 --port ${PORT:-8080} --proxy-headers"]
