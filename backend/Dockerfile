FROM python:3.12-slim

WORKDIR /app

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app/src

RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential \
    libpq-dev \
    && rm -rf /var/lib/apt/lists/* \
    && addgroup --system nexora \
    && adduser --system --ingroup nexora nexora

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY alembic.ini ./
COPY alembic ./alembic
COPY src ./src

RUN chown -R nexora:nexora /app
USER nexora

EXPOSE 8000

CMD ["sh", "-c", "alembic upgrade head && uvicorn nexora.main:app --host 0.0.0.0 --port 8000"]
