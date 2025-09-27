# Dockerfile
FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1
ENV PYTHONUNBUFFERED=1

WORKDIR /app

COPY requirements.txt /app/
RUN pip install --no-cache-dir -r requirements.txt

COPY . /app

# Don't set CMD so Render can run different start commands per service.
# Recommended start commands (set on Render):
# Web service: uvicorn web_api:app --host 0.0.0.0 --port $PORT
# Worker:    python bot_worker.py

