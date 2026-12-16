# Application runtime image: Python 3.12 + Gunicorn
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

# Run as an unprivileged user (UID 1000), not as root
RUN useradd --uid 1000 --create-home appuser
USER appuser

EXPOSE 8000

# 2 worker processes; --preload creates DB tables once before forking
CMD ["gunicorn", "--workers", "2", "--bind", "0.0.0.0:8000", "--preload", "--access-logfile", "-", "app:app"]
